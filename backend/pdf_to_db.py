#!/usr/bin/env python
"""
PDF / CSV / Excel -> Supabase import (text-based PDFs, CSV, Excel).

Usage:
    python pdf_to_db.py             # Clear existing catalog data & import all files
    python pdf_to_db.py --dry-run   # Parse all files and write report without DB writes
"""

import argparse
import datetime
import json
import math
import os
import re
from pathlib import Path

import pandas as pd
import pdfplumber
from dotenv import load_dotenv
from supabase import Client, create_client

# Maximum number of PDF pages to scan for tables - set to None to process all pages.
MAX_PAGES = None

BASE_DIR = Path(r"D:/3. Internships/ArtiBits/Mekatron_Product/backend/DATA")
REPORT_PATH = BASE_DIR / "extract_report.json"

# Load .env from project root or backend folder
for env_candidate in (
    Path(__file__).resolve().parents[1] / ".env",
    Path(__file__).resolve().parent / ".env",
):
    if env_candidate.exists():
        load_dotenv(env_candidate)
        break

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

SKU_HEADER_RE = re.compile(
    r"\b(sku|item\s*code|item\s*no\.?|item\s*#|product\s*code|code|art\.?\s*no\.?|model|ref)\b",
    re.I,
)
DESC_HEADER_RE = re.compile(
    r"\b(description|desc|product|name|articel|article|technical)\b",
    re.I,
)
PRICE_HEADER_RE = re.compile(
    r"\b(unit\s*price|nett\s*price|net\s*price|provisionalunitprice|price|gross|rrp|cost)\b",
    re.I,
)
SKIP_SKU_RE = re.compile(
    r"^(sku|code|item\s*no\.?|item\s*code|product\s*code|model|ref|total|subtotal|page|note|nan|none)$",
    re.I,
)


# --------------------------- HELPERS ---------------------------
def clean_str(val) -> str:
    """Normalise a scalar cell value into a clean single-line string."""
    if val is None or isinstance(val, (pd.Series, pd.DataFrame)):
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    s = re.sub(r"\s+", " ", str(val)).strip()
    if not s or "(cid:" in s or s.lower() in {"nan", "none", "nat"}:
        return ""
    return s


def parse_price(val):
    """Parse EU/US formatted currency strings into a float, or return None."""
    if val is None or isinstance(val, (pd.Series, pd.DataFrame)):
        return None
    if isinstance(val, (int, float)):
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            return None
        v = round(float(val), 2)
        return v if 0 <= v < 1_000_000 else None

    s = clean_str(val)
    if not s or "%" in s:
        return None

    # Strip common currency symbols/markers
    s_num = re.sub(r"[€$£¥*]", "", s)
    s_num = re.sub(r"\b(EUR|USD|GBP|AED)\b", "", s_num, flags=re.I).strip()
    m = re.search(r"-?\d[\d.,\s]*", s_num)
    if not m:
        return None

    num_str = m.group(0).replace(" ", "")
    if "," in num_str and "." in num_str:
        # Whichever separator appears last is the decimal mark
        if num_str.rfind(",") > num_str.rfind("."):
            num_str = num_str.replace(".", "").replace(",", ".")
        else:
            num_str = num_str.replace(",", "")
    elif "," in num_str:
        parts = num_str.split(",")
        if len(parts[-1]) in (1, 2):
            num_str = "".join(parts[:-1]) + "." + parts[-1]
        else:
            num_str = num_str.replace(",", "")

    try:
        v = round(float(num_str), 2)
        return v if 0 <= v < 1_000_000 else None
    except ValueError:
        return None


def is_valid_sku(sku: str) -> bool:
    """Filter out blank, header, URL, or prose strings masquerading as SKUs."""
    if not sku or len(sku) < 2 or len(sku) > 100:
        return False
    if SKIP_SKU_RE.match(sku):
        return False
    if "http://" in sku.lower() or "https://" in sku.lower() or "www." in sku.lower():
        return False
    if sku.count(" ") > 6:
        return False
    return bool(re.search(r"[A-Za-z0-9]", sku))


def dedup_columns(cols) -> list[str]:
    """Make column names safe strings and unique (e.g. ['Code', 'Code'] -> ['Code', 'Code__2'])."""
    seen = {}
    out = []
    for idx, c in enumerate(cols):
        name = clean_str(c) or f"col_{idx}"
        if name in seen:
            seen[name] += 1
            out.append(f"{name}__{seen[name]}")
        else:
            seen[name] = 1
            out.append(name)
    return out


