# NARO Agricultural Data Engineering Sample Dataset

## Purpose
Synthetic dataset for the Uganda Christian University MSc Data Science project examination:
Data Engineering and Cloud Computing, Question One (NARO agricultural data platform).

## Important
All records are fictional and generated for teaching and assessment practice. They are NOT actual NARO, district-office, farmer, weather-station, market or satellite records. Coordinates are synthetic points near district centroids and must not be treated as real farm locations.

## Coverage
Districts: Masaka, Mbarara, Mbale, Gulu and Wakiso.
Reference crops: Maize, Beans, Cassava, Coffee, Banana, Rice, Groundnuts and Sweet potatoes.
Approximately 500 farmers and more than 500 farms; weather observations, weekly market prices and farm-season production records are included.

## Folder guide
- `raw/mobile_forms/`: farmer records resembling mobile form submissions.
- `raw/csv_uploads/`: farmer master file and farm records.
- `raw/weather_api/`: weather observations in JSON format, as specified in the examination.
- `raw/market_submissions/`: field-officer market-price submissions.
- `raw/district_production/`: crop production records from district offices.
- `raw/geospatial/`: farm coordinates and land characteristics.
- `reference/`: district and crop lookup tables plus data dictionary.
- `processed/`: clean synthetic versions to support analysis after students implement and document validation/cleaning.

## Intentional data-quality issues in selected raw files
Some raw files contain a small number of deliberate anomalies for ETL demonstrations:
- invalid/unknown district or crop identifiers;
- missing phone number;
- implausible farmer age;
- whitespace/case inconsistencies in a name;
- invalid date and negative market price;
- implausible temperature and negative rainfall;
- zero planted area.
Do not assume every row is valid. Identify, document, handle and quantify these anomalies. The `processed/` files provide a clean comparison dataset, not a substitute for explaining your own ETL decisions.

## Suggested analytical indicators
1. Average crop yield (kg/ha) by district and crop.
2. Average market price (UGX/kg) by district and crop over time.
3. Month-to-month or week-to-week market-price change.
4. Rainfall and temperature trends by district.
5. Total production (kg) by district, crop and season.
6. Relationship between rainfall and crop yield (exploratory; not causal evidence).
7. Farm area and production distribution by district.

## Suggested joins
- `farmers.district_id` -> `districts.district_id`
- `farms.farmer_id` -> `farmers.farmer_id`
- `farms.district_id` -> `districts.district_id`
- `farm_geospatial.farm_id` -> `farms.farm_id`
- `production.farm_id` -> `farms.farm_id`
- `production.crop_id` -> `crops.crop_id`
- `market_prices.district_id` -> `districts.district_id`
- `market_prices.crop_id` -> `crops.crop_id`
- `weather.district_id` -> `districts.district_id`

## Suggested star-schema direction
Dimensions: `dim_district`, `dim_crop`, `dim_farmer`, `dim_farm`, `dim_date`.
Facts: `fact_production`, `fact_market_price`, `fact_weather`.
Geospatial attributes may be retained in `dim_farm` or a separate farm-location table.

## Assumptions
- Market prices are represented in UGX per kilogram.
- Production quantities are kilograms; farm areas are hectares.
- Seasons A/B are illustrative agricultural seasons, not official harmonised national season labels.
- Weather data is sampled three times monthly for 2025.
- Market prices are weekly for 2025.
- Each production record represents one crop grown on one farm in one illustrative season/year.
