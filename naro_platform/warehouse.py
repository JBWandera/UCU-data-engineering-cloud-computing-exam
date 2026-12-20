"""Silver -> gold: load the star schema and run the indicator queries."""
import hashlib
import math
import re
import sqlite3

import pandas as pd

from . import config


def connect(path=None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or config.WAREHOUSE_DB)
    conn.execute("PRAGMA journal_mode=MEMORY")
    conn.execute("PRAGMA foreign_keys=ON")
    # SQRT is not compiled into every SQLite build, so register it
    conn.create_function("SQRT", 1, lambda x: math.sqrt(x) if x is not None and x >= 0 else None)
    return conn


def _phone_token(phone) -> str | None:
    if not isinstance(phone, str) or not phone:
        return None
    return hashlib.sha256((config.PII_SALT + phone).encode()).hexdigest()


def _phone_mask(phone) -> str | None:
    if not isinstance(phone, str) or len(phone) < 4:
        return None
    return f"{phone[:2]}XX XXX {phone[-3:]}"


def _age_band(a):
    if pd.isna(a):
        return "Unknown"
    a = int(a)
    if a < 25:
        return "18-24"
    if a < 35:
        return "25-34"
    if a < 50:
        return "35-49"
    if a < 65:
        return "50-64"
    return "65+"


def build_dim_date(start="2024-01-01", end="2026-12-31") -> pd.DataFrame:
    dates = pd.date_range(start, end, freq="D")
    season = pd.Series("Off", index=dates)
    season[(dates.month >= 3) & (dates.month <= 7)] = "A"
    season[dates.month >= 8] = "B"
    return pd.DataFrame({
        "date_key": dates.strftime("%Y%m%d").astype(int),
        "full_date": dates.strftime("%Y-%m-%d"),
        "year": dates.year, "quarter": dates.quarter, "month": dates.month,
        "month_name": dates.strftime("%b"), "iso_week": dates.isocalendar().week.astype(int).values,
        "day_of_week": dates.dayofweek + 1, "crop_season": season.values,
    })


def build_dim_season(codes) -> pd.DataFrame:
    rows = []
    for i, code in enumerate(sorted(set(codes)), start=1):
        y, letter = int(code[:4]), code[4]
        start, end = (f"{y}0301", f"{y}0731") if letter == "A" else (f"{y}0801", f"{y}1231")
        rows.append({"season_key": i, "season_code": code, "season_year": y, "season_letter": letter,
                     "start_date_key": int(start), "end_date_key": int(end)})
    return pd.DataFrame(rows)