def _detect_header_row(raw_rows: list[list]) -> int | None:
    """Return index of the header row in the first few rows, or None."""
    for i, row in enumerate(raw_rows[:4]):
        cells = [clean_str(c) for c in row]
        sku_hits = sum(1 for c in cells if c and SKU_HEADER_RE.search(c))
        price_hits = sum(1 for c in cells if c and PRICE_HEADER_RE.search(c))
        if sku_hits >= 1 or (price_hits >= 1 and sum(bool(c) for c in cells) >= 2):
            return i
    return None


def _build_merged_header(raw_rows: list[list], hdr_idx: int) -> list[str]:
    """Merge multi-row table banners (e.g. 'Gross' in row 0, 'Item no.' in row 1)."""
    width = max(len(r) for r in raw_rows[: hdr_idx + 1])
    merged = []
    for col_i in range(width):
        top = clean_str(raw_rows[0][col_i]) if col_i < len(raw_rows[0]) else ""
        hdr = clean_str(raw_rows[hdr_idx][col_i]) if col_i < len(raw_rows[hdr_idx]) else ""
        if hdr:
            merged.append(hdr)
        elif top:
            merged.append(top)
        else:
            merged.append(f"col_{col_i}")
    return dedup_columns(merged)


def _extract_from_dataframe(df: pd.DataFrame) -> list[dict]:
    """
    Extract canonical product dicts ({sku, description, unit_price}) from a DataFrame.
    Handles side-by-side repeated SKU blocks and finish-column price tables without
    ever producing duplicate column names.
    """
    if df is None or df.empty:
        return []

    df = df.copy()
    df.columns = dedup_columns(list(df.columns))

    cols = list(df.columns)
    sku_indices = [i for i, c in enumerate(cols) if SKU_HEADER_RE.search(c)]

    # Split side-by-side blocks (e.g. CEBI Door Handles: Handle block + Escutcheon block)
    if len(sku_indices) > 1:
        blocks = []
        for idx_pos, start_i in enumerate(sku_indices):
            left = max(0, start_i - 1) if idx_pos == 0 else start_i
            right = sku_indices[idx_pos + 1] if idx_pos + 1 < len(sku_indices) else len(cols)
            blocks.append(df.iloc[:, left:right])
        records = []
        for blk in blocks:
            records.extend(_extract_single_block(blk))
        return records

    return _extract_single_block(df)


def _extract_single_block(df: pd.DataFrame) -> list[dict]:
    """Extract {sku, description, unit_price} from a single table block."""
    if df.empty or len(df.columns) < 2:
        return []

    cols = [str(c) for c in df.columns]
    sku_col = None
    asset_col = None
    desc_col = None
    price_col = None

    for c in cols:
        lc = c.lower()
        # Strip __2 suffix added by dedup_columns for pattern matching
        lc_base = re.sub(r"__\d+$", "", lc)
        if sku_col is None and SKU_HEADER_RE.search(lc_base):
            sku_col = c
        elif asset_col is None and re.search(r"\basset_no_?\b", lc_base):
            asset_col = c
        elif desc_col is None and DESC_HEADER_RE.search(lc_base):
            desc_col = c
        elif price_col is None and PRICE_HEADER_RE.search(lc_base):
            price_col = c

    # If no explicit price header (e.g. finish price columns like MP02, PC24), detect by cell values
    if sku_col is not None and price_col is None:
        sample = df.head(15)
        for c in cols:
            if c in (sku_col, desc_col, asset_col):
                continue
            if re.search(r"qty|box|page|col_\d+", c, re.I):
                continue
            hits = sum(
                1
                for v in sample[c]
                if parse_price(v) is not None and re.search(r"[€$£,.]", clean_str(v))
            )
            if hits >= 1:
                price_col = c
                break

    if sku_col is None or price_col is None:
        return []

    # Handle Access 2 style where Code='DG-AA1' repeats across Asset_No_='FINISH-02'
    combine_asset = False
    if asset_col is not None:
        sku_vals = [clean_str(v) for v in df[sku_col] if clean_str(v)]
        if sku_vals and len(set(sku_vals)) < len(sku_vals) * 0.5:
            combine_asset = True

    records = []
    for _, row in df.iterrows():
        sku = clean_str(row.get(sku_col))
        if combine_asset and asset_col is not None:
            asset = clean_str(row.get(asset_col))
            if sku and asset:
                sku = f"{sku}-{asset}"
        if not is_valid_sku(sku):
            continue

        price = parse_price(row.get(price_col))
        if price is None:
            continue

        desc = clean_str(row.get(desc_col)) if desc_col else ""
        if not desc and asset_col:
            desc = clean_str(row.get(asset_col))
        if not desc:
            desc = sku

        records.append(
            {
                "sku": sku[:100],
                "description": desc[:255],
                "unit_price": price,
            }
        )
    return records


