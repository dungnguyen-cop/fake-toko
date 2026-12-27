"""Phase 2 file generators matching exact AIKOTO parsers for IF-4, IF-4b, IF-4c, and IF-3."""

from __future__ import annotations

import csv
import io
from typing import Iterable

from openpyxl import Workbook

from app.db import TokoDb
from app.seed import generate_partner_rows

UTF8_BOM = b"\xef\xbb\xbf"
FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")

IF4_HEADER = ["工事キー", "工程ID", "工程項目", "予定", "実施日"]
IF4B_HEADER = ["指摘キー", "場所", "残工事内容", "状態", "備考"]
IF4C_SETTINGS_HEADER = [
    "現場ID",
    "現場名",
    "設定版",
    "採取対象",
    "利用開始日",
    "連携元",
    "外部キー",
    "対応状態",
    "変更理由",
]
IF4C_PARTNERS_HEADER = ["取引先コード", "名称", "略称", "カナ", "更新日", "元シート行", "状態"]
IF3_EXTERNAL_HEADER = ["検査日", "検査種別", "階", "室名", "場所", "指摘事項", "是正内容", "協力会社", "状態"]


def _protect(cell: str) -> str:
    if cell and cell[0] in FORMULA_TRIGGERS:
        return "'" + cell
    return cell


def _encode_csv(rows: list[list[str]], encoding: str = "utf8_bom", lineterminator: str = "\n") -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator=lineterminator)
    writer.writerows(rows)
    text = buf.getvalue()
    if encoding == "utf8_bom":
        return UTF8_BOM + text.encode("utf-8")
    if encoding == "utf8":
        return text.encode("utf-8")
    if encoding in {"sjis", "shift_jis"}:
        return text.encode("shift_jis", errors="replace")
    raise ValueError(f"Unsupported encoding: {encoding}")


def generate_if4_process_csv(
    db: TokoDb,
    project_keys: Iterable[str] | None = None,
    snapshot: str = "T1",
    encoding: str = "utf8_bom",
    inject_duplicate_id: bool = False,
) -> tuple[bytes, str]:
    """Generate IF-4 工程管理CSV (`ProcessCsvService`)."""
    if snapshot not in {"T1", "T2"}:
        raise ValueError("snapshot must be 'T1' or 'T2'")
    keys_list = [k.strip() for k in (project_keys or []) if k.strip()]
    with db.read() as conn:
        if keys_list:
            placeholders = ",".join("?" for _ in keys_list)
            rows_db = conn.execute(
                f"""
                SELECT c.project_key, s.process_id, s.item_name,
                       s.planned_t1, s.planned_t2, s.actual_t1, s.actual_t2
                FROM erp_inspection_schedules s
                JOIN erp_constructions c ON c.id = s.construction_id
                WHERE c.project_key IN ({placeholders})
                ORDER BY c.project_key, s.item_no
                """,
                keys_list,
            ).fetchall()
        else:
            rows_db = conn.execute(
                """
                SELECT c.project_key, s.process_id, s.item_name,
                       s.planned_t1, s.planned_t2, s.actual_t1, s.actual_t2
                FROM erp_inspection_schedules s
                JOIN erp_constructions c ON c.id = s.construction_id
                ORDER BY c.project_key, s.item_no
                """
            ).fetchall()

    out_rows: list[list[str]] = [IF4_HEADER]
    for r in rows_db:
        planned = r["planned_t1"] if snapshot == "T1" else r["planned_t2"]
        actual = r["actual_t1"] if snapshot == "T1" else r["actual_t2"]
        out_rows.append([r["project_key"], r["process_id"], r["item_name"], planned, actual])

    if inject_duplicate_id and len(out_rows) > 1:
        out_rows.append(list(out_rows[1]))

    suffix = "_dup" if inject_duplicate_id else ""
    file_name = f"process_schedule_{snapshot}{suffix}.csv"
    return _encode_csv(out_rows, encoding=encoding), file_name


def generate_if4b_remaining_file(
    db: TokoDb,
    koji_no: str | None = None,
    round_no: int = 1,
    fmt: str = "csv",
    encoding: str = "utf8_bom",
) -> tuple[bytes, str]:
    """Generate IF-4b 残工事リスト (.csv / .xlsx / fake .xlsm refusal test)."""
    if fmt not in {"csv", "xlsx", "xlsm"}:
        raise ValueError("fmt must be 'csv', 'xlsx', or 'xlsm'")

    with db.read() as conn:
        if koji_no:
            wh = conn.execute(
                """
                SELECT shiteki_key, place_str, floor, blueprint_title, text_raw
                FROM toko_wh_shiteki
                WHERE koji_no = ? AND (round_no = ? OR round_no IS NULL OR round_no = '')
                ORDER BY shiteki_key
                LIMIT 6
                """,
                (koji_no, str(round_no)),
            ).fetchall()
        else:
            wh = conn.execute(
                """
                SELECT shiteki_key, place_str, floor, blueprint_title, text_raw
                FROM toko_wh_shiteki
                ORDER BY shiteki_key
                LIMIT 6
                """
            ).fetchall()

    data_rows: list[list[str]] = [IF4B_HEADER]
    if wh:
        r0 = wh[0]
        raw_id = str(r0["shiteki_key"]).removeprefix("SPLUS-")
        # Case 1: Match 1:1 by 指摘キー (open)
        data_rows.append([raw_id, r0["place_str"] or r0["floor"] or "1F", r0["text_raw"] or "照明未施工", "未完了", "次回中間検査へ繰越"])
        # Case 2: Match without key by exact 場所 + 残工事内容
        if len(wh) > 1:
            r1 = wh[1]
            data_rows.append(["", r1["place_str"] or r1["blueprint_title"] or "", r1["text_raw"] or "", "残工事", "キーなし完全一致テスト"])
        # Case 3: Ambiguous / unmatched -> hold
        data_rows.append(["", "不明エリア", "確認不能な残工事項目", "未着手", "保留テスト"])
        # Case 4: Done row (skipped) & duplicate row
        data_rows.append([raw_id, r0["place_str"] or "", r0["text_raw"] or "", "重複", "重複テスト"])
        data_rows.append([raw_id, r0["place_str"] or "", r0["text_raw"] or "", "完了", "完了除外テスト"])
    else:
        # Standalone realistic sample rows when warehouse is empty
        data_rows.extend(
            [
                ["200101", "2F 執務室", "照明器具カバー取付未施工", "未完了", "材料納期待ち"],
                ["", "1F 電気室", "分電盤テプラ未貼付", "残工事", "キーなし完全一致テスト"],
                ["", "3F 共用部", "詳細不明の補修作業", "未着手", "保留テスト"],
                ["200102", "B1F ポンプ室", "接地線端子増し締め", "完了", "是正完了につき除外"],
                ["200101", "2F 執務室", "照明器具カバー取付未施工", "未完了", "重複行テスト"],
            ]
        )

    tag = koji_no or "sample"
    if fmt == "csv":
        return _encode_csv(data_rows, encoding=encoding), f"remaining_work_{tag}_r{round_no}.csv"

    wb = Workbook()
    ws = wb.active
    ws.title = "残工事リスト"
    for r in data_rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    ext = "xlsm" if fmt == "xlsm" else "xlsx"
    return buf.getvalue(), f"remaining_work_{tag}_r{round_no}.{ext}"


