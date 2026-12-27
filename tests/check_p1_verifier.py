"""Phase 1 tests: CSV byte-exact SHA-256, BOM/Shift_JIS, RFC 4180, formula guard, 5 datasets."""

from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.csv_verifier import (  # noqa: E402
    DATASET_HEADERS,
    parse_handoff_filename,
    unguard_formula_cell,
    verify_and_parse_csv,
)


def _csv_line(cells: list[str]) -> str:
    out: list[str] = []
    for c in cells:
        if any(ch in c for ch in [",", '"', "\n", "\r"]):
            out.append('"' + c.replace('"', '""') + '"')
        else:
            out.append(c)
    return ",".join(out)


class TestCsvVerifier(unittest.TestCase):
    def test_ft_csv_01_utf8_bom_raw_sha256_and_51_cols(self) -> None:
        header = DATASET_HEADERS["v_shiteki"]
        self.assertEqual(len(header), 51)
        row = ["SPLUS-1001", "splus", "25東0123", "東京駅前ビル", "東京支社"] + [""] * (51 - 5)
        row[17] = "照明器具カバー取付未施工"
        text = "\n".join([_csv_line(list(header)), _csv_line(row)]) + "\n"
        raw = b"\xef\xbb\xbf" + text.encode("utf-8")

        res = verify_and_parse_csv("v_shiteki", raw)
        self.assertTrue(res.ok, res.errors)
        self.assertEqual(res.raw_sha256, hashlib.sha256(raw).hexdigest())
        self.assertNotEqual(res.raw_sha256, hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertEqual(res.encoding_detected, "utf8_bom")
        self.assertTrue(res.bom_present)
        self.assertEqual(res.row_count, 1)
        self.assertEqual(res.distinct_findings, 1)

    def test_ft_csv_02_utf8_no_bom_sjis_and_corrupt_bytes(self) -> None:
        header = DATASET_HEADERS["v_dictionary"]
        row = ["確定", "equipment", "照明器具取付不良", "照明器具", "", "5", "1", "2026-12-01 07:00:00"]
        text = "\n".join([_csv_line(list(header)), _csv_line(row)]) + "\n"

        res_utf8 = verify_and_parse_csv("v_dictionary", text.encode("utf-8"))
        self.assertTrue(res_utf8.ok)
        self.assertEqual(res_utf8.encoding_detected, "utf8")
        self.assertFalse(res_utf8.bom_present)

        sjis_bytes = text.encode("shift_jis")
        res_sjis = verify_and_parse_csv("v_dictionary", sjis_bytes)
        self.assertTrue(res_sjis.ok)
        self.assertEqual(res_sjis.encoding_detected, "sjis")
        self.assertEqual(res_sjis.raw_sha256, hashlib.sha256(sjis_bytes).hexdigest())
        self.assertEqual(res_sjis.rows[0]["text_or_keyword"], "照明器具取付不良")

        bad = verify_and_parse_csv("v_dictionary", b"\xff\xfe\x80\x81\xfe")
        self.assertFalse(bad.ok)
        self.assertTrue(any(e["code"] == "INVALID_ENCODING" for e in bad.errors))

    def test_ft_csv_03_carryover_distinct_findings(self) -> None:
        header = list(DATASET_HEADERS["v_shiteki"])
        idx = {k: i for i, k in enumerate(header)}
        r1 = [""] * len(header)
        r1[idx["shiteki_key"]] = "SPLUS-200101"
        r1[idx["inspection_id"]] = "round-uuid-1"
        r1[idx["round_no"]] = "1"
        r1[idx["is_remaining_work"]] = "true"
        r2 = list(r1)
        r2[idx["inspection_id"]] = "round-uuid-2"
        r2[idx["round_no"]] = "2"
        r2[idx["is_remaining_work"]] = "false"
        raw = b"\xef\xbb\xbf" + ("\n".join([_csv_line(header), _csv_line(r1), _csv_line(r2)]) + "\n").encode("utf-8")

        res = verify_and_parse_csv("v_shiteki", raw)
        self.assertTrue(res.ok)
        self.assertEqual(res.row_count, 2)
        self.assertEqual(res.distinct_findings, 1)

    def test_ft_csv_04_formula_guard_and_rfc4180_multiline(self) -> None:
        header = list(DATASET_HEADERS["v_review_queue"])
        self.assertEqual(len(header), 10)
        row = [
            "q-1",
            "SPLUS-10",
            "25東0123",
            '=SUM(A1)'.replace("=", "'="),
            "'+1",
            "'-cmd",
            "'@cmd",
            "1",
            "waiting",
            "2026-12-26 07:00:00",
        ]
        # also embed multiline + quoted comma in a second row with spaced formula guard
        row2 = [
            "q-2",
            "SPLUS-11",
            "25東0123",
            'A, "B"\nC',
            "all",
            "'  =1+1",
            "cand",
            "2",
            "waiting",
            "2026-12-26 07:00:00",
        ]
        raw = b"\xef\xbb\xbf" + ("\n".join([_csv_line(header), _csv_line(row), _csv_line(row2)]) + "\n").encode("utf-8")
        res = verify_and_parse_csv("v_review_queue", raw)
        self.assertTrue(res.ok, res.errors)
        self.assertEqual(res.row_count, 2)
        self.assertEqual(res.formula_guarded_cells, 5)
        self.assertEqual(res.raw_rows[0]["site_name"], "'=SUM(A1)")
        self.assertEqual(res.rows[0]["site_name"], "=SUM(A1)")
        self.assertEqual(res.rows[1]["site_name"], 'A, "B"\nC')
        val, guarded = unguard_formula_cell("'\t=cmd")
        self.assertTrue(guarded)
        self.assertEqual(val, "\t=cmd")

    def test_ft_csv_05_schema_mismatch_and_literal_leak(self) -> None:
        bad_header = list(DATASET_HEADERS["v_inspection_round"][:-1])
        raw_bad = (",".join(bad_header) + "\n").encode("utf-8")
        res_bad = verify_and_parse_csv("v_inspection_round", raw_bad)
        self.assertFalse(res_bad.ok)
        self.assertTrue(any(e["code"] == "SCHEMA_MISMATCH" for e in res_bad.errors))

        good_header = list(DATASET_HEADERS["v_site_summary"])
        self.assertEqual(len(good_header), 13)
        leak_row = ["25東0123", "Site", "東京支社", "OFF", "", "中間検査", "設備", "照明", "NULL", "1", "NaN", "0.0000", "2026-12-26 07:00:00"]
        raw_leak = ("\n".join([_csv_line(good_header), _csv_line(leak_row)]) + "\n").encode("utf-8")
        res_leak = verify_and_parse_csv("v_site_summary", raw_leak)
        self.assertFalse(res_leak.ok)
        self.assertTrue(any(e["code"] == "LITERAL_LEAK" for e in res_leak.errors))

    def test_filename_parser(self) -> None:
        p = parse_handoff_filename("toko/v_shiteki_20261226_J-2026-1226-01.csv")
        self.assertIsNotNone(p)
        assert p is not None
        self.assertEqual(p.dataset, "v_shiteki")
        self.assertEqual(p.period_compact, "20261226")
        self.assertEqual(p.job_code, "J-2026-1226-01")
        self.assertIsNone(parse_handoff_filename("toko/readme.txt"))
        self.assertIsNone(parse_handoff_filename("toko/unknown_20261226_J-1.csv"))


if __name__ == "__main__":
    unittest.main()
