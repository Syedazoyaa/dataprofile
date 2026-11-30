"""Build data/reference/labour_reference.json and places.json from data/raw/labour.

Every block is either a direct published table ("observed") or, where a country
does not publish it, the average of its five most similar publishing countries
("estimated": similarity uses agricultural and self-employment shares,
urbanisation, internet use and life expectancy -- never GDP or GNI). Estimated
blocks are listed per country under "estimated".

Run:  python scripts/acquire_labour_data.py && python scripts/build_labour_reference.py
"""
from __future__ import annotations

import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.geography_world import COUNTRIES_WORLD  # noqa: E402

RAW = ROOT / "data" / "raw" / "labour"
OUT = ROOT / "data" / "reference"
A3 = {v["alpha3"]: v["code"] for v in COUNTRIES_WORLD.values()}
N = NormalDist()
AGES = ("1519", "2024", "2529", "3034", "3539", "4044", "4549", "5054", "5559", "6064", "6569", "7074", "7579")
AGE4 = ("Y15-24", "Y25-54", "Y55-64", "YGE65")
LF_AGES = ("AGE_AGGREGATE_Y15-24", "AGE_AGGREGATE_Y25-54", "AGE_AGGREGATE_Y55-64", "AGE_AGGREGATE_YGE65")
BANDS = ("Y15-24", "Y25-34", "Y35-44", "Y45-54", "Y55-64", "YGE65")
OCC = [str(i) for i in range(1, 10)]
ISIC = list("ABCDEFGHIJKLMNOPQRST")
EDU4 = ("LTB", "BAS", "INT", "ADV")
SEXES = {"SEX_F": "F", "SEX_M": "M"}


def load(name):
    d = pd.read_csv(RAW / f"{name}.csv")
    d["c"] = d.ref_area.map(A3)
    for col in ("classif1", "classif2"):
        if col in d:
            d[col] = d[col].astype(str)
    return d


def norm(values):
    total = sum(values)
    return [round(v / total, 5) for v in values] if total > 0 else None


def gini_sigma(gini):
    return math.sqrt(2) * N.inv_cdf((min(max(gini, 0.12), 0.75) + 1) / 2)


blocks: dict[str, dict] = defaultdict(dict)   # block name -> {alpha2: value}
years: dict[str, dict] = defaultdict(dict)


def put(block, code, value, year=None):
    if value is not None:
        blocks[block][code] = value
        if year is not None:
            years[block][code] = int(year)


# --- World Bank ------------------------------------------------------------
wb = pd.read_csv(RAW / "world_bank.csv")
wb["c"] = wb.iso3.map(A3)
WB = {(r.c, r.indicator, int(r.year)): r.value for r in wb.itertuples()}
latest = {}
for (c, ind, y), v in sorted(WB.items(), key=lambda kv: kv[0][2]):
    latest[c, ind] = v


def one(c, ind):
    return latest.get((c, ind))


for c in A3.values():
    age = {}
    for s, sfx in (("F", "FE"), ("M", "MA")):
        total = one(c, f"SP.POP.TOTL.{sfx}.IN")
        shares = [one(c, f"SP.POP.{a}.{sfx}.5Y") for a in AGES]
        if total and all(v is not None for v in shares):
            age[s] = [round(total * v / 100) for v in shares]
    put("age", c, age if len(age) == 2 else None)
    tfr = {y: WB.get((c, "SP.DYN.TFRT.IN", y)) for y in range(1975, 2026, 5)}
    if all(tfr[y] for y in range(1975, 2021, 5)):
        put("tfr", c, [round(tfr[y] or tfr[2020], 2) for y in range(1975, 2026, 5)])

us_cpi = {y: WB[("US", "FP.CPI.TOTL", y)] for y in range(2010, 2026) if ("US", "FP.CPI.TOTL", y) in WB}
us_now = us_cpi[max(us_cpi)]


def uprate(year):
    """US price change since `year`: keeps PPP dollars on one price basis."""
    return us_now / us_cpi[min(max(us_cpi), max(min(us_cpi), int(year)))]


