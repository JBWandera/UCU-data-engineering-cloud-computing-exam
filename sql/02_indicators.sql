-- Analytical indicators. Each block starts with "-- name:" so the pipeline
-- can run them one by one and save each result as a CSV.

-- name: i1_yield_by_district_crop
-- Indicator 1. Area weighted yield (kg/ha) by district and crop.
-- Weighted yield = total kg / total planted ha, which is fairer than a plain
-- average of farm yields because big and small plots count in proportion.
SELECT d.district_name, c.crop_name,
       COUNT(*)                                   AS records,
       ROUND(SUM(p.production_kg) / SUM(p.area_planted_ha), 1) AS weighted_yield_kg_ha,
       ROUND(AVG(p.yield_kg_per_ha), 1)           AS mean_farm_yield_kg_ha,
       ROUND(SUM(p.area_planted_ha), 1)           AS area_ha
FROM fact_production p
JOIN dim_district d ON d.district_key = p.district_key
JOIN dim_crop c     ON c.crop_key = p.crop_key
GROUP BY d.district_name, c.crop_name
ORDER BY c.crop_name, weighted_yield_kg_ha DESC;

-- name: i2_production_by_district_season
-- Indicator 2. Total production (tonnes) by district, crop and season.
SELECT d.district_name, c.crop_name, s.season_code,
       ROUND(SUM(p.production_kg) / 1000.0, 2) AS production_t,
       ROUND(SUM(p.area_planted_ha), 2)        AS area_ha,
       COUNT(DISTINCT p.farm_key)              AS farms
FROM fact_production p
JOIN dim_district d ON d.district_key = p.district_key
JOIN dim_crop c     ON c.crop_key = p.crop_key
JOIN dim_season s   ON s.season_key = p.season_key
GROUP BY d.district_name, c.crop_name, s.season_code
ORDER BY d.district_name, c.crop_name, s.season_code;

-- name: i3_price_monthly_change
-- Indicator 3. Average monthly price (UGX/kg) and month on month change, using
-- a window function over each district and crop series.
WITH monthly AS (
    SELECT district_name, crop_name, year_month, avg_price, n_obs
    FROM v_market_monthly
)
SELECT district_name, crop_name, year_month,
       ROUND(avg_price, 0) AS avg_price_ugx_kg,
       ROUND(100.0 * (avg_price - LAG(avg_price) OVER w) / LAG(avg_price) OVER w, 2) AS mom_change_pct,
       n_obs
FROM monthly
WINDOW w AS (PARTITION BY district_name, crop_name ORDER BY year_month)
ORDER BY crop_name, district_name, year_month;

-- name: i4_price_volatility
-- Indicator 4. Price level, spread between districts and volatility.
-- Coefficient of variation (CV) of weekly prices; high CV means unstable prices.
SELECT c.crop_name, d.district_name,
       ROUND(AVG(m.price_ugx_per_kg), 0) AS mean_price,
       ROUND(MIN(m.price_ugx_per_kg), 0) AS min_price,
       ROUND(MAX(m.price_ugx_per_kg), 0) AS max_price,
       ROUND(100.0 * SQRT(AVG(m.price_ugx_per_kg * m.price_ugx_per_kg) - AVG(m.price_ugx_per_kg) * AVG(m.price_ugx_per_kg))
             / AVG(m.price_ugx_per_kg), 2) AS cv_pct,
       COUNT(*) AS weeks
FROM fact_market_price m
JOIN dim_crop c ON c.crop_key = m.crop_key
JOIN dim_district d ON d.district_key = m.district_key
GROUP BY c.crop_name, d.district_name
ORDER BY c.crop_name, mean_price DESC;

-- name: i5_weather_monthly
-- Indicator 5. Monthly rainfall total and mean temperature by district.
SELECT d.district_name, dt.year, dt.month,
       printf('%04d-%02d', dt.year, dt.month) AS year_month,
       ROUND(SUM(w.rainfall_mm), 1)   AS rainfall_mm,
       ROUND(AVG(w.temperature_c), 1) AS mean_temp_c,
       ROUND(AVG(w.relative_humidity_pct), 1) AS mean_humidity_pct,
       COUNT(*) AS observations,
       SUM(CASE WHEN w.rainfall_mm IS NULL OR w.temperature_c IS NULL THEN 1 ELSE 0 END) AS incomplete_obs
