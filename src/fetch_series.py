"""
fetch_series.py

Fetches three public time series needed for the Italy Mortgage Affordability project:

1. ECB composite cost-of-borrowing indicator for house purchase loans (Italy + euro area), monthly.
2. Eurostat House Price Index (prc_hpi_q), total dwellings, 2015=100 (Italy, DE, ES, FR, EA), quarterly.
3. Eurostat annual net earnings (earn_nt_net), single person, no children, 100% average wage,
   in EUR (Italy, DE, ES, FR, EA20), annual.

Design: fallback-first. Each block tries to hit the live API first. If the request fails
(network error, non-200 status, empty payload), it looks for a manually downloaded CSV with
the same expected filename in data/raw/ and parses that instead.

Output:
- data/processed/series_tidy.csv  (columns: series_name, geo, period, value)
- Postgres table `series_raw` (same columns), written via SQLAlchemy + psycopg2

Usage:
    python src/fetch_series.py
"""

import io
import sys
from pathlib import Path

import pandas as pd
import requests
from sqlalchemy import create_engine

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
RAW_DIR.mkdir(parents=True, exist_ok=True)
PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

DB_URL = "postgresql+psycopg2://localhost:5433/it_mortgage"

START_PERIOD_MONTHLY = "2015-01"
START_PERIOD_QUARTERLY = "2015-Q1"
START_PERIOD_ANNUAL = "2015"

HTTP_TIMEOUT = 30


def try_fetch_url(url: str, params: dict | None = None) -> str | None:
    try:
        resp = requests.get(url, params=params, timeout=HTTP_TIMEOUT)
        if resp.status_code == 200 and resp.text.strip():
            return resp.text
        print(f"  [warn] request to {url} returned status {resp.status_code}")
        return None
    except requests.RequestException as exc:
        print(f"  [warn] request to {url} failed: {exc}")
        return None


def load_fallback_csv(filename: str) -> str | None:
    path = RAW_DIR / filename
    if path.exists():
        print(f"  [fallback] using manual CSV: {path}")
        return path.read_text()
    print(f"  [error] no fallback file found at {path}")
    return None


def fetch_with_fallback(url: str, params: dict, fallback_filename: str) -> str | None:
    text = try_fetch_url(url, params)
    if text is not None:
        return text
    return load_fallback_csv(fallback_filename)


def fetch_ecb_mortgage_rate() -> pd.DataFrame:
    """
    Series: MIR.M.{geo}.B.A2C.AM.R.A.2250.EUR.N
    Composite cost-of-borrowing indicator for households, house purchase, new business,
    weighted moving average. Available for IT and U2 (euro area).
    """
    print("Fetching ECB mortgage cost-of-borrowing series...")
    base_url = "https://data-api.ecb.europa.eu/service/data/MIR"

    frames = []
    geo_map = {"IT": "IT", "U2": "EA"}  # U2 = ECB code for euro area; relabel to EA

    for ecb_geo, display_geo in geo_map.items():
        key = f"M.{ecb_geo}.B.A2C.AM.R.A.2250.EUR.N"
        url = f"{base_url}/{key}"
        params = {"format": "csvdata", "startPeriod": START_PERIOD_MONTHLY}
        fallback_name = f"ecb_mortgage_rate_{display_geo.lower()}.csv"

        text = fetch_with_fallback(url, params, fallback_name)
        if text is None:
            print(f"  [error] could not obtain ECB series for {display_geo}, skipping")
            continue

        df = pd.read_csv(io.StringIO(text))
        if "TIME_PERIOD" not in df.columns or "OBS_VALUE" not in df.columns:
            print(f"  [error] unexpected ECB CSV schema for {display_geo}: {df.columns.tolist()}")
            continue

        tidy = pd.DataFrame({
            "series_name": "mortgage_rate",
            "geo": display_geo,
            "period": pd.to_datetime(df["TIME_PERIOD"], format="%Y-%m").dt.date.astype(str),
            "value": df["OBS_VALUE"],
        })
        frames.append(tidy)
        print(f"  [ok] {display_geo}: {len(tidy)} points, "
              f"{tidy['period'].min()} to {tidy['period'].max()}")

    if not frames:
        print("  [error] no ECB data obtained at all")
        return pd.DataFrame(columns=["series_name", "geo", "period", "value"])

    return pd.concat(frames, ignore_index=True)