# --- Peer similarity (for estimated blocks) ---------------------------------
FEATURES = ("SL.AGR.EMPL.ZS", "SL.EMP.SELF.ZS", "SP.URB.TOTL.IN.ZS", "IT.NET.USER.ZS", "SP.DYN.LE00.IN")
m49 = {A3[r["iso3"]]: r for r in csv.DictReader(open(RAW / "un_m49.csv", encoding="utf-8"))}
F = np.array([[one(c, f) if one(c, f) is not None else np.nan for f in FEATURES] for c in A3.values()], dtype=float)
F = (F - np.nanmean(F, 0)) / np.nanstd(F, 0)
codes = list(A3.values())
for j, c in enumerate(codes):
    same = [i for i, d in enumerate(codes) if m49[d]["subregion"] == m49[c]["subregion"]]
    for k in range(F.shape[1]):
        if np.isnan(F[j, k]):
            F[j, k] = np.nanmean(F[same, k])
F = np.nan_to_num(F)
DIST = ((F[:, None] - F[None]) ** 2).sum(-1)


def average(values):
    first = values[0]
    if isinstance(first, dict):
        return {k: average([v[k] for v in values if k in v]) for k in first if all(k in v for v in values)}
    if isinstance(first, list):
        return [average([v[i] for v in values]) for i in range(len(first))]
    return round(sum(values) / len(values), 5)


def peers(code, have, k=5):
    order = np.argsort(DIST[codes.index(code)])
    return [codes[i] for i in order if codes[i] in have and codes[i] != code][:k]


# --- Labour force -----------------------------------------------------------
d = load("EAP_2WAP_SEX_AGE_RT_A")
for c, g in d.groupby("c"):
    t = {(r.sex, r.classif1): r.obs_value / 100 for r in g.itertuples()}
    put("lfpr", c, {s: [round(t[k, a], 4) for a in LF_AGES] for k, s in SEXES.items()}, g.time.max())
d = load("UNE_2EAP_SEX_AGE_RT_A")
for c, g in d.groupby("c"):
    t = {(r.sex, r.classif1): r.obs_value / 100 for r in g.itertuples()}
    put("unemployment", c, {s: [round(t[k, "AGE_YTHADULT_Y15-24"], 4), round(t[k, "AGE_YTHADULT_YGE25"], 4)]
                            for k, s in SEXES.items()}, g.time.max())
d = load("EIP_2EET_SEX_RT_A")
for c, g in d.groupby("c"):
    put("neet", c, {SEXES[r.sex]: round(r.obs_value / 100, 4) for r in g.itertuples() if r.sex in SEXES}, g.time.max())
d = load("SDG_0131_SEX_SOC_RT_A")
cover = d[d.sex == "SEX_T"].pivot_table(index="c", columns="classif1", values="obs_value")
for c, r in cover.iterrows():
    if not math.isnan(r.get("SOC_CONTIG_PENSION", math.nan)):
        put("pension_coverage", c, round(min(r["SOC_CONTIG_PENSION"], 100) / 100, 4))
    if not math.isnan(r.get("SOC_CONTIG_UNE", math.nan)):
        put("unemployment_cover", c, round(min(r["SOC_CONTIG_UNE"], 100) / 100, 4))

# --- Education: 7 levels none/primary/lower sec/upper sec/diploma/bachelor/postgrad
LEVEL = {"ISCED11_X": 0, "ISCED11_0": 0, "ISCED11_1": 1, "ISCED11_2": 2, "ISCED11_3": 3, "ISCED11_4": 4,
         "ISCED11_5": 4, "ISCED11_6": 5, "ISCED11_7": 6, "ISCED11_8": 6,
         "ISCED97_X": 0, "ISCED97_0": 0, "ISCED97_1": 1, "ISCED97_2": 2, "ISCED97_3": 3, "ISCED97_4": 4,
         "ISCED97_5": 5, "ISCED97_6": 6}
