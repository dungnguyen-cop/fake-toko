"""Phase 2 tests: QMR Viewer (22-col / 6-col audit and IF-5 cross-reconciliation)."""

from __future__ import annotations

import csv
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import TokoDb  # noqa: E402
from app.qmr_viewer import BY_CLASS_6_HEADER, REPORT_22_HEADER, inspect_qmr_csv  # noqa: E402


def _csv_bytes(rows: list[list[str]]) -> bytes:
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


class TestQmrViewer(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="fake-toko-qmr-")
        self.db = TokoDb(str(Path(self.td.name) / "toko.sqlite"))
        with self.db.write() as conn:
            conn.execute(
                """
                INSERT INTO toko_wh_shiteki (
                    shiteki_key, inspection_key, report_selected, is_noise, is_deleted,
                    is_remaining_work, raw_json, last_job_code, updated_at_jst
                ) VALUES
                  ('SPLUS-1001', 'r1', 'true', 'false', 'false', 'false', '{}', 'J-1', '2026-12-26T07:00:00+09:00'),
                  ('SPLUS-1002', 'r1', 'false', 'false', 'false', 'true', '{}', 'J-1', '2026-12-26T07:00:00+09:00')
                """
            )

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_ft_qmr_01_valid_detail_and_summary_pass(self) -> None:
        detail = _csv_bytes(
            [
                list(REPORT_22_HEADER),
                [
                    "2026", "中間検査", "東京支社", "首都圏", "1", "未施工", "照明カバー未施工", "取付",
                    "東京ビル", "照明器具", "未施工", "是正必要", "確認不足", "25東0123", "東京ビル",
                    "第1回", "2027-02-15", "SPLUS-1001", "主要", "照明カバー未施工", "", "対象内",
                ],
            ]
        )
        summary = _csv_bytes(
            [
                list(BY_CLASS_6_HEADER),
                ["2026", "中間検査", "未施工", "1", "0", "1"],
            ]
        )
        res = inspect_qmr_csv(detail, "report_22.csv", self.db, by_class_bytes=summary)
        self.assertEqual(res["status"], "PASS", res["issues"])
        self.assertEqual(res["kind"], "report_22")

    def test_ft_qmr_02_detects_fiscal_year_area_sum_and_unselected(self) -> None:
        detail = _csv_bytes(
            [
                list(REPORT_22_HEADER),
                [
                    "2027", "中間検査", "東京支社", "首都圏", "1", "未施工", "x", "y",
                    "東京ビル", "照明器具", "未施工", "是正必要", "確認不足", "25東0123", "東京ビル",
                    "第1回", "2027-02-15", "SPLUS-1002", "誤選定", "x", "", "対象内",
                ],
            ]
        )
        summary = _csv_bytes(
            [
                list(BY_CLASS_6_HEADER),
                ["2027", "中間検査", "未施工", "1", "1", "3"],
            ]
        )
        res = inspect_qmr_csv(detail, "bad.csv", self.db, by_class_bytes=summary)
        self.assertEqual(res["status"], "MISMATCH")
        codes = {i["code"] for i in res["issues"]}
        self.assertIn("FISCAL_YEAR_MISMATCH", codes)
        self.assertIn("UNSELECTED_FINDING_IN_QMR", codes)
        self.assertIn("AREA_SUM_MISMATCH", codes)
        self.assertIn("DETAIL_SUMMARY_MISMATCH", codes)


if __name__ == "__main__":
    unittest.main()