def _extract_headerless_rows(raw_rows: list[list]) -> list[dict]:
    """
    Fallback for continuation tables without header rows (e.g. Forme General Price List)
    where rows look like [..., SKU, Description, '65,00 EUR', ...].
    """
    if not raw_rows:
        return []
    width = max(len(r) for r in raw_rows)
    if width < 2:
        return []

    # Find which column holds currency/price strings
    price_col_idx = None
    best_hits = 0
    for col_i in range(width):
        hits = 0
        for r in raw_rows[:20]:
            if col_i < len(r):
                s = clean_str(r[col_i])
                if (
                    s
                    and "%" not in s
                    and re.search(r"[€$£]|,\d{2}$", s)
                    and parse_price(s) is not None
                ):
                    hits += 1
        if hits > best_hits:
            best_hits = hits
            price_col_idx = col_i

    if price_col_idx is None or best_hits == 0:
        return []

    records = []
    for r in raw_rows:
        if price_col_idx >= len(r):
            continue
        price = parse_price(r[price_col_idx])
        if price is None:
            continue

        # Candidate SKU: short alphanumeric token column before price_col_idx
        sku = ""
        desc = ""
        for col_i in range(price_col_idx):
            cell = clean_str(r[col_i]) if col_i < len(r) else ""
            if not cell:
                continue
            if not sku and len(cell) <= 45 and cell.count(" ") <= 3 and is_valid_sku(cell):
                sku = cell
            elif len(cell) > len(desc):
                desc = cell

        if not is_valid_sku(sku):
            continue
        records.append(
            {
                "sku": sku[:100],
                "description": (desc or sku)[:255],
                "unit_price": price,
            }
        )
    return records


# --------------------------- EXTRACTORS ---------------------------
def extract_excel(p: Path) -> list[dict]:
    """Scan all sheets of an Excel workbook and extract product rows."""
    xl = pd.ExcelFile(p)
    all_records = []
    for sheet in xl.sheet_names:
        df = pd.read_excel(xl, sheet_name=sheet)
        recs = _extract_from_dataframe(df)
        if recs:
            all_records.extend(recs)
            continue

        # Retry by locating a header row inside the first 15 rows
        raw = pd.read_excel(xl, sheet_name=sheet, header=None, nrows=25)
        for i in range(min(15, len(raw))):
            row_vals = [clean_str(v) for v in raw.iloc[i].tolist()]
            if any(SKU_HEADER_RE.search(v) for v in row_vals if v) and any(
                PRICE_HEADER_RE.search(v) for v in row_vals if v
            ):
                df_hdr = pd.read_excel(xl, sheet_name=sheet, header=i)
                all_records.extend(_extract_from_dataframe(df_hdr))
                break
    return all_records


def extract_csv(p: Path) -> list[dict]:
    return _extract_from_dataframe(pd.read_csv(p))


def extract_pdf(p: Path) -> list[dict]:
    """Extract tables from all pages of a text-based PDF using pdfplumber."""
    all_records = []
    last_headers_by_width: dict[int, list[str]] = {}

    with pdfplumber.open(p) as pdf:
        pages = pdf.pages if MAX_PAGES is None else pdf.pages[:MAX_PAGES]
        for page in pages:
            try:
                tables = page.extract_tables() or []
            except Exception:
                continue

            for tbl in tables:
                if not tbl or len(tbl) < 1:
                    continue
                hdr_idx = _detect_header_row(tbl)
                if hdr_idx is not None and hdr_idx + 1 < len(tbl):
                    header = _build_merged_header(tbl, hdr_idx)
                    body = tbl[hdr_idx + 1 :]
                    width = len(header)
                    norm_body = [
                        (r + [None] * (width - len(r)))[:width] for r in body
                    ]
                    df = pd.DataFrame(norm_body, columns=header)
                    recs = _extract_from_dataframe(df)
                    if recs:
                        last_headers_by_width[width] = header
                        all_records.extend(recs)
                        continue

                # Continuation table matching a previously seen header width
                width = max(len(r) for r in tbl)
                if width in last_headers_by_width:
                    header = last_headers_by_width[width]
                    norm_body = [
                        (r + [None] * (width - len(r)))[:width] for r in tbl
                    ]
                    df = pd.DataFrame(norm_body, columns=header)
                    recs = _extract_from_dataframe(df)
                    if recs:
                        all_records.extend(recs)
                        continue

                # Fallback for headerless price tables (e.g. Forme)
                recs = _extract_headerless_rows(tbl)
                if recs:
                    all_records.extend(recs)

    return all_records


# --------------------------- DATABASE HELPERS ---------------------------
def get_supabase_client() -> Client:
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise RuntimeError("SUPABASE_URL and SUPABASE_KEY must be set in .env")
    return create_client(SUPABASE_URL, SUPABASE_KEY)