d = load("POP_XWAP_SEX_AGE_EDU_NB_A")
agg_only = {}
for c, g in d.groupby("c"):
    t = {(r.sex, r.classif1[4:].split("_")[-1], r.classif2[4:]): r.obs_value for r in g.itertuples()
         if "10YRBANDS" in r.classif1}
    fine, coarse = {}, {}
    for k, s in SEXES.items():
        rows, rows4 = [], []
        for b in BANDS:
            v = [0.0] * 7
            for lab, i in LEVEL.items():
                v[i] += t.get((k, b, lab), 0) or 0
            rows.append(norm(v))
            rows4.append(norm([t.get((k, b, f"AGGREGATE_{e}"), 0) or 0 for e in EDU4]))
        fine[s], coarse[s] = rows, rows4
    # ISCED-97 code 5 mixes short-cycle, bachelor and master: split by peers below.
    if all(r is not None for s in fine.values() for r in s):
        split = not any(lab.startswith("ISCED11") for (_, _, lab) in t)
        tertiary_ok = all(sum(r[4:]) > 0.0 for s in fine.values() for r in s[1:4])
        if tertiary_ok and not split and max(sum(r[:3]) for s in fine.values() for r in s) < 1:
            put("education", c, fine, g.time.max())
        elif all(r is not None for s in coarse.values() for r in s):
            agg_only[c] = (coarse, g.time.max(), fine if split else None)
    elif all(r is not None for s in coarse.values() for r in s):
        agg_only[c] = (coarse, g.time.max(), None)
for c, (coarse, year, fine97) in agg_only.items():
    ref = average([blocks["education"][p] for p in peers(c, set(blocks["education"]) - set(agg_only))])
    out = {}
    for s in "FM":
        out[s] = []
        for bi in range(6):
            r, four = ref[s][bi], coarse[s][bi]
            groups = ((0,), (1, 2), (3, 4), (5, 6))
            v = [0.0] * 7
            for grp, share in zip(groups, four):
                inner = sum(r[i] for i in grp) or 1
                src = fine97[s][bi] if fine97 and grp != (5, 6) and grp != (3, 4) else r
                inner = sum(src[i] for i in grp)
                for i in grp:
                    v[i] += share * (src[i] / inner if inner else 1 / len(grp))
            out[s].append(norm(v))
    put("education", c, out, year)

# --- Occupations (ISCO-08) and industries (ISIC rev.4) -----------------------
d = load("EMP_TEMP_SEX_AGE_OCU_NB_A")
split69 = {}
for c, g in d[d.classif2.str.contains("ISCO08_[1-9]$")].groupby("c"):
    t = defaultdict(float)
    for r in g[g.classif1.str.contains("AGGREGATE")].itertuples():
        t[r.sex, r.classif1.split("_")[-1], r.classif2[-1]] = r.obs_value
    if not t:
        continue
    tot = [t["SEX_T", "YGE15", o] for o in OCC]
    if min(sum(tot), 1) and all(x > 0 for i, x in enumerate(tot) if i != 5):
        share = norm(tot)
        rel = []
        for b in AGE4:
            row = norm([t["SEX_T", b, o] for o in OCC]) or share
            rel.append([round(min(max(a / s, 0.02), 6), 3) if s else 1.0 for a, s in zip(row, share)])
        put("occ_age", c, rel, g.time.max())
    split69[c] = {s: (t[k, "YGE15", "6"], t[k, "YGE15", "9"]) for k, s in SEXES.items()}
d = load("EMP_2EMP_SEX_OCU_NB_A")
base = {c: {(r.sex, r.classif1.split("_")[-1]): r.obs_value for r in g.itertuples()} for c, g in d.groupby("c")}
for c, t in base.items():
    out = {}
    for k, s in SEXES.items():
        src = [split69[c][s]] if c in split69 and sum(split69[c][s]) else [split69[p][s] for p in peers(c, split69)]
        six = sum(a / (a + b) for a, b in src if a + b) / max(1, sum(1 for a, b in src if a + b))
        v = {o: t.get((k, o), 0) for o in OCC}
        v["6"], v["9"] = t.get((k, "96"), 0) * six, t.get((k, "96"), 0) * (1 - six)
        out[s] = norm([v[o] for o in OCC])
    put("occ", c, out, int(d[d.c == c].time.max()))
d = load("EMP_TEMP_SEX_OCU_EDU_NB_A")
for c, g in d[(d.sex == "SEX_T") & d.classif1.str.contains("ISCO08_[1-9]$")].groupby("c"):
    t = {(r.classif1[-1], r.classif2.split("_")[-1]): r.obs_value for r in g.itertuples() if "AGGREGATE" in r.classif2}
    share = norm([sum(t.get((o, e), 0) for e in EDU4) for o in OCC])
    if share:
        rel = []
        for e in EDU4:
            row = norm([t.get((o, e), 0) for o in OCC]) or share
            rel.append([round(min(max(a / s, 0.01), 12), 3) if s else 1.0 for a, s in zip(row, share)])
        put("occ_edu", c, rel, g.time.max())
