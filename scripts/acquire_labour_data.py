"""Download the benchmark tables behind data/reference/labour_reference.json.

Sources (all public): ILOSTAT bulk API, World Bank WDI, UN DESA household and
marriage databases, GeoNames (CC BY 4.0), ILO ISCO-08 structure, UN M49,
ISO 4217 list one. Only trimmed extracts are stored, always as NEW files under
data/raw/labour/; the original data/raw/*.csv files are never touched.

Run:  python scripts/acquire_labour_data.py   (then build_labour_reference.py)
"""
from __future__ import annotations

import csv
import gzip
import html
import io
import json
import re
import sys
import time
import urllib.request
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.geography_world import COUNTRIES_WORLD  # noqa: E402

OUT = ROOT / "data" / "raw" / "labour"
ISO3 = {v["alpha3"] for v in COUNTRIES_WORLD.values()}
ALPHA2 = {v["code"] for v in COUNTRIES_WORLD.values()}

# ILOSTAT table -> first year worth keeping
ILO = {
    "EAP_2WAP_SEX_AGE_RT_A": 2023, "UNE_2EAP_SEX_AGE_RT_A": 2023, "EIP_2EET_SEX_RT_A": 2023,
    "EMP_2EMP_SEX_OCU_NB_A": 2023, "EMP_2EMP_SEX_ECO_NB_A": 2023, "LAP_2LID_QTL_RT_A": 2023,
    "POP_XWAP_SEX_AGE_EDU_NB_A": 2010, "EMP_TEMP_SEX_OC2_NB_A": 2010,
    "EMP_TEMP_SEX_OCU_EDU_NB_A": 2010, "EMP_TEMP_SEX_AGE_OCU_NB_A": 2010,
    "EMP_TEMP_SEX_STE_OCU_NB_A": 2010, "EMP_TEMP_ECO_OCU_NB_A": 2010, "EMP_TEMP_SEX_HOW_NB_A": 2010,
    "EMP_NIFL_SEX_STE_RT_A": 2010, "EMP_NIFL_SEX_OCU_RT_A": 2010, "EMP_PTER_SEX_RT_A": 2010,
    "EAR_EMTA_SEX_CUR_NB_A": 2010, "EAR_EMTM_SEX_CUR_NB_A": 2010, "EAR_EMTG_SEX_NB_A": 2010,
    "EAR_EMTA_SEX_OCU_CUR_NB_A": 2010, "EAR_EMTM_SEX_OCU_CUR_NB_A": 2010, "EAR_EMTG_SEX_OCU_NB_A": 2010,
    "EAR_EMTM_SEX_EDU_CUR_NB_A": 2010, "EAR_EMTM_SEX_AGE_CUR_NB_A": 2010,
    "EAR_EMTM_SEX_GEO_CUR_NB_A": 2010, "EAR_EMTM_SEX_ECO_CUR_NB_A": 2010,
    "EAR_INEE_CUR_NB_A": 2015, "SDG_0131_SEX_SOC_RT_A": 2015,
}
# ILO modelled series run into projections; observed-to-date only.
LAST_YEAR = 2025
HISTORY = {"EAR_EMTA_SEX_CUR_NB_A", "EAR_EMTM_SEX_CUR_NB_A", "EAR_EMTG_SEX_NB_A"}
DROP = "CUR_TYPE_USD|OCU_SKILL|ECO_AGGREGATE|ECO_SECTOR|AGE_YTHADULT_Y15-64|AGE_5YRBANDS|ISCO88|ISIC3"
AGES = ("1519", "2024", "2529", "3034", "3539", "4044", "4549", "5054", "5559", "6064", "6569", "7074", "7579")
WB = (["PA.NUS.PRVT.PP", "PA.NUS.PPP", "PA.NUS.FCRF", "FP.CPI.TOTL", "SP.DYN.TFRT.IN"]
      + [f"SP.POP.{a}.{s}.5Y" for a in AGES for s in ("FE", "MA")]
      + ["SP.POP.TOTL.FE.IN", "SP.POP.TOTL.MA.IN", "SP.POP.TOTL", "SP.URB.TOTL.IN.ZS", "SL.AGR.EMPL.ZS",
         "IT.NET.USER.ZS", "SL.EMP.SELF.ZS", "SP.DYN.LE00.IN"])