FROM fact_weather w
JOIN dim_district d ON d.district_key = w.district_key
JOIN dim_date dt    ON dt.date_key = w.date_key
GROUP BY d.district_name, dt.year, dt.month
ORDER BY d.district_name, year_month;

-- name: i6_season_rain_vs_yield
-- Indicator 6. Season rainfall next to season yield (2025 seasons only,
-- because weather covers 2025). Exploratory, not causal.
WITH season_rain AS (
    SELECT w.district_key, s.season_key, s.season_code,
           SUM(w.rainfall_mm) AS season_rain_mm, COUNT(w.rainfall_mm) AS rain_obs
    FROM fact_weather w
    JOIN dim_season s ON w.date_key BETWEEN s.start_date_key AND s.end_date_key
    GROUP BY w.district_key, s.season_key, s.season_code
)
SELECT d.district_name, c.crop_name, r.season_code,
       ROUND(r.season_rain_mm, 1) AS season_rain_mm, r.rain_obs,
       ROUND(SUM(p.production_kg) / SUM(p.area_planted_ha), 1) AS weighted_yield_kg_ha,
       COUNT(*) AS records
FROM fact_production p
JOIN season_rain r  ON r.district_key = p.district_key AND r.season_key = p.season_key
JOIN dim_district d ON d.district_key = p.district_key
JOIN dim_crop c     ON c.crop_key = p.crop_key
GROUP BY d.district_name, c.crop_name, r.season_code
ORDER BY c.crop_name, d.district_name, r.season_code;

-- name: i7_farmer_profile
-- Indicator 7. Who the platform serves: farmers, women share, age, farm size.
SELECT d.district_name,
       COUNT(DISTINCT fr.farmer_key) AS farmers,
       ROUND(100.0 * SUM(CASE WHEN fr.sex = 'Female' THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_women,
       ROUND(AVG(fr.age_years), 1) AS mean_age,
       ROUND(100.0 * SUM(CASE WHEN fr.age_years < 35 THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_youth_under35,
       (SELECT COUNT(*) FROM dim_farm f WHERE f.district_key = d.district_key) AS farms,
       (SELECT ROUND(AVG(f.farm_area_ha), 2) FROM dim_farm f WHERE f.district_key = d.district_key) AS mean_farm_ha,
       (SELECT ROUND(100.0 * SUM(CASE WHEN f.farming_system = 'Irrigated' THEN 1 ELSE 0 END) / COUNT(*), 1)
          FROM dim_farm f WHERE f.district_key = d.district_key) AS pct_irrigated
FROM dim_farmer fr
JOIN dim_district d ON d.district_key = fr.district_key
WHERE fr.is_current = 1
GROUP BY d.district_key, d.district_name
ORDER BY d.district_name;

-- name: i8_yield_by_farming_system
-- Indicator 8. Weighted yield by crop and farming system (irrigated, mixed, rain-fed).
SELECT c.crop_name, f.farming_system,
       ROUND(SUM(p.production_kg) / SUM(p.area_planted_ha), 1) AS weighted_yield_kg_ha,
       COUNT(*) AS records
FROM fact_production p
JOIN dim_farm f ON f.farm_key = p.farm_key
JOIN dim_crop c ON c.crop_key = p.crop_key
GROUP BY c.crop_name, f.farming_system
ORDER BY c.crop_name, weighted_yield_kg_ha DESC;

-- name: i9_data_quality_by_entity
-- Indicator 9. Data quality scorecard from the issue log.
SELECT entity, action, COUNT(*) AS issues, COUNT(DISTINCT record_id) AS records
FROM dq_issue
GROUP BY entity, action
ORDER BY entity, action;
