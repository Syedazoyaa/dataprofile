"""Before/after validation against published benchmarks over independent seeds.

"Before" is the generator at commit c0effa3 (schema 1.2), exported from git and
run unchanged in a subprocess; "after" is the working tree. Both use the public
``generate_profiles`` path with the same seeds. Writes
reports/before_after_comparison.md.

Run: python scripts/before_after_comparison.py
"""
from __future__ import annotations

import io
import json
import statistics as st
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = "c0effa3"
SEEDS = (11, 202, 3003, 40404, 505050)
N = 500
COUNTRIES = ("India", "Nigeria", "Pakistan", "Ethiopia", "Brazil", "South Africa", "China", "Japan", "Germany", "United States")
OUT = ROOT / "reports" / "before_after_comparison.md"
KEEP = ("age", "gender", "education_level", "years_of_education", "employment_status", "occupation", "industry",
        "annual_income", "monthly_income", "monthly_savings", "household_size", "marital_status", "city", "isco_code",
        "informal_employment", "labour_force_status")
CHILD = """
import json, sys
sys.path.insert(0, sys.argv[1])
from app.generator import generate_profiles
from app.geography import COUNTRIES
cfg = json.loads(sys.argv[2])
out = {}
for c in cfg["countries"]:
    out[c] = [[{k: p.get(k) for k in cfg["keep"]} for p in generate_profiles(cfg["n"], s, country=c)] for s in cfg["seeds"]]
sys.stdout.reconfigure(encoding="utf-8")
json.dump(out, sys.stdout)
"""


def run(root: Path) -> dict:
    cfg = json.dumps({"countries": COUNTRIES, "seeds": SEEDS, "n": N, "keep": KEEP})
    done = subprocess.run([sys.executable, "-B", "-c", CHILD, str(root), cfg], capture_output=True, cwd=root, check=True)
    return json.loads(done.stdout)


def gini(values) -> float:
    v = sorted(values)
    n, total = len(v), sum(v)
    return sum((2 * i - n + 1) * x for i, x in enumerate(v)) / (n * total) if total else 0.0


def metrics(rows: list[dict]) -> dict:
    n = len(rows)
    employee = [p["annual_income"] for p in rows if str(p["employment_status"]).startswith("Employed")]
    adults = [p for p in rows if p["age"] >= 25]
    paid = [p for p in rows if p["monthly_income"]]
    working = {"Employed full-time", "Employed part-time", "Self-employed", "Contributing family worker"}

    def rate(sex):
        g = [p for p in rows if p["gender"] == sex and 25 <= p["age"] <= 54]
        return sum(p["employment_status"] in working for p in g) / len(g)
    return {
        "Median employee pay (LCU/yr)": st.median(employee),
        "Mean / median pay": st.mean(employee) / st.median(employee),
        "Employee pay Gini": gini(employee),
        "Employment rate, men 25-54": rate("Male"),
        "Employment rate, women 25-54": rate("Female"),
        "Unemployed share of all": sum(p["employment_status"] == "Unemployed" for p in rows) / n,
        "Adults 25+ with tertiary": sum(p["education_level"] in ("Professional diploma", "Undergraduate", "Postgraduate") for p in adults) / len(adults),
        "Mean household size": st.mean(p["household_size"] for p in rows),
        "Savings / income (median)": st.median(p["monthly_savings"] / p["monthly_income"] for p in paid),
        "Annual = 12 x monthly": sum(p["annual_income"] == 12 * p["monthly_income"] for p in rows) / n,
        "Distinct occupations": len({p["occupation"] for p in rows}),
        "Distinct cities": len({p["city"] for p in rows}),
    }


def benchmark(ref: dict, size: tuple) -> dict:
    """Published values on the same definitions (population aged 16-78)."""
    edu = []
    for s in "FM":
        counts = ref["age"][s]
        for i in range(2, 13):
            band = min(5, 1 + (5 * i + 15 - 25) // 10)
            edu.append((counts[i], sum(ref["education"][s][band][4:])))
    return {
        "Median employee pay (LCU/yr)": ref["median_ppp"] * ref["ppp"] * 12,
        "Employee pay Gini": ref["gini"],
        "Employment rate, men 25-54": ref["lfpr"]["M"][1] * (1 - ref["unemployment"]["M"][1]),
        "Employment rate, women 25-54": ref["lfpr"]["F"][1] * (1 - ref["unemployment"]["F"][1]),
        "Adults 25+ with tertiary": sum(n * t for n, t in edu) / sum(n for n, _ in edu),
        "Mean household size": sum((i + 1) * w for i, w in enumerate(size)) / sum(size),
    }


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        blob = subprocess.run(["git", "archive", BASELINE, "app", "data"], capture_output=True, cwd=ROOT, check=True).stdout
        tarfile.open(fileobj=io.BytesIO(blob)).extractall(tmp, filter="data")
        before = run(Path(tmp))
    after = run(ROOT)
    snap = json.loads((ROOT / "data/reference/labour_reference.json").read_text(encoding="utf-8"))["countries"]
    sys.path.insert(0, str(ROOT))
    from app.economy import _size_weights
    from app.geography import COUNTRIES as REGISTRY
    lines = ["# Before/after validation", "",
             f"Before = commit {BASELINE} (schema 1.2); after = schema 2.0. {len(SEEDS)} independent seeds x {N} profiles per country.",
             "Cells show the mean over seeds; 'after' adds the min-max across seeds. Benchmark = ILOSTAT / World Bank / UN value;",
             "an asterisk means that table is estimated from similar countries, not published for this one.",
             "The median and Gini are calibration targets. Employment, tertiary and mean/median values are not fitted.", ""]
    blocks = {"Median employee pay (LCU/yr)": "median_ppp", "Employee pay Gini": "gini", "Adults 25+ with tertiary": "education"}
    worst = []
    for c in COUNTRIES:
        ref = snap[REGISTRY[c]["code"]]
        bench = benchmark(ref, _size_weights(REGISTRY[c]["code"]))
        b = [metrics(x) for x in before[c]]
        a = [metrics(x) for x in after[c]]
        lines += [f"## {c}", "", "| Metric | Before | After | After range | Benchmark |", "|---|---|---|---|---|"]
        for m in a[0]:
            f = (lambda v: f"{v:,.0f}") if max(x[m] for x in a) > 50 else (lambda v: f"{v:.2f}")
            star = "*" if blocks.get(m) in ref["estimated"] else ""
            av = [x[m] for x in a]
            lines.append(f"| {m} | {f(st.mean(x[m] for x in b))} | {f(st.mean(av))} | {f(min(av))} - {f(max(av))} | {f(bench[m]) + star if m in bench else 'n/a'} |")
            if m in bench and m != "Adults 25+ with tertiary":
                worst.append((abs(st.mean(av) / bench[m] - 1), abs(st.mean(x[m] for x in b) / bench[m] - 1), c, m))
        lines.append("")
    lines += ["## Average absolute deviation from benchmark", "", "| Metric | Before | After |", "|---|---|---|"]
    for m in ("Median employee pay (LCU/yr)", "Employee pay Gini", "Employment rate, men 25-54", "Employment rate, women 25-54", "Mean household size"):
        row = [w for w in worst if w[3] == m]
        lines.append(f"| {m} | {st.mean(w[1] for w in row):.0%} | {st.mean(w[0] for w in row):.0%} |")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