d = load("EMP_TEMP_SEX_OC2_NB_A")
SUB = sorted({r["code"] for r in csv.DictReader(open(RAW / "isco08.csv", encoding="utf-8")) if r["level"] == "2"
              and not r["code"].startswith("0")})
for c, g in d[(d.sex == "SEX_T") & d.classif1.str.contains("ISCO08")].groupby("c"):
    t = {r.classif1.split("_")[-1]: r.obs_value for r in g.itertuples()}
    out = {}
    for o in OCC:
        v = norm([t.get(x, 0) for x in SUB if x[0] == o])
        if v:
            out[o] = v
    if len(out) == 9:
        put("occ2", c, out, g.time.max())
d = load("EMP_TEMP_SEX_STE_OCU_NB_A")
for c, g in d[(d.sex == "SEX_T") & d.classif2.str.contains("ISCO08_[1-9]$")].groupby("c"):
    t = {(r.classif1, r.classif2[-1]): r.obs_value for r in g.itertuples()}
    total = norm([sum(t.get((f"STE_ICSE93_{i}", o), 0) for o in OCC) for i in (1, 2, 3, 5)])
    rows = {}
    for o in OCC:
        v = [t.get((f"STE_ICSE93_{i}", o), 0) for i in (1, 2, 3, 5)]
        v[0] = v[0] or t.get(("STE_AGGREGATE_EES", o), 0)
        v[2] += t.get(("STE_ICSE93_4", o), 0)
        rows[o] = norm(v) or total
    if total and total[0] > 0:
        put("status", c, rows, g.time.max())
d = load("EMP_TEMP_ECO_OCU_NB_A")
for c, g in d[d.classif1.str.contains("ISIC4_[A-T]$") & d.classif2.str.contains("ISCO08_[1-9]$")].groupby("c"):
    t = {(r.classif1[-1], r.classif2[-1]): r.obs_value for r in g.itertuples()}
    total = norm([sum(t.get((i, o), 0) for o in OCC) for i in ISIC])
    if total and sum(1 for x in total if x > 0) >= 15:
        put("isic", c, {o: norm([t.get((i, o), 0) for i in ISIC]) or total for o in OCC}, g.time.max())
HOURS = ("H01-14", "H15-29", "H30-34", "H35-39", "H40-48", "HGE49")
d = load("EMP_TEMP_SEX_HOW_NB_A")
for c, g in d.groupby("c"):
    t = {(r.sex, r.classif1.split("_")[-1]): r.obs_value for r in g.itertuples()}
    v = {s: norm([t.get((k, h), 0) for h in HOURS]) for k, s in SEXES.items()}
    if all(v.values()):
        put("hours", c, v, g.time.max())
d = load("EMP_NIFL_SEX_STE_RT_A")
for c, g in d[d.sex == "SEX_T"].groupby("c"):
    t = {r.classif1: r.obs_value / 100 for r in g.itertuples()}
    if "STE_AGGREGATE_EES" in t and "STE_AGGREGATE_SLF" in t:
        put("informal", c, [round(t["STE_AGGREGATE_EES"], 4), round(t["STE_AGGREGATE_SLF"], 4)], g.time.max())
d = load("EMP_NIFL_SEX_OCU_RT_A")
for c, g in d[(d.sex == "SEX_T") & d.classif1.str.contains("ISCO08_(?:[1-9]|TOTAL)$")].groupby("c"):
    t = {r.classif1.split("_")[-1]: r.obs_value for r in g.itertuples()}
    if t.get("TOTAL"):
        put("informal_occ", c, [round(min(max(t.get(o, t["TOTAL"]) / t["TOTAL"], 0.05), 8), 3) for o in OCC], g.time.max())


# --- Earnings (PPP dollars per month, one price basis) ------------------------
def earnings(name, class_re, key, sex=True):
    """{country: ({class: median/mean PPP}, year)} for one ILOSTAT earnings table."""
    d = load(name)
    cur = "classif2" if "classif2" in d else "classif1"
    out = {}
    for c, g in d.groupby("c"):
        ppp = g[g[cur] == "CUR_TYPE_PPP"]
        if len(ppp):
            rows, scale = ppp, 1.0
        else:
            rate = WB.get((c, "PA.NUS.PRVT.PP", int(g.time.max())))
            if not rate:
                continue
            rows, scale = g[g[cur] == "CUR_TYPE_LCU"], 1 / rate
        rows = rows[rows.classif1.str.contains(class_re)] if cur == "classif2" else rows
        year = int(g.time.max())
        out[c] = ({key(r): r.obs_value * scale * uprate(year) for r in rows.itertuples()}, year)
    return out


