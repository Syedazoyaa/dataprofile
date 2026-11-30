"""Person-level and population-level realism checks over independent seeds.

Targets are read from the committed reference tables. Tolerances are sampling
allowances (about 1000-1500 profiles per country), not tuned to the output.
"""
import math
import statistics as st

import pytest

from app import economy
from app.generator import generate_profiles
from app.geography import COUNTRIES, _places, get_context
from app.geography_world import COUNTRIES_WORLD
from app.rules import assess_profile
from app.schemas import PROFILE_COLUMNS
from app.utils import profile_rng

SEEDS = (11, 202, 3003, 40404, 505050)
SAMPLE = ("India", "Nigeria", "Brazil", "South Africa", "Germany", "United States", "Japan", "Pakistan")
PER_SEED = 300
WORKING = {"Employed full-time", "Employed part-time", "Self-employed", "Contributing family worker"}


@pytest.fixture(scope="module")
def population():
    return {c: [generate_profiles(PER_SEED, s, country=c) for s in SEEDS] for c in SAMPLE}


def pooled(population, c):
    return [p for batch in population[c] for p in batch]


def ref(c):
    return economy.country(COUNTRIES[c]["code"])


# --- person level ---------------------------------------------------------------
def test_every_profile_is_valid_and_consistent(population):
    for c in SAMPLE:
        for p in pooled(population, c):
            result = assess_profile(p, include_behavioral=False)
            assert result["valid"], result["violations"]
            assert p["annual_income"] == 12 * p["monthly_income"]
            assert p["years_of_experience"] <= p["age"] - 16
            if p["monthly_income"]:
                assert p["monthly_income"] == p["monthly_expenses"] + p["monthly_savings"]


def test_validator_rejects_contradictions(population):
    worker = next(p for p in pooled(population, "India") if p["isco_code"].startswith("61"))
    for change in ({"isic_section": "K"}, {"occupation": "Wrong title"}, {"annual_income": worker["annual_income"] + 1},
                   {"employment_status": "Unemployed"}, {"dependents_count": 50}, {"household_earners": 99}):
        assert not assess_profile({**worker, **change}, include_behavioral=False)["valid"], change


def test_occupation_education_and_industry_agree(population):
    for c in SAMPLE:
        for p in pooled(population, c):
            code = p["isco_code"]
            if code[0] == "2":
                assert p["years_of_education"] >= 12 and p["age"] >= 21
            if code.startswith("221"):
                assert p["education_level"] in {"Undergraduate", "Postgraduate"}
            if code.startswith("61"):
                assert p["industry"] == "Agriculture"
            if code.startswith("23"):
                assert p["industry"] not in {"Agriculture", "Manufacturing", "Construction"}


# --- population level -------------------------------------------------------------
@pytest.mark.parametrize("c", SAMPLE)
def test_wages_match_benchmarks(population, c):
    r = ref(c)
    pay = [p["annual_income"] for p in pooled(population, c) if p["employment_status"].startswith("Employed")]
    target = r["median_ppp"] * r["ppp"] * 12
    # 4 standard errors of a lognormal sample median.
    se = 1.25 * economy.gini_sigma(r["gini"]) / math.sqrt(len(pay))
    assert abs(math.log(st.median(pay) / target)) < 4 * se + 0.05, (st.median(pay), target, len(pay))


@pytest.mark.parametrize("c", SAMPLE)
def test_participation_matches_by_sex(population, c):
    r = ref(c)
    for gender, sex in (("Male", "M"), ("Female", "F")):
        group = [p for p in pooled(population, c) if p["gender"] == gender and 25 <= p["age"] <= 54]
        got = sum(p["labour_force_status"] != "Outside the labour force" for p in group) / len(group)
        want = r["lfpr"][sex][1]
        assert abs(got - want) < 4 * math.sqrt(0.25 / len(group)), (c, sex, got, want)