def clear_existing_catalog(supabase: Client) -> None:
    """Delete dummy catalog/price data in foreign-key-safe order."""
    # Delete child tables first to satisfy foreign-key constraints
    for table in ("supplier_price_list", "quotation_items", "products", "suppliers"):
        supabase.table(table).delete().gt("id", 0).execute()
    print("[Info] Existing data cleared from supplier_price_list, quotation_items, products, and suppliers.")


def upsert_supplier(supabase: Client, name: str) -> int:
    """Return existing supplier id by name or insert a new supplier row."""
    existing = (
        supabase.table("suppliers")
        .select("id")
        .eq("name", name)
        .limit(1)
        .execute()
        .data
    )
    if existing:
        return existing[0]["id"]
    return supabase.table("suppliers").insert({"name": name}).execute().data[0]["id"]


def upsert_products_and_prices(
    supabase: Client, sup_id: int, records: list[dict], effective_date: str
) -> int:
    """Batch upsert products on unique sku and insert supplier_price_list rows."""
    if not records:
        return 0

    inserted_count = 0
    chunk_size = 200

    for i in range(0, len(records), chunk_size):
        chunk = records[i : i + chunk_size]
        prod_rows = [
            {
                "sku": r["sku"],
                "name": r["description"],
                "supplier_id": sup_id,
                "base_price": r["unit_price"],
            }
            for r in chunk
        ]
        res = (
            supabase.table("products")
            .upsert(prod_rows, on_conflict="sku")
            .execute()
            .data
        )
        sku_to_id = {row["sku"]: row["id"] for row in res}

        price_rows = [
            {
                "supplier_id": sup_id,
                "product_id": sku_to_id[r["sku"]],
                "price": r["unit_price"],
                "effective_date": effective_date,
            }
            for r in chunk
            if r["sku"] in sku_to_id
        ]
        if price_rows:
            supabase.table("supplier_price_list").insert(price_rows).execute()
            inserted_count += len(price_rows)

    return inserted_count


# --------------------------- MAIN ---------------------------
def main(dry_run: bool = False):
    report = {}
    supabase = None if dry_run else get_supabase_client()

    if not dry_run:
        try:
            clear_existing_catalog(supabase)
        except Exception as exc:
            print(f"[Warning] Failed to clear existing data: {exc}")
    else:
        print("[Dry-Run] Skipping database clear and writes.")

    for supplier_dir in sorted(filter(lambda d: d.is_dir(), BASE_DIR.iterdir())):
        sup_name = supplier_dir.name
        report[sup_name] = {"files": []}

        sup_id = None
        if not dry_run:
            sup_id = upsert_supplier(supabase, sup_name)

        for fp in sorted(supplier_dir.iterdir()):
            if not fp.is_file():
                continue

            suffix = fp.suffix.lower()
            print(f"Processing [{sup_name}] {fp.name} ({suffix})...", flush=True)

            if suffix not in {".xlsx", ".xls", ".csv", ".pdf"}:
                print(f"  [Skipped] Unsupported file type: {suffix}")
                report[sup_name]["files"].append(
                    {
                        "file": fp.name,
                        "status": "skipped",
                        "reason": f"Unsupported file type ({suffix})",
                    }
                )
                continue

            effective_date = datetime.date.today().isoformat()

            try:
                if suffix in {".xlsx", ".xls"}:
                    records = extract_excel(fp)
                elif suffix == ".csv":
                    records = extract_csv(fp)
                else:
                    records = extract_pdf(fp)

                # Deduplicate within file by SKU
                unique_skus = {r["sku"]: r for r in records}
                if not unique_skus:
                    print("  [OK] 0 product rows extracted (non-tabular or CID-encoded).")
                    report[sup_name]["files"].append(
                        {"file": fp.name, "status": "ok", "rows_inserted": 0}
                    )
                    continue

                if dry_run:
                    count = len(unique_skus)
                else:
                    count = upsert_products_and_prices(
                        supabase, sup_id, list(unique_skus.values()), effective_date
                    )

                print(f"  [OK] {count} rows {'parsed' if dry_run else 'inserted'}.")
                report[sup_name]["files"].append(
                    {"file": fp.name, "status": "ok", "rows_inserted": count}
                )
            except Exception as exc:
                print(f"  [Error] {exc}")
                report[sup_name]["files"].append(
                    {"file": fp.name, "status": "error", "error": str(exc)}
                )

    with open(REPORT_PATH, "w", encoding="utf-8") as out:
        json.dump(report, out, indent=2, ensure_ascii=False)
    print(f"\nExtraction finished - see {REPORT_PATH}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Import supplier price lists to Supabase.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse files without writing to DB.",
    )
    args = parser.parse_args()
    main(dry_run=args.dry_run)