def national(name):
    """{country: {year: {sex: PPP earnings}}} with every published vintage."""
    out = defaultdict(lambda: defaultdict(dict))
    for r in load(name).itertuples():
        if r.classif1 == "CUR_TYPE_PPP":
            out[r.c][r.time][r.sex] = r.obs_value * uprate(r.time)
    return out


mean, med = national("EAR_EMTA_SEX_CUR_NB_A"), national("EAR_EMTM_SEX_CUR_NB_A")
gini = defaultdict(dict)
for r in load("EAR_EMTG_SEX_NB_A").itertuples():
    if r.sex == "SEX_T":
        gini[r.c][r.time] = r.obs_value / 100 if r.obs_value > 1.5 else r.obs_value
screened = {}
MED_MEAN = float(np.median([med[c][y]["SEX_T"] / mean[c][y]["SEX_T"] for c in med for y in med[c]
                            if "SEX_T" in med[c][y] and "SEX_T" in mean[c].get(y, {})]))
lid = {c: g.sort_values("classif1").obs_value.to_numpy() / 100 for c, g in load("LAP_2LID_QTL_RT_A").groupby("c")}


def share_gini(shares):
    cum = np.concatenate([[0], np.cumsum(shares)])
    return 1 - ((cum[1:] + cum[:-1]) * 0.1).sum()


for c in sorted(set(mean) | set(med)):
    # Level of a typical vintage, used only to detect broken ones.
    candidates = {y: (med[c].get(y) or {}).get("SEX_T") or (mean[c].get(y) or {}).get("SEX_T", 0) * MED_MEAN
                  for y in set(mean[c]) | set(med[c])}
    candidates = {y: v for y, v in candidates.items() if v and 25 <= v <= 12000}
    if not candidates:
        screened[c] = "no plausible national wage level"
        continue
    typical = float(np.median([candidates[y] for y in sorted(candidates)[-5:]]))
    for y in sorted(candidates, reverse=True):
        md, m = med[c].get(y, {}).get("SEX_T"), mean[c].get(y, {}).get("SEX_T")
        # A pay distribution is right-skewed: median clearly below the mean.
        if md and m and not 0.35 <= md / m <= 0.96:
            screened[f"{c} {y}"] = f"median/mean ratio {md / m:.2f}"
            continue
        if not 0.5 <= candidates[y] / typical <= 2:
            screened[f"{c} {y}"] = f"{candidates[y]:.0f} PPP against a typical {typical:.0f}"
            continue
        put("median_ppp", c, round(candidates[y], 2), y)
        if not md:
            years["median_from_mean"][c] = y
        src = med[c][y] if md else mean[c][y]
        if "SEX_F" in src and "SEX_M" in src:
            put("wage_sex", c, {"F": round(min(max(src["SEX_F"] / src["SEX_T"], 0.4), 1.6), 3),
                                 "M": round(min(max(src["SEX_M"] / src["SEX_T"], 0.6), 1.6), 3)}, y)
        break
    for y in sorted(gini.get(c, {}), reverse=True):
        g = gini[c][y]
        # Employee inequality far below total labour-income inequality means truncated pay data.
        if 0.12 <= g <= 0.75 and (c not in lid or g >= 0.5 * share_gini(lid[c])):
            put("gini", c, round(g, 4), y)
            break
        screened[f"{c} {y} gini"] = f"{g:.2f}"
for name, block in (("EAR_EMTM_SEX_OCU_CUR_NB_A", "wage_occ"), ("EAR_EMTA_SEX_OCU_CUR_NB_A", "wage_occ_mean")):
    for c, (t, year) in earnings(name, "ISCO08_(?:[1-9]|TOTAL)$", lambda r: (r.sex, r.classif1.split("_")[-1])).items():
        tot = t.get(("SEX_T", "TOTAL"))
        if tot and sum(("SEX_T", o) in t for o in OCC) >= 7:
            put(block, c, [round(min(max(t.get(("SEX_T", o), tot) / tot, 0.3), 5), 3) for o in OCC], year)
