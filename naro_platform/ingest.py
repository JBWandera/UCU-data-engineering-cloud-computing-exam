"""Ingestion: get every source into the landing zone, then into bronze.

Landing holds files exactly as received. Bronze holds the same rows as
tables, with lineage columns added (_source_object, _channel, _ingested_at)
and with exact duplicate uploads removed.

Sources and how they arrive:
  * mobile forms (farmers, market prices)  -> device outbox -> JSONL batches
  * district office CSV uploads             -> batch file upload with manifest
  * weather                                 -> scheduled pull from a JSON API
  * geospatial attributes                   -> batch file (CSV here, GeoJSON or
                                               shapefile in practice)
"""
import json
import logging
import random
import time
from datetime import datetime, timezone

import pandas as pd

from . import config
from .storage import list_objects, put_object, verify_object

log = logging.getLogger("naro.ingest")


# ---------------------------------------------------------------- batch files
BATCH_SOURCES = {
    # entity: (source path relative to SOURCE_DIR, channel)
    "farmer_master": ("csv_uploads/farmer_registrations_master.csv", "district_csv_upload"),
    "farm": ("csv_uploads/farms.csv", "district_csv_upload"),
    "production": ("district_production/district_crop_production.csv", "district_csv_upload"),
    "geospatial": ("geospatial/farm_geospatial_attributes.csv", "gis_batch"),
}


def land_batch_files(run_date=config.RUN_DATE) -> pd.DataFrame:
    """Upload district office and GIS files to landing with a manifest."""
    rows = []
    for entity, (rel, channel) in BATCH_SOURCES.items():
        src = config.SOURCE_DIR / rel
        data = src.read_bytes()
        n = max(data.count(b"\n") - 1, 0)
        key = f"batch_upload/{entity}/date={run_date:%Y-%m-%d}/{src.name}"
        put_object(config.LANDING, key, data, records=n, extra={"channel": channel})
        rows.append({"entity": entity, "object": key, "records": n, "channel": channel})

    # Market prices sent as CSV by officers (the rest come through the app)
    mk = pd.read_csv(config.SOURCE_DIR / "market_submissions" / "market_prices_field_officers.csv",
                     dtype=str, keep_default_na=False)
    mk_csv = mk[mk["submission_channel"] == "CSV upload"]
    data = mk_csv.to_csv(index=False).encode("utf-8")
    key = f"batch_upload/market_price_csv/date={run_date:%Y-%m-%d}/market_prices_csv_channel.csv"
    put_object(config.LANDING, key, data, records=len(mk_csv), extra={"channel": "officer_csv_upload"})
    rows.append({"entity": "market_price_csv", "object": key, "records": len(mk_csv),
                 "channel": "officer_csv_upload"})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- weather API
class TransientAPIError(Exception):
    """Stands in for HTTP 429, 502, 503 or a timeout."""


class MockWeatherAPI:
    """Serves the weather JSON file the way a paginated REST API would.

    GET /observations?since=YYYY-MM-DD&page=N&page_size=M
    It fails at random to imitate a real external service.
    """

    def __init__(self, path=None, failure_rate=config.WEATHER_FAILURE_RATE, seed=config.RANDOM_SEED):
        path = path or (config.SOURCE_DIR / "weather_api" / "weather_observations.json")
        doc = json.loads(path.read_text())
        self.source = doc.get("source")
        self.obs = sorted(doc["observations"], key=lambda o: (o["observation_date"], o["observation_id"]))
        self.rng = random.Random(seed)
        self.failure_rate = failure_rate
        self.calls = 0

    def get(self, since: str | None, page: int, page_size: int) -> dict:
        self.calls += 1
        if self.rng.random() < self.failure_rate:
            raise TransientAPIError("503 Service Unavailable")
        items = [o for o in self.obs if since is None or o["observation_date"] > since]
        start = (page - 1) * page_size
        chunk = items[start:start + page_size]
        return {"source": self.source, "page": page, "page_size": page_size,
                "total": len(items), "observations": chunk,
                "next_page": page + 1 if start + page_size < len(items) else None}


