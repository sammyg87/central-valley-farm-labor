# 🌾 Central Valley Farm Labor Monitor

**👉 [Read the latest report](LATEST_REPORT.md)** · [All reports](reports/)

An AI agent that publishes a **quarterly farm labor report** for California's Central Valley (Fresno, Tulare, Kern, Kings and Madera counties). It covers wages, headcount, seasonality, the shift toward labor contractors, a **wage-inflation assumption for next year's labor budget**, and a sourced **policy watch** on H-2A and California wage rules. It runs on its own and publishes whenever the U.S. Bureau of Labor Statistics releases a new quarter.

Built by **Samuel Gonzalez**, Farm Analyst in the Central Valley moving into FP&A. Part of a series of finance and ag agents (see my GitHub profile).

---

## Why it matters

Labor is the largest cost line for most fresh-fruit growers, and 2026 brought big changes: USDA ended its Farm Labor Survey in 2025, a federal court sent the H-2A wage methodology back to the Labor Department, and California set a new $19.75 floor for H-2A and corresponding farmworkers starting in 2027. Finance teams need a steady, sourced read on where labor costs are heading.

## How it works

```
BLS QCEW open data (free, no key): 5 counties × 4 industries × 20 quarters
  Crop production · Fruit & tree nut farming · Support activities · Farm labor contractors
        ▼
CODE
  • YoY wage and job growth, using only counties disclosed in BOTH years
  • Seasonality: peak and low month, peak-to-low ratio
  • Contractor share, using only counties where every input is disclosed
  • Budget range: low / average / high of the last 4 quarters of wage growth
        ▼
AGENT LOOP (Claude + 5 data tools + web search)
  Data tools → explore trends, counties, seasonality, contractor share
  Web search → limited to official and established sources (DOL, Federal Register, CA DIR,
               Governor's office, courts, Farm Bureau, DTN, The Packer…), with dated links
        ▼
Report ──► GUARDRAIL: every $ and % outside Policy watch must exist in the data
        ▼
reports/ + LATEST_REPORT.md   (publishes only when BLS has a new quarter)
```

## Data integrity choices

- **Suppression-safe math.** BLS withholds some county figures to protect confidentiality. Year-over-year changes compare only counties reported in both years, and the contractor share uses only counties where all inputs are published. Every table shows how many counties are included.
- **The AI never calculates.** Code produces every number in the data sections, and the agent explains them.
- **Sourced policy.** Web searches are limited to official and established sources. Every item has a date and a link, and conflicts are flagged.

## Sample: 2026 Q1 (first run)

| Industry | Counties | Avg jobs | Jobs vs LY | Avg weekly wage | Wage vs LY |
|---|---:|---:|---:|---:|---:|
| Crop production | 3 of 5 | 22,876 | -5.6% | $977 | +3.4% |
| Farm labor contractors | 5 of 5 | 69,550 | +3.4% | $553 | +0.2% |
| Fruit & tree nut farming | 5 of 5 | 18,523 | -5.7% | $946 | +6.3% |
| Support activities | 5 of 5 | 90,690 | +3.5% | $669 | +0.6% |

**What the agent found**
- Direct-hire grower headcount fell while contractor and support headcount rose, so work is shifting toward contractors.
- Contractors held about **59% of jobs** (contractors vs. crop production + support), within a 55.7–61.5% band since 2022.
- Hiring is very seasonal: employment peaked in August and bottomed in March, about 1.4× from peak to low.
- It flagged Kern County (crop jobs -26% while wages rose 10%) as a likely change in workforce mix rather than a real raise.

### My analyst take

The agent's budget recommendation uses trailing averages (6.6% direct crop, 10.0% fruit & tree nut), but those averages carry a 2025 Q4 spike, and **average weekly wage** also moves with hours and workforce mix, not just pay rates. For a 2027 labor budget I'd anchor on the known wage floors first: California's $17.40 minimum wage, and the $19.75 AB 2646 floor for H-2A and corresponding workers. Then I'd use the QCEW range as a sensitivity band, and add a scenario for whatever new H-2A rates DOL publishes. The agent drafts the analysis; the analyst makes the call.

## Run it yourself

```bash
pip3 install anthropic pandas requests
export ANTHROPIC_API_KEY="your-key"

python3 farm_labor_agent.py              # newest quarter BLS has published
python3 farm_labor_agent.py --no-ai      # tables only, no API key needed
python3 farm_labor_agent.py --quarter 2026Q1 --force
```

**Automation:** `.github/workflows/labor_monitor.yml` checks monthly and publishes only when a new quarter is out. It needs one repository secret, `ANTHROPIC_API_KEY`.

## Data notes

- Source: U.S. Bureau of Labor Statistics, Quarterly Census of Employment and Wages, private ownership, NAICS 111, 1113, 1151, 115115. Public domain.
- QCEW counts jobs covered by unemployment insurance, not every farmworker, and it publishes about 5 months after each quarter ends.
- Average weekly wage = total wages ÷ average employment ÷ 13 weeks. It reflects hours and workforce mix as well as pay rates.
- This is independent analysis of public data. It isn't affiliated with any company and isn't legal advice.

## Tech

Python · pandas · BLS QCEW open data · Claude API (tool use + web search) · GitHub Actions
