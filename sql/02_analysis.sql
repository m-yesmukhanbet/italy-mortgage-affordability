-- sql/02_analysis.sql
-- Phase 3 analysis queries for the Italy Mortgage Affordability project.
-- Source table: affordability (geo, period, mortgage_rate, hpi, net_annual_income,
--                                income_method, price_adjusted_loan, monthly_payment,
--                                affordability_ratio, ratio_2015avg, affordability_index)
-- Only IT and EA are present (only geos with a complete rate+hpi+income series).
-- DE/ES/FR only exist in series_raw (hpi + income), not in affordability -- used in Q4.

-- ============================================================
-- Q1: Current quarter vs 10-year average (per geo)
-- ============================================================
WITH current_quarter AS (
    SELECT geo, period, affordability_index
    FROM affordability
    WHERE period = (SELECT MAX(period) FROM affordability)
),
ten_year_avg AS (
    SELECT geo, AVG(affordability_index) AS avg_index_10y
    FROM affordability
    GROUP BY geo
)
SELECT
    c.geo,
    c.period AS current_period,
    ROUND(c.affordability_index::numeric, 2) AS current_index,
    ROUND(t.avg_index_10y::numeric, 2) AS avg_index_10y,
    ROUND((c.affordability_index - t.avg_index_10y)::numeric, 2) AS diff_vs_10y_avg,
    CASE
        WHEN c.affordability_index > t.avg_index_10y THEN 'less affordable than 10y average'
        WHEN c.affordability_index < t.avg_index_10y THEN 'more affordable than 10y average'
        ELSE 'equal to 10y average'
    END AS interpretation
FROM current_quarter c
JOIN ten_year_avg t USING (geo)
ORDER BY c.geo;


-- ============================================================
-- Q2: Top-3 worst and top-3 best quarters (per geo)
-- ============================================================
WITH ranked AS (
    SELECT
        geo, period, affordability_index,
        RANK() OVER (PARTITION BY geo ORDER BY affordability_index DESC) AS rank_worst,
        RANK() OVER (PARTITION BY geo ORDER BY affordability_index ASC) AS rank_best
    FROM affordability
)
SELECT geo, period, ROUND(affordability_index::numeric, 2) AS affordability_index, 'worst' AS category
FROM ranked WHERE rank_worst <= 3
UNION ALL
SELECT geo, period, ROUND(affordability_index::numeric, 2) AS affordability_index, 'best' AS category
FROM ranked WHERE rank_best <= 3
ORDER BY geo, category, affordability_index DESC;


-- ============================================================
-- Q3: Year-over-year change in affordability_index (per geo)
-- ============================================================
WITH yoy AS (
    SELECT
        geo, period, affordability_index,
        LAG(affordability_index, 4) OVER (PARTITION BY geo ORDER BY period) AS index_year_ago
    FROM affordability
)
SELECT
    geo, period,
    ROUND(affordability_index::numeric, 2) AS affordability_index,
    ROUND(index_year_ago::numeric, 2) AS index_year_ago,
    ROUND((affordability_index - index_year_ago)::numeric, 2) AS yoy_change,
    ROUND(((affordability_index - index_year_ago) / NULLIF(index_year_ago, 0) * 100)::numeric, 2) AS yoy_change_pct
FROM yoy
WHERE index_year_ago IS NOT NULL
ORDER BY geo, period;


-- ============================================================
-- Q4: Country comparison by HPI growth since 2015 (IT, DE, ES, FR, EA)
-- Uses series_raw directly, not the affordability table,
-- because DE/ES/FR have HPI but no national mortgage_rate.
-- ============================================================
WITH hpi_2015avg AS (
    SELECT geo, AVG(value) AS hpi_2015avg
    FROM series_raw
    WHERE series_name = 'hpi' AND EXTRACT(YEAR FROM period::date) = 2015
    GROUP BY geo
),
hpi_latest AS (
    SELECT DISTINCT ON (geo) geo, period, value AS hpi_latest
    FROM series_raw
    WHERE series_name = 'hpi'
    ORDER BY geo, period DESC
)
SELECT
    l.geo,
    l.period AS latest_period,
    ROUND(b.hpi_2015avg::numeric, 2) AS hpi_2015avg,
    ROUND(l.hpi_latest::numeric, 2) AS hpi_latest,
    ROUND(((l.hpi_latest - b.hpi_2015avg) / b.hpi_2015avg * 100)::numeric, 2) AS hpi_growth_pct_since_2015
FROM hpi_latest l
JOIN hpi_2015avg b USING (geo)
ORDER BY hpi_growth_pct_since_2015 DESC;


-- ============================================================
-- Q5: Counterfactual scenarios
-- Both scenarios anchor on the same 2015 average (rate_2015avg, hpi_2015avg),
-- so both start from the same point as the real 2015 average payment.
--
-- Scenario A: rate fixed at 2015avg, HPI real per quarter -> isolates price effect
-- Scenario B: HPI fixed at 2015avg, rate real per quarter -> isolates rate effect
--
-- annuity formula: M = P * r/12 * (1+r/12)^n / ((1+r/12)^n - 1), n = 300 months
-- ============================================================
WITH base_2015 AS (
    SELECT
        geo,
        AVG(mortgage_rate) AS rate_2015avg,
        AVG(hpi) AS hpi_2015avg
    FROM affordability
    WHERE EXTRACT(YEAR FROM period::date) = 2015
    GROUP BY geo
),
scenarios AS (
    SELECT
        a.geo,
        a.period,
        a.mortgage_rate AS real_rate,
        a.hpi AS real_hpi,
        b.rate_2015avg,
        b.hpi_2015avg,
        a.monthly_payment AS real_payment,
        -- Scenario A: fixed rate (2015avg), real HPI
        200000.0 * (a.hpi / 100.0)
            * (b.rate_2015avg / 100.0 / 12.0) * POWER(1 + b.rate_2015avg / 100.0 / 12.0, 300)
            / (POWER(1 + b.rate_2015avg / 100.0 / 12.0, 300) - 1)
            AS scenario_a_fixed_rate_payment,
        -- Scenario B: fixed HPI (2015avg), real rate
        200000.0 * (b.hpi_2015avg / 100.0)
            * (a.mortgage_rate / 100.0 / 12.0) * POWER(1 + a.mortgage_rate / 100.0 / 12.0, 300)
            / (POWER(1 + a.mortgage_rate / 100.0 / 12.0, 300) - 1)
            AS scenario_b_fixed_hpi_payment
    FROM affordability a
    JOIN base_2015 b USING (geo)
)
SELECT
    geo, period,
    ROUND(real_payment::numeric, 2) AS real_payment,
    ROUND(scenario_a_fixed_rate_payment::numeric, 2) AS scenario_a_fixed_rate_real_hpi,
    ROUND(scenario_b_fixed_hpi_payment::numeric, 2) AS scenario_b_fixed_hpi_real_rate,
    ROUND((real_payment - scenario_a_fixed_rate_payment)::numeric, 2) AS diff_real_vs_a,
    ROUND((real_payment - scenario_b_fixed_hpi_payment)::numeric, 2) AS diff_real_vs_b
FROM scenarios
ORDER BY geo, period;


SELECT geo, period, value AS hpi
FROM series_raw
WHERE series_name = 'hpi'
ORDER BY geo, period;