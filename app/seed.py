"""Toko ERP seed data grounded in docs/mtg/toko-shiteki (09-0915 hearing & 10-0918 watari)."""

from __future__ import annotations

import random

from app.db import TokoDb

# Representative 37 items from Toko's 検査関係 process schedule (≥1億円 projects).
INSPECTION_ITEMS_37: list[tuple[str, str, str, str]] = [
    ("社内中間検査（1回目）", "2026-10-15", "2026-10-15", "2026-10-15"),
    ("幹線設備中間検査", "2026-10-20", "2026-10-20", "2026-10-20"),
    ("分電盤設置中間確認", "2026-10-25", "2026-10-25", ""),
    ("照明器具取付中間確認", "2026-11 上旬", "2026-11-05", ""),
    ("中間検査（2回目）", "2026-11 中旬", "2026-11-18", ""),
    ("弱電配管配線中間確認", "2026-11 下旬", "2026-11-24", ""),
    ("接地抵抗測定（中間）", "2026-11 下旬", "2026-11-26", ""),
    ("非常用照明バッテリー確認", "2026-12 上旬", "2026-12-03", ""),
    ("キュービクル搬入据付確認", "2026-12 上旬", "2026-12-05", ""),
    ("受変電設備絶縁耐力試験", "2026-12 中旬", "2026-12-12", ""),
    ("保護継電器試験", "2026-12 中旬", "2026-12-14", ""),
    ("受電前検査", "2026-12-18", "2026-12-18", ""),
    ("受電立会検査", "2026-12-20", "2026-12-20", ""),
    ("発電機負荷試験", "2027-01 上旬", "2027-01-08", ""),
    ("UPS切替試験", "2027-01 上旬", "2027-01-10", ""),
    ("中央監視盤連動試験", "2027-01 中旬", "2027-01-14", ""),
    ("自動火災報知設備試験", "2027-01 中旬", "2027-01-16", ""),
    ("放送設備音響確認", "2027-01 中旬", "2027-01-18", ""),
    ("誘導灯視認性確認", "2027-01 下旬", "2027-01-22", ""),
    ("避雷設備接地確認", "2027-01 下旬", "2027-01-23", ""),
    ("照度測定試験", "2027-01 下旬", "2027-01-25", ""),
    ("コンセント極性確認", "2027-01 下旬", "2027-01-27", ""),
    ("電話LAN導通試験", "2027-02 上旬", "2027-02-02", ""),
    ("テレビ共聴レベル測定", "2027-02 上旬", "2027-02-04", ""),
    ("入退室管理システム試験", "2027-02 上旬", "2027-02-06", ""),
    ("監視カメラ画角確認", "2027-02 中旬", "2027-02-10", ""),
    ("駐車場管制設備確認", "2027-02 中旬", "2027-02-12", ""),
    ("空調動力盤試運転確認", "2027-02 中旬", "2027-02-14", ""),
    ("衛生ポンプ制御確認", "2027-02 下旬", "2027-02-18", ""),
    ("EV電源設備確認", "2027-02 下旬", "2027-02-20", ""),
    ("太陽光発電連系試験", "2027-02 下旬", "2027-02-22", ""),
    ("消防検査事前確認", "2027-02 下旬", "2027-02-25", ""),
    ("消防検査", "2027-03 上旬", "2027-03-03", ""),
    ("建築主事完了検査", "2027-03 上旬", "2027-03-06", ""),
    ("社内竣工検査", "2027-03 中旬", "2027-03-12", ""),
    ("施主竣工検査", "2027-03 中旬", "2027-03-18", ""),
    ("竣工検査", "2027-03 下旬", "2027-03-25", ""),
]

COMPACT_ITEMS_6: list[tuple[str, str, str, str]] = [
    ("中間検査（1回目）", "2026-10-12", "2026-10-12", "2026-10-12"),
    ("分電盤設置確認", "2026-11 上旬", "2026-11-08", ""),
    ("受電前検査", "2026-12 中旬", "2026-12-15", ""),
    ("消防検査", "2027-01 中旬", "2027-01-19", ""),
    ("社内竣工検査", "2027-02 上旬", "2027-02-05", ""),
    ("竣工検査", "2027-02 下旬", "2027-02-20", ""),
]

