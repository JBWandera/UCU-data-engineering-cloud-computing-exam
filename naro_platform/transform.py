"""Bronze -> silver: validate, clean, reconcile and conform every dataset.

Every decision is written to the issue log so it can be audited later.
"""
import re

import numpy as np
import pandas as pd

from . import config
from .quality import IssueLog

PHONE_RE = re.compile(r"^07\d{8}$")
FARMER_RE = re.compile(r"^F\d{4}$")
SEASON_RE = re.compile(r"^(\d{4})([AB])$")


def _read(name: str) -> pd.DataFrame:
    return pd.read_csv(config.BRONZE / f"{name}.csv", dtype=str, keep_default_na=False)


def reference():
    d = pd.read_csv(config.REFERENCE_DIR / "districts.csv")
    c = pd.read_csv(config.REFERENCE_DIR / "crops.csv")
    return d, c


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi = p2 - p1
    dl = np.radians(np.asarray(lon2, dtype=float) - np.asarray(lon1, dtype=float))
    a = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * r * np.arcsin(np.sqrt(a))


def _quarantine(df: pd.DataFrame, reasons: pd.Series, name: str) -> pd.DataFrame:
    q = df.loc[reasons != ""].copy()
    q.insert(0, "quarantine_reason", reasons[reasons != ""].str.strip("; "))
    q.to_csv(config.QUARANTINE / f"{name}.csv", index=False)
    return q


# ---------------------------------------------------------------- farmers
def _std_farmer(df: pd.DataFrame, log: IssueLog | None, source: str) -> pd.DataFrame:
    df = df.copy()
    raw_name = df["farmer_name"]
    df["farmer_name"] = raw_name.str.strip().str.replace(r"\s+", " ", regex=True).str.title()
    if log is not None:
        changed = raw_name != df["farmer_name"]
        log.add_many("FR05", df.loc[changed, "farmer_id"], raw_name[changed], note=f"in {source}")
    df["sex"] = df["sex"].str.strip().str.title().replace({"M": "Male", "F": "Female"})
    df["phone_number"] = df["phone_number"].str.replace(r"[\s-]", "", regex=True)
    df["phone_number"] = df["phone_number"].str.replace(r"^\+?256", "0", regex=True)
    return df


def _valid_mask(df: pd.DataFrame, field: str, districts: set) -> pd.Series:
    if field == "age_years":
        a = pd.to_numeric(df[field], errors="coerce")
        lo, hi = config.LIMITS["age_years"]
        return a.between(lo, hi)
    if field == "phone_number":
        return df[field].str.match(PHONE_RE)
    if field == "district_id":
        return df[field].isin(districts)
    if field == "sex":
        return df[field].isin(["Male", "Female"])
    if field == "registration_date":
        d = pd.to_datetime(df[field], format="%Y-%m-%d", errors="coerce")
        return d.notna() & (d <= pd.Timestamp(config.RUN_DATE))
    return df[field].str.strip() != ""


FARMER_FIELDS = ["farmer_name", "sex", "age_years", "phone_number", "district_id",
                 "farmer_group", "registration_date", "source_system"]
FIX_RULE = {"district_id": "FR02", "age_years": "FR03", "phone_number": "FR04"}


