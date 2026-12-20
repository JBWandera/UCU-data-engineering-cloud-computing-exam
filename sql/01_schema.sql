-- NARO agricultural data warehouse: star schema
-- Written for SQLite (local simulation). The same design runs on PostgreSQL;
-- notes marked PG show what changes there.

PRAGMA foreign_keys = ON;

DROP VIEW  IF EXISTS v_production_enriched;
DROP VIEW  IF EXISTS v_market_monthly;
DROP TABLE IF EXISTS fact_production;
DROP TABLE IF EXISTS fact_market_price;
DROP TABLE IF EXISTS fact_weather;
DROP TABLE IF EXISTS dim_farm;
DROP TABLE IF EXISTS dim_farmer;
DROP TABLE IF EXISTS dim_season;
DROP TABLE IF EXISTS dim_date;
DROP TABLE IF EXISTS dim_crop;
DROP TABLE IF EXISTS dim_district;
DROP TABLE IF EXISTS dq_issue;
DROP TABLE IF EXISTS etl_run_log;

-- ----------------------------------------------------------- dimensions
CREATE TABLE dim_district (
    district_key        INTEGER PRIMARY KEY,          -- PG: GENERATED ALWAYS AS IDENTITY
    district_id         TEXT NOT NULL UNIQUE,
    district_name       TEXT NOT NULL,
    region              TEXT NOT NULL,
    centroid_latitude   REAL,
    centroid_longitude  REAL                           -- PG/PostGIS: geom geometry(Point,4326)
);

CREATE TABLE dim_crop (
    crop_key            INTEGER PRIMARY KEY,
    crop_id             TEXT NOT NULL UNIQUE,
    crop_name           TEXT NOT NULL,
    crop_category       TEXT NOT NULL,
    production_unit     TEXT NOT NULL DEFAULT 'kg'
);

CREATE TABLE dim_date (
    date_key            INTEGER PRIMARY KEY,          -- yyyymmdd
    full_date           TEXT NOT NULL UNIQUE,         -- PG: DATE
    year                INTEGER NOT NULL,
    quarter             INTEGER NOT NULL,
    month               INTEGER NOT NULL,
    month_name          TEXT NOT NULL,
    iso_week            INTEGER NOT NULL,
    day_of_week         INTEGER NOT NULL,
    crop_season         TEXT NOT NULL                 -- A (Mar-Jul), B (Aug-Dec), Off (Jan-Feb)
);

CREATE TABLE dim_season (
    season_key          INTEGER PRIMARY KEY,
    season_code         TEXT NOT NULL UNIQUE,         -- e.g. 2025A
    season_year         INTEGER NOT NULL,
    season_letter       TEXT NOT NULL CHECK (season_letter IN ('A','B')),
    start_date_key      INTEGER REFERENCES dim_date(date_key),
    end_date_key        INTEGER REFERENCES dim_date(date_key)
);

