"""
Central Valley Farm Labor Monitor
---------------------------------
A quarterly farm labor brief for California's Central Valley, built from free public
BLS data (Quarterly Census of Employment and Wages, QCEW). No API key needed for BLS.

  1. DATA (code): employment and wages for crop production, fruit & tree nut farms,
     and farm labor contractors in Fresno, Tulare, Kern, Kings and Madera counties,
     for the last 5 years.
  2. MATH (code): wage growth vs last year, seasonal headcount swings, share of
     workers hired through labor contractors, and a budget wage-inflation range.
  3. AGENT (Claude + tools + web search): explores the numbers, checks current labor
     policy news (H-2A wage rules, California minimum wage / overtime) with sources,
     and writes the brief. A guardrail checks every $ and % outside the policy section.
  4. Publishes only when BLS releases a new quarter.

Usage:
  pip3 install anthropic pandas requests
  export ANTHROPIC_API_KEY=...
  python3 farm_labor_agent.py            # newest quarter BLS has published
  python3 farm_labor_agent.py --no-ai    # tables only
  python3 farm_labor_agent.py --force    # rebuild even if this quarter was already published
"""

import argparse
import io
import json
import os
import re
from datetime import date

import pandas as pd

BLS = "https://data.bls.gov/cew/data/api"
HEADERS = {"User-Agent": "Mozilla/5.0 (farm-labor-monitor; public research project)"}
MODEL = "claude-sonnet-5-5"
MAX_AGENT_TURNS = 25
COUNTIES = {"06019": "Fresno", "06107": "Tulare", "06029": "Kern", "06031": "Kings", "06039": "Madera"}
INDUSTRIES = {  # NAICS code: label
    "111": "Crop production",
    "1113": "Fruit & tree nut farming",
    "1151": "Support activities for crop production",
    "115115": "Farm labor contractors & crew leaders",
}
YEARS_BACK = 5
DATA_DIR, REPORT_DIR = "data", "reports"


# ---------------- 1. DATA ----------------
def get_slice(year: int, qtr: int, area: str) -> pd.DataFrame | None:
    """One county, one quarter. Cached in data/. Returns None if BLS hasn't published it."""
    os.makedirs(DATA_DIR, exist_ok=True)
    path = f"{DATA_DIR}/{year}_q{qtr}_{area}.csv"
    if os.path.exists(path):
        return pd.read_csv(path, dtype={"area_fips": str, "industry_code": str})
    import requests
    r = requests.get(f"{BLS}/{year}/{qtr}/area/{area}.csv", headers=HEADERS, timeout=60)
    if r.status_code != 200 or not r.text.startswith('"area_fips"') and not r.text.startswith("area_fips"):
        return None
    df = pd.read_csv(io.StringIO(r.text), dtype={"area_fips": str, "industry_code": str})
    df = df[(df["own_code"].astype(str) == "5") & (df["industry_code"].isin(INDUSTRIES))]  # private sector only
    df.to_csv(path, index=False)
    return df


def latest_quarter() -> tuple[int, int]:
    y, q = date.today().year, (date.today().month - 1) // 3 + 1
    for _ in range(8):
        q -= 1
        if q == 0:
            y, q = y - 1, 4
        if get_slice(y, q, "06019") is not None:
            return y, q
    raise SystemExit("Couldn't find any recent QCEW quarter at BLS.")


