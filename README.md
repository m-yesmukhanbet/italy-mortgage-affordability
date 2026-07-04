# Italy Mortgage Affordability, 2015–2026

**Is buying a home in Italy more or less affordable than in 2015, and how much of the change comes from interest rates versus house prices?**

Quarterly affordability model for Italy and the euro area built from three official series (ECB mortgage rates, Eurostat house prices and net earnings), computed in Python and PostgreSQL, presented in a Tableau dashboard.

**[Interactive dashboard on Tableau Public](https://public.tableau.com/views/Italy_Mortgage/Dashboard1)**

![Dashboard](dashboard/dashboard.png)

## Data

Three public sources, fetched by `src/fetch_series.py` with a fallback-first design: the script tries the live API and falls back to a manually downloaded CSV in `data/raw/` only if the request fails.

| Series | Source | Geo | Frequency | Range |
|---|---|---|---|---|
| Mortgage cost-of-borrowing (composite, house purchase) | ECB (MIR dataset) | IT, EA | Monthly | 2015-01 to 2026-05 |
| House Price Index (2015=100) | Eurostat `prc_hpi_q` | IT, DE, ES, FR, EA | Quarterly | 2015-Q1 to 2026-Q1 |
| Net annual earnings, single person, 100% avg wage | Eurostat `earn_nt_net` | IT, DE, ES, FR, EA20 | Annual | 2015 to 2025 |

## Model

Built in `src/build_model.py` (tables are created by the scripts; there is no separate schema file), analyzed in `sql/02_analysis.sql`.

The affordability index covers **IT and EA**, the only two geos with complete rate, price and income series in these datasets. DE, ES and FR appear in the house-price comparison only.

1. Mortgage rate: monthly → quarterly average.
2. Net annual income → quarterly by linear interpolation; the latest year is held flat across its quarters (flagged `income_method = held_flat`) because no following year exists to interpolate toward.
3. `price_adjusted_loan = EUR 200,000 × (HPI / 100)`: a fixed housing basket repriced each quarter.
4. `monthly_payment`: 25-year annuity on that loan at the quarter's actual rate.
5. `affordability_ratio = monthly_payment / (net_annual_income / 12)`.
6. `affordability_index = ratio / (2015 average ratio) × 100`.

**Counterfactuals** (Q5) split the payment into its two drivers, both anchored on 2015 averages: a fixed-rate scenario isolates the price effect, a fixed-price scenario isolates the rate effect.

The EUR 200,000 / 25-year loan is a yardstick for comparability across time, and says nothing about typical Italian mortgage size. Principal and rate both float with each quarter's actual values because the index answers "how expensive is an equivalent home today", and 2015 anchors both the index and the counterfactuals.

## Findings

**1. Italy is 11% less affordable than in 2015; the euro area is 51% less affordable.**
The Italian index stands at 111.3 in 2025-Q4 against 151.2 for the euro area. Both sit above their 10-year averages (Italy by 15.7 points, the euro area by 35.6), and Italy remains by far the milder market of the two.

**2. For seven years Italy was cheaper than in 2015.**
The index stayed below 100 from 2016 through 2022-Q3, bottoming at 78.5 in 2020-Q4, when buying an equivalent home took 21% less of net income than in 2015. It crossed back above 100 only in 2022-Q4.

**3. Best and worst windows of the decade.**
Best: H2 2020 to early 2021 (index 78.5–79.4). Worst: 2023-Q3 to 2024-Q2 (114.5–117.0). Since the 2023-Q4 peak, affordability has recovered about 6 points to 111.3, driven by rate cuts.

**4. The 2022–23 shock came from rates; today's gap comes from prices.**
The model payment rose from EUR 898 (2015 average) to EUR 1,203 at the 2023-Q4 peak (+34%): the counterfactuals attribute ~EUR 209 of that increase to rates and ~EUR 78 to prices. By 2025-Q4 the picture flipped: of the EUR 263 increase (payment EUR 1,161, +29%), prices account for ~EUR 162 and rates for ~EUR 86, with a small interaction remainder. Mortgage rates in both regions jumped from about 1.3% to above 4% during 2022–23 and have since eased to ~3.3%.

**5. Italy's advantage is weak house-price growth, and it is shrinking.**
HPI since 2015: Spain +94%, euro area +57%, Germany +53%, France +27%, Italy +19%, the weakest of the group. Income growth was similar in Italy and the euro area (roughly +16% implied by the model), so the affordability gap between them comes almost entirely from prices. Italian prices, flat until 2021, have been accelerating since.

## Limitations

- The index stops at 2025-Q4, the last quarter with rate, HPI and income all published. Rates and HPI run further into 2026; Eurostat has not yet released 2026 income.
- The latest income year is held flat rather than extrapolated, so the final quarters read slightly more pessimistic than the true, still unpublished, trend.
- Counterfactuals anchor on 2015 averages, so individual 2015 quarters do not match the scenario lines exactly.
- One borrower profile (single person, 100% average wage) and one loan yardstick; the index tracks relative change and no figure here describes a specific city or buyer.
- DE, ES and FR lack a national mortgage-rate series in this ECB dataset and are excluded from the index.

## Repository structure

```
├── README.md
├── requirements.txt
├── src/
│   ├── fetch_series.py     # ECB + Eurostat fetch with manual-CSV fallback
│   └── build_model.py      # quarterly model -> PostgreSQL + CSV
├── sql/
│   └── 02_analysis.sql     # Q1-Q5: vs 10y average, best/worst windows, YoY, HPI, decomposition
├── dashboard/              # Tableau screenshot
└── data/                   # raw and processed (gitignored)
```

## Reproduce

```bash
git clone <repo-url> && cd italy-mortgage-affordability
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
createdb it_mortgage

python src/fetch_series.py
python src/build_model.py
psql -d it_mortgage -f sql/02_analysis.sql
```

## Attribution

European Central Bank, MIR dataset (composite cost-of-borrowing indicator). Eurostat, `prc_hpi_q` and `earn_nt_net`. Both sources permit reuse with attribution.

---

**Author:** Mukhammed Yesmukhanbet, MSc Management, Finance and Data Analytics (LUMSA, Rome)
[LinkedIn](https://www.linkedin.com/in/myesmukhanbet) · [GitHub](https://github.com/m-yesmukhanbet)
