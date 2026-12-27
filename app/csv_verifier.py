"""Byte-exact CSV verifier for the 5 Toko IF-5 outbound datasets (`aitoko_handoff/exporter.rs`)."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field

UTF8_BOM = b"\xef\xbb\xbf"
FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")
FORBIDDEN_LITERALS = {"NULL", "NaN", "undefined"}

# Exact column lists mirrored from aitoko-sv/crates/aitoko_handoff/src/application/exporter.rs
DATASET_HEADERS: dict[str, tuple[str, ...]] = {
    "v_shiteki": (
        "shiteki_key",
        "source",
        "koji_no",
        "site_name",
        "branch",
        "job_id",
        "annotation_id",
        "blueprint_title",
        "annotation_title",
        "inspection_id",
        "inspection_type",
        "round_no",
        "inspection_date",
        "assign_basis",
        "floor",
        "room",
        "place_str",
        "text_raw",
        "text_norm",
        "text_edited",
        "tag_equipment",
        "tag_event",
        "tag_judgement",
        "tag_cause",
        "cause_state",
        "confidence",
        "method",
        "dict_version",
        "taxonomy_version",
        "prompt_version",
        "model_id",
        "judged_at",
        "is_remaining_work",
        "remaining_flag_label",
        "carry_to_round_id",
        "carry_recheck_status",
        "hold_reason",
        "report_selected",
        "report_reason",
        "is_noise",
        "is_deleted",
        "rectification",
        "sched_date",
        "comp_date",
        "is_confirmed",
        "confirmed_date",
        "photo_count",
        "has_before_after",
        "partner_names",
        "created_at_src",
        "updated_at_src",
    ),
    "v_site_summary": (
        "koji_no",
        "site_name",
        "branch",
        "usage_code",
        "gross_floor_area",
        "inspection_type",
        "axis",
        "value",
        "count",
        "count_excl_remaining_work",
        "ratio",
        "unknown_ratio",
        "as_of",
    ),
    "v_inspection_round": (
        "koji_no",
        "site_name",
        "inspection_type",
        "round_no",
        "inspection_date",
        "shiteki_count",
        "remaining_work_count",
        "prev_round_confirmed",
        "prev_round_open",
        "unknown_count",
        "top_events",
    ),
    "v_review_queue": (
        "queue_id",
        "shiteki_key",
        "koji_no",
        "site_name",
        "axis",
        "reason",
        "ai_candidates",
        "occurrence",
        "status",
        "created_at",
    ),
    "v_dictionary": (
        "kind",
        "axis",
        "text_or_keyword",
        "value",
        "purity",
        "support",
        "version",
        "valid_from",
    ),
}

# Columns checked strictly for forbidden JS/SQL literal leaks (NULL / NaN / undefined).
STRICT_SCALAR_COLUMNS: dict[str, set[str]] = {
    "v_shiteki": {
        "shiteki_key",
        "job_id",
        "annotation_id",
        "inspection_id",
        "round_no",
        "inspection_date",
        "sched_date",
        "comp_date",
        "confirmed_date",
        "photo_count",
        "created_at_src",
        "updated_at_src",
    },
    "v_site_summary": {"count", "count_excl_remaining_work", "ratio", "unknown_ratio", "as_of"},
    "v_inspection_round": {
        "round_no",
        "inspection_date",
        "shiteki_count",
        "remaining_work_count",
        "prev_round_confirmed",
        "prev_round_open",
        "unknown_count",
    },
    "v_review_queue": {"queue_id", "shiteki_key", "occurrence", "created_at"},
    "v_dictionary": {"purity", "support", "valid_from"},
}

FILENAME_RE = re.compile(
    r"^(?P<dataset>v_shiteki|v_site_summary|v_inspection_round|v_review_queue|v_dictionary)_(?P<date>\d{8})_(?P<job>[A-Za-z0-9._-]+)\.csv$"
)
ALT_FILENAME_RE = re.compile(
    r"^(?P<dataset>v_shiteki|v_site_summary|v_inspection_round|v_review_queue|v_dictionary).*?_(?P<job>J-[A-Za-z0-9-]+)\.csv$"
)


@dataclass(frozen=True)
class ParsedFileName:
    dataset: str
    period_compact: str | None
    job_code: str
    file_name: str


@dataclass
class VerifiedCsvResult:
    ok: bool
    dataset: str
    raw_sha256: str
    byte_size: int
    encoding_detected: str
    bom_present: bool
    header_valid: bool
    row_count: int = 0
    distinct_findings: int | None = None
    formula_guarded_cells: int = 0
    headers: list[str] = field(default_factory=list)
    rows: list[dict[str, str]] = field(default_factory=list)
    raw_rows: list[dict[str, str]] = field(default_factory=list)
    errors: list[dict[str, object]] = field(default_factory=list)


def parse_handoff_filename(s3_key: str) -> ParsedFileName | None:
    file_name = s3_key.rsplit("/", 1)[-1]
    m = FILENAME_RE.match(file_name)
    if m:
        return ParsedFileName(
            dataset=m.group("dataset"),
            period_compact=m.group("date"),
            job_code=m.group("job"),
            file_name=file_name,
        )
    m2 = ALT_FILENAME_RE.match(file_name)
    if m2:
        return ParsedFileName(
            dataset=m2.group("dataset"),
            period_compact=None,
            job_code=m2.group("job"),
            file_name=file_name,
        )
    return None


def unguard_formula_cell(val: str) -> tuple[str, bool]:
    """Strip single leading quote inserted by formula-injection protection."""
    if len(val) >= 2 and val[0] == "'":
        after = val[1:]
        stripped = after.lstrip(" ")
        if after.startswith(FORMULA_TRIGGERS) or (stripped and stripped.startswith(FORMULA_TRIGGERS)):
            return after, True
    return val, False


def _detect_and_decode(raw_bytes: bytes) -> tuple[str | None, str, bool]:
    if raw_bytes.startswith(UTF8_BOM):
        try:
            return raw_bytes[len(UTF8_BOM) :].decode("utf-8", errors="strict"), "utf8_bom", True
        except UnicodeDecodeError:
            return None, "invalid", True
    try:
        return raw_bytes.decode("utf-8", errors="strict"), "utf8", False
    except UnicodeDecodeError:
        pass
    try:
        return raw_bytes.decode("shift_jis", errors="strict"), "sjis", False
    except UnicodeDecodeError:
        return None, "invalid", False


def verify_and_parse_csv(dataset: str, raw_bytes: bytes) -> VerifiedCsvResult:
    raw_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    expected = DATASET_HEADERS.get(dataset)
    if expected is None:
        return VerifiedCsvResult(
            ok=False,
            dataset=dataset,
            raw_sha256=raw_sha256,
            byte_size=len(raw_bytes),
            encoding_detected="unknown",
            bom_present=False,
            header_valid=False,
            errors=[{"code": "UNKNOWN_DATASET", "message": f"Unknown dataset: {dataset}"}],
        )

    text, encoding, bom = _detect_and_decode(raw_bytes)
    if text is None:
        return VerifiedCsvResult(
            ok=False,
            dataset=dataset,
            raw_sha256=raw_sha256,
            byte_size=len(raw_bytes),
            encoding_detected="invalid",
            bom_present=bom,
            header_valid=False,
            errors=[{"code": "INVALID_ENCODING", "message": "Bytes are neither strict UTF-8 nor strict Shift_JIS"}],
        )

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        records = list(reader)
    except csv.Error as exc:
        return VerifiedCsvResult(
            ok=False,
            dataset=dataset,
            raw_sha256=raw_sha256,
            byte_size=len(raw_bytes),
            encoding_detected=encoding,
            bom_present=bom,
            header_valid=False,
            errors=[{"code": "CSV_PARSE_ERROR", "message": str(exc)}],
        )

    if not records:
        return VerifiedCsvResult(
            ok=False,
            dataset=dataset,
            raw_sha256=raw_sha256,
            byte_size=len(raw_bytes),
            encoding_detected=encoding,
            bom_present=bom,
            header_valid=False,
            errors=[{"code": "EMPTY_FILE", "message": "CSV file has no header row"}],
        )

    header = records[0]
    header_valid = tuple(header) == expected
    errors: list[dict[str, object]] = []
    if not header_valid:
        errors.append(
            {
                "code": "SCHEMA_MISMATCH",
                "message": f"Expected {len(expected)} columns, got {len(header)}",
                "expected": list(expected),
                "actual": header,
            }
        )

    strict_cols = STRICT_SCALAR_COLUMNS.get(dataset, set())
    raw_rows: list[dict[str, str]] = []
    clean_rows: list[dict[str, str]] = []
    guarded_count = 0
    unique_keys: set[str] = set()

    for line_no, cells in enumerate(records[1:], start=2):
        if not cells:
            continue
        if len(cells) != len(header):
            errors.append(
                {
                    "code": "COLUMN_WIDTH_MISMATCH",
                    "line": line_no,
                    "expected": len(header),
                    "actual": len(cells),
                }
            )
            continue
        raw_dict: dict[str, str] = {}
        clean_dict: dict[str, str] = {}
        for col_name, raw_val in zip(header, cells):
            raw_dict[col_name] = raw_val
            unescaped, was_guarded = unguard_formula_cell(raw_val)
            if was_guarded:
                guarded_count += 1
            clean_dict[col_name] = unescaped
            if col_name in strict_cols and unescaped.strip() in FORBIDDEN_LITERALS:
                errors.append(
                    {
                        "code": "LITERAL_LEAK",
                        "line": line_no,
                        "column": col_name,
                        "value": unescaped,
                    }
                )
        raw_rows.append(raw_dict)
        clean_rows.append(clean_dict)
        if dataset == "v_shiteki":
            sk = clean_dict.get("shiteki_key", "").strip()
            if sk:
                unique_keys.add(sk)

    return VerifiedCsvResult(
        ok=len(errors) == 0,
        dataset=dataset,
        raw_sha256=raw_sha256,
        byte_size=len(raw_bytes),
        encoding_detected=encoding,
        bom_present=bom,
        header_valid=header_valid,
        row_count=len(clean_rows),
        distinct_findings=len(unique_keys) if dataset == "v_shiteki" else None,
        formula_guarded_cells=guarded_count,
        headers=header,
        rows=clean_rows,
        raw_rows=raw_rows,
        errors=errors,
    )