def clean_farmers(log: IssueLog) -> tuple[pd.DataFrame, dict]:
    d, _ = reference()
    districts = set(d["district_id"])
    mob = _std_farmer(_read("farmer_mobile"), log, "mobile form")
    reg = _std_farmer(_read("farmer_master"), log, "district register")
    n_in = {"mobile": len(mob), "register": len(reg)}

    # Last writer wins inside the mobile channel: newest capture per farmer
    if "_captured_at" in mob.columns:
        mob = mob.sort_values(["farmer_id", "_captured_at"]).drop_duplicates("farmer_id", keep="last")

    mob = mob.set_index("farmer_id")
    reg = reg.set_index("farmer_id")
    ids = mob.index.union(reg.index)
    out = pd.DataFrame(index=ids)
    out.index.name = "farmer_id"
    resolved = pd.Series("", index=ids)

    for f in FARMER_FIELDS:
        m = mob[f].reindex(ids)
        r = reg[f].reindex(ids)
        mv = _valid_mask(mob, f, districts).reindex(ids, fill_value=False)
        rv = _valid_mask(reg, f, districts).reindex(ids, fill_value=False)
        val = pd.Series(pd.NA, index=ids, dtype="object")
        both = mv & rv
        val[both] = m[both]                       # mobile is the newer capture
        val[mv & ~rv] = m[mv & ~rv]
        val[~mv & rv] = r[~mv & rv]
        conflict = both & (m != r)
        for fid in ids[conflict]:
            log.add("FR08", fid, f"{f}: mobile={m[fid]} register={r[fid]}")
        from_reg = ~mv & rv & m.notna()
        rule = FIX_RULE.get(f)
        for fid in ids[from_reg]:
            if rule:
                log.add(rule, fid, m[fid], note=f"mobile value invalid; {r[fid]!r} taken from district register")
            resolved[fid] += f"{f};"
        neither = ~mv & ~rv
        for fid in ids[neither]:
            bad = m[fid] if pd.notna(m[fid]) else r[fid]
            if rule:
                log.add(rule, fid, bad, note="no valid value in any source; set to NULL")
            elif f == "sex":
                log.add("FR06", fid, bad)
            elif f == "registration_date":
                log.add("FR07", fid, bad)
        out[f] = val

    out = out.reset_index()
    out["resolved_from_register"] = resolved.reindex(out["farmer_id"]).str.strip(";").values
    out["age_years"] = pd.to_numeric(out["age_years"], errors="coerce").astype("Int64")

    reasons = pd.Series("", index=out.index)
    bad_id = ~out["farmer_id"].str.match(FARMER_RE)
    log.add_many("FR01", out.loc[bad_id, "farmer_id"])
    reasons[bad_id] += "FR01;"
    no_dist = out["district_id"].isna()
    reasons[no_dist] += "FR02 unresolved;"
    q = _quarantine(out, reasons, "farmers")
    clean = out.loc[reasons == ""].copy()
    clean.to_csv(config.SILVER / "farmers.csv", index=False)
    return clean, {"rows_in": n_in, "rows_out": len(clean), "quarantined": len(q)}


