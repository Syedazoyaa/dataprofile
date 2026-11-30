"""PERSON -> OCCUPATION -> INCOME -> HOUSEHOLD model.

Every distribution comes from ``data/reference/labour_reference.json`` (ILOSTAT,
World Bank, UN DESA; see scripts/build_labour_reference.py). Choices without a
published source are in ``data/reference/model_assumptions.json``. Earnings are
modelled in PPP dollars per month and converted to local currency once.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from statistics import NormalDist

_DATA = Path(__file__).resolve().parent.parent / "data" / "reference"
_NORMAL = NormalDist()

EDUCATION_LABELS = ("No formal education", "School education", "School education", "School education",
                    "Professional diploma", "Undergraduate", "Postgraduate")
EDUCATION_YEARS = (0, 6, 9, 12, 14, 16, 18)
_EDU4 = (0, 1, 1, 2, 2, 3, 3)          # 7 levels -> ILO LTB/BAS/INT/ADV aggregates
_HOURS = ((4, 14), (15, 29), (30, 34), (35, 39), (40, 48), (49, 66))
_WEEKS_PER_MONTH_DAYS = 365 / 12
PART_TIME_HOURS = 35
NOT_WORKING = ("School student", "Student", "Retired", "Unemployed", "Not in labour force")


@lru_cache(maxsize=1)
def snapshot() -> dict:
    return json.loads((_DATA / "labour_reference.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def assumptions() -> dict:
    return json.loads((_DATA / "model_assumptions.json").read_text(encoding="utf-8"))


def country(code: str) -> dict:
    return snapshot()["countries"][code]


def median_annual_wage(code: str) -> int:
    """Median annual earnings of employees in local currency."""
    ref = country(code)
    return max(12, round(ref["median_ppp"] * ref["ppp"] * 12))


def gini_sigma(gini: float) -> float:
    """Log standard deviation of a lognormal with this Gini coefficient."""
    return math.sqrt(2) * _NORMAL.inv_cdf((min(max(gini, 0.12), 0.75) + 1) / 2)


def _pick(rng, values, weights):
    return rng.choices(values, weights=weights, k=1)[0]


@lru_cache(maxsize=1)
def _titles() -> tuple[dict, dict]:
    """({sub-major: {minor: [unit codes]}}, code -> title)."""
    titles = snapshot()["isco_titles"]
    tree: dict[str, list[str]] = {}
    for code in titles:
        if len(code) == 4:
            tree.setdefault(code[:2], []).append(code)
    return tree, titles


# --- Demography ---------------------------------------------------------------
@lru_cache(maxsize=4096)
def _age_weights(code: str, lo: int, hi: int):
    cells, weights = [], []
    for sex, counts in country(code)["age"].items():
        for i, n in enumerate(counts):
            for age in range(15 + 5 * i, 20 + 5 * i):
                if lo <= age <= hi:
                    cells.append((age, sex))
                    weights.append(n / 5)
    total = 0.0
    cumulative = []
    for w in weights:
        total += w
        cumulative.append(total)
    return cells, cumulative


def draw_age_sex(rng, code: str, age_range=None) -> tuple[int, str]:
    lo, hi = age_range or (16, 78)
    cells, cumulative = _age_weights(code, lo, hi)
    return rng.choices(cells, cum_weights=cumulative, k=1)[0]


def draw_gender(rng, sex: str) -> str:
    """Recorded sex drives labour statistics; gender adds the unmeasured non-binary share."""
    if rng.random() < assumptions()["non_binary_share"]:
        return "Non-binary"
    return "Female" if sex == "F" else "Male"


def _band(age: int) -> int:
    return 0 if age < 25 else min(5, 1 + (age - 25) // 10)


def _age4(age: int) -> int:
    """ILO aggregate age bands 15-24, 25-54, 55-64, 65+."""
    return 0 if age < 25 else 1 if age < 55 else 2 if age < 65 else 3


def draw_education(rng, ref: dict, sex: str, age: int, tilt: float = 0.0) -> int:
    """Attainment level 0-6; ``tilt`` (-1..1) is a mild conscientiousness/openness shift."""
    weights = [w * math.exp(0.12 * tilt * (i - 3)) if age >= EDUCATION_YEARS[i] + 6 else 0.0
               for i, w in enumerate(ref["education"][sex][_band(age)])]
    if not any(weights):
        weights[0] = 1.0
    return _pick(rng, range(7), weights)


def draw_labour_status(rng, ref: dict, sex: str, age: int) -> str:
    """Employed / Unemployed / Student / Retired / Not in labour force."""
    lfpr = ref["lfpr"][sex]
    if age < 25:
        # Participation climbs through the 15-24 band; mean over the band is the ILO rate.
        rate = min(0.97, lfpr[0] * (0.35 + 1.3 * (age - 15) / 9))
    elif age < 55:
        rate = lfpr[1]
    elif age < 65:
        # 55-64 band: linear decline through the band, keeping its mean.
        step = min(lfpr[2], lfpr[1] - lfpr[2], 0.30) if lfpr[1] > lfpr[2] else 0.0
        rate = lfpr[2] + step * (59.5 - age) / 5
    else:
        rate = min(0.97, lfpr[3] * (1.75 - 1.25 * (age - 65) / 13))
    if rng.random() < rate:
        u = ref["unemployment"][sex][0 if age < 25 else 1]
        return "Unemployed" if rng.random() < u else "Employed"
    if age < 30:
        # Enrolment among inactive youth: 1 - employed - NEET, as a share of the inactive.
        employed = lfpr[0] * (1 - ref["unemployment"][sex][0])
        inactive = max(0.05, 1 - lfpr[0])
        enrolled = min(1.0, max(0.05, (1 - employed - ref["neet"][sex]) / inactive))
        by_age = 1.15 if age < 18 else 1.0 if age < 22 else 0.8 if age < 25 else 0.35 if age < 28 else 0.15
        if rng.random() < min(0.99, enrolled * by_age):
            return "Student"
        return "Not in labour force"
    if age >= 55 and rng.random() < lfpr[1] * min(1.0, (age - 50) / 12):
        return "Retired"       # ever-active probability follows prime-age participation
    return "Not in labour force"


# --- Occupation and industry -----------------------------------------------------
def draw_occupation(rng, ref: dict, sex: str, age: int, edu: int) -> tuple[str, str]:
    """(ISCO-08 unit group, ISIC section) consistent with sex, age and education."""
    rules = assumptions()
    min_edu, min_age = rules["skill_min_education"], rules["skill_min_age"]

    def allowed(code):
        return all(edu >= min_edu.get(code[:n], 0) and age >= min_age.get(code[:n], 0) for n in (1, 2, 3))

    by_edu, by_age = ref["occ_edu"][_EDU4[edu]], ref["occ_age"][_age4(age)]
    weights = [p * e * a if allowed(str(i + 1)) else 0.0
               for i, (p, e, a) in enumerate(zip(ref["occ"][sex], by_edu, by_age))]
    major = str(_pick(rng, range(1, 10), weights) if any(weights) else 9)
    tree, _ = _titles()
    # Sub-majors that still contain an allowed unit group for this person.
    options = {s: [u for u in tree[s] if allowed(u)] for s in snapshot()["isco_submajor"] if s[0] == major}
    weights = [w if options[s] else 0.0 for s, w in zip(options, ref["occ2"][major])]
    sub = _pick(rng, list(options), weights) if any(weights) else rng.choice([s for s in options if options[s]])
    unit = rng.choice(options[sub])
    affinity, excluded = rules["isco_isic_affinity"].get(sub, {}), rules["isco_isic_excluded"].get(sub, "")
    isic = snapshot()["isic"]
    weights = [0.0 if s in excluded else (w + 1e-4 * (s in affinity)) * affinity.get(s, 1)
               for s, w in zip(isic, ref["isic"][major])]
    return unit, _pick(rng, isic, weights if any(weights) else None)


# --- Earnings ----------------------------------------------------------------------
def _systematic(ref: dict, sex: str, age: int, edu: int, isic: str, urban: bool, hours: int, extra_years: float) -> float:
    """Log pay shift from personal and job characteristics within an occupation.

    Published premia are marginal, so part of each already works through the
    occupation; only ``within_occupation_share`` of it is applied again.
    """
    share = assumptions()["within_occupation_share"]
    log = (math.log(ref["wage_edu"][_EDU4[edu]]) + math.log(ref["wage_age"][_age4(age)])
           + math.log(ref["wage_sex"][sex]) + math.log(ref["wage_geo"][0 if urban else 1])
           + math.log(ref["wage_isic"][ord(isic) - 65]))
    part_time = math.log(min(1.0, max(hours, 4) / 40))
    return share * log + part_time + assumptions()["experience_return_per_year"] * extra_years


def draw_job(rng, ref: dict, sex: str, age: int, edu: int, urban: bool, experience: int, trait_z: float = 0.0) -> dict:
    """Occupation, status, hours, informality and monthly PPP earnings for an employed person."""
    rules = assumptions()
    unit, isic = draw_occupation(rng, ref, sex, age, edu)
    major = unit[0]
    status = _pick(rng, ("Employee", "Employer", "Own-account worker", "Contributing family worker"), ref["status"][major])
    if status == "Employer" and age < 21:
        status = "Own-account worker"
    lo, hi = _HOURS[_pick(rng, range(6), ref["hours"][sex])]
    hours = rng.randint(lo, hi)
    informal_rate = ref["informal"][0 if status == "Employee" else 1]
    if status == "Employee":
        informal_rate *= ref["informal_occ"][int(major) - 1]
    informal = status == "Contributing family worker" or rng.random() < min(0.995, informal_rate)
    expected = max(0, min(age, 60) - EDUCATION_YEARS[edu] - 6) * 0.85
    log = _systematic(ref, sex, age, edu, isic, urban, hours, experience - expected)
    rho = rules["trait_income_correlation"]
    z = rho * trait_z + math.sqrt(1 - rho * rho) * rng.gauss(0, 1)
    calibration = ref.get("calibration")
    if status == "Contributing family worker":
        pay = 0.0
    elif status == "Employee":
        shift, sigma = (calibration["employee"][int(major) - 1] if calibration
                        else (0.0, gini_sigma(ref["gini_occ"][int(major) - 1])))
        pay = ref["median_ppp"] * math.exp(math.log(ref["wage_occ"][int(major) - 1]) + log + shift + sigma * z)
    else:
        ratio, spread = ref["self_employment"]
        shift, sigma = calibration["self"] if calibration else (0.0, spread)
        occ = rules["within_occupation_share"] * math.log(ref["wage_occ"][int(major) - 1])
        pay = ref["median_ppp"] * ratio * math.exp(occ + log + shift + sigma * z)
    return {"isco": unit, "isic": isic, "status": status, "hours": hours, "informal": informal,
            "pay_ppp": pay, "systematic": log}


def draw_experience(rng, ref: dict, sex: str, age: int, edu: int) -> int:
    """Years worked: potential years minus gaps that grow with the country's inactivity."""
    start = max(16, EDUCATION_YEARS[edu] + 6)
    potential = max(0, age - start)
    inactivity = 1 - ref["lfpr"][sex][1]
    gap = min(0.8, max(0.0, rng.gauss(0.05 + 0.45 * inactivity, 0.07)))
    return max(0, int(potential * (1 - gap)))