SERIES = {"PA.NUS.PRVT.PP", "PA.NUS.PPP", "FP.CPI.TOTL"}
UN = "https://www.un.org/development/desa/pd/sites/www.un.org.development.desa.pd/files/"
URLS = {
    "household": UN + "undesa_pd_2022_hh-size-composition.xlsx",
    "marriage": UN + "undesa_pd_2019_wmd_marital_status.xlsx",
    "isco": "https://webapps.ilo.org/ilostat-files/ISCO/newdocs-08-2021/ISCO-08/ISCO-08%20EN%20Structure%20and%20definitions.xlsx",
    "m49": "https://unstats.un.org/unsd/methodology/m49/overview",
    "iso4217": "https://www.six-group.com/dam/download/financial-information/data-center/iso-currrency/lists/list-one.xml",
    "cities": "https://download.geonames.org/export/dump/cities500.zip",
    "admin1": "https://download.geonames.org/export/dump/admin1CodesASCII.txt",
}


def get(url: str, attempts: int = 4) -> bytes:
    for attempt in range(1, attempts + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (reference-data refresh)"})
            with urllib.request.urlopen(req, timeout=240) as resp:
                return resp.read()
        except Exception:  # noqa: BLE001 - public APIs are intermittently flaky
            if attempt == attempts:
                raise
            time.sleep(3 * attempt)
    raise AssertionError


def ilo(table: str) -> str:
    raw = get(f"https://rplumber.ilo.org/data/indicator/?id={table}&timefrom={ILO[table]}&timeto={LAST_YEAR}"
              "&type=code&format=.csv")
    d = pd.read_csv(io.BytesIO(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw), low_memory=False)
    d = d[d.ref_area.isin(ISO3) & d.obs_value.notna()]
    cls = [c for c in ("classif1", "classif2") if c in d]
    for c in cls:
        d = d[~d[c].astype(str).str.contains(DROP)]
    # Latest year per country, so each country's table is one survey vintage.
    # National wage totals keep their history so faulty vintages can be screened.
    if table not in HISTORY:
        d = d[d.time == d.groupby("ref_area").time.transform("max")]
    keep = ["ref_area", "time"] + (["sex"] if "sex" in d else []) + cls + ["obs_value"]
    d[keep].to_csv(OUT / f"{table}.csv", index=False)
    return f"{table}: {d.ref_area.nunique()} countries, {len(d)} rows"


def write(name, header, rows):
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def world_bank() -> str:
    def one(ind):
        span = "date=1975:2025" if ind == "SP.DYN.TFRT.IN" else "date=2010:2025" if ind in SERIES else "mrnev=1"
        url = f"https://api.worldbank.org/v2/country/all/indicator/{ind}?format=json&per_page=20000&{span}"
        return [(r["countryiso3code"], ind, r["date"], r["value"]) for r in (json.loads(get(url))[1] or [])
                if r["countryiso3code"] in ISO3 and r["value"] is not None
                and (ind != "SP.DYN.TFRT.IN" or int(r["date"]) % 5 == 0)]
    rows = []
    with ThreadPoolExecutor(4) as pool:
        for part in pool.map(one, WB):
            rows += part
    write("world_bank.csv", ["iso3", "indicator", "year", "value"], sorted(rows))
    return f"world_bank: {len(rows)} rows"


def sheet(blob: bytes, number: int):
    """Minimal xlsx reader (avoids an extra dependency): yields {column: value}."""
    z = zipfile.ZipFile(io.BytesIO(blob))
    shared = [html.unescape(re.sub("<[^>]+>", "", x)) for x in
              re.findall(r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode("utf-8"), re.S)]
    xml = z.read(f"xl/worksheets/sheet{number}.xml").decode("utf-8")
    for row in re.finditer(r"<row .*?</row>", xml, re.S):
        out = {}
        for col, attrs, body in re.findall(r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>(.*?)</c>)', row.group(0), re.S):
            v = re.search(r"<v>(.*?)</v>", body or "")
            if v:
                out[col] = shared[int(v.group(1))] if 't="s"' in attrs else html.unescape(v.group(1))
        yield out


def un_households(numeric) -> str:
    latest = {}
    rows = []
    for r in sheet(get(URLS["household"]), 3):
        iso = numeric.get(r.get("B", ""))
        size = r.get("E", "..")
        if not iso or size == "..":
            continue
        d = r.get("D", "")
        year = int(d[-4:]) if "/" in d else 1900 + int(float(d) / 365.25)
        rows.append([iso, year, size] + ["" if r.get(c) in (None, "..") else r[c] for c in
                    ("F", "G", "H", "I", "AE", "AF", "AG", "AH", "AK", "AL", "AO")])
    for r in sorted(rows, key=lambda r: r[1]):
        latest[r[0]] = r
    write("un_household.csv", ["iso3", "year", "avg_size", "p1", "p2_3", "p4_5", "p6plus", "one_person",
                                "couple", "couple_children", "single_parent", "extended", "non_relatives",
                                "multigeneration"], sorted(latest.values()))
    return f"households: {len(latest)}"


def un_marriage(numeric) -> str:
    series = defaultdict(dict)
    for r in sheet(get(URLS["marriage"]), 3):
        iso = numeric.get(r.get("B", ""))
        if iso and r.get("L") not in (None, "..", "") and r.get("J", "").isdigit() and int(r["J"]) % 5 == 0:
            series[(iso, int(r["D"]), r.get("N"))][(r["E"], int(r["J"]), r["F"])] = r["L"]
    best = {}
    for (iso, year, _), vals in series.items():
        if len(vals) >= 60 and (iso not in best or (year, len(vals)) > best[iso][0]):
            best[iso] = ((year, len(vals)), vals)
    write("un_marriage.csv", ["iso3", "year", "sex", "age_start", "status", "percent"],
          [[iso, b[0][0], *k, v] for iso, b in sorted(best.items()) for k, v in sorted(b[1].items())])
    return f"marriage: {len(best)}"


def classifications() -> str:
    isco = []
    for n in (1, 2):
        for r in sheet(get(URLS["isco"]), n):
            if r.get("A") in {"1", "2", "3", "4"} and r.get("B", "").strip():
                isco.append([r["A"], r["B"].strip(), r.get("C", "").strip()])
        if isco:
            break
    write("isco08.csv", ["level", "code", "title"], isco)
    page = get(URLS["m49"]).decode("utf-8")
    table = page[page.index("downloadTableEN"):]
    table = table[:table.index("</table>")]
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S):
        cells = [html.unescape(re.sub("<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        iso = [c for c in cells if c in ISO3]
        if iso:
            rows.append([iso[0], cells[9], *cells[2:8]])
    write("un_m49.csv", ["iso3", "m49", "region_code", "region", "subregion_code", "subregion",
                          "intermediate_code", "intermediate"], sorted(rows))
    xml = get(URLS["iso4217"]).decode("utf-8")
    cur = re.findall(r"<CcyNtry>\s*<CtryNm>(.*?)</CtryNm>.*?<Ccy>(.*?)</Ccy>", xml, re.S)
    write("iso4217.csv", ["entity", "currency"], sorted((html.unescape(a), b) for a, b in cur))
    return f"isco {len(isco)}, m49 {len(rows)}, iso4217 {len(cur)}"


def places() -> str:
    adm = {}
    for line in get(URLS["admin1"]).decode("utf-8").splitlines():
        code, _, name, *_ = line.split("\t")
        adm[code] = name
    by = defaultdict(list)
    z = zipfile.ZipFile(io.BytesIO(get(URLS["cities"])))
    kinds = {"PPL", "PPLA", "PPLA2", "PPLA3", "PPLA4", "PPLA5", "PPLC", "PPLG"}
    for line in z.read("cities500.txt").decode("utf-8").splitlines():
        f = line.split("\t")
        if f[8] in ALPHA2 and f[7] in kinds and int(f[14]) > 0:
            by[f[8]].append((int(f[14]), f[2] or f[1], adm.get(f"{f[8]}.{f[10]}", f[2] or f[1])))
    rows = []
    for code, found in sorted(by.items()):
        found.sort(reverse=True)
        # Urban pool: largest settlements. Rural pool: small settlements spread
        # round-robin over administrative regions.
        urban = [p for p in found if p[0] >= 15000][:120] or found[:5]
        groups = defaultdict(list)
        for p in found:
            if 500 <= p[0] < 5000 and p not in urban:
                groups[p[2]].append(p)
        rural, depth = [], 0
        while len(rural) < 40 and any(len(g) > depth for g in groups.values()):
            rural += [g[depth] for g in groups.values() if len(g) > depth]
            depth += 1
        rows += [[code, "U", n, a, p] for p, n, a in urban] + [[code, "R", n, a, p] for p, n, a in rural[:40]]
    write("geonames_places.csv", ["alpha2", "kind", "name", "admin1", "population"], rows)
    return f"places: {len(by)} countries, {len(rows)} rows"


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    by_number = {str(int(v["numeric"])): v["alpha3"] for v in COUNTRIES_WORLD.values()}
    tasks = {t: (lambda t=t: ilo(t)) for t in ILO}
    tasks |= {"wb": world_bank, "households": lambda: un_households(by_number),
              "marriage": lambda: un_marriage(by_number), "class": classifications, "places": places}
    with ThreadPoolExecutor(5) as pool:
        jobs = {name: pool.submit(fn) for name, fn in tasks.items() if not sys.argv[1:] or name in sys.argv[1:]}
        for name, job in jobs.items():
            try:
                print(job.result(), flush=True)
            except Exception as exc:  # noqa: BLE001 - report, keep other tables
                print("FAILED", name, repr(exc), flush=True)