# ---------------------------------------------------------------- farms
def clean_farms(log: IssueLog, farmers: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    df = _read("farm")
    n_in = len(df)
    df["farm_area_ha"] = pd.to_numeric(df["farm_area_ha"], errors="coerce")
    reasons = pd.Series("", index=df.index)

    fk = ~df["farmer_id"].isin(farmers["farmer_id"])
    log.add_many("FM01", df.loc[fk, "farm_id"], df.loc[fk, "farmer_id"])
    reasons[fk] += "FM01;"
    lo, hi = config.LIMITS["farm_area_ha"]
    area = ~df["farm_area_ha"].between(lo, hi)
    log.add_many("FM02", df.loc[area, "farm_id"], df.loc[area, "farm_area_ha"])
    reasons[area] += "FM02;"
    fd = df.merge(farmers[["farmer_id", "district_id"]], on="farmer_id", how="left", suffixes=("", "_f"))
    mism = (fd["district_id"] != fd["district_id_f"]) & fd["district_id_f"].notna()
    log.add_many("FM03", df.loc[mism.values, "farm_id"], df.loc[mism.values, "district_id"])

    q = _quarantine(df, reasons, "farms")
    clean = df.loc[reasons == ""].drop(columns=[c for c in df.columns if c.startswith("_")]).copy()
    return clean, {"rows_in": n_in, "rows_out": len(clean), "quarantined": len(q)}


def clean_geospatial(log: IssueLog, farms: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    d, _ = reference()
    g = _read("geospatial")
    n_in = len(g)
    for c in ["latitude", "longitude", "elevation_m"]:
        g[c] = pd.to_numeric(g[c], errors="coerce")
    reasons = pd.Series("", index=g.index)
    fk = ~g["farm_id"].isin(farms["farm_id"])
    log.add_many("GS03", g.loc[fk, "farm_id"])
    reasons[fk] += "GS03;"
    bb = ~(g["latitude"].between(*config.UGANDA_BBOX["lat"]) & g["longitude"].between(*config.UGANDA_BBOX["lon"]))
    log.add_many("GS01", g.loc[bb, "farm_id"], g.loc[bb, "latitude"].astype(str) + "," + g.loc[bb, "longitude"].astype(str))
    reasons[bb] += "GS01;"
    lo, hi = config.LIMITS["elevation_m"]
    el = g["elevation_m"].notna() & ~g["elevation_m"].between(lo, hi)
    log.add_many("GS04", g.loc[el, "farm_id"], g.loc[el, "elevation_m"])
    g.loc[el, "elevation_m"] = np.nan

    m = g.merge(farms[["farm_id", "district_id"]], on="farm_id", how="left").merge(
        d[["district_id", "centroid_latitude", "centroid_longitude"]], on="district_id", how="left")
    g["km_from_district_centre"] = haversine_km(m["latitude"], m["longitude"],
                                                m["centroid_latitude"], m["centroid_longitude"]).round(2)
    far = g["km_from_district_centre"] > config.LIMITS["max_km_from_district_centre"]
    log.add_many("GS02", g.loc[far, "farm_id"], g.loc[far, "km_from_district_centre"])

    q = _quarantine(g, reasons, "geospatial")
    clean = g.loc[reasons == ""].drop(columns=[c for c in g.columns if c.startswith("_")]).copy()
    return clean, {"rows_in": n_in, "rows_out": len(clean), "quarantined": len(q)}


def build_farm_silver(farms: pd.DataFrame, geo: pd.DataFrame) -> pd.DataFrame:
    farm = farms.merge(geo, on="farm_id", how="left")
    farm.to_csv(config.SILVER / "farms.csv", index=False)
    return farm


# ---------------------------------------------------------------- production
def clean_production(log: IssueLog, farm: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    _, c = reference()
    p = _read("production")
    n_in = len(p)
    for col in ["area_planted_ha", "production_quantity_kg", "yield_kg_per_ha", "harvest_year"]:
        p[col] = pd.to_numeric(p[col], errors="coerce")
    reasons = pd.Series("", index=p.index)

    def reject(rule, mask, values=None):
        log.add_many(rule, p.loc[mask, "production_record_id"], None if values is None else values[mask])
        reasons[mask] += f"{rule};"

    reject("PR05", ~p["farm_id"].isin(farm["farm_id"]), p["farm_id"])
    reject("PR01", ~p["crop_id"].isin(c["crop_id"]), p["crop_id"])
    season_ok = p["season"].str.match(SEASON_RE)
    reject("PR07", ~season_ok, p["season"])
    reject("PR02", ~(p["area_planted_ha"] > 0), p["area_planted_ha"])
    reject("PR03", ~(p["production_quantity_kg"] >= 0), p["production_quantity_kg"])

    ok = reasons == ""
    expected = (p["production_quantity_kg"] / p["area_planted_ha"]).round(1)
    off = ok & ((p["yield_kg_per_ha"] - expected).abs() > expected.abs() * config.LIMITS["yield_tolerance_pct"] / 100)
    log.add_many("PR04", p.loc[off, "production_record_id"], p.loc[off, "yield_kg_per_ha"])
    p.loc[ok, "yield_kg_per_ha"] = expected[ok]

    p["season_year"] = pd.to_numeric(p["season"].str.slice(0, 4), errors="coerce")
    p["season_letter"] = p["season"].str.slice(4, 5)
    fa = p.merge(farm[["farm_id", "farm_area_ha", "district_id"]], on="farm_id", how="left", suffixes=("", "_farm"))
    big = ok & (fa["area_planted_ha"] > fa["farm_area_ha"]).values
    log.add_many("PR06", p.loc[big, "production_record_id"], p.loc[big, "area_planted_ha"])
    dmis = ok & (fa["district_id"] != fa["district_id_farm"]).values & fa["district_id_farm"].notna().values
    log.add_many("PR11", p.loc[dmis, "production_record_id"], p.loc[dmis, "district_id"])
    hy = ok & ((p["harvest_year"] < p["season_year"]) | (p["harvest_year"] > p["season_year"] + 1))
    log.add_many("PR08", p.loc[hy, "production_record_id"],
                 p.loc[hy, "season"] + " harvested " + p.loc[hy, "harvest_year"].astype("Int64").astype(str))

    tot = fa[ok.values].groupby(["farm_id", "season"])["area_planted_ha"].transform("sum")
    over = pd.Series(False, index=p.index)
    over[tot.index] = tot.values > fa.loc[tot.index, "farm_area_ha"].values
    log.add_many("PR09", p.loc[over, "production_record_id"], p.loc[over, "season"])

    # Robust z-score of yield within each crop
    med = p[ok].groupby("crop_id")["yield_kg_per_ha"].transform("median")
    mad = p[ok].groupby("crop_id")["yield_kg_per_ha"].transform(lambda s: (s - s.median()).abs().median())
    rz = 0.6745 * (p.loc[ok, "yield_kg_per_ha"] - med) / mad.replace(0, np.nan)
    outl = pd.Series(False, index=p.index)
    outl[rz.index] = rz.abs() > 3.5
    log.add_many("PR10", p.loc[outl, "production_record_id"], p.loc[outl, "yield_kg_per_ha"])

    p["dq_flags"] = ""
    for rule, mask in [("PR06", big), ("PR08", hy), ("PR09", over), ("PR10", outl)]:
        p.loc[mask, "dq_flags"] += rule + ";"
    p["dq_flags"] = p["dq_flags"].str.strip(";")

    q = _quarantine(p, reasons, "production")
    clean = p.loc[reasons == ""].drop(columns=[x for x in p.columns if x.startswith("_")]).copy()
    clean["harvest_year"] = clean["harvest_year"].astype("Int64")
    clean.to_csv(config.SILVER / "production.csv", index=False)
    return clean, {"rows_in": n_in, "rows_out": len(clean), "quarantined": len(q),
                   "harvest_year_inconsistent": int(hy.sum()), "farm_season_over_area": int(over.sum())}


# ---------------------------------------------------------------- market prices
def clean_market(log: IssueLog) -> tuple[pd.DataFrame, dict]:
    d, c = reference()
    m = _read("market_price")
    n_in = len(m)
    channel_counts = m["submission_channel"].value_counts().to_dict()
    if "_captured_at" in m.columns:
        m["_order"] = m["_captured_at"].replace("", "0")
        m = m.sort_values(["market_price_id", "_order"]).drop_duplicates("market_price_id", keep="last")
        m = m.drop(columns="_order")
    m = m.sort_values("market_price_id").reset_index(drop=True)
    m["price_dt"] = pd.to_datetime(m["price_date"], format="%Y-%m-%d", errors="coerce")
    m["price_per_unit"] = pd.to_numeric(m["price_per_unit"], errors="coerce")
    reasons = pd.Series("", index=m.index)

    def reject(rule, mask, col):
        log.add_many(rule, m.loc[mask, "market_price_id"], m.loc[mask, col])
        reasons[mask] += f"{rule};"

    reject("MP01", m["price_dt"].isna(), "price_date")
    lo, hi = config.LIMITS["price_ugx_per_kg"]
    reject("MP02", ~m["price_per_unit"].between(lo, hi), "price_per_unit")
    reject("MP03", ~m["district_id"].isin(d["district_id"]), "district_id")
    reject("MP04", ~m["crop_id"].isin(c["crop_id"]), "crop_id")
    reject("MP05", ~((m["currency"].str.upper() == "UGX") & (m["unit"].str.lower() == "kg")), "currency")

    ok = reasons == ""
    dup = ok & m.duplicated(["district_id", "crop_id", "price_date"], keep="last")
    log.add_many("MP06", m.loc[dup, "market_price_id"], m.loc[dup, "price_date"])
    reasons[dup] += "MP06 superseded;"

    clean = m.loc[reasons == ""].copy().sort_values(["district_id", "crop_id", "price_dt"])
    clean["wow_change_pct"] = (clean.groupby(["district_id", "crop_id"])["price_per_unit"].pct_change() * 100).round(2)
    jump = clean["wow_change_pct"].abs() > 50
    log.add_many("MP07", clean.loc[jump, "market_price_id"], clean.loc[jump, "wow_change_pct"])
    clean["dq_flags"] = np.where(jump, "MP07", "")

    q = _quarantine(m.drop(columns="price_dt"), reasons, "market_prices")
    clean = clean.drop(columns=["price_dt"] + [x for x in clean.columns if x.startswith("_")])
    clean.to_csv(config.SILVER / "market_prices.csv", index=False)
    return clean, {"rows_in": n_in, "rows_out": len(clean), "quarantined": len(q),
                   "by_channel": channel_counts}


# ---------------------------------------------------------------- weather
WEATHER_RANGES = {
    "temperature_c": ("WE01", config.LIMITS["temperature_c"]),
    "rainfall_mm": ("WE02", config.LIMITS["rainfall_mm"]),
    "relative_humidity_pct": ("WE03", config.LIMITS["humidity_pct"]),
    "wind_speed_kmh": ("WE04", config.LIMITS["wind_kmh"]),
}


def clean_weather(log: IssueLog) -> tuple[pd.DataFrame, dict]:
    d, _ = reference()
    w = _read("weather")
    n_in = len(w)
    reasons = pd.Series("", index=w.index)
    dt = pd.to_datetime(w["observation_date"], format="%Y-%m-%d", errors="coerce")
    log.add_many("WE05", w.loc[dt.isna(), "observation_id"], w.loc[dt.isna(), "observation_date"])
    reasons[dt.isna()] += "WE05;"
    bad_d = ~w["district_id"].isin(d["district_id"])
    log.add_many("WE06", w.loc[bad_d, "observation_id"], w.loc[bad_d, "district_id"])
    reasons[bad_d] += "WE06;"
    nullified = 0
    for col, (rule, (lo, hi)) in WEATHER_RANGES.items():
        w[col] = pd.to_numeric(w[col], errors="coerce")
        bad = w[col].notna() & ~w[col].between(lo, hi)
        log.add_many(rule, w.loc[bad, "observation_id"], w.loc[bad, col], note="value set to NULL, row kept")
        w.loc[bad, col] = np.nan
        nullified += int(bad.sum())
    q = _quarantine(w, reasons, "weather")
    clean = w.loc[reasons == ""].drop(columns=[x for x in w.columns if x.startswith("_")]).copy()
    clean = clean.sort_values(["district_id", "observation_date"])
    clean.to_csv(config.SILVER / "weather.csv", index=False)
    return clean, {"rows_in": n_in, "rows_out": len(clean), "quarantined": len(q), "values_nullified": nullified}


def run_all() -> dict:
    log = IssueLog()
    metrics = {}
    farmers, metrics["farmers"] = clean_farmers(log)
    farms, metrics["farms"] = clean_farms(log, farmers)
    geo, metrics["geospatial"] = clean_geospatial(log, farms)
    farm = build_farm_silver(farms, geo)
    prod, metrics["production"] = clean_production(log, farm)
    mkt, metrics["market_prices"] = clean_market(log)
    wx, metrics["weather"] = clean_weather(log)
    issues = log.frame()
    issues.to_csv(config.QUALITY_DIR / "dq_issue_log.csv", index=False)
    summary = (issues.groupby(["entity", "rule_id", "action", "rule"]).size()
               .reset_index(name="rows_affected").sort_values(["entity", "rule_id"]))
    summary.to_csv(config.QUALITY_DIR / "dq_summary.csv", index=False)
    return {"metrics": metrics, "issues": issues, "summary": summary,
            "frames": {"farmers": farmers, "farm": farm, "production": prod, "market": mkt, "weather": wx}}