def load(frames: dict, issues: pd.DataFrame, run_id: str) -> dict:
    conn = connect()
    conn.executescript((config.SQL_DIR / "01_schema.sql").read_text())
    d = pd.read_csv(config.REFERENCE_DIR / "districts.csv")
    c = pd.read_csv(config.REFERENCE_DIR / "crops.csv")

    dim_district = d.reset_index(names="district_key").assign(district_key=lambda x: x.district_key + 1)
    dim_crop = c.reset_index(names="crop_key").assign(crop_key=lambda x: x.crop_key + 1)
    dkey = dict(zip(dim_district.district_id, dim_district.district_key))
    ckey = dict(zip(dim_crop.crop_id, dim_crop.crop_key))
    dim_date = build_dim_date()

    farmers = frames["farmers"].copy().reset_index(drop=True)
    pii = farmers[["farmer_id", "phone_number"]].copy()
    dim_farmer = pd.DataFrame({
        "farmer_key": range(1, len(farmers) + 1),
        "farmer_id": farmers["farmer_id"],
        "farmer_name": farmers["farmer_name"],
        "sex": farmers["sex"],
        "age_years": farmers["age_years"],
        "age_band": farmers["age_years"].map(_age_band),
        "phone_token": farmers["phone_number"].map(_phone_token),
        "phone_masked": farmers["phone_number"].map(_phone_mask),
        "district_key": farmers["district_id"].map(dkey),
        "farmer_group": farmers["farmer_group"],
        "registration_date_key": pd.to_numeric(farmers["registration_date"].str.replace("-", ""), errors="coerce").astype("Int64"),
        "source_system": farmers["source_system"],
        "resolved_from_register": farmers["resolved_from_register"],
        "valid_from": config.RUN_DATE.isoformat(), "valid_to": None, "is_current": 1,
    })
    fkey = dict(zip(dim_farmer.farmer_id, dim_farmer.farmer_key))

    farm = frames["farm"].copy().reset_index(drop=True)
    farm = farm[farm["farmer_id"].isin(fkey)]
    dim_farm = pd.DataFrame({
        "farm_key": range(1, len(farm) + 1), "farm_id": farm["farm_id"].values,
        "farmer_key": farm["farmer_id"].map(fkey).values, "district_key": farm["district_id"].map(dkey).values,
        "farm_area_ha": farm["farm_area_ha"].values, "land_tenure": farm["land_tenure"].values,
        "farming_system": farm["farming_system"].values, "latitude": farm["latitude"].values,
        "longitude": farm["longitude"].values, "soil_type": farm["soil_type"].values,
        "elevation_m": farm["elevation_m"].values, "slope_class": farm["slope_class"].values,
        "km_from_district_centre": farm["km_from_district_centre"].values,
    })
    farm_key = dict(zip(dim_farm.farm_id, dim_farm.farm_key))

    prod = frames["production"].copy()
    prod = prod[prod["farm_id"].isin(farm_key)]
    dim_season = build_dim_season(prod["season"])
    skey = dict(zip(dim_season.season_code, dim_season.season_key))
    fact_prod = pd.DataFrame({
        "production_record_id": prod["production_record_id"].values,
        "farm_key": prod["farm_id"].map(farm_key).values,
        "farmer_key": prod["farmer_id"].map(fkey).values,
        "district_key": prod["district_id"].map(dkey).values,
        "crop_key": prod["crop_id"].map(ckey).values,
        "season_key": prod["season"].map(skey).values,
        "harvest_year": prod["harvest_year"].values,
        "area_planted_ha": prod["area_planted_ha"].values,
        "production_kg": prod["production_quantity_kg"].values,
        "yield_kg_per_ha": prod["yield_kg_per_ha"].values,
        "source_system": prod["source_system"].values,
        "dq_flags": prod["dq_flags"].values,
    })

    mk = frames["market"]
    fact_mkt = pd.DataFrame({
        "market_price_id": mk["market_price_id"].values,
        "district_key": mk["district_id"].map(dkey).values,
        "crop_key": mk["crop_id"].map(ckey).values,
        "date_key": mk["price_date"].str.replace("-", "").astype(int).values,
        "price_ugx_per_kg": mk["price_per_unit"].values,
        "wow_change_pct": mk["wow_change_pct"].values,
        "submitted_by": mk["submitted_by"].values,
        "submission_channel": mk["submission_channel"].values,
        "dq_flags": mk["dq_flags"].values,
    })

    wx = frames["weather"]
    fact_wx = pd.DataFrame({
        "observation_id": wx["observation_id"].values,
        "district_key": wx["district_id"].map(dkey).values,
        "date_key": wx["observation_date"].str.replace("-", "").astype(int).values,
        "temperature_c": wx["temperature_c"].values, "rainfall_mm": wx["rainfall_mm"].values,
        "relative_humidity_pct": wx["relative_humidity_pct"].values,
        "wind_speed_kmh": wx["wind_speed_kmh"].values, "source": wx["source"].values,
    })

    tables = [
        ("dim_district", dim_district[["district_key", "district_id", "district_name", "region",
                                       "centroid_latitude", "centroid_longitude"]]),
        ("dim_crop", dim_crop[["crop_key", "crop_id", "crop_name", "crop_category", "production_unit"]]),
        ("dim_date", dim_date), ("dim_season", dim_season), ("dim_farmer", dim_farmer),
        ("dim_farm", dim_farm), ("fact_production", fact_prod), ("fact_market_price", fact_mkt),
        ("fact_weather", fact_wx),
    ]
    counts = {}
    for name, df in tables:
        df = df.astype(object).where(pd.notna(df), None)
        cols = list(df.columns)
        sql = f"INSERT INTO {name} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
        conn.executemany(sql, df.itertuples(index=False, name=None))
        counts[name] = len(df)

    iss = issues.rename(columns={"column": "column_name"}).assign(run_id=run_id)
    iss = iss[["run_id", "rule_id", "entity", "record_id", "column_name", "bad_value", "action", "rule", "note"]]
    conn.executemany("INSERT INTO dq_issue VALUES (?,?,?,?,?,?,?,?,?)",
                     iss.astype(str).itertuples(index=False, name=None))
    conn.commit()

    # Integrity check: SQLite reports any broken foreign key here
    fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
    conn.close()

    # Restricted personal data store, kept apart from the analytics warehouse
    pconn = sqlite3.connect(config.PII_DB)
    pconn.execute("PRAGMA journal_mode=MEMORY")
    pconn.execute("DROP TABLE IF EXISTS farmer_contact")
    pconn.execute("CREATE TABLE farmer_contact (farmer_id TEXT PRIMARY KEY, phone_number TEXT, phone_token TEXT)")
    pconn.executemany("INSERT INTO farmer_contact VALUES (?,?,?)",
                      [(r.farmer_id, r.phone_number if isinstance(r.phone_number, str) else None,
                        _phone_token(r.phone_number)) for r in pii.itertuples()])
    pconn.commit()
    pconn.close()
    return {"rows_loaded": counts, "fk_violations": len(fk_errors)}


def log_stage(run_id, stage, entity, rows_in, rows_out, rows_rejected, started, finished, status="ok"):
    conn = connect()
    conn.execute("INSERT INTO etl_run_log VALUES (?,?,?,?,?,?,?,?,?)",
                 (run_id, stage, entity, rows_in, rows_out, rows_rejected, started, finished, status))
    conn.commit()
    conn.close()


def split_queries(text: str) -> dict:
    blocks = re.split(r"^-- name:\s*", text, flags=re.M)
    out = {}
    for b in blocks[1:]:
        name, _, body = b.partition("\n")
        out[name.strip()] = body.strip()
    return out


def run_indicators() -> dict:
    conn = connect()
    queries = split_queries((config.SQL_DIR / "02_indicators.sql").read_text())
    results = {}
    for name, sql in queries.items():
        df = pd.read_sql_query(sql, conn)
        df.to_csv(config.INDICATOR_DIR / f"{name}.csv", index=False)
        results[name] = df
    conn.close()
    return results