# Median occupational relativities, else mean-based ones.
for c, v in blocks.pop("wage_occ_mean").items():
    if c not in blocks["wage_occ"]:
        put("wage_occ", c, v, years["wage_occ_mean"][c])
d = load("EAR_EMTG_SEX_OCU_NB_A")
for c, g in d[(d.sex == "SEX_T") & d.classif1.str.contains("ISCO08_[1-9]$")].groupby("c"):
    t = {r.classif1[-1]: (r.obs_value / 100 if r.obs_value > 1.5 else r.obs_value) for r in g.itertuples()}
    if c in blocks["gini"]:
        if g.time.max() == years["gini"][c]:
            put("gini_occ", c, [round(min(max(t.get(o, blocks["gini"][c]), 0.1), 0.7), 4) for o in OCC], g.time.max())


def relative(name, cls, labels, block, lo=0.3, hi=4.0):
    for c, (t, year) in earnings(name, cls, lambda r: (r.sex, r.classif1.split("_")[-1])).items():
        tot = t.get(("SEX_T", labels[0]))
        if tot:
            put(block, c, [round(min(max(t.get(("SEX_T", x), tot) / tot, lo), hi), 3) for x in labels[1]], year)


relative("EAR_EMTM_SEX_EDU_CUR_NB_A", "EDU_AGGREGATE", ("TOTAL", EDU4), "wage_edu")
relative("EAR_EMTM_SEX_AGE_CUR_NB_A", "AGE_AGGREGATE", ("YGE15", ("Y15-24", "Y25-54", "Y55-64", "YGE65")), "wage_age")
relative("EAR_EMTM_SEX_GEO_CUR_NB_A", "GEO_COV", ("NAT", ("URB", "RUR")), "wage_geo")
relative("EAR_EMTM_SEX_ECO_CUR_NB_A", "ISIC4", ("TOTAL", ISIC), "wage_isic")

# --- Purchasing power conversion ---------------------------------------------
NOW = 2025
fx_levels = {c: one(c, "PA.NUS.PRVT.PP") / one(c, "PA.NUS.FCRF") for c in codes
             if one(c, "PA.NUS.PRVT.PP") and one(c, "PA.NUS.FCRF")}
when = {}
for (c, ind, y) in WB:
    when[c, ind] = max(y, when.get((c, ind), 0))
for c in codes:      # consumer PPP if current, else GDP PPP
    for ind in ("PA.NUS.PRVT.PP", "PA.NUS.PPP"):
        if when.get((c, ind), 0) >= 2022:
            put("ppp", c, round(one(c, ind), 5), when[c, ind])
            break
for c in codes:      # no current PPP: market rate x peers' price level
    if c not in blocks["ppp"] and when.get((c, "PA.NUS.FCRF"), 0) >= 2022:
        level = average([fx_levels[p] for p in peers(c, fx_levels)])
        blocks["ppp"][c] = round(one(c, "PA.NUS.FCRF") * level, 5)
        years["ppp_estimated"][c] = NOW
# Microstates with no own series borrow their currency issuer's conversion.
for c, src in {"MC": "FR", "SM": "IT", "VA": "IT", "AD": "ES", "LI": "CH"}.items():
    if c not in blocks["ppp"]:
        blocks["ppp"][c] = blocks["ppp"][src]
        years["ppp_estimated"][c] = NOW
# No public PPP or exchange rate at all (Cuba, North Korea, Venezuela): the local
# price level stays at the registry's legacy amount and is flagged as unverified.
for c in codes:
    if c not in blocks["ppp"]:
        years["ppp_unverified"][c] = NOW

# --- Households, marriage -----------------------------------------------------
for r in csv.DictReader(open(RAW / "un_household.csv", encoding="utf-8")):
    sizes = [r["p1"], r["p2_3"], r["p4_5"], r["p6plus"]]
    if all(sizes):
        put("household", A3[r["iso3"]], {"avg": round(float(r["avg_size"]), 2), "bands": norm([float(x) for x in sizes])}, r["year"])
