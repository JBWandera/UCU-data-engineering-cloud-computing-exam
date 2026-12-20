"""Tests for the NARO pipeline. Run from the project folder:

    python -m unittest discover -s tests -v

Uses only the standard library unittest module, so nothing extra is needed.
"""
import json
import random
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from naro_platform import config, edge_sync, ingest, storage  # noqa: E402
import run_pipeline  # noqa: E402


class TestStorage(unittest.TestCase):
    def test_checksum_detects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = storage.put_object(Path(tmp), "a/b.csv", b"x,y\n1,2\n", records=1)
            self.assertEqual(storage.verify_object(p), (True, "ok"))
            p.write_bytes(b"x,y\n1,3\n")          # corrupted in transit
            self.assertEqual(storage.verify_object(p), (False, "checksum mismatch"))


class TestEdgeSync(unittest.TestCase):
    def test_record_survives_offline_and_resend_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            dev = edge_sync.EdgeDevice("D004", root=tmp / "edge")
            rec = {"farmer_id": "F9999", "district_id": "D004", "age_years": "40"}
            u1 = dev.capture("farmer_registration", "F9999", rec, "2025-03-01")
            u2 = dev.capture("farmer_registration", "F9999", rec, "2025-03-01")   # double tap
            dev.commit()
            self.assertEqual(u1, u2)
            self.assertEqual(dev.total_count(), 1)
            clock = datetime(2026, 1, 1, tzinfo=timezone.utc)
            # no signal: nothing leaves the device
            r = dev.sync_round(1, random.Random(0), clock, tmp / "landing", p_connect=0.0,
                               batch_size=10, p_ack_loss=0.0)
            self.assertFalse(r["connected"])
            self.assertEqual(dev.pending_count(), 1)
            # signal but ack lost: uploaded, still pending, so it will be resent
            dev.sync_round(2, random.Random(0), clock, tmp / "landing", 1.0, 10, p_ack_loss=1.0)
            self.assertEqual(dev.pending_count(), 1)
            dev.sync_round(3, random.Random(0), clock.replace(hour=1), tmp / "landing", 1.0, 10, 0.0)
            self.assertEqual(dev.pending_count(), 0)
            files = storage.list_objects(tmp / "landing")
            uuids = [json.loads(l)["_record_uuid"] for f in files for l in f.read_text().splitlines()]
            self.assertEqual(len(uuids), 2)            # sent twice
            self.assertEqual(len(set(uuids)), 1)       # but it is one record
            dev.close()

    def test_changed_record_gets_new_version(self):
        a = edge_sync.make_record_uuid("farmer", "F1", {"phone": "0700000001"})
        b = edge_sync.make_record_uuid("farmer", "F1", {"phone": "0700000002"})
        self.assertNotEqual(a, b)


class TestWeatherAPI(unittest.TestCase):
    def test_retry_then_success(self):
        api = ingest.MockWeatherAPI(failure_rate=0.6, seed=1)
        resp, retries = ingest.call_with_retry(api.get, None, 1, 40, max_retries=10)
        self.assertEqual(len(resp["observations"]), 40)
        self.assertGreaterEqual(api.calls, 1 + retries)

    def test_gives_up_after_max_retries(self):
        api = ingest.MockWeatherAPI(failure_rate=1.0)
        with self.assertRaises(ingest.TransientAPIError):
            ingest.call_with_retry(api.get, None, 1, 40, max_retries=3)

    def test_incremental_filter(self):
        api = ingest.MockWeatherAPI(failure_rate=0.0)
        resp = api.get("2025-12-14", 1, 100)
        self.assertTrue(all(o["observation_date"] > "2025-12-14" for o in resp["observations"]))