def calibrate(code: str, n: int = 4000) -> dict:
    """Centre pay so occupation medians and within-occupation spread match the tables.

    Run once by the build script; results are stored in the snapshot. Means, sex
    and occupation relativities and deciles are not fitted, so they stay checks.
    """
    import random
    import numpy as np

    ref = {k: v for k, v in country(code).items() if k != "calibration"}
    rng = random.Random(f"calibrate:{code}")
    employee, own, weights = {i: [] for i in range(9)}, [], []
    while len(weights) < n:
        age, sex = draw_age_sex(rng, code)
        if draw_labour_status(rng, ref, sex, age) != "Employed":
            continue
        edu = draw_education(rng, ref, sex, age)
        job = draw_job(rng, ref, sex, age, edu, rng.random() < ref["urban"], draw_experience(rng, ref, sex, age, edu))
        weights.append(1)
        if job["status"] == "Employee":
            employee[int(job["isco"][0]) - 1].append(job["systematic"])
        elif job["status"] != "Contributing family worker":
            own.append(job["systematic"] + assumptions()["within_occupation_share"]
                       * math.log(ref["wage_occ"][int(job["isco"][0]) - 1]))
    everyone = [x for v in employee.values() for x in v]
    out = []
    for i in range(9):
        sample = employee[i] if len(employee[i]) >= 25 else everyone
        var = float(np.var(sample)) if sample else 0.0
        target = gini_sigma(ref["gini_occ"][i])
        out.append([-float(np.median(sample)) if sample else 0.0, math.sqrt(max(target ** 2 - var, 0.15 ** 2))])
    # One common extra variance aligns total employee inequality with the published
    # Gini, and one common shift puts the employee median on the national median.
    normal = np.random.default_rng(0)
    z = {i: normal.standard_normal(len(v)) for i, v in employee.items()}

    def log_pay(extra):
        return np.concatenate([math.log(ref["wage_occ"][i]) + np.array(v) + out[i][0]
                               + math.sqrt(out[i][1] ** 2 + extra) * z[i] for i, v in employee.items() if v])

    def gini(extra):
        pay = np.sort(np.exp(log_pay(extra)))
        return float(((2 * np.arange(len(pay)) - len(pay) + 1) * pay).sum() / (len(pay) * pay.sum()))

    lo, hi = 0.0, 1.0
    for _ in range(14):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if gini(mid) < ref["gini"] else (lo, mid)
    level = float(np.median(log_pay(lo)))
    spread = ref["self_employment"][1]
    own_pay = np.array(own or [0.0])
    sigma = math.sqrt(max(spread ** 2 - float(np.var(own_pay)), 0.15 ** 2))
    return {"size_tilt": _calibrate_size_tilt(rng, code, ref),
            "employee": [[round(a - level, 4), round(math.sqrt(b * b + lo), 4)] for a, b in out],
            "self": [round(-float(np.median(own_pay + sigma * normal.standard_normal(len(own_pay)))), 4), round(sigma, 4)]}