-- Farmer dimension holds no direct identifiers. The phone number lives in a
-- separate restricted store; here we keep only a salted hash and a mask.
CREATE TABLE dim_farmer (
    farmer_key          INTEGER PRIMARY KEY,
    farmer_id           TEXT NOT NULL UNIQUE,
    farmer_name         TEXT NOT NULL,
    sex                 TEXT CHECK (sex IN ('Male','Female')),
    age_years           INTEGER CHECK (age_years BETWEEN 18 AND 100),
    age_band            TEXT,
    phone_token         TEXT,                         -- sha256(salt||phone)
    phone_masked        TEXT,                         -- 07XX XXX 123
    district_key        INTEGER NOT NULL REFERENCES dim_district(district_key),
    farmer_group        TEXT,
    registration_date_key INTEGER REFERENCES dim_date(date_key),
    source_system       TEXT,
    resolved_from_register TEXT,
    valid_from          TEXT NOT NULL,                -- SCD type 2 ready
    valid_to            TEXT,
    is_current          INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE dim_farm (
    farm_key            INTEGER PRIMARY KEY,
    farm_id             TEXT NOT NULL UNIQUE,
    farmer_key          INTEGER NOT NULL REFERENCES dim_farmer(farmer_key),
    district_key        INTEGER NOT NULL REFERENCES dim_district(district_key),
    farm_area_ha        REAL NOT NULL CHECK (farm_area_ha > 0),
    land_tenure         TEXT,
    farming_system      TEXT,
    latitude            REAL,                          -- PG/PostGIS: geom geometry(Point,4326)
    longitude           REAL,
    soil_type           TEXT,
    elevation_m         REAL,
    slope_class         TEXT,
    km_from_district_centre REAL
);

-- ----------------------------------------------------------- facts
CREATE TABLE fact_production (
    production_record_id TEXT PRIMARY KEY,
    farm_key            INTEGER NOT NULL REFERENCES dim_farm(farm_key),
    farmer_key          INTEGER NOT NULL REFERENCES dim_farmer(farmer_key),
    district_key        INTEGER NOT NULL REFERENCES dim_district(district_key),
    crop_key            INTEGER NOT NULL REFERENCES dim_crop(crop_key),
    season_key          INTEGER NOT NULL REFERENCES dim_season(season_key),
    harvest_year        INTEGER,
    area_planted_ha     REAL NOT NULL CHECK (area_planted_ha > 0),
    production_kg       REAL NOT NULL CHECK (production_kg >= 0),
    yield_kg_per_ha     REAL NOT NULL,
    source_system       TEXT,
    dq_flags            TEXT
);

CREATE TABLE fact_market_price (
    market_price_id     TEXT PRIMARY KEY,
    district_key        INTEGER NOT NULL REFERENCES dim_district(district_key),
    crop_key            INTEGER NOT NULL REFERENCES dim_crop(crop_key),
    date_key            INTEGER NOT NULL REFERENCES dim_date(date_key),
    price_ugx_per_kg    REAL NOT NULL CHECK (price_ugx_per_kg > 0),
    wow_change_pct      REAL,
    submitted_by        TEXT,
    submission_channel  TEXT,
    dq_flags            TEXT,
    UNIQUE (district_key, crop_key, date_key)
);

CREATE TABLE fact_weather (
    observation_id      TEXT PRIMARY KEY,
    district_key        INTEGER NOT NULL REFERENCES dim_district(district_key),
    date_key            INTEGER NOT NULL REFERENCES dim_date(date_key),
    temperature_c       REAL,
    rainfall_mm         REAL CHECK (rainfall_mm IS NULL OR rainfall_mm >= 0),
    relative_humidity_pct REAL,
    wind_speed_kmh      REAL,
    source              TEXT,
    UNIQUE (district_key, date_key)
);

-- ----------------------------------------------------------- audit
CREATE TABLE etl_run_log (
    run_id              TEXT NOT NULL,
    stage               TEXT NOT NULL,
    entity              TEXT,
    rows_in             INTEGER,
    rows_out            INTEGER,
    rows_rejected       INTEGER,
    started_at          TEXT,
    finished_at         TEXT,
    status              TEXT
);

CREATE TABLE dq_issue (
    run_id              TEXT,
    rule_id             TEXT,
    entity              TEXT,
    record_id           TEXT,
    column_name         TEXT,
    bad_value           TEXT,
    action              TEXT,
    rule                TEXT,
    note                TEXT
);

-- ----------------------------------------------------------- indexes
CREATE INDEX ix_prod_district_crop_season ON fact_production(district_key, crop_key, season_key);
CREATE INDEX ix_price_crop_date ON fact_market_price(crop_key, date_key);
CREATE INDEX ix_weather_district_date ON fact_weather(district_key, date_key);
CREATE INDEX ix_farm_farmer ON dim_farm(farmer_key);

-- ----------------------------------------------------------- convenience views
CREATE VIEW v_production_enriched AS
SELECT p.production_record_id, d.district_name, d.region, c.crop_name, c.crop_category,
       s.season_code, s.season_year, s.season_letter, f.farm_id, f.farm_area_ha,
       f.farming_system, f.land_tenure, f.soil_type, f.slope_class, fr.sex AS farmer_sex,
       fr.age_band, p.area_planted_ha, p.production_kg, p.yield_kg_per_ha, p.dq_flags
FROM fact_production p
JOIN dim_district d ON d.district_key = p.district_key
JOIN dim_crop c     ON c.crop_key = p.crop_key
JOIN dim_season s   ON s.season_key = p.season_key
JOIN dim_farm f     ON f.farm_key = p.farm_key
JOIN dim_farmer fr  ON fr.farmer_key = p.farmer_key;

CREATE VIEW v_market_monthly AS
SELECT d.district_name, c.crop_name, dt.year, dt.month,
       printf('%04d-%02d', dt.year, dt.month) AS year_month,
       AVG(m.price_ugx_per_kg) AS avg_price, MIN(m.price_ugx_per_kg) AS min_price,
       MAX(m.price_ugx_per_kg) AS max_price, COUNT(*) AS n_obs
FROM fact_market_price m
JOIN dim_district d ON d.district_key = m.district_key
JOIN dim_crop c     ON c.crop_key = m.crop_key
JOIN dim_date dt    ON dt.date_key = m.date_key
GROUP BY d.district_name, c.crop_name, dt.year, dt.month;