class TestEndToEnd(unittest.TestCase):
    """Runs the full pipeline once, then checks the results."""

    @classmethod
    def setUpClass(cls):
        cls.summary = run_pipeline.main(make_dashboard=False)
        cls.issues = pd.read_csv(config.QUALITY_DIR / "dq_issue_log.csv", dtype=str)
        cls.conn = sqlite3.connect(config.WAREHOUSE_DB)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def has(self, rule, record):
        return ((self.issues.rule_id == rule) & (self.issues.record_id == record)).any()

    def test_every_planted_anomaly_is_caught(self):
        expected = [("FR03", "F0005"), ("FR04", "F0013"), ("FR02", "F0021"), ("FR05", "F0032"),
                    ("PR02", "PR00006"), ("PR01", "PR00008"), ("MP02", "MP00011"),
                    ("MP01", "MP00023"), ("MP03", "MP00031"), ("WE01", "W00004"), ("WE02", "W00010")]
        for rule, rec in expected:
            with self.subTest(rule=rule, record=rec):
                self.assertTrue(self.has(rule, rec))

    def test_rows_reconcile(self):
        """rows in = rows loaded + rows quarantined, for every fact source."""
        for ent, table, key in [("production", "fact_production", "production_record_id"),
                                ("market_prices", "fact_market_price", "market_price_id"),
                                ("weather", "fact_weather", "observation_id")]:
            m = self.summary["silver"][ent]
            loaded = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            self.assertEqual(m["rows_in"], loaded + m["quarantined"], ent)

    def test_no_orphan_keys(self):
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_quarantined_rows_not_in_warehouse(self):
        for rid in ["PR00006", "PR00008"]:
            n = self.conn.execute("SELECT COUNT(*) FROM fact_production WHERE production_record_id=?", (rid,)).fetchone()[0]
            self.assertEqual(n, 0)
        n = self.conn.execute("SELECT COUNT(*) FROM fact_market_price WHERE price_ugx_per_kg <= 0").fetchone()[0]
        self.assertEqual(n, 0)

    def test_reconciled_farmers_match_reference(self):
        silver = pd.read_csv(config.SILVER / "farmers.csv", dtype=str, keep_default_na=False).set_index("farmer_id")
        ref = pd.read_csv(config.PROVIDED_CLEAN_DIR / "farmers_clean.csv", dtype=str, keep_default_na=False).set_index("farmer_id")
        cols = list(ref.columns)
        self.assertTrue((silver.loc[ref.index, cols] == ref[cols]).all().all())

    def test_mobile_duplicates_removed(self):
        self.assertEqual(self.conn.execute("SELECT COUNT(DISTINCT farmer_id) FROM dim_farmer").fetchone()[0],
                         self.conn.execute("SELECT COUNT(*) FROM dim_farmer").fetchone()[0])
        bronze = self.summary["bronze"]
        self.assertEqual(bronze["bronze_rows"]["farmer_mobile"], 500)
        self.assertEqual(bronze["bronze_rows"]["market_price"], 2080)

    def test_no_raw_phone_in_warehouse(self):
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(dim_farmer)")]
        self.assertNotIn("phone_number", cols)
        masked = self.conn.execute("SELECT phone_masked FROM dim_farmer LIMIT 1").fetchone()[0]
        self.assertIn("XX", masked)

    def test_weighted_yield_matches_manual_calculation(self):
        ind = pd.read_csv(config.INDICATOR_DIR / "i1_yield_by_district_crop.csv")
        prod = pd.read_csv(config.SILVER / "production.csv")
        d = pd.read_csv(config.REFERENCE_DIR / "districts.csv")
        c = pd.read_csv(config.REFERENCE_DIR / "crops.csv")
        p = prod.merge(d, on="district_id").merge(c, on="crop_id")
        sums = p.groupby(["district_name", "crop_name"])[["production_quantity_kg", "area_planted_ha"]].sum()
        g = (sums.production_quantity_kg / sums.area_planted_ha).round(1).rename("manual")
        m = ind.set_index(["district_name", "crop_name"]).join(g)
        self.assertTrue(((m.weighted_yield_kg_ha - m.manual).abs() < 0.11).all())

    def test_rerun_is_idempotent(self):
        before = self.conn.execute("SELECT COUNT(*) FROM fact_market_price").fetchone()[0]
        s2 = run_pipeline.main(make_dashboard=False)
        self.assertEqual(sum(r["rows_uploaded"] for r in s2["offline_sync"]), 0)
        self.assertEqual(s2["weather_pull"]["observations"], 0)
        conn = sqlite3.connect(config.WAREHOUSE_DB)
        after = conn.execute("SELECT COUNT(*) FROM fact_market_price").fetchone()[0]
        conn.close()
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main(verbosity=2)