@pytest.mark.parametrize("c", SAMPLE)
def test_education_urban_and_informality(population, c):
    r, rows = ref(c), pooled(population, c)
    adults = [p for p in rows if p["age"] >= 25]
    want = sum(n * sum(r["education"][s][min(5, 1 + (5 * i - 10) // 10)][4:]) for s in "FM" for i, n in enumerate(r["age"][s]) if i >= 2)
    want /= sum(n for s in "FM" for i, n in enumerate(r["age"][s]) if i >= 2)
    got = sum(p["education_level"] in {"Professional diploma", "Undergraduate", "Postgraduate"} for p in adults) / len(adults)
    assert abs(got - want) < 0.06, (got, want)
    assert all((p["city"] in {x[1] for k in "UR" for x in _places()[COUNTRIES[c]["code"]][k]}) for p in rows)
    workers = [p for p in rows if p["employment_status"] in WORKING]
    lo, hi = min(r["informal"]), max(r["informal"])
    share = sum(p["informal_employment"] for p in workers) / len(workers)
    assert lo * 0.5 <= share <= min(1, hi + 0.1), (share, r["informal"])


def test_urban_share_follows_country():
    for c in SAMPLE:
        hits = sum(get_context(profile_rng(5, i), "specific", c).urban_rural == "Urban" for i in range(1500)) / 1500
        assert abs(hits - COUNTRIES[c]["urban_share"]) < 0.05


def test_results_are_stable_across_seeds(population):
    for c in SAMPLE:
        rates = [sum(p["employment_status"] in WORKING for p in batch) / PER_SEED for batch in population[c]]
        assert max(rates) - min(rates) < 0.16, (c, rates)
        assert len({tuple(p["monthly_income"] for p in batch) for batch in population[c]}) == len(SEEDS)


def test_inequality_and_work_patterns_differ_between_countries(population):
    def gini(c):
        v = sorted(p["annual_income"] for p in pooled(population, c) if p["employment_status"].startswith("Employed"))
        return sum((2 * i - len(v) + 1) * x for i, x in enumerate(v)) / (len(v) * sum(v))
    assert gini("South Africa") > gini("Japan") + 0.1
    agri = {c: sum(p["isic_section"] == "A" for p in pooled(population, c)) for c in SAMPLE}
    assert agri["India"] > 4 * agri["Germany"]
    for c in SAMPLE:
        assert any(p["employment_status"] == "Unemployed" for p in pooled(population, c))
        assert any(p["employment_status"] == "Retired" for p in pooled(population, c))


def test_household_model(population):
    for c in SAMPLE:
        rows = pooled(population, c)
        paid = [p for p in rows if p["monthly_income"]]
        rates = [p["monthly_savings"] / p["monthly_income"] for p in paid]
        assert -0.2 < st.median(rates) < 0.35
        assert any(r < 0 for r in rates), "dissaving must be possible"
        assert len({round(r, 2) for r in rates}) > 20, "no fixed savings rate"
        size = economy._size_weights(COUNTRIES[c]["code"])
        want = sum((i + 1) * w for i, w in enumerate(size)) / sum(size)
        assert abs(st.mean(p["household_size"] for p in rows) / want - 1) < 0.1


# --- registry and API contract -------------------------------------------------------
def test_m49_currency_and_coverage():
    import csv
    from pathlib import Path
    raw = Path(__file__).resolve().parent.parent / "data" / "raw" / "labour"
    official = {r["iso3"]: r for r in csv.DictReader(open(raw / "un_m49.csv", encoding="utf-8"))}
    active = {r["currency"] for r in csv.DictReader(open(raw / "iso4217.csv", encoding="utf-8"))}
    for name, item in COUNTRIES.items():
        row = official[item["alpha3"]]
        assert item["m49"] == item["numeric"] == row["m49"], name
        assert item["subregion"] in {row["subregion"], row["intermediate"]}, name
        assert item["currency"] in active, name
        assert item["income"] > 0 and len(item["places"]) >= 1, name
    for big in ("India", "China", "United States", "Indonesia", "Brazil", "Nigeria", "Pakistan"):
        assert len(COUNTRIES[big]["places"]) >= 100, big
    assert COUNTRIES["Bulgaria"]["currency"] == "EUR" and COUNTRIES["Zimbabwe"]["currency"] == "ZWG"
    assert set(COUNTRIES) == set(COUNTRIES_WORLD)


def test_balanced_and_population_sampling():
    def top(mode):
        names = [get_context(profile_rng(9, i), "global", country_sampling=mode).country for i in range(3000)]
        return sum(n in {"India", "China"} for n in names) / 3000
    assert top("balanced") < 0.03
    world = sum(v["population"] for v in COUNTRIES.values())
    want = (COUNTRIES["India"]["population"] + COUNTRIES["China"]["population"]) / world
    assert abs(top("population") - want) < 0.04


def test_schema_size_and_determinism():
    assert len(PROFILE_COLUMNS) >= 450
    assert generate_profiles(20, 5) == generate_profiles(20, 5)
    assert generate_profiles(20, 5) != generate_profiles(20, 6)
    from fastapi.testclient import TestClient
    from app.main import app
    body = TestClient(app).post("/generate", json={"count": 5, "seed": 1, "country_sampling": "population"}).json()
    assert {"count", "seed", "profiles", "feature_count"} <= set(body)
