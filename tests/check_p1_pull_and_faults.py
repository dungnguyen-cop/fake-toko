"""Phase 1 tests: S3 pull worker, Cách B receipts, republish detection, and 7 fault modes."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.clock import VirtualClock  # noqa: E402
from app.config import TokoConfig  # noqa: E402
from app.csv_verifier import DATASET_HEADERS  # noqa: E402
from app.db import TokoDb  # noqa: E402
from app.faults import FaultInjector  # noqa: E402
from app.pull_worker import PullWorker  # noqa: E402
from app.s3_client import InMemoryS3Gateway  # noqa: E402


def _make_dataset_csv(dataset: str, rows: int) -> bytes:
    header = list(DATASET_HEADERS[dataset])
    lines = [",".join(header)]
    for i in range(rows):
        r = [""] * len(header)
        if dataset == "v_shiteki":
            r[0] = f"SPLUS-{1000 + i}"
            r[1] = "splus"
            r[2] = "25東0123"
            r[3] = "東京駅前ビル"
            r[4] = "東京支社"
            r[9] = "round-1"
            r[11] = "1"
            r[17] = f"指摘内容 {i}"
            r[32] = "false"
            r[37] = "true"
            r[39] = "false"
            r[40] = "false"
            r[46] = "1"
            r[47] = "false"
        elif dataset == "v_site_summary":
            r = ["25東0123", "東京駅前ビル", "東京支社", "OFF", "", "中間検査", "設備", f"V{i}", "2", "2", "0.5000", "0.0000", "2026-12-26 07:00:00"]
        elif dataset == "v_inspection_round":
            r = ["25東0123", "東京駅前ビル", "中間検査", str(i + 1), "2026-10-15", "10", "1", "0", "0", "0", "未施工"]
        elif dataset == "v_review_queue":
            r = [f"q-{i}", f"SPLUS-{1000 + i}", "25東0123", "東京駅前ビル", "cause", "cause_needs_check", "cand", "1", "waiting", "2026-12-26 07:00:00"]
        elif dataset == "v_dictionary":
            r = ["確定", "equipment", f"文面{i}", "照明器具", "", "3", "1", "2026-12-26 07:00:00"]
        lines.append(",".join(r))
    return b"\xef\xbb\xbf" + ("\n".join(lines) + "\n").encode("utf-8")


class TestPullWorkerAndFaults(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="fake-toko-p1-")
        self.db = TokoDb(str(Path(self.td.name) / "toko.sqlite"))
        self.clock = VirtualClock("2026-12-26T07:05:00+09:00")
        self.cfg = TokoConfig.from_env()
        self.s3 = InMemoryS3Gateway(
            bucket=self.cfg.s3_bucket,
            internal_bucket=self.cfg.s3_internal_bucket,
            inbound_prefix=self.cfg.s3_inbound_prefix,
            report_prefix=self.cfg.s3_report_prefix,
        )
        self.faults = FaultInjector()
        self.worker = PullWorker(self.cfg, self.db, self.s3, self.faults, self.clock)

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_ft_flt_01_normal_five_datasets_and_receipts(self) -> None:
        hashes: dict[str, str] = {}
        for idx, ds in enumerate(DATASET_HEADERS.keys(), start=1):
            payload = _make_dataset_csv(ds, 10 if ds == "v_shiteki" else 2)
            key = f"toko/{ds}_20261226_J-2026-1226-0{idx}.csv"
            self.s3.put_object_as_writer(key, payload)
            hashes[ds] = hashlib.sha256(payload).hexdigest()

        summary = self.worker.pull_once()
        self.assertEqual(len(summary["processed"]), 5)
        pickups = [k for k in self.s3.list_report_keys() if k.startswith("toko-reports/pickups/")]
        reports = [k for k in self.s3.list_report_keys() if k.startswith("toko-reports/import_reports/")]
        self.assertEqual(len(pickups), 5)
        self.assertEqual(len(reports), 5)

        for k in reports:
            body = json.loads(self.s3.get_raw(self.cfg.s3_bucket, k).decode("utf-8"))
            self.assertEqual(body["kind"], "import_report")
            self.assertEqual(body["reportedSha256"], hashes[body["dataset"]])
            expected_rows = 10 if body["dataset"] == "v_shiteki" else 2
            self.assertEqual(body["reportedRows"], expected_rows)

        # Second pull with no changes does nothing
        summary2 = self.worker.pull_once()
        self.assertEqual(len(summary2["processed"]), 0)

    def test_ft_flt_02_pause_pickup(self) -> None:
        self.s3.put_object_as_writer("toko/v_shiteki_20261226_J-PAUSE-01.csv", _make_dataset_csv("v_shiteki", 5))
        self.faults.set_rule(mode="pause_pickup")
        summary = self.worker.pull_once()
        self.assertEqual(summary["processed"], [])
        self.assertEqual(self.s3.reader_get_count, 0)
        self.assertEqual(self.s3.list_report_keys(), [])

    def test_ft_flt_03_pickup_only_no_report(self) -> None:
        self.s3.put_object_as_writer("toko/v_shiteki_20261226_J-NOREP-01.csv", _make_dataset_csv("v_shiteki", 5))
        self.faults.set_rule(mode="pickup_only_no_report")
        self.worker.pull_once()
        self.assertEqual(len([k for k in self.s3.list_report_keys() if "pickups/" in k]), 1)
        self.assertEqual(len([k for k in self.s3.list_report_keys() if "import_reports/" in k]), 0)

    def test_ft_flt_04_missing_and_duplicate_rows(self) -> None:
        self.s3.put_object_as_writer("toko/v_shiteki_20261226_J-MISS-01.csv", _make_dataset_csv("v_shiteki", 10))
        self.faults.set_rule(mode="missing_rows", delta=4, times=1)
        self.worker.pull_once()
        rep_miss = json.loads(
            self.s3.get_raw(self.cfg.s3_bucket, sorted(self.s3.list_report_keys("toko-reports/import_reports/"))[0]).decode()
        )
        self.assertEqual(rep_miss["reportedRows"], 6)
        self.assertEqual(rep_miss["verification"]["faultInjected"], "missing_rows")

        self.s3.put_object_as_writer("toko/v_shiteki_20261226_J-DUP-01.csv", _make_dataset_csv("v_shiteki", 10))
        self.faults.set_rule(mode="duplicate_rows", delta=6, times=1)
        self.worker.pull_once()
        rep_dup_key = [k for k in self.s3.list_report_keys("toko-reports/import_reports/") if "J-DUP-01" in k][0]
        rep_dup = json.loads(self.s3.get_raw(self.cfg.s3_bucket, rep_dup_key).decode())
        self.assertEqual(rep_dup["reportedRows"], 16)
        self.assertEqual(rep_dup["verification"]["faultInjected"], "duplicate_rows")

    def test_ft_flt_05_corrupt_sha256(self) -> None:
        payload = _make_dataset_csv("v_shiteki", 8)
        orig_sha = hashlib.sha256(payload).hexdigest()
        self.s3.put_object_as_writer("toko/v_shiteki_20261226_J-HASH-01.csv", payload)
        self.faults.set_rule(mode="corrupt_sha256", times=1)
        self.worker.pull_once()
        rep_key = self.s3.list_report_keys("toko-reports/import_reports/")[0]
        rep = json.loads(self.s3.get_raw(self.cfg.s3_bucket, rep_key).decode())
        self.assertEqual(rep["reportedRows"], 8)
        self.assertNotEqual(rep["reportedSha256"], orig_sha)
        self.assertEqual(len(rep["reportedSha256"]), 64)

    def test_ft_flt_06_republish_detection_same_etag_new_mtime(self) -> None:
        payload = _make_dataset_csv("v_shiteki", 4)
        t1 = datetime(2026, 12, 26, 7, 0, 0, tzinfo=timezone.utc)
        t2 = t1 + timedelta(seconds=60)
        key = "toko/v_shiteki_20261226_J-REPUB-01.csv"
        self.s3.put_object_as_writer(key, payload, last_modified=t1)
        s1 = self.worker.pull_once()
        self.assertEqual(len(s1["processed"]), 1)

        # Republish identical bytes (same ETag) with newer LastModified
        self.s3.put_object_as_writer(key, payload, last_modified=t2)
        self.clock.advance(60)
        s2 = self.worker.pull_once()
        self.assertEqual(len(s2["processed"]), 1)
        self.assertTrue(s2["processed"][0]["republishDetected"])
        pickups = self.s3.list_report_keys("toko-reports/pickups/")
        self.assertEqual(len(pickups), 2)

    def test_ft_s3_01_probe_illegal_mutations_denied(self) -> None:
        self.s3.put_object_as_writer("toko/v_shiteki_20261226_J-SEC-01.csv", _make_dataset_csv("v_shiteki", 1))
        self.s3.put_object_as_internal("ab/cd/secret-artifact", b"frozen")
        probe = self.s3.probe_illegal_mutations()
        self.assertEqual(probe["putOutbound"]["code"], "AccessDenied")
        self.assertEqual(probe["deleteOutbound"]["code"], "AccessDenied")
        self.assertEqual(probe["readInternal"]["code"], "AccessDenied")
        self.assertTrue(probe["allDenied"])


if __name__ == "__main__":
    unittest.main()
