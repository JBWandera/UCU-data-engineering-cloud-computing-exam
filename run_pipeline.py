"""Run the whole NARO pipeline end to end.

    python run_pipeline.py

Stages
  1. offline capture and sync from district devices  (edge -> landing)
  2. batch uploads from district offices and GIS      (files -> landing)
  3. weather API pull with retry and watermark        (API -> landing)
  4. bronze build with checksum checks and dedup      (landing -> bronze)
  5. validation, cleaning and reconciliation          (bronze -> silver)
  6. warehouse load (star schema)                     (silver -> gold)
  7. indicators, charts and dashboard                 (gold -> users)

Running it again is safe: device records already synced are not resent, the
weather pull only asks for new observations and the warehouse is rebuilt.
"""
import json
import logging
import sys
import time
import uuid
from datetime import datetime, timezone

from naro_platform import config, edge_sync, ingest, transform, warehouse


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main(make_dashboard: bool = True) -> dict:
    config.ensure_dirs()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    log_path = config.LOG_DIR / f"pipeline_{run_id}.log"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
                        force=True)
    log = logging.getLogger("naro.pipeline")
    stages = []
    summary = {"run_id": run_id, "started_at": now()}
    t0 = time.time()

    def stage(name, entity, rows_in, rows_out, rejected, started):
        stages.append((run_id, name, entity, rows_in, rows_out, rejected, started, now(), "ok"))

    s = now()
    sync = edge_sync.run_offline_sync()
    sync.to_csv(config.QUALITY_DIR / "offline_sync_summary.csv", index=False)
    log.info("offline sync:\n%s", sync.to_string(index=False))
    stage("1_offline_sync", "mobile_app", int(sync.captured.sum()), int(sync.rows_uploaded.sum()), 0, s)
    summary["offline_sync"] = sync.to_dict("records")

    s = now()
    landed = ingest.land_batch_files()
    log.info("batch files landed:\n%s", landed.to_string(index=False))
    stage("2_batch_upload", "district_files", int(landed.records.sum()), int(landed.records.sum()), 0, s)

    s = now()
    wx = ingest.pull_weather()
    log.info("weather pull: %s", wx)
    stage("3_weather_api", "weather", wx["observations"], wx["observations"], 0, s)
    summary["weather_pull"] = wx

    s = now()
    bronze = ingest.build_bronze()
    log.info("bronze: %s", bronze)
    stage("4_bronze", "all", None, sum(bronze["bronze_rows"].values()), sum(bronze["duplicates_removed"].values()), s)
    summary["bronze"] = bronze

    s = now()
    res = transform.run_all()
    for ent, m in res["metrics"].items():
        rin = m["rows_in"] if isinstance(m["rows_in"], int) else sum(m["rows_in"].values())
        stage("5_silver", ent, rin, m["rows_out"], m["quarantined"], s)
    log.info("silver metrics: %s", json.dumps(res["metrics"], default=str))
    log.info("data quality summary:\n%s", res["summary"].to_string(index=False))
    summary["silver"] = res["metrics"]

    s = now()
    wh = warehouse.load(res["frames"], res["issues"], run_id)
    log.info("warehouse: %s", wh)
    for t, n in wh["rows_loaded"].items():
        stage("6_warehouse", t, n, n, 0, s)
    summary["warehouse"] = wh

    s = now()
    ind = warehouse.run_indicators()
    stage("7_indicators", "queries", len(ind), len(ind), 0, s)
    summary["indicators"] = {k: len(v) for k, v in ind.items()}

    if make_dashboard:
        from naro_platform import dashboard
        s = now()
        dash = dashboard.build(ind)
        stage("7_dashboard", "html", None, len(dash["figures"]), 0, s)
        summary["dashboard"] = dash

    conn = warehouse.connect()
    conn.executemany("INSERT INTO etl_run_log VALUES (?,?,?,?,?,?,?,?,?)", stages)
    conn.commit()
    conn.close()

    summary["finished_at"] = now()
    summary["seconds"] = round(time.time() - t0, 2)
    (config.OUTPUT_DIR / "run_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    log.info("run %s finished in %.1fs", run_id, summary["seconds"])
    return summary


if __name__ == "__main__":
    main(make_dashboard="--no-dashboard" not in sys.argv)
