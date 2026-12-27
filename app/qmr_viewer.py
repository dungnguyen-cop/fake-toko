"""Phase 2 QMR Viewer: audits AIKOTO 品質管理報告書 CSVs (22 / 35 / 6 / 4 cols) against IF-5 warehouse."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any

from app.db import TokoDb

UTF8_BOM = b"\xef\xbb\xbf"

REPORT_22_HEADER = (
    "年度", "検査種別", "支社", "首都圏／地方", "No", "分類", "指摘事項", "是正方法",
    "備考（現場名）", "設備", "事象", "判定", "原因", "工事親番", "現場名", "回次",
    "検査日", "指摘キー", "選定理由", "原文", "保留理由", "検査範囲照合",
)
FULL_35_EXTRA = (
    "登録日", "検査ID", "元検査ID", "残工事由来", "対象範囲外", "分類確認待ち",
    "繰越先検査ID", "繰越再確認待ち", "振り分け根拠", "フラグ根拠",
    "残工事フラグ", "繰越元の残工事フラグ", "次回引継ぎ待ち",
)
BY_CLASS_6_HEADER = ("年度", "検査種別", "分類", "首都圏", "地方", "合計")
ROUNDS_4_HEADER = ("支社", "中間検査", "受電前検査", "竣工検査")


def _decode_csv(raw_bytes: bytes) -> tuple[list[dict[str, str]], list[str]]:
    if raw_bytes.startswith(UTF8_BOM):
        text = raw_bytes[3:].decode("utf-8", errors="strict")
    else:
        try:
            text = raw_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            text = raw_bytes.decode("shift_jis", errors="strict")
    reader = csv.reader(io.StringIO(text, newline=""))
    records = list(reader)
    if not records:
        return [], []
    header = records[0]
    rows = []
    for cells in records[1:]:
        if not cells:
            continue
        rows.append({h: (cells[i] if i < len(cells) else "") for i, h in enumerate(header)})
    return rows, header


def _expected_fiscal_year(date_str: str) -> int | None:
    s = (date_str or "").strip().replace("/", "-")
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s[: len("2026-01-01")] if fmt == "%Y-%m-%d" else s, fmt)
            return dt.year if dt.month >= 4 else dt.year - 1
        except ValueError:
            continue
    return None


def _detect_kind(header: list[str]) -> str:
    ht = tuple(header)
    if ht == REPORT_22_HEADER:
        return "report_22"
    if ht == BY_CLASS_6_HEADER:
        return "by_class_6"
    if ht == ROUNDS_4_HEADER:
        return "rounds_4"
    if len(header) == 35 and "残工事フラグ" in header and "指摘キー" in header:
        return "full_35"
    return "unknown"


def _normalize_shiteki_key(raw: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    if s.startswith("SPLUS-"):
        return s
    return f"SPLUS-{s}" if s.isdigit() else s


def inspect_qmr_csv(
    raw_bytes: bytes,
    file_name: str,
    db: TokoDb,
    by_class_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Parse and audit an AIKOTO 品質管理報告書 CSV and cross-check against toko_wh_shiteki."""
    rows, header = _decode_csv(raw_bytes)
    kind = _detect_kind(header)
    issues: list[dict[str, object]] = []
    if kind == "unknown":
        issues.append({"code": "UNKNOWN_QMR_FORMAT", "fileName": file_name, "columns": len(header)})
        return {"status": "ERROR", "kind": kind, "fileName": file_name, "rowCount": len(rows), "issues": issues, "preview": rows[:20]}

    # 1. Row-level checks for report_22 / full_35
    grouped_from_detail: dict[tuple[str, str, str], list[int]] = {}
    if kind in {"report_22", "full_35"}:
        with db.read() as conn:
            wh_map = {
                r["shiteki_key"]: dict(r)
                for r in conn.execute("SELECT shiteki_key, report_selected, is_noise, is_deleted, is_remaining_work FROM toko_wh_shiteki").fetchall()
            }
        for idx, row in enumerate(rows, start=2):
            fy_raw = row.get("年度", "").strip()
            exp_fy = _expected_fiscal_year(row.get("検査日", ""))
            if exp_fy is not None and fy_raw and fy_raw != str(exp_fy):
                issues.append(
                    {
                        "code": "FISCAL_YEAR_MISMATCH",
                        "line": idx,
                        "expected": str(exp_fy),
                        "actual": fy_raw,
                        "inspectionDate": row.get("検査日", ""),
                    }
                )
            if kind == "report_22" and wh_map:
                sk = _normalize_shiteki_key(row.get("指摘キー", ""))
                if sk and sk in wh_map:
                    w = wh_map[sk]
                    if str(w.get("report_selected", "")).lower() != "true":
                        issues.append({"code": "UNSELECTED_FINDING_IN_QMR", "line": idx, "shitekiKey": sk})
                    if str(w.get("is_noise", "")).lower() == "true" or str(w.get("is_deleted", "")).lower() == "true":
                        issues.append({"code": "EXCLUDED_FINDING_IN_QMR", "line": idx, "shitekiKey": sk})
                elif sk:
                    issues.append({"code": "MISSING_IN_IF5_WAREHOUSE", "line": idx, "shitekiKey": sk})
            grp = (fy_raw, row.get("検査種別", "").strip(), row.get("分類", "").strip())
            bucket = grouped_from_detail.setdefault(grp, [0, 0])
            area = row.get("首都圏／地方", "").strip()
            if area == "首都圏":
                bucket[0] += 1
            elif area == "地方":
                bucket[1] += 1

    # 2. Row-level checks for by_class_6
    if kind == "by_class_6":
        for idx, row in enumerate(rows, start=2):
            cap = int(row.get("首都圏", "0") or "0")
            loc = int(row.get("地方", "0") or "0")
            tot = int(row.get("合計", "0") or "0")
            if cap + loc != tot:
                issues.append(
                    {
                        "code": "AREA_SUM_MISMATCH",
                        "line": idx,
                        "key": f"{row.get('年度')}/{row.get('検査種別')}/{row.get('分類')}",
                        "expected": cap + loc,
                        "actual": tot,
                    }
                )

    # 3. Cross-check optional by_class_6 CSV against report_22 detail rows
    if by_class_bytes is not None and kind in {"report_22", "full_35"}:
        bc_rows, bc_header = _decode_csv(by_class_bytes)
        if _detect_kind(bc_header) != "by_class_6":
            issues.append({"code": "INVALID_BY_CLASS_FORMAT", "columns": len(bc_header)})
        else:
            for idx, r in enumerate(bc_rows, start=2):
                cap = int(r.get("首都圏", "0") or "0")
                loc = int(r.get("地方", "0") or "0")
                tot = int(r.get("合計", "0") or "0")
                if cap + loc != tot:
                    issues.append({"code": "AREA_SUM_MISMATCH", "line": idx, "expected": cap + loc, "actual": tot})
                grp = (r.get("年度", "").strip(), r.get("検査種別", "").strip(), r.get("分類", "").strip())
                det = grouped_from_detail.get(grp, [0, 0])
                if det[0] != cap or det[1] != loc:
                    issues.append(
                        {
                            "code": "DETAIL_SUMMARY_MISMATCH",
                            "key": "/".join(grp),
                            "detailCounts": {"capital": det[0], "local": det[1]},
                            "summaryCounts": {"capital": cap, "local": loc},
                        }
                    )

    return {
        "status": "PASS" if not issues else "MISMATCH",
        "kind": kind,
        "fileName": file_name,
        "rowCount": len(rows),
        "issueCount": len(issues),
        "issues": issues,
        "preview": rows[:20],
    }