def call_with_retry(fn, *args, max_retries=config.WEATHER_MAX_RETRIES, base_delay=0.5,
                    sleep=lambda s: None, **kwargs):
    """Exponential backoff with jitter. sleep() is injectable so tests run fast."""
    attempt = 0
    while True:
        try:
            return fn(*args, **kwargs), attempt
        except TransientAPIError as exc:
            attempt += 1
            if attempt > max_retries:
                raise
            delay = base_delay * (2 ** (attempt - 1)) * (1 + random.random() * 0.1)
            log.warning("weather API error (%s), retry %d in %.1fs", exc, attempt, delay)
            sleep(delay)


def pull_weather(api: MockWeatherAPI | None = None, run_date=config.RUN_DATE) -> dict:
    """Incremental pull. Only observations newer than the stored watermark."""
    api = api or MockWeatherAPI()
    wm_file = config.STATE_DIR / "weather_watermark.json"
    since = json.loads(wm_file.read_text())["max_observation_date"] if wm_file.exists() else None
    page, pages, retries, fetched, newest = 1, 0, 0, 0, since
    while page:
        resp, r = call_with_retry(api.get, since, page, config.WEATHER_PAGE_SIZE)
        retries += r
        obs = resp["observations"]
        if obs:
            key = f"weather_api/date={run_date:%Y-%m-%d}/since={since or 'start'}_page_{page:03d}.json"
            put_object(config.LANDING, key, json.dumps(resp, indent=1).encode("utf-8"),
                       records=len(obs), extra={"channel": "weather_api"})
            fetched += len(obs)
            newest = max([newest or ""] + [o["observation_date"] for o in obs])
            pages += 1
        page = resp["next_page"]
    if newest:
        wm_file.write_text(json.dumps({"max_observation_date": newest,
                                       "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}))
    return {"since": since, "pages": pages, "observations": fetched, "retries": retries,
            "api_calls": api.calls, "new_watermark": newest}


# ---------------------------------------------------------------- bronze
def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_bronze() -> dict:
    """Read every landing object, verify it, add lineage, write bronze tables."""
    stamp = _stamp()
    report = {"objects_ok": 0, "objects_rejected": [], "duplicates_removed": {}}
    frames: dict[str, list[pd.DataFrame]] = {}

    def add(entity, df):
        frames.setdefault(entity, []).append(df)

    for obj in list_objects(config.LANDING):
        ok, reason = verify_object(obj)
        rel = obj.relative_to(config.LANDING).as_posix()
        if not ok:
            report["objects_rejected"].append({"object": rel, "reason": reason})
            log.error("rejected landing object %s: %s", rel, reason)
            continue
        report["objects_ok"] += 1
        if rel.startswith("mobile_app/"):
            recs = [json.loads(line) for line in obj.read_text(encoding="utf-8").splitlines() if line.strip()]
            df = pd.DataFrame(recs).astype(str)
            df["_source_object"] = rel
            df["_channel"] = "mobile_app"
            df["_ingested_at"] = stamp
            for entity, part in df.groupby("_entity"):
                add(entity, part.drop(columns=["_entity"]))
        elif rel.startswith("weather_api/"):
            doc = json.loads(obj.read_text())
            df = pd.DataFrame(doc["observations"]).astype(str)
            df["_source_object"] = rel
            df["_channel"] = "weather_api"
            df["_ingested_at"] = stamp
            add("weather", df)
        elif rel.startswith("batch_upload/"):
            entity = rel.split("/")[1]
            df = pd.read_csv(obj, dtype=str, keep_default_na=False)
            df["_source_object"] = rel
            df["_channel"] = "batch_upload"
            df["_ingested_at"] = stamp
            if entity == "market_price_csv":
                df["_record_uuid"] = ""
                entity = "market_price"
            add(entity, df)

    out = {}
    for entity, parts in frames.items():
        df = pd.concat(parts, ignore_index=True).fillna("")
        before = len(df)
        if "_record_uuid" in df.columns:
            has_uuid = df["_record_uuid"] != ""
            dedup = df[has_uuid].drop_duplicates(subset="_record_uuid", keep="first")
            df = pd.concat([dedup, df[~has_uuid]], ignore_index=True)
        if entity == "weather":
            df = df.drop_duplicates(subset="observation_id", keep="last")
        removed = before - len(df)
        report["duplicates_removed"][entity] = removed
        name = {"farmer_registration": "farmer_mobile"}.get(entity, entity)
        path = config.BRONZE / f"{name}.csv"
        df.to_csv(path, index=False)
        out[name] = len(df)
    report["bronze_rows"] = out
    return report