CONSTRUCTIONS_SEED: list[dict[str, object]] = [
    {
        "koji_parent_no": "25東0123",
        "branch_no": "00",
        "project_key": "25東0123-00",
        "transfer_from_parent_no": "24東9876",
        "transfer_to_parent_no": None,
        "site_name": "東京駅前再開発ビル電気設備工事",
        "branch_name": "東京支社",
        "area_group": "首都圏",
        "department_code": "T101",
        "department_name": "第一電気工事部",
        "work_type_code": "001",
        "work_type_name": "一般ビル電気設備工事",
        "work_cat2_code": "01",
        "work_cat2_name": "新築・民間",
        "building_use_code": "OFFICE",
        "contract_amount_jpy": 450_000_000,
        "gross_floor_area": "28500",
        "start_date": "2026-01-10",
        "completion_date": "2027-03-31",
    },
    {
        "koji_parent_no": "25東0123",
        "branch_no": "01",
        "project_key": "25東0123-01",
        "transfer_from_parent_no": None,
        "transfer_to_parent_no": None,
        "site_name": "東京駅前再開発ビル（増工・非常発電設備）",
        "branch_name": "東京支社",
        "area_group": "首都圏",
        "department_code": "T101",
        "department_name": "第一電気工事部",
        "work_type_code": "018",
        "work_type_name": "自家発電設備工事",
        "work_cat2_code": "02",
        "work_cat2_name": "増工・追加工事",
        "building_use_code": "OFFICE",
        "contract_amount_jpy": 120_000_000,
        "gross_floor_area": "28500",
        "start_date": "2026-04-01",
        "completion_date": "2027-03-31",
    },
    {
        "koji_parent_no": "25東0123",
        "branch_no": "02",
        "project_key": "25東0123-02",
        "transfer_from_parent_no": None,
        "transfer_to_parent_no": None,
        "site_name": "東京駅前再開発ビル（テナント弱電追加工事）",
        "branch_name": "東京支社",
        "area_group": "首都圏",
        "department_code": "T102",
        "department_name": "情報通信工事部",
        "work_type_code": "042",
        "work_type_name": "情報通信設備工事",
        "work_cat2_code": "02",
        "work_cat2_name": "増工・追加工事",
        "building_use_code": "OFFICE",
        "contract_amount_jpy": 65_000_000,
        "gross_floor_area": "28500",
        "start_date": "2026-06-01",
        "completion_date": "2027-03-31",
    },
    {
        "koji_parent_no": "25関0456",
        "branch_no": "00",
        "project_key": "25関0456-00",
        "transfer_from_parent_no": None,
        "transfer_to_parent_no": None,
        "site_name": "横浜物流センター新築電気工事",
        "branch_name": "関東支社",
        "area_group": "首都圏",
        "department_code": "K201",
        "department_name": "関東電設部",
        "work_type_code": "012",
        "work_type_name": "倉庫・物流施設電気工事",
        "work_cat2_code": "01",
        "work_cat2_name": "新築・民間",
        "building_use_code": "WAREHOUSE",
        "contract_amount_jpy": 88_000_000,
        "gross_floor_area": "14200",
        "start_date": "2026-02-01",
        "completion_date": "2027-02-28",
    },
    {
        "koji_parent_no": "25阪0789",
        "branch_no": "00",
        "project_key": "25阪0789-00",
        "transfer_from_parent_no": None,
        "transfer_to_parent_no": None,
        "site_name": "梅田メディカルタワー電気工事",
        "branch_name": "大阪支社",
        "area_group": "地方",
        "department_code": "O301",
        "department_name": "関西医療施設部",
        "work_type_code": "005",
        "work_type_name": "病院・医療施設電気工事",
        "work_cat2_code": "01",
        "work_cat2_name": "新築・民間",
        "building_use_code": "HOSPITAL",
        "contract_amount_jpy": 320_000_000,
        "gross_floor_area": "19800",
        "start_date": "2026-01-15",
        "completion_date": "2027-03-31",
    },
    {
        "koji_parent_no": "25北0321",
        "branch_no": "00",
        "project_key": "25北0321-00",
        "transfer_from_parent_no": None,
        "transfer_to_parent_no": None,
        "site_name": "仙台データセンター受変電工事",
        "branch_name": "東北支社",
        "area_group": "地方",
        "department_code": "N401",
        "department_name": "発変電工事部",
        "work_type_code": "063",
        "work_type_name": "特別高圧受変電設備工事",
        "work_cat2_code": "03",
        "work_cat2_name": "インフラ・DC",
        "building_use_code": "DATACENTER",
        "contract_amount_jpy": 610_000_000,
        "gross_floor_area": "22400",
        "start_date": "2025-11-01",
        "completion_date": "2027-03-31",
    },
]

_BASE_PARTNERS = [
    ("10001", "株式会社東京電工サービス", "東京電工S", "トウキョウデンコウサービス"),
    ("10002", "関東電気工業株式会社", "関東電気", "カントウデンキコウギョウ"),
    ("10003", "株式会社光洋配線", "光洋配線", "コウヨウハイセン"),
    ("10004", "東都制御システム株式会社", "東都制御", "トウトセイギョシステム"),
    ("10005", "中央照明設備株式会社", "中央照明", "チュウオウショウメイセツビ"),
    ("10006", "新日防災工業株式会社", "新日防災", "シンニチボウサイコウギョウ"),
    ("10007", "関西通信電設株式会社", "関西通信", "カンサイツウシンデンセツ"),
    ("10008", "浪速パワーライン株式会社", "浪速パワー", "ナニワパワーライン"),
    ("10009", "東北変電サービス株式会社", "東北変電", "トウホクヘンデンサービス"),
    ("10010", "株式会社協栄計装", "協栄計装", "キョウエイケイソウ"),
]

