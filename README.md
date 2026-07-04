# Italy Mortgage Affordability (2015–2026)

Is buying a home in Italy more or less affordable today than it was in 2015, and how much of that change comes from interest rates versus house prices?

## Data

Three public sources, fetched by `src/fetch_series.py` with a fallback-first design: it tries the live API first and falls back to a manually downloaded CSV in `data/raw/` only if the request fails.

| Series | Source | Geo | Frequency | Range |
|---|---|---|---|---|
| Mortgage cost-of-borrowing (composite indicator, house purchase) | ECB (MIR dataset) | IT, EA | Monthly | 2015-01 to 2026-05 |
| House Price Index (2015=100) | Eurostat (`prc_hpi_q`) | IT, DE, ES, FR, EA | Quarterly | 2015-Q1 to 2026-Q1 |
| Net annual earnings, single person, no children, 100% avg wage, EUR | Eurostat (`earn_nt_net`) | IT, DE, ES, FR, EA20 | Annual | 2015 to 2025 |

Raw data lands in `data/processed/series_tidy.csv` and a Postgres table `series_raw`.

## Model

Built in `src/build_model.py`, analyzed in `sql/02_analysis.sql`.

**Affordability index** is computed only for **IT and EA**, the only two geos with a complete rate, HPI, and income series. DE, ES, and FR have no national mortgage rate published in this ECB dataset, so they appear only in the house-price comparison, not in the affordability index.

Steps:
1. Mortgage rate (monthly) → quarterly average.
2. Net annual income (annual) → quarterly, via linear interpolation between known years. For the most recent year, where no following year is published yet, the value is held flat across its four quarters (flagged `income_method = held_flat`) instead of being extrapolated.
3. `price_adjusted_loan = €200,000 × (HPI / 100)`: a fixed hypothetical loan, rescaled to track how much a fixed basket of housing costs today.
4. `monthly_payment`: standard 25-year annuity on `price_adjusted_loan` at that quarter's real mortgage rate.
5. `affordability_ratio = monthly_payment / (net_annual_income / 12)`.
6. `affordability_index = affordability_ratio / (2015 average ratio) × 100`.

**Counterfactual scenarios** (`sql/02_analysis.sql`, Q5) isolate the two drivers of the real payment, both anchored on the same 2015 average rate and HPI:
- **Scenario A** holds the rate at its 2015 average and lets HPI move with actual data, isolating the price effect.
- **Scenario B** holds HPI at its 2015 average and lets the rate move with actual data, isolating the rate effect.

### Assumptions

The €200,000, 25-year loan is a fixed yardstick, not a claim about typical Italian mortgage size. The loan principal and the interest rate both float with each quarter's real values because the index answers "how expensive is it to buy an equivalent home today," not "how would payments on one fixed 2015 loan have changed." 2015 is the baseline year for both the index (set to 100) and the counterfactual anchors, keeping the whole model consistent.

## Findings

**Affordability in Italy dropped by roughly a third since 2015.** By late 2025 the index sits at 133–137 against a 2015 base of 100. Buying an equivalent home now costs about a third more of net income than it did a decade ago.

**House prices, not interest rates, drive most of that drop.** In the Q5 counterfactual, the gap between the real payment and the fixed-rate scenario (prices only) is wider than the gap between the real payment and the fixed-price scenario (rates only). Price growth outweighs the rate cycle in Italy.

**Italy had the weakest house-price growth of the five regions compared, yet a worse affordability outcome than that alone would predict.** Since 2015: Spain's HPI grew about 94%, the euro area 57%, Germany 53%, France 27%, Italy only 19–20%. Slow Italian income growth explains the gap between mild price growth and a steep affordability drop.

**2022–2023 delivered the sharpest shock.** IT and EA mortgage rates both jumped from roughly 1.3% to over 4% in about a year, tracking the ECB rate cycle.

**The euro area index deteriorated even more than Italy's.** Steeper average house-price growth across the euro area as a whole outweighs Italy's comparatively mild HPI trend.

## Limitations

The affordability index stops at 2025-Q4, the last quarter with mortgage rate, HPI, and net income all available. Rate and HPI data run a few quarters further into 2026, but Eurostat has not yet published 2026 annual income.

The model holds the latest income year flat across its four quarters instead of interpolating, since no following year exists yet to interpolate toward. Quarterly interpolation resumes automatically once Eurostat releases the next annual figure. One side effect: income freezes in that final year while rates and prices keep moving, so the index reads slightly more pessimistic there than the true (still unknown) trend would show.

The Q5 counterfactual scenarios anchor on the 2015 *average* rate and HPI, not the 2015-Q1 value. Individual 2015 quarters won't match the counterfactual lines exactly; only the yearly average is a shared reference point.

DE, ES, and FR appear only in the house-price comparison, not in the affordability index. The ECB series used here publishes a national mortgage rate for Italy and the euro area but not for those three countries.

## Reproduction

```bash
python src/fetch_series.py      # fetch ECB + Eurostat data → CSV + Postgres
python src/build_model.py       # build affordability model → CSV + Postgres
psql -f sql/02_analysis.sql     # run the 5 analysis queries
```

Dashboard: [[Tableau Public link](https://public.tableau.com/views/Italy_Mortgage/Dashboard1?:language=en-US&:sid=&:redirect=auth&:display_count=n&:origin=viz_share_link)]

## Attribution

- European Central Bank, MIR dataset (composite cost-of-borrowing indicator).
- Eurostat, `prc_hpi_q` (House Price Index) and `earn_nt_net` (net earnings).