def fetch_eurostat_hpi() -> pd.DataFrame:
    """
    Dataset: prc_hpi_q
    Dimensions used: freq=Q, purchase=TOTAL (all dwellings), unit=I15_Q (index 2015=100)
    Geo: IT, DE, ES, FR, EA (euro area).
    """
    print("Fetching Eurostat House Price Index (prc_hpi_q)...")
    geo_list = ["IT", "DE", "ES", "FR", "EA"]
    url = "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/prc_hpi_q/Q.TOTAL.I15_Q." + "+".join(geo_list)
    params = {"format": "SDMX-CSV", "startPeriod": START_PERIOD_QUARTERLY}

    text = fetch_with_fallback(url, params, "eurostat_hpi.csv")
    if text is None:
        print("  [error] could not obtain Eurostat HPI data")
        return pd.DataFrame(columns=["series_name", "geo", "period", "value"])

    df = pd.read_csv(io.StringIO(text))

    geo_col = "geo" if "geo" in df.columns else "GEO"
    time_col = "TIME_PERIOD" if "TIME_PERIOD" in df.columns else "time"
    value_col = "OBS_VALUE" if "OBS_VALUE" in df.columns else "obs_value"

    missing = [c for c in (geo_col, time_col, value_col) if c not in df.columns]
    if missing:
        print(f"  [error] unexpected Eurostat HPI schema, missing {missing}: {df.columns.tolist()}")
        return pd.DataFrame(columns=["series_name", "geo", "period", "value"])

    def quarter_to_date(q: str) -> str:
        year, qtr = q.split("-Q")
        month = {"1": "01", "2": "04", "3": "07", "4": "10"}[qtr]
        return f"{year}-{month}-01"

    tidy = pd.DataFrame({
        "series_name": "hpi",
        "geo": df[geo_col],
        "period": df[time_col].astype(str).apply(quarter_to_date),
        "value": df[value_col],
    })

    for geo in geo_list:
        subset = tidy[tidy["geo"] == geo]
        if len(subset):
            print(f"  [ok] {geo}: {len(subset)} points, "
                  f"{subset['period'].min()} to {subset['period'].max()}")
        else:
            print(f"  [warn] no HPI data found for {geo}")

    return tidy


def fetch_eurostat_net_earnings() -> pd.DataFrame:
    """
    Dataset: earn_nt_net
    Key structure: freq.currency.estruct.ecase.geo
    We use: A.EUR.NET.P1_NCH_AW100.{geo}
      - currency=EUR (euro amounts, not PPS/NAC)
      - estruct=NET (net earnings, after tax)
      - ecase=P1_NCH_AW100 (single person, no children, 100% average wage)

    Geo: IT, DE, ES, FR use plain country codes. Euro area is published under
    EA20 (20-country composition) in this dataset, not a plain "EA" code -- confirmed
    by direct query. We use EA20 as the closest euro-area comparator.
    """
    print("Fetching Eurostat annual net earnings (earn_nt_net)...")
    geo_list = ["IT", "DE", "ES", "FR", "EA20"]
    url = ("https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/earn_nt_net/"
           "A.EUR.NET.P1_NCH_AW100." + "+".join(geo_list))
    params = {"format": "SDMX-CSV", "startPeriod": START_PERIOD_ANNUAL}

    text = fetch_with_fallback(url, params, "eurostat_net_earnings.csv")
    if text is None:
        print("  [error] could not obtain Eurostat net earnings data")
        return pd.DataFrame(columns=["series_name", "geo", "period", "value"])

    df = pd.read_csv(io.StringIO(text))

    geo_col = "geo" if "geo" in df.columns else "GEO"
    time_col = "TIME_PERIOD" if "TIME_PERIOD" in df.columns else "time"
    value_col = "OBS_VALUE" if "OBS_VALUE" in df.columns else "obs_value"

    missing = [c for c in (geo_col, time_col, value_col) if c not in df.columns]
    if missing:
        print(f"  [error] unexpected Eurostat earnings schema, missing {missing}: {df.columns.tolist()}")
        return pd.DataFrame(columns=["series_name", "geo", "period", "value"])

    tidy = pd.DataFrame({
        "series_name": "net_annual_income",
        # Relabel EA20 -> EA for consistency with the other two series (HPI, rate use "EA")
        "geo": df[geo_col].replace({"EA20": "EA"}),
        "period": df[time_col].astype(str) + "-01-01",
        "value": df[value_col],
    })

    for geo in [g.replace("EA20", "EA") for g in geo_list]:
        subset = tidy[tidy["geo"] == geo]
        if len(subset):
            print(f"  [ok] {geo}: {len(subset)} points, "
                  f"{subset['period'].min()} to {subset['period'].max()}")
        else:
            print(f"  [warn] no net earnings data found for {geo} (may not be published)")

    return tidy


def main():
    rate_df = fetch_ecb_mortgage_rate()
    hpi_df = fetch_eurostat_hpi()
    income_df = fetch_eurostat_net_earnings()

    combined = pd.concat([rate_df, hpi_df, income_df], ignore_index=True)

    if combined.empty:
        print("\n[fatal] no data was fetched from any source. Check network access or "
              "provide manual CSV fallbacks in data/raw/.")
        sys.exit(1)

    out_csv = PROCESSED_DIR / "series_tidy.csv"
    combined.to_csv(out_csv, index=False)
    print(f"\nSaved tidy series to {out_csv} ({len(combined)} rows total)")

    print("\nSanity check (series x geo):")
    summary = combined.groupby(["series_name", "geo"])["period"].agg(["min", "max", "count"])
    print(summary.to_string())

    try:
        engine = create_engine(DB_URL)
        combined.to_sql("series_raw", engine, if_exists="replace", index=False)
        print(f"\nWrote {len(combined)} rows to Postgres table `series_raw` ({DB_URL})")
    except Exception as exc:
        print(f"\n[warn] could not write to Postgres: {exc}")
        print("The CSV output above is still complete; fix the DB connection and re-run "
              "if you need the Postgres table.")


if __name__ == "__main__":
    main()