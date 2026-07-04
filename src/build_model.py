"""
build_model.py

Phase 3 of the Italy Mortgage Affordability project.

Reads data/processed/series_tidy.csv (source of truth) and builds the
affordability model for IT and EA (the only two geos with a complete set
of all three series: mortgage_rate, hpi, net_annual_income).

Steps:
1. Load series_tidy.csv, pivot to wide quarterly format per geo.
2. Resample mortgage_rate (monthly) to quarterly average.
3. Interpolate net_annual_income (annual) to quarterly via linear interpolation
   between known annual points. For the latest year (no next year published yet),
   hold the last annual value flat across its quarters instead of extrapolating.
   Track the method used per row in `income_method` ('interpolated' | 'held_flat').
4. Compute:
     price_adjusted_loan   = 200000 * (hpi / 100)
     monthly_payment       = standard annuity formula on price_adjusted_loan
                              at that quarter's rate, 25-year term
     affordability_ratio   = monthly_payment / (net_annual_income / 12)
     affordability_index   = affordability_ratio / ratio_2015avg * 100
5. Truncate the affordability calculation to the last quarter where all three
   series have real data (no held_flat/interpolated income beyond what's available,
   no missing rate/hpi).
6. Write results to data/processed/affordability.csv and Postgres table `affordability`.

Usage:
    python src/build_model.py
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
INPUT_CSV = PROCESSED_DIR / "series_tidy.csv"
OUTPUT_CSV = PROCESSED_DIR / "affordability.csv"

DB_URL = "postgresql+psycopg2://localhost:5433/it_mortgage"

LOAN_PRINCIPAL = 200_000.0
LOAN_TERM_YEARS = 25
LOAN_TERM_MONTHS = LOAN_TERM_YEARS * 12

GEOS = ["IT", "EA"]  # only geos with a complete rate + hpi + income set


def annuity_payment(principal: float, annual_rate_pct: float, n_months: int) -> float:
    """
    Standard mortgage annuity formula.
    annual_rate_pct is the annual nominal rate in percent (e.g. 3.25 for 3.25%).
    """
    if pd.isna(principal) or pd.isna(annual_rate_pct):
        return np.nan
    r = (annual_rate_pct / 100.0) / 12.0
    if r == 0:
        return principal / n_months
    return principal * r * (1 + r) ** n_months / ((1 + r) ** n_months - 1)


def load_series(geo: str, series_name: str, df: pd.DataFrame) -> pd.DataFrame:
    subset = df[(df["geo"] == geo) & (df["series_name"] == series_name)].copy()
    subset["period"] = pd.to_datetime(subset["period"])
    return subset[["period", "value"]].sort_values("period").reset_index(drop=True)


def rate_to_quarterly(rate_monthly: pd.DataFrame) -> pd.DataFrame:
    """Average monthly mortgage_rate into quarterly values."""
    s = rate_monthly.set_index("period")["value"]
    quarterly = s.resample("QS").mean()
    out = quarterly.reset_index()
    out.columns = ["period", "mortgage_rate"]
    return out


def hpi_to_quarterly(hpi_quarterly: pd.DataFrame) -> pd.DataFrame:
    out = hpi_quarterly.rename(columns={"value": "hpi"})
    return out


def income_to_quarterly(income_annual: pd.DataFrame, quarter_index: pd.DatetimeIndex) -> pd.DataFrame:
    """
    Linearly interpolate annual net_annual_income onto a quarterly index.
    Quarters within the span [first_year, last_year] are interpolated.
    Quarters in the last available year (no following year to interpolate towards)
    are held flat at that year's value, flagged 'held_flat'.
    Quarters before the first year or with no basis for interpolation are dropped (NaN).
    """
    income_annual = income_annual.copy()
    income_annual["year"] = income_annual["period"].dt.year
    year_to_value = dict(zip(income_annual["year"], income_annual["value"]))
    last_year = income_annual["year"].max()
    first_year = income_annual["year"].min()

    # Build an annual anchor series indexed at Jan 1 of each year, then reindex to
    # quarterly and interpolate. This gives true linear interpolation between years.
    annual_series = income_annual.set_index("period")["value"].sort_index()

    rows = []
    for q_start in quarter_index:
        year = q_start.year
        if year < first_year:
            rows.append({"period": q_start, "net_annual_income": np.nan, "income_method": None})
            continue
        if year > last_year:
            rows.append({"period": q_start, "net_annual_income": np.nan, "income_method": None})
            continue
        if year == last_year:
            # held flat: no next year to interpolate towards
            rows.append({
                "period": q_start,
                "net_annual_income": year_to_value[last_year],
                "income_method": "held_flat",
            })
            continue
        # interpolated: between year_to_value[year] (Jan 1 of this year)
        # and year_to_value[year+1] (Jan 1 of next year)
        y0 = pd.Timestamp(year=year, month=1, day=1)
        y1 = pd.Timestamp(year=year + 1, month=1, day=1)
        v0 = year_to_value[year]
        v1 = year_to_value.get(year + 1)
        if v1 is None:
            rows.append({"period": q_start, "net_annual_income": np.nan, "income_method": None})
            continue
        frac = (q_start - y0).days / (y1 - y0).days
        value = v0 + frac * (v1 - v0)
        rows.append({"period": q_start, "net_annual_income": value, "income_method": "interpolated"})

    return pd.DataFrame(rows)


def build_geo_model(geo: str, df: pd.DataFrame) -> pd.DataFrame:
    print(f"\nBuilding model for {geo}...")

    rate_raw = load_series(geo, "mortgage_rate", df)
    hpi_raw = load_series(geo, "hpi", df)
    income_raw = load_series(geo, "net_annual_income", df)

    if rate_raw.empty or hpi_raw.empty or income_raw.empty:
        print(f"  [warn] missing one or more series for {geo}, skipping")
        return pd.DataFrame()

    rate_q = rate_to_quarterly(rate_raw)
    hpi_q = hpi_to_quarterly(hpi_raw)

    # quarterly index spans the full range covered by rate and hpi
    full_quarters = pd.date_range(
        start=min(rate_q["period"].min(), hpi_q["period"].min()),
        end=max(rate_q["period"].max(), hpi_q["period"].max()),
        freq="QS",
    )
    income_q = income_to_quarterly(income_raw, full_quarters)

    merged = (
        pd.DataFrame({"period": full_quarters})
        .merge(rate_q, on="period", how="left")
        .merge(hpi_q, on="period", how="left")
        .merge(income_q, on="period", how="left")
    )

    # Truncate to rows where all three series have real data
    complete = merged.dropna(subset=["mortgage_rate", "hpi", "net_annual_income"]).copy()
    complete = complete.sort_values("period").reset_index(drop=True)

    if complete.empty:
        print(f"  [warn] no overlapping data for {geo}, skipping")
        return pd.DataFrame()

    print(f"  quarters with complete data: {complete['period'].min().date()} "
          f"to {complete['period'].max().date()} ({len(complete)} points)")

    # Core calculations
    complete["price_adjusted_loan"] = LOAN_PRINCIPAL * (complete["hpi"] / 100.0)
    complete["monthly_payment"] = complete.apply(
        lambda row: annuity_payment(row["price_adjusted_loan"], row["mortgage_rate"], LOAN_TERM_MONTHS),
        axis=1,
    )
    complete["affordability_ratio"] = complete["monthly_payment"] / (complete["net_annual_income"] / 12.0)

    # 2015 average ratio as the base for the index
    mask_2015 = complete["period"].dt.year == 2015
    ratio_2015avg = complete.loc[mask_2015, "affordability_ratio"].mean()
    if pd.isna(ratio_2015avg):
        print(f"  [error] no 2015 data available for {geo}, cannot compute affordability_index")
        complete["affordability_index"] = np.nan
    else:
        complete["affordability_index"] = complete["affordability_ratio"] / ratio_2015avg * 100

    complete["geo"] = geo
    complete["ratio_2015avg"] = ratio_2015avg

    cols = [
        "geo", "period", "mortgage_rate", "hpi", "net_annual_income", "income_method",
        "price_adjusted_loan", "monthly_payment", "affordability_ratio",
        "ratio_2015avg", "affordability_index",
    ]
    return complete[cols]


def sanity_check(result: pd.DataFrame):
    """
    Readiness checks from the project spec:
    - payment at a control point converges with an online calculator (±1 EUR) -> manual check, printed here
    - affordability_index(2015avg) == 100
    - (Q5 counterfactual check happens in build_model output consumers / SQL, not here)
    """
    print("\n--- Sanity checks ---")
    for geo in result["geo"].unique():
        g = result[result["geo"] == geo]
        first_row = g.iloc[0]
        print(f"{geo} first row ({first_row['period'].date()}): "
              f"rate={first_row['mortgage_rate']:.3f}%, hpi={first_row['hpi']:.2f}, "
              f"loan={first_row['price_adjusted_loan']:.2f}, "
              f"monthly_payment={first_row['monthly_payment']:.2f} EUR "
              f"-> verify manually against an online mortgage calculator (should match ±1 EUR)")

        avg_index_2015 = g.loc[g["period"].dt.year == 2015, "affordability_index"].mean()
        print(f"{geo}: affordability_index 2015 average = {avg_index_2015:.4f} (expected ~100)")


def main():
    if not INPUT_CSV.exists():
        print(f"[fatal] input file not found: {INPUT_CSV}")
        sys.exit(1)

    df = pd.read_csv(INPUT_CSV)
    df["period"] = df["period"]  # keep as string here, parsed per-series in load_series

    results = []
    for geo in GEOS:
        geo_result = build_geo_model(geo, df)
        if not geo_result.empty:
            results.append(geo_result)

    if not results:
        print("[fatal] no affordability data could be built for any geo")
        sys.exit(1)

    final = pd.concat(results, ignore_index=True)
    final = final.sort_values(["geo", "period"]).reset_index(drop=True)

    sanity_check(final)

    out = final.copy()
    out["period"] = out["period"].dt.date.astype(str)
    out.to_csv(OUTPUT_CSV, index=False)
    print(f"\nSaved affordability model to {OUTPUT_CSV} ({len(out)} rows)")

    try:
        engine = create_engine(DB_URL)
        out.to_sql("affordability", engine, if_exists="replace", index=False)
        print(f"Wrote {len(out)} rows to Postgres table `affordability` ({DB_URL})")
    except Exception as exc:
        print(f"\n[warn] could not write to Postgres: {exc}")
        print("The CSV output above is still complete; fix the DB connection and re-run "
              "if you need the Postgres table.")


if __name__ == "__main__":
    main()
