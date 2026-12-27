"""Phase 2 tests: Toko ERP seed, IF-4 / IF-4b (.csv/.xlsx) / IF-4c / IF-3 generators."""

from __future__ import annotations

import csv
import io
import sys
import tempfile
import time
import unittest
from pathlib import Path

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import TokoDb  # noqa: E402
from app.erp_generators import (  # noqa: E402
    IF4_HEADER,
    IF4B_HEADER,
    IF4C_PARTNERS_HEADER,
    IF4C_SETTINGS_HEADER,
    generate_if3_external_findings_csv,
    generate_if4_process_csv,
    generate_if4b_remaining_file,
    generate_if4c_partners_csv,
    generate_if4c_site_settings_csv,
)
from app.seed import seed_erp  # noqa: E402


class TestErpAndGenerators(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="fake-toko-p2-")
        self.db = TokoDb(str(Path(self.td.name) / "toko.sqlite"))
        seed_erp(self.db, profile="toko_erp")

    def tearDown(self) -> None:
        self.td.cleanup()

    def test_ft_erp_01_seed_constructions_and_37_items(self) -> None:
        with self.db.read() as conn:
            big = conn.execute("SELECT * FROM erp_constructions WHERE project_key = '25東0123-00'").fetchone()
            self.assertIsNotNone(big)
            self.assertEqual(big["transfer_from_parent_no"], "24東9876")
            self.assertEqual(big["area_group"], "首都圏")
            cnt_big = conn.execute(
                "SELECT COUNT(*) FROM erp_inspection_schedules WHERE construction_id = ?", (big["id"],)
            ).fetchone()[0]
            self.assertEqual(cnt_big, 37)

            small = conn.execute("SELECT * FROM erp_constructions WHERE project_key = '25関0456-00'").fetchone()
            cnt_small = conn.execute(
                "SELECT COUNT(*) FROM erp_inspection_schedules WHERE construction_id = ?", (small["id"],)
            ).fetchone()[0]
            self.assertEqual(cnt_small, 6)

            areas = {r[0] for r in conn.execute("SELECT DISTINCT area_group FROM erp_constructions").fetchall()}
            self.assertEqual(areas, {"首都圏", "地方"})

    def test_ft_erp_02_if4_t1_t2_sjis_and_duplicate_id(self) -> None:
        b1, name1 = generate_if4_process_csv(self.db, ["25東0123-00"], snapshot="T1")
        self.assertTrue(b1.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(name1, "process_schedule_T1.csv")
        rows1 = list(csv.reader(io.StringIO(b1[3:].decode("utf-8"))))
        self.assertEqual(rows1[0], IF4_HEADER)
        self.assertEqual(len(rows1) - 1, 37)
        self.assertTrue(any("中旬" in r[3] and r[4] == "" for r in rows1[1:]))

        b2, _ = generate_if4_process_csv(self.db, ["25東0123-00"], snapshot="T2", encoding="sjis")
        rows2 = list(csv.reader(io.StringIO(b2.decode("shift_jis"))))
        self.assertEqual(rows1[5][1], rows2[5][1])  # stable process_id
        self.assertEqual(rows2[5][3], "2026-11-18")  # planned date confirmed in T2

        bdup, _ = generate_if4_process_csv(self.db, ["25東0123-00"], snapshot="T1", inject_duplicate_id=True)
        rows_dup = list(csv.reader(io.StringIO(bdup[3:].decode("utf-8"))))
        self.assertEqual(len(rows_dup), len(rows1) + 1)

    def test_ft_rem_01_if4b_csv_and_xlsx(self) -> None:
        raw_csv, _ = generate_if4b_remaining_file(self.db, fmt="csv")
        rows_csv = list(csv.reader(io.StringIO(raw_csv[3:].decode("utf-8"))))
        self.assertEqual(rows_csv[0], IF4B_HEADER)
        self.assertGreaterEqual(len(rows_csv), 6)

        raw_xlsx, fname = generate_if4b_remaining_file(self.db, fmt="xlsx")
        self.assertTrue(fname.endswith(".xlsx"))
        wb = load_workbook(io.BytesIO(raw_xlsx))
        ws = wb.active
        self.assertEqual([c.value for c in ws[1]], IF4B_HEADER)
        self.assertEqual(ws.max_row, len(rows_csv))

        _, bad_name = generate_if4b_remaining_file(self.db, fmt="xlsm")
        self.assertTrue(bad_name.endswith(".xlsm"))

    def test_ft_mst_01_if4c_settings_and_partners_25767(self) -> None:
        raw_set, _ = generate_if4c_site_settings_csv(self.db)
        set_rows = list(csv.reader(io.StringIO(raw_set[3:].decode("utf-8"))))
        self.assertEqual(set_rows[0], IF4C_SETTINGS_HEADER)
        self.assertEqual(len(set_rows) - 1, 6)

        t0 = time.monotonic()
        raw_big, name_big = generate_if4c_partners_csv(self.db, scale="full_25767")
        elapsed = time.monotonic() - t0
        self.assertEqual(name_big, "partners_master_25767.csv")
        self.assertTrue(raw_big.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", raw_big)
        self.assertLess(elapsed, 2.0)
        lines = raw_big[3:].decode("utf-8").splitlines()
        self.assertEqual(lines[0].split(","), IF4C_PARTNERS_HEADER)
        self.assertEqual(len(lines) - 1, 25_767)

        raw_if3, _ = generate_if3_external_findings_csv(self.db, "25東0123")
        self.assertTrue(raw_if3.startswith(b"\xef\xbb\xbf"))


if __name__ == "__main__":
    unittest.main()