def load(end_y: int, end_q: int) -> pd.DataFrame:
    frames, y, q = [], end_y, end_q
    for _ in range(YEARS_BACK * 4):
        for fips in COUNTIES:
            d = get_slice(y, q, fips)
            if d is not None and not d.empty:
                frames.append(d)
        q -= 1
        if q == 0:
            y, q = y - 1, 4
    df = pd.concat(frames, ignore_index=True)
    df["county"] = df["area_fips"].map(COUNTIES)
    df["industry"] = df["industry_code"].map(INDUSTRIES)
    df["period"] = df["year"].astype(str) + " Q" + df["qtr"].astype(str)
    df["suppressed"] = df["disclosure_code"].fillna("").astype(str).str.strip().eq("N")
    for c in ("month1_emplvl", "month2_emplvl", "month3_emplvl", "total_qtrly_wages", "avg_wkly_wage"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["avg_emp"] = df[["month1_emplvl", "month2_emplvl", "month3_emplvl"]].mean(axis=1)
    return df


# ---------------- 2. MATH ----------------
def region_by_quarter(df: pd.DataFrame) -> pd.DataFrame:
    """Five-county totals per industry and quarter (suppressed county rows excluded)."""
    d = df[~df.suppressed]
    g = d.groupby(["industry", "year", "qtr", "period"]).agg(
        avg_emp=("avg_emp", "sum"), total_wages=("total_qtrly_wages", "sum"),
        counties=("county", "nunique")).reset_index()
    g["avg_wkly_wage"] = (g.total_wages / (g.avg_emp * 13)).round(0)  # 13 weeks per quarter
    # Year-over-year uses only counties disclosed in BOTH years, so BLS suppression can't distort growth
    cur = d[["county", "industry", "year", "qtr", "avg_emp", "total_qtrly_wages"]]
    ly = cur.copy()
    ly["year"] += 1
    m = cur.merge(ly, on=["county", "industry", "year", "qtr"], suffixes=("", "_ly"))
    yoy = m.groupby(["industry", "year", "qtr"]).agg(e=("avg_emp", "sum"), w=("total_qtrly_wages", "sum"),
                                                     e_ly=("avg_emp_ly", "sum"), w_ly=("total_qtrly_wages_ly", "sum")).reset_index()
    yoy["wage_yoy_pct"] = (((yoy.w / yoy.e) / (yoy.w_ly / yoy.e_ly) - 1) * 100).round(1)
    yoy["emp_yoy_pct"] = ((yoy.e / yoy.e_ly - 1) * 100).round(1)
    g = g.merge(yoy[["industry", "year", "qtr", "wage_yoy_pct", "emp_yoy_pct"]], on=["industry", "year", "qtr"], how="left")
    g["avg_emp"] = g.avg_emp.round(0)
    return g.sort_values(["industry", "year", "qtr"])


def county_table(df: pd.DataFrame, y: int, q: int) -> pd.DataFrame:
    cur = df[(df.year == y) & (df.qtr == q)]
    ly = df[(df.year == y - 1) & (df.qtr == q)][["county", "industry", "avg_wkly_wage", "avg_emp"]]
    t = cur.merge(ly, on=["county", "industry"], how="left", suffixes=("", "_ly"))
    t["wage_yoy_pct"] = ((t.avg_wkly_wage / t.avg_wkly_wage_ly - 1) * 100).round(1)
    t["emp_yoy_pct"] = ((t.avg_emp / t.avg_emp_ly - 1) * 100).round(1)
    t.loc[t.suppressed, ["avg_emp", "avg_wkly_wage", "wage_yoy_pct", "emp_yoy_pct"]] = None
    t["avg_emp"] = t.avg_emp.round(0)
    return t[["county", "industry", "avg_emp", "avg_wkly_wage", "wage_yoy_pct", "emp_yoy_pct", "suppressed"]]


def seasonality(df: pd.DataFrame) -> pd.DataFrame:
    """Monthly employment, last 12 months available, five-county total per industry."""
    d = df[~df.suppressed]
    rows = []
    for r in d.itertuples():
        for i, col in enumerate(("month1_emplvl", "month2_emplvl", "month3_emplvl")):
            rows.append({"industry": r.industry, "month": f"{r.year}-{(r.qtr - 1) * 3 + i + 1:02d}",
                         "employment": getattr(r, col)})
    m = pd.DataFrame(rows).groupby(["industry", "month"]).employment.sum().reset_index()
    last12 = sorted(m.month.unique())[-12:]
    m = m[m.month.isin(last12)]
    summary = m.groupby("industry").employment.agg(["max", "min"]).reset_index()
    summary["peak_month"] = summary.industry.map(lambda i: m[m.industry == i].sort_values("employment").month.iloc[-1])
    summary["low_month"] = summary.industry.map(lambda i: m[m.industry == i].sort_values("employment").month.iloc[0])
    summary["peak_to_low_ratio"] = (summary["max"] / summary["min"]).round(2)
    return summary.rename(columns={"max": "peak_employment", "min": "low_employment"}), m


def contractor_share(df: pd.DataFrame) -> pd.DataFrame:
    """Labor contractor jobs as a share of (crop production + support activities) jobs.
    Uses only counties where all three industries are disclosed that quarter, so coverage matches."""
    flc, crop, sup = "Farm labor contractors & crew leaders", "Crop production", "Support activities for crop production"
    d = df[~df.suppressed & df.industry.isin([flc, crop, sup])]
    p = d.pivot_table(index=["year", "qtr", "period", "county"], columns="industry", values="avg_emp").dropna().reset_index()
    if p.empty or not {flc, crop, sup} <= set(p.columns):
        return pd.DataFrame()
    g = p.groupby(["year", "qtr", "period"]).agg(flc=(flc, "sum"), crop=(crop, "sum"), sup=(sup, "sum"),
                                                 counties_included=("county", "nunique")).reset_index()
    g["contractor_share_pct"] = (g.flc / (g.crop + g.sup) * 100).round(1)
    return g.sort_values(["year", "qtr"])[["period", "contractor_share_pct", "counties_included"]]


def budget_range(reg: pd.DataFrame) -> dict:
    """Wage-inflation planning range from the last 4 quarters of year-over-year wage growth."""
    out = {}
    for ind in ("Crop production", "Farm labor contractors & crew leaders", "Fruit & tree nut farming"):
        s = reg[(reg.industry == ind)].dropna(subset=["wage_yoy_pct"]).tail(4)
        if len(s):
            out[ind] = {"last_4q_yoy_pct": s.wage_yoy_pct.tolist(), "periods": s.period.tolist(),
                        "low_pct": float(s.wage_yoy_pct.min()), "high_pct": float(s.wage_yoy_pct.max()),
                        "average_pct": round(float(s.wage_yoy_pct.mean()), 1)}
    return out


# ---------------- 3. AGENT ----------------
class Tools:
    def __init__(self, period, reg, ctab, seas, seas_monthly, share, budget):
        self.period, self.reg, self.ctab = period, reg, ctab
        self.seas, self.seas_monthly, self.share, self.budget = seas, seas_monthly, share, budget

    def overview(self):
        latest = self.reg[self.reg.period == self.period]
        return {"latest_quarter": self.period, "counties": list(COUNTIES.values()),
                "region_latest": latest.to_dict("records"), "budget_wage_range": self.budget}

    def trend(self, industry):
        r = self.reg[self.reg.industry.str.contains(industry, case=False)]
        return {"quarters": r.tail(20).to_dict("records")}

    def counties(self, industry=""):
        t = self.ctab
        if industry:
            t = t[t.industry.str.contains(industry, case=False)]
        return {"latest_quarter": self.period, "rows": t.to_dict("records"),
                "note": "Rows marked suppressed are withheld by BLS for confidentiality. Five-county totals only "
                "include disclosed counties, so compare industries' job LEVELS only when county coverage matches."}

    def season(self):
        return {"summary": self.seas.to_dict("records"), "monthly": self.seas_monthly.to_dict("records")}

    def contractors(self):
        return {"contractor_share_by_quarter": self.share.tail(20).to_dict("records") if not self.share.empty else []}


TOOL_DEFS = [
    {"name": "get_overview", "description": "Latest quarter five-county totals by industry (employment, avg weekly wage, "
     "YoY changes) and the computed budget wage-inflation range.", "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_trend", "description": "Quarterly five-county trend for one industry over 5 years "
     "(e.g. 'Crop production', 'Fruit', 'contractors', 'Support').",
     "input_schema": {"type": "object", "properties": {"industry": {"type": "string"}}, "required": ["industry"]}},
    {"name": "get_counties", "description": "Latest quarter by county: employment, avg weekly wage, YoY changes.",
     "input_schema": {"type": "object", "properties": {"industry": {"type": "string"}}}},
    {"name": "get_seasonality", "description": "Last 12 months of monthly employment: peak and low months, peak-to-low ratio.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_contractor_share", "description": "Share of jobs held by farm labor contractors vs crop production + "
     "support activities, by quarter.", "input_schema": {"type": "object", "properties": {}}},
    {"type": "web_search_20250305", "name": "web_search", "max_uses": 8,
     "allowed_domains": ["dol.gov", "flag.dol.gov", "federalregister.gov", "dir.ca.gov", "gov.ca.gov", "labor.ca.gov",
                         "leginfo.legislature.ca.gov", "cdfa.ca.gov", "edd.ca.gov", "uscourts.gov", "crsreports.congress.gov",
                         "cfbf.com", "dtnpf.com", "agri-pulse.com", "thepacker.com", "farmprogress.com", "wga.com",
                         "calmatters.org", "abc30.com", "nationalaglawcenter.org"]},
]

PROMPT = """You are an FP&A analyst writing the quarterly Central Valley Farm Labor Monitor (Fresno, Tulare,
Kern, Kings, Madera counties), latest BLS QCEW quarter: {period}. Readers: finance and operations leaders at
farms and packers who budget labor.

Investigate with the data tools first (overview, trends, counties, seasonality, contractor share). Then use web
search (up to 6 searches; check flag.dol.gov announcements for the latest H-2A notices and deadlines) for CURRENT labor policy affecting California agriculture: H-2A Adverse Effect Wage Rate
status, California minimum wage, and agricultural overtime rules. Be neutral and factual; no opinions on policy.

Write the brief in Markdown, under 450 words, with exactly these sections:
## Bottom line          (2-3 sentences)
## Wages                (YoY wage growth by industry; county differences)
## Headcount & seasonality
## Labor contractors    (share trend and what it means for cost structure)
## Budget assumption    (recommend a wage-inflation range for next year's labor budget using ONLY the computed
                         budget_wage_range numbers; explain the choice in 2-3 sentences)
## Policy watch         (from web search. Prefer official sources (DOL, Federal Register, CA DIR, Governor,
                         courts). For each item give the date and a Markdown link to the source. Include any
                         upcoming deadlines. If sources conflict or a figure can't be confirmed, say so.)

Note: average weekly wage reflects hours worked and workforce mix, not just pay rates, so say so when growth looks
unusually high or low; for the budget assumption, also note any known 2027 wage floors from Policy watch.
Rules: in every section except Policy watch, use ONLY numbers from the tools; never compute new ones. BLS data
lags ~5 months; say which quarter. Note that QCEW covers workers on payroll (UI-covered), not all farmworkers.
Reply with only the brief."""


def run_agent(tools: Tools) -> str:
    import anthropic

    client = anthropic.Anthropic()
    messages = [{"role": "user", "content": PROMPT.format(period=tools.period)}]
    text = ""
    for _ in range(MAX_AGENT_TURNS):
        resp = client.messages.create(model=MODEL, max_tokens=4000, tools=TOOL_DEFS, messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        text = "".join(b.text for b in resp.content if b.type == "text")
        if resp.stop_reason == "pause_turn":   # server-side web search still working: continue
            continue
        if resp.stop_reason != "tool_use":
            break
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            try:
                i = b.input or {}
                out = {"get_overview": lambda: tools.overview(),
                       "get_trend": lambda: tools.trend(i["industry"]),
                       "get_counties": lambda: tools.counties(i.get("industry", "")),
                       "get_seasonality": lambda: tools.season(),
                       "get_contractor_share": lambda: tools.contractors()}[b.name]()
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(out, default=str)})
            except Exception as e:
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": f"Error: {e}", "is_error": True})
        messages.append({"role": "user", "content": results})
    return text