def generate_if4c_site_settings_csv(
    db: TokoDb,
    site_entries: list[dict[str, object]] | None = None,
    encoding: str = "utf8_bom",
) -> tuple[bytes, str]:
    """Generate IF-4c 設定CSV (9 cols matching site-settings.service.ts)."""
    rows: list[list[str]] = [IF4C_SETTINGS_HEADER]
    if site_entries:
        for e in site_entries:
            rows.append(
                [
                    str(e.get("siteId", "")),
                    str(e.get("siteName", "")),
                    str(e.get("version", 1)),
                    str(e.get("collect", "ON")),
                    str(e.get("startDate", "2026-01-01")),
                    str(e.get("system", "工程管理")),
                    str(e.get("externalKey", "")),
                    str(e.get("state", "確認済み")),
                    str(e.get("reason", "東光ERP一括設定反映")),
                ]
            )
    else:
        with db.read() as conn:
            consts = conn.execute("SELECT project_key, site_name, start_date FROM erp_constructions ORDER BY project_key").fetchall()
        for c in consts:
            slug = str(c["project_key"]).lower().replace("東", "e").replace("関", "k").replace("阪", "o").replace("北", "n")
            rows.append(
                [
                    slug,
                    c["site_name"],
                    "1",
                    "ON",
                    c["start_date"] or "2026-01-01",
                    "工程管理",
                    c["project_key"],
                    "確認済み",
                    "東光ERP初期設定",
                ]
            )
    return _encode_csv(rows, encoding=encoding), "site_settings_batch.csv"


def generate_if4c_partners_csv(db: TokoDb, scale: str = "sample") -> tuple[bytes, str]:
    """Generate IF-4c 協力会社マスタCSV (7 cols, UTF-8 BOM + CRLF matching aitoko_partners)."""
    if scale == "full_25767":
        partners = generate_partner_rows(25_767)
        file_name = "partners_master_25767.csv"
    elif scale == "sample":
        with db.read() as conn:
            db_rows = conn.execute(
                "SELECT code, name, short_name, kana, updated_at, sheet_row, status FROM erp_partners ORDER BY code"
            ).fetchall()
        partners = [dict(r) for r in db_rows] if db_rows else generate_partner_rows(60)
        file_name = "partners_master_sample.csv"
    else:
        raise ValueError("scale must be 'sample' or 'full_25767'")

    out_rows: list[list[str]] = [IF4C_PARTNERS_HEADER]
    for p in partners:
        out_rows.append(
            [
                _protect(str(p.get("code") or "")),
                _protect(str(p.get("name") or "")),
                _protect(str(p.get("short_name") or "")),
                _protect(str(p.get("kana") or "")),
                str(p.get("updated_at") or ""),
                str(p.get("sheet_row") or ""),
                str(p.get("status") or "有効"),
            ]
        )
    return _encode_csv(out_rows, encoding="utf8_bom", lineterminator="\r\n"), file_name


def generate_if3_external_findings_csv(db: TokoDb, koji_no: str = "25東0123") -> tuple[bytes, str]:
    """Generate IF-3 external (non-S+) findings CSV sample."""
    with db.read() as conn:
        c = conn.execute("SELECT site_name FROM erp_constructions WHERE koji_parent_no = ? LIMIT 1", (koji_no,)).fetchone()
    site_name = c["site_name"] if c else koji_no
    rows = [
        IF3_EXTERNAL_HEADER,
        ["2026-10-15", "中間検査", "2F", "執務室A", f"{site_name} 2F 天井", "照明器具の傾きあり", "吊りボルト調整", "関東電気工業株式会社", "未完了"],
        ["2026-10-15", "中間検査", "1F", "電気室", f"{site_name} 1F 盤裏", "接地線表示タグ未貼付", "銘板作成・貼付", "株式会社東京電工サービス", "未完了"],
        ["2026-10-15", "中間検査", "B1F", "廊下", f"{site_name} B1F 壁面", "非常灯点灯試験ラベル汚れ", "清掃・張り替え", "新日防災工業株式会社", "完了"],
    ]
    return _encode_csv(rows, encoding="utf8_bom"), f"if3_external_findings_{koji_no}.csv"
