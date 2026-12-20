"""Offline first data collection and later synchronisation.

Every district has field devices (phones or tablets running the collection
app). A device never sends a record straight to the server. It first saves the
record in a local SQLite outbox, so nothing is lost when there is no signal.
When the device finds a connection it pushes a batch of pending records to the
landing zone and waits for an acknowledgement. Only acknowledged records are
marked as synced.

Two failure cases are simulated:
  1. No connection: the attempt fails and the records stay in the outbox.
  2. Lost acknowledgement: the batch reaches the server but the device never
     hears back, so it sends the same records again later. The server must
     therefore treat uploads as idempotent, using the record_uuid.
"""
import json
import random
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from . import config
from .storage import put_object

NAMESPACE = uuid.UUID("6f1c1a52-3d0b-4c39-9a57-1d2a1e4b9c01")

OUTBOX_DDL = """
CREATE TABLE IF NOT EXISTS outbox (
    record_uuid   TEXT PRIMARY KEY,
    entity        TEXT NOT NULL,
    business_key  TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    captured_at   TEXT NOT NULL,
    attempts      INTEGER NOT NULL DEFAULT 0,
    synced_at     TEXT
);
CREATE TABLE IF NOT EXISTS sync_log (
    attempt_no    INTEGER PRIMARY KEY AUTOINCREMENT,
    round_no      INTEGER,
    connected     INTEGER,
    records_sent  INTEGER,
    ack_received  INTEGER,
    batch_key     TEXT,
    logged_at     TEXT
);
"""


def make_record_uuid(entity: str, business_key: str, payload: dict) -> str:
    """Same record, same uuid. A changed record gets a new uuid (new version)."""
    body = json.dumps(payload, sort_keys=True, default=str)
    return str(uuid.uuid5(NAMESPACE, f"{entity}|{business_key}|{body}"))


class EdgeDevice:
    def __init__(self, district_id: str, root: Path | None = None):
        self.district_id = district_id
        root = root or config.EDGE_DIR
        self.db_path = root / district_id / "outbox.sqlite"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        # Keep the rollback journal in memory so no side files are created
        self.conn.execute("PRAGMA journal_mode=MEMORY")
        self.conn.executescript(OUTBOX_DDL)

    def capture(self, entity: str, business_key: str, payload: dict, captured_at: str) -> str:
        """Save a record locally. Works with no network at all."""
        rid = make_record_uuid(entity, business_key, payload)
        self.conn.execute(
            "INSERT OR IGNORE INTO outbox(record_uuid, entity, business_key, payload_json, captured_at)"
            " VALUES (?,?,?,?,?)",
            (rid, entity, business_key, json.dumps(payload, default=str), captured_at),
        )
        return rid

    def commit(self):
        self.conn.commit()

    def pending(self, limit: int) -> list[tuple]:
        cur = self.conn.execute(
            "SELECT record_uuid, entity, business_key, payload_json, captured_at FROM outbox"
            " WHERE synced_at IS NULL ORDER BY captured_at, record_uuid LIMIT ?",
            (limit,),
        )
        return cur.fetchall()

    def pending_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM outbox WHERE synced_at IS NULL").fetchone()[0]

    def total_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]

    def sync_round(self, round_no: int, rng: random.Random, clock: datetime, landing_dir: Path,
                   p_connect: float, batch_size: int, p_ack_loss: float) -> dict:
        """One attempt to sync. Returns a small dict describing what happened."""
        pending = self.pending(batch_size)
        if not pending:
            return {"round": round_no, "connected": None, "sent": 0, "ack": None}
        connected = rng.random() < p_connect
        batch_key = None
        ack = False
        if connected:
            lines = []
            for rid, entity, bkey, payload, captured_at in pending:
                rec = json.loads(payload)
                rec.update({"_record_uuid": rid, "_entity": entity, "_captured_at": captured_at,
                            "_device_district": self.district_id})
                lines.append(json.dumps(rec, default=str))
            data = ("\n".join(lines) + "\n").encode("utf-8")
            entity = pending[0][1]
            stamp = clock.strftime("%Y%m%dT%H%M")
            batch_key = (f"mobile_app/district={self.district_id}/date={clock:%Y-%m-%d}/"
                         f"batch_{self.district_id}_{stamp}_r{round_no:02d}.jsonl")
            put_object(landing_dir, batch_key, data, records=len(lines),
                       extra={"device_district": self.district_id, "round": round_no})
            ack = rng.random() >= p_ack_loss
            ids = [r[0] for r in pending]
            self.conn.executemany("UPDATE outbox SET attempts = attempts + 1 WHERE record_uuid = ?",
                                  [(i,) for i in ids])
            if ack:
                self.conn.executemany("UPDATE outbox SET synced_at = ? WHERE record_uuid = ?",
                                      [(clock.isoformat(timespec="seconds"), i) for i in ids])
        self.conn.execute(
            "INSERT INTO sync_log(round_no, connected, records_sent, ack_received, batch_key, logged_at)"
            " VALUES (?,?,?,?,?,?)",
            (round_no, int(connected), len(pending) if connected else 0, int(ack) if connected else None,
             batch_key, clock.isoformat(timespec="seconds")),
        )
        self.conn.commit()
        return {"round": round_no, "connected": connected, "sent": len(pending) if connected else 0,
                "ack": ack if connected else None}

    def close(self):
        self.conn.close()


