"""Phase 3 tests: /_ui, /api/*, /_control/*, and MinIO -> EventBridge relay."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.control import minio_to_eventbridge  # noqa: E402
from tests._server import http_json, run_server  # noqa: E402


class TestUiAndControl(unittest.TestCase):
    def test_eventbridge_conversion(self) -> None:
        raw = {
            "Records": [
                {
                    "eventName": "s3:ObjectAccessed:Get",
                    "eventTime": "2026-12-26T07:05:00Z",
                    "userIdentity": {"principalId": "toko-integration-reader"},
                    "responseElements": {"x-amz-request-id": "REQ1"},
                    "s3": {
                        "bucket": {"name": "aitoko-outbound"},
                        "object": {"key": "toko/v_shiteki_20261226_J-1.csv", "sequencer": "SEQ1"},
                    },
                }
            ]
        }
        out = minio_to_eventbridge(raw)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["source"], "aws.s3")
        self.assertEqual(out[0]["detail"]["eventName"], "GetObject")
        self.assertEqual(out[0]["detail"]["userIdentity"]["sessionContext"]["sessionIssuer"]["userName"], "toko-integration-reader")

    def test_ui_api_and_control_endpoints(self) -> None:
        with run_server() as (base, _):
            st, html = http_json(f"{base}/_ui")
            self.assertEqual(st, 200)
            self.assertIn("IF-5 Data Hub", html)
            self.assertIn("品質管理報告書", html)

            st, status = http_json(f"{base}/api/status")
            self.assertEqual(st, 200)
            self.assertEqual(status["counts"]["constructions"], 6)

            st, _ = http_json(f"{base}/_control/faults", method="POST", body={"mode": "missing_rows", "delta": 4})
            self.assertEqual(st, 200)
            st, cur = http_json(f"{base}/_control/faults")
            self.assertEqual(cur["mode"], "missing_rows")
            self.assertEqual(cur["delta"], 4)

            st, _ = http_json(f"{base}/_control/clock", method="POST", body={"now": "2026-12-26T08:00:00+09:00"})
            self.assertEqual(st, 200)
            st, clk = http_json(f"{base}/_control/clock")
            self.assertTrue(clk["now"].startswith("2026-12-26T08:00:00"))

            st, _ = http_json(f"{base}/api/relay/format", method="POST", body={"format": "aws_eventbridge"})
            self.assertEqual(st, 200)
            st, rel = http_json(
                f"{base}/_events/minio-relay",
                method="POST",
                body={
                    "Records": [
                        {
                            "eventName": "s3:ObjectAccessed:Get",
                            "eventTime": "2026-12-26T08:00:05Z",
                            "userIdentity": {"principalId": "toko-integration-reader"},
                            "responseElements": {"x-amz-request-id": "R1"},
                            "s3": {"bucket": {"name": "aitoko-outbound"}, "object": {"key": "toko/x.csv", "sequencer": "S1"}},
                        }
                    ]
                },
            )
            self.assertEqual(st, 200)
            self.assertEqual(rel["relayFormat"], "aws_eventbridge")

            st, evs = http_json(f"{base}/_control/events")
            self.assertEqual(st, 200)
            self.assertGreaterEqual(len(evs["events"]), 1)

            st, _ = http_json(f"{base}/_control/reset", method="POST", body={})
            self.assertEqual(st, 200)


if __name__ == "__main__":
    unittest.main()