def numbers_in(*objs) -> list[float]:
    nums = []

    def walk(x):
        if isinstance(x, dict):
            [walk(v) for v in x.values()]
        elif isinstance(x, list):
            [walk(v) for v in x]
        elif isinstance(x, (int, float)) and not isinstance(x, bool) and x == x:
            nums.append(abs(float(x)))
    for o in objs:
        walk(o)
    return nums


def guardrail(text: str, known: list[float]) -> list[str]:
    """Checks $ and % everywhere except the Policy watch section (that one is sourced from the web)."""
    checked = re.split(r"^##\s*Policy watch", text, flags=re.M | re.I)[0]
    bad = []
    for m in re.finditer(r"\$\s?([\d,]+(?:\.\d+)?)\s?([KkMm])?(?![A-Za-z])", checked):
        mult = {"k": 1e3, "m": 1e6}.get((m.group(2) or "").lower(), 1)
        v = float(m.group(1).replace(",", "")) * mult
        if not any(abs(v - k) <= max(0.06 * mult, v * 0.01, 1) for k in known):
            bad.append(m.group(0).strip())
    for m in re.finditer(r"([+-]?\d+(?:\.\d+)?)\s?%", checked):
        v = abs(float(m.group(1)))
        if not any(abs(v - k) <= 0.15 for k in known):
            bad.append(m.group(0).strip())
    return sorted(set(bad))