mar = defaultdict(lambda: defaultdict(float))
mar_year = {}
CAT = {"Married": 1, "Consensual union": 2, "Married or in consensual union": 1, "Living together": 2, "Partnered": 1,
       "Divorced": 3, "Separated": 3, "Widowed": 3, "Divorced or separated": 3, "Formerly married": 3, "Single": 0, "Never married": 0, "Not in union": 0,
       "Married or Living together": 1, "Divorced or Separated": 3, "Not living together": 3, "Registred partnership": 1}
unknown = set()
seen = defaultdict(set)
for r in csv.DictReader(open(RAW / "un_marriage.csv", encoding="utf-8")):
    c = A3[r["iso3"]]
    mar_year[c] = int(r["year"])
    seen[c].add(r["status"])
    if r["status"] not in CAT:
        unknown.add(r["status"])
        continue
    mar[c]["F" if r["sex"] == "Women" else "M", min(int(r["age_start"]), 65), CAT[r["status"]], r["status"], int(r["age_start"])] = float(r["percent"])
for c, t in mar.items():
    out, ok = {}, True
    for s in "FM":
        out[s] = []
        for a in range(15, 70, 5):
            v = [0.0] * 4
            for (sx, _, k, status, start), p in t.items():
                if sx == s and start == a:
                    if status in ("Divorced or separated",) and {"Divorced", "Separated"} <= seen[c]:
                        continue
                    if status in ("Never married", "Not in union") and "Single" in seen[c]:
                        continue
                    if status == "Not in union" and "Never married" in seen[c]:
                        continue
                    if status == "Not living together" and "Separated" in seen[c]:
                        continue
                    if status == "Divorced or Separated" and {"Divorced", "Separated"} & seen[c]:
                        continue
                    if status == "Married or Living together" and "Married" in seen[c]:
                        continue
                    if status == "Formerly married" and "Widowed" in seen[c]:
                        continue
                    if status == "Married or in consensual union" and "Married" in seen[c]:
                        continue
                    v[k] += p
            if sum(v) < 90 and a >= 55 and out[s]:
                out[s].append(out[s][-1])
                continue
            ok &= 90 <= sum(v) <= 112
            out[s].append(norm(v))
    if ok:
        put("marital", c, out, mar_year[c])

# --- Self-employment income: fitted to ILO labour-income deciles --------------
d = load("LAP_2LID_QTL_RT_A")
grid = (np.arange(2000) + 0.5) / 2000
Z = np.array([N.inv_cdf(float(p)) for p in grid])
deciles = {c: [float(x) for x in g.sort_values("classif1").obs_value / 100] for c, g in d.groupby("c")}


def decile_shares(values, weights):
    order = np.argsort(values)
    v, w = values[order], weights[order]
    cw = np.cumsum(w) / w.sum()
    cv = np.cumsum(v * w) / (v * w).sum()
    return np.diff(np.concatenate([[0], np.interp(np.arange(1, 11) / 10, cw, cv)]))


def fill(block):
    have = set(blocks[block])
    for c in codes:
        if c not in have:
            p = peers(c, have)
            blocks[block][c] = average([blocks[block][x] for x in p])
            estimated[c].append(block)


estimated = defaultdict(list)
for c in codes:
    if c in years["ppp_estimated"]:
        estimated[c].append("ppp")
    if c in years["ppp_unverified"]:
        estimated[c].append("ppp_unverified")
    if c in years["median_from_mean"]:
        estimated[c].append("median_from_mean")
for block in list(blocks):
    if block != "ppp":
        fill(block)
R_GRID, S_GRID = np.geomspace(0.3, 1.2, 12), np.linspace(0.5, 1.3, 9)
errors, self_share = {}, {}
for c, share in deciles.items():
    occ_tot = np.array(blocks["occ"][c]["F"]) + np.array(blocks["occ"][c]["M"])
    mix = (occ_tot[:, None] * np.array([blocks["status"][c][o] for o in OCC])).sum(0)
    we, ws = mix[0], mix[1] + mix[2]
    self_share[c] = ws / (we + ws)
    emp = np.exp(gini_sigma(blocks["gini"][c]) * Z)
    w = np.concatenate([np.full(2000, we), np.full(2000, ws)])
    errors[c] = np.array([[((decile_shares(np.concatenate([emp, r * np.exp(s * Z)]), w) - np.array(share)) ** 2).sum()
                           for s in S_GRID] for r in R_GRID])