_PREFIXES = ("東京", "関東", "横浜", "埼玉", "千葉", "大阪", "京都", "神戸", "仙台", "札幌", "福岡", "広島", "名古屋", "新潟")
_CORES = ("電工", "電設", "電気", "配線", "照明", "通信", "防災", "計装", "制御", "エネルギー", "パワー", "テクノロジー")
_SUFFIXES = ("株式会社", "工業株式会社", "システム株式会社", "サービス株式会社", "設備株式会社")


def generate_partner_rows(count: int = 60) -> list[dict[str, object]]:
    """Deterministic partner master rows matching Toko's 25,767-row catalog structure."""
    rows: list[dict[str, object]] = []
    for idx, (code, name, short_name, kana) in enumerate(_BASE_PARTNERS, start=1):
        if len(rows) >= count:
            return rows
        rows.append(
            {
                "code": code,
                "name": name,
                "short_name": short_name,
                "kana": kana,
                "updated_at": "2026-09-01",
                "sheet_row": idx + 1,
                "status": "有効",
            }
        )
    rng = random.Random(20261226)
    for idx in range(len(rows) + 1, count + 1):
        p = _PREFIXES[(idx * 7) % len(_PREFIXES)]
        c = _CORES[(idx * 5) % len(_CORES)]
        s = _SUFFIXES[idx % len(_SUFFIXES)]
        tag = f"{idx:05d}"
        status = "停止" if (idx % 37 == 0) else "有効"
        short_nm = f"{p}{c}{idx % 99}"
        rows.append(
            {
                "code": f"{10000 + idx}",
                "name": f"{p}{c}第{idx % 100}{s}",
                "short_name": short_nm,
                "kana": f"カブシキガイシャ{tag}",
                "updated_at": f"2026-{(rng.randint(1, 12)):02d}-{(rng.randint(1, 28)):02d}",
                "sheet_row": idx + 1,
                "status": status,
            }
        )
    return rows


def seed_erp(db: TokoDb, profile: str = "toko_erp") -> None:
    constructions = CONSTRUCTIONS_SEED if profile != "minimal" else CONSTRUCTIONS_SEED[:2]
    partners = generate_partner_rows(60 if profile != "minimal" else 10)
    with db.write() as conn:
        for c in constructions:
            is_over = 1 if int(c["contract_amount_jpy"]) >= 100_000_000 else 0
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO erp_constructions (
                    koji_parent_no, branch_no, project_key, transfer_from_parent_no,
                    transfer_to_parent_no, site_name, branch_name, area_group,
                    department_code, department_name, work_type_code, work_type_name,
                    work_cat2_code, work_cat2_name, building_use_code, contract_amount_jpy,
                    is_over_100m, gross_floor_area, start_date, completion_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    c["koji_parent_no"],
                    c["branch_no"],
                    c["project_key"],
                    c["transfer_from_parent_no"],
                    c["transfer_to_parent_no"],
                    c["site_name"],
                    c["branch_name"],
                    c["area_group"],
                    c["department_code"],
                    c["department_name"],
                    c["work_type_code"],
                    c["work_type_name"],
                    c["work_cat2_code"],
                    c["work_cat2_name"],
                    c["building_use_code"],
                    c["contract_amount_jpy"],
                    is_over,
                    c["gross_floor_area"],
                    c["start_date"],
                    c["completion_date"],
                ),
            )
            if cur.rowcount == 0:
                continue
            cid = cur.lastrowid
            items = INSPECTION_ITEMS_37 if is_over else COMPACT_ITEMS_6
            safe_key = str(c["project_key"]).replace("東", "E").replace("関", "K").replace("阪", "O").replace("北", "N")
            for idx, (iname, p1, p2, a1) in enumerate(items, start=1):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO erp_inspection_schedules (
                        construction_id, process_id, item_no, item_name,
                        planned_t1, planned_t2, actual_t1, actual_t2
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (cid, f"PROC-{safe_key}-{idx:02d}", idx, iname, p1, p2, a1, p2 if idx <= 12 else ""),
                )
        for p in partners:
            conn.execute(
                """
                INSERT OR IGNORE INTO erp_partners (code, name, short_name, kana, updated_at, sheet_row, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (p["code"], p["name"], p["short_name"], p["kana"], p["updated_at"], p["sheet_row"], p["status"]),
            )