def assign_device_district(df: pd.DataFrame, valid_ids: set) -> pd.Series:
    """Work out which district device captured each row.

    The sample files carry no device id. Rows are in capture order, so a row
    with a broken district code is assumed to come from the same device as
    the row before it. This only routes the record; it does not correct the
    district code, which validation still flags.
    """
    dev = df["district_id"].where(df["district_id"].isin(valid_ids))
    return dev.ffill().bfill()


def load_mobile_captures(valid_districts: set) -> dict[str, pd.DataFrame]:
    farmers = pd.read_csv(config.SOURCE_DIR / "mobile_forms" / "farmer_registrations_mobile.csv",
                          dtype=str, keep_default_na=False)
    market = pd.read_csv(config.SOURCE_DIR / "market_submissions" / "market_prices_field_officers.csv",
                         dtype=str, keep_default_na=False)
    market = market[market["submission_channel"] == "Mobile form"].copy()
    farmers["device_district"] = assign_device_district(farmers, valid_districts)
    market["device_district"] = assign_device_district(market, valid_districts)
    return {"farmer_registration": farmers, "market_price": market}


def run_offline_sync(seed: int = config.RANDOM_SEED, landing_dir: Path | None = None,
                     edge_root: Path | None = None) -> pd.DataFrame:
    """Capture all mobile records offline, then sync them over unreliable links.

    Returns one summary row per district.
    """
    landing_dir = landing_dir or config.LANDING
    edge_root = edge_root or config.EDGE_DIR
    valid = set(pd.read_csv(config.REFERENCE_DIR / "districts.csv")["district_id"])
    captures = load_mobile_captures(valid)
    devices = {d: EdgeDevice(d, edge_root) for d in sorted(valid)}

    # 1. Capture while offline
    for entity, df in captures.items():
        key_col = "farmer_id" if entity == "farmer_registration" else "market_price_id"
        date_col = "registration_date" if entity == "farmer_registration" else "price_date"
        for rec in df.to_dict("records"):
            dev = devices[rec.pop("device_district")]
            captured_at = rec.get(date_col) or "1900-01-01"
            dev.capture(entity, rec[key_col], rec, captured_at)
    for dev in devices.values():
        dev.commit()

    # 2. Sync rounds. Each round is one scheduled attempt (for example hourly).
    rng = random.Random(seed)
    clock = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
    stats = {d: {"district_id": d, "captured": devices[d].total_count(),
                 "pending_at_start": devices[d].pending_count(), "attempts": 0,
                 "failed_no_signal": 0, "lost_acks": 0, "rows_uploaded": 0, "rounds_to_clear": None}
             for d in devices}
    for rnd in range(1, config.MAX_SYNC_ROUNDS + 1):
        for d, dev in devices.items():
            if dev.pending_count() == 0:
                continue
            res = dev.sync_round(rnd, rng, clock, landing_dir, config.CONNECTIVITY[d],
                                 config.SYNC_BATCH_SIZE, config.ACK_LOSS_PROBABILITY)
            s = stats[d]
            s["attempts"] += 1
            if res["connected"] is False:
                s["failed_no_signal"] += 1
            else:
                s["rows_uploaded"] += res["sent"]
                if res["ack"] is False:
                    s["lost_acks"] += 1
            if dev.pending_count() == 0 and s["rounds_to_clear"] is None:
                s["rounds_to_clear"] = rnd
        clock += timedelta(hours=1)
        if all(dev.pending_count() == 0 for dev in devices.values()):
            break

    rows = []
    for d, dev in devices.items():
        s = stats[d]
        s["still_pending"] = dev.pending_count()
        s["duplicate_rows_sent"] = s["rows_uploaded"] - (s["pending_at_start"] - s["still_pending"])
        if s["rounds_to_clear"] is None:
            s["rounds_to_clear"] = 0
        s["p_connect"] = config.CONNECTIVITY[d]
        rows.append(s)
        dev.close()
    return pd.DataFrame(rows)


def device_history(edge_root: Path | None = None) -> pd.DataFrame:
    """Cumulative sync history read from every device's own sync_log.

    Unlike the per-run summary, this keeps counting across runs, so a rerun
    that has nothing to send does not hide what happened earlier.
    """
    edge_root = edge_root or config.EDGE_DIR
    rows = []
    for db in sorted(edge_root.glob("D*/outbox.sqlite")):
        conn = sqlite3.connect(db)
        conn.execute("PRAGMA journal_mode=MEMORY")
        captured, synced = conn.execute(
            "SELECT COUNT(*), SUM(synced_at IS NOT NULL) FROM outbox").fetchone()
        att, fail, lost, sent, last_round = conn.execute(
            "SELECT COUNT(*), SUM(connected=0), SUM(connected=1 AND ack_received=0),"
            " COALESCE(SUM(records_sent),0), MAX(round_no) FROM sync_log").fetchone()
        conn.close()
        d = db.parent.name
        rows.append({"district_id": d, "p_connect": config.CONNECTIVITY.get(d), "captured": captured,
                     "synced": synced or 0, "attempts": att, "failed_no_signal": fail or 0,
                     "lost_acks": lost or 0, "rows_uploaded": sent, "duplicate_rows_sent": sent - (synced or 0),
                     "rounds_to_clear": last_round})
    return pd.DataFrame(rows)