# ---------------- 4. REPORT ----------------
def f_int(v):
    return "—" if v is None or v != v else f"{v:,.0f}"


def f_pct(v):
    return "—" if v is None or v != v else f"{v:+.1f}%"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--quarter", help="e.g. 2026Q2 (default: newest published)")
    args = ap.parse_args()

    if args.quarter:
        y, q = int(args.quarter[:4]), int(args.quarter[-1])
    else:
        y, q = latest_quarter()
    period = f"{y} Q{q}"
    out = f"{REPORT_DIR}/farm_labor_{y}Q{q}.md"
    if os.path.exists(out) and not args.force:
        print(f"{period} already published ({out}). Nothing new from BLS yet.")
        return
    print(f"Building the Farm Labor Monitor for {period}...")

    df = load(y, q)
    reg = region_by_quarter(df)
    ctab = county_table(df, y, q)
    seas, seas_m = seasonality(df)
    share = contractor_share(df)
    budget = budget_range(reg)
    tools = Tools(period, reg, ctab, seas, seas_m, share, budget)

    brief, warn = "_AI brief skipped (--no-ai)._", ""
    if not args.no_ai:
        brief = run_agent(tools)
        known = numbers_in(reg.to_dict("records"), ctab.to_dict("records"), seas.to_dict("records"),
                           share.to_dict("records"), budget)
        bad = guardrail(brief, known)
        if bad:
            warn = f"\n> ⚠️ **Check these** — not found in the data: {', '.join(bad)}\n"

    latest = reg[reg.period == period]
    lines = [f"# Central Valley Farm Labor Monitor — {period}", "",
             "_Fresno, Tulare, Kern, Kings and Madera counties. Source: U.S. Bureau of Labor Statistics, Quarterly "
             "Census of Employment and Wages (private sector, UI-covered jobs). BLS data lags about 5 months. "
             "Policy section sourced from the web. Written by an AI agent; every data figure is checked._",
             "", brief, warn, "## Five-county totals", "",
             "| Industry | Counties reported | Avg jobs | Jobs vs LY | Avg weekly wage | Wage vs LY |", "|---|---:|---:|---:|---:|---:|"]
    for r in latest.to_dict("records"):
        lines.append(f"| {r['industry']} | {r['counties']} of 5 | {f_int(r['avg_emp'])} | {f_pct(r['emp_yoy_pct'])} | "
                     f"${f_int(r['avg_wkly_wage'])} | {f_pct(r['wage_yoy_pct'])} |")
    lines += ["", "## By county (crop production)", "", "| County | Avg jobs | Avg weekly wage | Wage vs LY |",
              "|---|---:|---:|---:|"]
    for r in ctab[ctab.industry == "Crop production"].to_dict("records"):
        lines.append(f"| {r['county']} | {f_int(r['avg_emp'])} | "
                     f"{'withheld' if r['suppressed'] else '$' + f_int(r['avg_wkly_wage'])} | {f_pct(r['wage_yoy_pct'])} |")
    if budget:
        lines += ["", "## Budget wage-inflation range (last 4 quarters, YoY)", "", "| Industry | Low | Average | High |",
                  "|---|---:|---:|---:|"]
        for k, v in budget.items():
            lines.append(f"| {k} | {f_pct(v['low_pct'])} | {f_pct(v['average_pct'])} | {f_pct(v['high_pct'])} |")
    report = "\n".join(lines) + "\n"

    os.makedirs(REPORT_DIR, exist_ok=True)
    for path in (out, "LATEST_REPORT.md"):
        with open(path, "w") as f:
            f.write(report)
    reg.to_csv(f"{REPORT_DIR}/region_trend.csv", index=False)
    print(report)
    print(f"Saved {out}, LATEST_REPORT.md and {REPORT_DIR}/region_trend.csv")


if __name__ == "__main__":
    main()
