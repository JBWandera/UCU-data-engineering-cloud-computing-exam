"""Central configuration for the NARO data platform simulation.

The cloud deployment would read these values from environment variables or a
secrets manager. In this local simulation a plain Python module is enough.
"""
from pathlib import Path
from datetime import date

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Source files as delivered by the five data producers
SOURCE_DIR = PROJECT_ROOT / "data" / "source_raw"
REFERENCE_DIR = PROJECT_ROOT / "data" / "reference"
PROVIDED_CLEAN_DIR = PROJECT_ROOT / "data" / "provided_processed"

# Everything the pipeline produces goes under outputs/
OUTPUT_DIR = PROJECT_ROOT / "outputs"
EDGE_DIR = OUTPUT_DIR / "edge_devices"          # simulated district devices
LAKE_DIR = OUTPUT_DIR / "lake"                  # simulated object storage
LANDING = LAKE_DIR / "landing"                  # files exactly as received
BRONZE = LAKE_DIR / "bronze"                    # raw + ingestion metadata
SILVER = LAKE_DIR / "silver"                    # validated and conformed
GOLD = LAKE_DIR / "gold"                        # analytics ready extracts
QUARANTINE = LAKE_DIR / "quarantine"            # rejected rows with reasons
STATE_DIR = OUTPUT_DIR / "state"                # watermarks, run ids
WAREHOUSE_DIR = OUTPUT_DIR / "warehouse"
WAREHOUSE_DB = WAREHOUSE_DIR / "naro_dw.sqlite"
PII_DB = WAREHOUSE_DIR / "restricted_pii.sqlite"
QUALITY_DIR = OUTPUT_DIR / "quality"
INDICATOR_DIR = OUTPUT_DIR / "indicators"
FIGURE_DIR = OUTPUT_DIR / "figures"
DASHBOARD_DIR = OUTPUT_DIR / "dashboard"
LOG_DIR = OUTPUT_DIR / "logs"
SQL_DIR = PROJECT_ROOT / "sql"

# The run date is fixed so that results are reproducible
RUN_DATE = date(2026, 12, 18)
RANDOM_SEED = 2026

# Probability that a sync attempt finds a usable connection, per district.
# These are assumptions, chosen to reflect weaker coverage in Gulu and Mbale.
CONNECTIVITY = {
    "D001": 0.80,  # Masaka
    "D002": 0.75,  # Mbarara
    "D003": 0.50,  # Mbale
    "D004": 0.40,  # Gulu
    "D005": 0.95,  # Wakiso
}
SYNC_BATCH_SIZE = 50           # records pushed per successful attempt
ACK_LOSS_PROBABILITY = 0.15    # upload arrives but acknowledgement is lost
MAX_SYNC_ROUNDS = 60

# Plausibility limits used by validation rules
LIMITS = {
    "age_years": (18, 100),
    "farm_area_ha": (0.01, 50.0),
    "area_planted_ha": (0.01, 50.0),
    "temperature_c": (5.0, 45.0),
    "rainfall_mm": (0.0, 400.0),
    "humidity_pct": (0.0, 100.0),
    "wind_kmh": (0.0, 150.0),
    "price_ugx_per_kg": (1.0, 100000.0),
    "elevation_m": (500.0, 4500.0),
    "max_km_from_district_centre": 30.0,
    "yield_tolerance_pct": 1.0,
}
UGANDA_BBOX = {"lat": (-1.5, 4.3), "lon": (29.5, 35.1)}

# Weather API simulation
WEATHER_PAGE_SIZE = 40
WEATHER_FAILURE_RATE = 0.25    # transient HTTP errors injected by the mock API
WEATHER_MAX_RETRIES = 5

# Salt for pseudonymising phone numbers. In production this lives in a vault.
PII_SALT = "replace-with-secret-from-vault"


def ensure_dirs():
    for d in [OUTPUT_DIR, EDGE_DIR, LANDING, BRONZE, SILVER, GOLD, QUARANTINE,
              STATE_DIR, WAREHOUSE_DIR, QUALITY_DIR, INDICATOR_DIR, FIGURE_DIR,
              DASHBOARD_DIR, LOG_DIR]:
        d.mkdir(parents=True, exist_ok=True)