def lognormal(rng, sigma: float) -> float:
    return math.exp(rng.gauss(0, sigma))


def other_income(rng, ref: dict, status: str, age: int) -> tuple[float, str]:
    """(monthly PPP income, source) for people without a job."""
    rules = assumptions()
    if status == "Retired" and rng.random() < ref["pension_coverage"]:
        return (ref["median_ppp"] * rules["pension_replacement_of_median_wage"]
                * lognormal(rng, rules["pension_log_sigma"]), "Pension")
    if status == "Not in labour force" and age >= 65 and rng.random() < ref["pension_coverage"]:
        return (ref["median_ppp"] * 0.6 * rules["pension_replacement_of_median_wage"]
                * lognormal(rng, rules["pension_log_sigma"]), "Pension")
    if status == "Unemployed" and rng.random() < ref["unemployment_cover"]:
        return (ref["median_ppp"] * rules["benefit_replacement_of_median_wage"]
                * lognormal(rng, rules["benefit_log_sigma"]), "Social benefit")
    return 0.0, "None"


def draw_member_income(rng, ref: dict, sex: str, age_band: int = 1, z: float = 0.0) -> float:
    """Monthly PPP income of another adult in the household (0 when not earning)."""
    if rng.random() >= ref["lfpr"][sex][age_band] * (1 - ref["unemployment"][sex][1]):
        if age_band == 3 and rng.random() < ref["pension_coverage"]:
            return other_income(rng, ref, "Retired", 70)[0]
        return 0.0
    i = _pick(rng, range(9), ref["occ"][sex])
    status = _pick(rng, range(4), ref["status"][str(i + 1)])
    if status == 3:
        return 0.0
    rho = assumptions()["spouse_income_correlation"]
    noise = rho * z + math.sqrt(1 - rho * rho) * rng.gauss(0, 1)
    if status == 0:
        return ref["median_ppp"] * ref["wage_occ"][i] * math.exp(gini_sigma(ref["gini_occ"][i]) * noise)
    ratio, spread = ref["self_employment"]
    return ref["median_ppp"] * ratio * math.exp(spread * noise)