# Self-employment pay is only identified where it is common; pool those
# countries for a prior and shrink every country's fit toward it.
good = [np.unravel_index(errors[c].argmin(), errors[c].shape) for c in errors if self_share[c] > 0.3]
r0, s0 = float(np.exp(np.median(np.log(R_GRID[[i for i, _ in good]])))), float(np.median(S_GRID[[j for _, j in good]]))
PENALTY = (np.log(R_GRID / r0))[:, None] ** 2 * 0.02 + (S_GRID - s0)[None] ** 2 * 0.002
for c, e in errors.items():
    i, j = np.unravel_index((e + PENALTY).argmin(), e.shape)
    put("self_employment", c, [round(float(R_GRID[i]), 3), round(float(S_GRID[j]), 3)])
fill("self_employment")
for c in years["ppp_unverified"]:
    legacy = next(v["income"] for v in COUNTRIES_WORLD.values() if v["code"] == c)
    blocks["ppp"][c] = round(legacy / 12 / blocks["median_ppp"][c], 5)

# --- Output -------------------------------------------------------------------
countries = {}
pop = {c: one(c, "SP.POP.TOTL") for c in codes}
for c in codes:
    countries[c] = {b: v[c] for b, v in blocks.items() if c in v}
    countries[c]["population"] = int(pop[c] or sum(sum(x) for x in countries[c]["age"].values()))
    urban = one(c, "SP.URB.TOTL.IN.ZS")
    countries[c]["urban"] = round((urban if urban is not None else 100.0) / 100, 6)
    countries[c]["m49"] = {k: m49[c][k] for k in ("m49", "region_code", "region", "subregion_code", "subregion",
                                                    "intermediate_code", "intermediate")}
    countries[c]["estimated"] = sorted(estimated[c])
    countries[c]["years"] = {b: y[c] for b, y in years.items() if c in y and b in blocks}
    if c in deciles:
        countries[c]["labour_income_deciles"] = [round(x, 4) for x in deciles[c]]
# Vatican City publishes no population series: its size only matters for sampling weights.
isco = [r for r in csv.DictReader(open(RAW / "isco08.csv", encoding="utf-8")) if not r["code"].startswith("0")]
snap = {
    "schema_version": "2.0",
    "price_basis": f"PPP dollars, US CPI {max(us_cpi)}",
    "isco_submajor": SUB,
    "isco_titles": {r["code"]: r["title"] for r in isco},
    "isic": ISIC,
    "screened_out": screened,
    "countries": countries,
}
(OUT / "labour_reference.json").write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

# Centre the earnings residual on the published tables (see economy.calibrate).
from app import economy  # noqa: E402

economy.snapshot.cache_clear()
for c in codes:
    countries[c]["calibration"] = economy.calibrate(c)
(OUT / "labour_reference.json").write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

places = defaultdict(lambda: {"U": [], "R": []})
for r in csv.DictReader(open(RAW / "geonames_places.csv", encoding="utf-8")):
    places[r["alpha2"]][r["kind"]].append([r["admin1"], r["name"], int(r["population"])])
(OUT / "places.json").write_text(json.dumps(places, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

if __name__ == "__main__":
    print("screened", screened)
    print("self-employment prior", r0, s0, "typical fit error", np.median([e.min() for e in errors.values()]))
    for c in ("AR", "VE", "ZW", "CU", "KP", "YE"):
        print(c, {i: [(y, v) for (a, k, y), v in sorted(WB.items()) if a == c and k == i][-2:] for i in ("PA.NUS.PRVT.PP", "PA.NUS.PPP", "PA.NUS.FCRF")})
    print("unknown marital", unknown)
    print("no ppp", [c for c in codes if c not in blocks["ppp"]], "ppp est", sorted(years["ppp_estimated"]))
    for b in blocks:
        n = sum(b in estimated[c] for c in codes)
        print(f"{b:20s} observed {193 - n:3d} estimated {n:3d}")
    for c in ("IN", "US", "NG", "DE", "PK", "CN", "JP", "BR", "IR", "AR", "VE", "ZW", "BG"):
        b = blocks
        print(c, "median LCU/month", round(b["median_ppp"][c] * b["ppp"].get(c, 0)), "gini", b["gini"][c], "self", b["self_employment"][c], "informal", b["informal"][c], "occ", b["wage_occ"][c])