# --- Family and household -------------------------------------------------------------
def draw_marital(rng, ref: dict, sex: str, age: int) -> str:
    row = ref["marital"][sex][min(10, (age - 15) // 5)]
    if age < 18:      # published 15-19 rates are concentrated at 18-19
        row = [1 - 0.4 * (1 - row[0]), 0.4 * row[1], 0.4 * row[2], 0.4 * row[3]]
    return _pick(rng, ("Single", "Married", "In a relationship", "Separated/Widowed"), row)


@lru_cache(maxsize=None)
def _home_share(age: int, sex: str) -> float:
    """Share of lifetime births that happened and whose child is still under 18 at home."""
    dist = NormalDist(28 if sex == "F" else 31, 6)
    return max(0.0, dist.cdf(age) - dist.cdf(age - 19))


def draw_children(rng, ref: dict, sex: str, age: int, marital: str, year: int) -> int:
    """Children living at home, from the cohort's fertility and timing of births."""
    if age < 20 or marital == "Single" and rng.random() > 0.12:
        return 0
    birth_year = year - age
    index = min(10, max(0, round((birth_year + 28 - 1975) / 5)))
    row = ref["marital"][sex][min(10, (age - 15) // 5)]
    ever = max(0.15, 1 - 0.88 * row[0])
    mean = min(6.0, ref["tfr"][index] * _home_share(age, sex) / ever)
    # Poisson draw; fathers/mothers living apart after separation keep fewer at home.
    if marital == "Separated/Widowed" and sex == "M":
        mean *= 0.4
    limit, k, p = math.exp(-mean), 0, rng.random()
    while p > limit and k < 8:
        k += 1
        p *= rng.random()
    return k


@lru_cache(maxsize=None)
def _size_weights(code: str) -> tuple:
    """Household sizes 1..12 from UN DESA bands, weighted by adults: profiles are adults."""
    h = country(code)["household"]
    p1, p23, p45, p6 = h["bands"]
    per_household = [p1, p23 * 0.55, p23 * 0.45, p45 * 0.56, p45 * 0.44]
    known = sum((i + 1) * p for i, p in enumerate(per_household))
    mean6 = min(11.0, max(6.2, (h["avg"] - known) / p6)) if p6 > 0.001 else 6.5
    decay = (mean6 - 6) / (mean6 - 5)
    tail = [decay ** k for k in range(7)]
    per_household += [p6 * t / sum(tail) for t in tail]
    return tuple(p * (1 if i == 0 else 2 + 0.4 * (i - 1)) for i, p in enumerate(per_household))


def _has_partner(rng, marital: str) -> bool:
    return marital == "Married" or (marital == "In a relationship" and rng.random() < 0.55)


def _calibrate_size_tilt(rng, code: str, ref: dict, n: int = 2000) -> float:
    """Tilt that keeps the mean household size once spouse and children are fixed."""
    weights = _size_weights(code)
    target = sum((i + 1) * w for i, w in enumerate(weights)) / sum(weights)
    cores = [0] * 13
    for _ in range(n):
        age, sex = draw_age_sex(rng, code)
        marital = draw_marital(rng, ref, sex, age)
        cores[min(12, 1 + _has_partner(rng, marital) + draw_children(rng, ref, sex, age, marital, 2026))] += 1
    lo, hi = -2.5, 1.0
    for _ in range(25):
        mid = (lo + hi) / 2
        mean = 0.0
        for core, count in enumerate(cores):
            if count:
                w = [(weights[s - 1] + 1e-9) * math.exp(mid * s) for s in range(core, 13)]
                mean += count * sum(x * s for x, s in zip(w, range(core, 13))) / sum(w) / n
        lo, hi = (mid, hi) if mean < target else (lo, mid)
    return round(lo, 4)


def draw_household(rng, code: str, sex: str, age: int, marital: str, children: int) -> dict:
    partner = _has_partner(rng, marital)
    core = 1 + partner + children
    weights = _size_weights(code)
    tilt = country(code)["calibration"]["size_tilt"]
    sizes = range(core, 13)
    size = _pick(rng, sizes, [(weights[s - 1] + 1e-9) * math.exp(tilt * s) for s in sizes]) if core < 13 else core
    if age < 18 and size == 1:
        size = 2
    others = size - core
    young = age < 30 and not partner
    parents = 0
    if others:
        p = 0.9 if age < 22 else 0.75 if age < 30 else 0.45 if age < 40 else 0.22 if age < 55 else 0.05
        if rng.random() < (p if not partner else p * 0.6):
            parents = min(others, 2 if rng.random() < 0.6 else 1)
    return {"size": size, "partner": partner, "parents": parents, "others": others - parents, "young": young}


def household_budget(rng, ref: dict, size: int, own_ppp: float, others_ppp: float, planning: float) -> tuple[float, float]:
    """(household income, household consumption) in PPP dollars per month.

    Consumption = living-cost floor + a propensity to consume out of the rest, so
    poor households dissave or rely on support and richer ones save more.
    """
    rules = assumptions()
    income = own_ppp + others_ppp
    floor = (rules["subsistence_ppp_dollars_per_person_day"] * _WEEKS_PER_MONTH_DAYS
             * size ** rules["economies_of_scale_in_household_size"])
    mpc = rng.gauss(rules["marginal_propensity_to_consume"] - 0.16 * (planning - 0.5), rules["marginal_propensity_spread"])
    if income <= floor:
        return income, floor * rng.uniform(0.75, 1.05)
    return income, floor + min(1.08, max(0.45, mpc)) * (income - floor)
