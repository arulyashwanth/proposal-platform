"""
dataset_analyzer.py — Deterministic extraction of door quantities and hardware specs
from uploaded project datasets (Excel, CSV, PDF, text) and natural-language descriptions.
"""
import io
import re
from typing import Any, Dict, List, Optional, Tuple


_DOOR_COUNT_PATTERNS = [
    re.compile(r"\btotal\s*(?:no\.?\s*of\s*)?(?:doors?|openings?)\s*[:=\-]?\s*(\d+)\b", re.I),
    re.compile(r"\b(?:door\s*quantity|door\s*count|estimated\s*doors?|qty\s*of\s*doors?)\s*[:=\-]?\s*(\d+)\b", re.I),
    re.compile(r"\b(\d+)\s*(?:nos?\.?\s*)?(?:fire[- ]?rated\s*|internal\s*|external\s*|commercial\s*|residential\s*|wooden\s*|steel\s*|glass\s*|acoustic\s*|security\s*)?(?:doors?|door\s*sets?|openings?|leaves?)\b", re.I),
]

_FIRE_RATING_RE = re.compile(r"\b(30|60|90|120|180|240)\s*(?:min(?:utes?)?|m\b|hr|hour)", re.I)


def extract_positive_int(value: Any) -> Optional[int]:
    """Parse a positive integer from an int, float, or string (e.g. '25 doors')."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        v = int(round(value))
        return v if v > 0 else None
    text = str(value).strip()
    if not text:
        return None
    m = re.search(r"\b(\d+)\b", text)
    if not m:
        return None
    v = int(m.group(1))
    return v if v > 0 else None


def extract_specs_from_text(text: str) -> Dict[str, Any]:
    """Extract door quantity and architectural specs from free text."""
    specs: Dict[str, Any] = {}
    if not text:
        return specs

    # Door quantity
    for pat in _DOOR_COUNT_PATTERNS:
        m = pat.search(text)
        if m:
            qty = int(m.group(1))
            if qty > 0:
                specs["door_quantity"] = qty
                break

    lower = text.lower()

    # Fire rating
    fm = _FIRE_RATING_RE.search(text)
    if fm:
        num = int(fm.group(1))
        if "hr" in fm.group(0).lower() or "hour" in fm.group(0).lower():
            num *= 60
        specs["fireRating"] = f"{num} minutes"

    # Door type
    if "fire exit" in lower or "panic" in lower or "emergency exit" in lower:
        specs["doorType"] = "Fire Exit"
    elif "main entry" in lower or "main entrance" in lower or "front door" in lower:
        specs["doorType"] = "Main Entry"
    elif "interior" in lower or "internal" in lower:
        specs["doorType"] = "Internal"
    elif "double leaf" in lower or "double door" in lower:
        specs["doorType"] = "Double Leaf"
    elif "sliding" in lower or "glass door" in lower:
        specs["doorType"] = "Sliding Glass"

    # Security level
    if "high security" in lower or "grade 1" in lower or "mortise" in lower:
        specs["securityLevel"] = "High"
    elif "medium security" in lower or "grade 2" in lower:
        specs["securityLevel"] = "Medium"
    elif "low security" in lower or "passage" in lower:
        specs["securityLevel"] = "Low"

    # Finish
    if "ral9005" in lower or "matt black" in lower or "matte black" in lower or "black matt" in lower:
        specs["finish"] = "Matt Black"
    elif "satin stainless" in lower or "sss" in lower or "stainless steel" in lower:
        specs["finish"] = "Stainless Steel"
    elif "polished chrome" in lower:
        specs["finish"] = "Polished Chrome"
    elif "brushed brass" in lower or "pvd gold" in lower:
        specs["finish"] = "Brushed Brass"
    elif "satin nickel" in lower:
        specs["finish"] = "Satin Nickel"

    return specs


def _analyze_tabular_rows(rows: List[List[Any]]) -> Tuple[Optional[int], int, List[Dict[str, Any]], str]:
    """
    Scan 2D table rows (from Excel sheet, CSV, or PDF table) for:
      1. Explicit 'TOTAL DOORS' / 'TOTAL OPENINGS' summary rows
      2. Door schedule tables (columns with DOOR + QTY)
      3. Hardware set summary tables (HARDWARE SETS + QTY)
      4. Material / product breakdown tables (DESCRIPTION + QTY)
    Returns (door_qty, detected_item_count, item_breakdown, raw_text_snippet).
    """
    explicit_door_total: Optional[int] = None
    door_schedule_sum = 0
    door_schedule_rows = 0
    hw_summary_sum = 0
    hw_summary_rows = 0
    item_breakdown: List[Dict[str, Any]] = []
    text_lines: List[str] = []

    door_col_idx: Optional[int] = None
    qty_col_idx: Optional[int] = None
    desc_col_idx: Optional[int] = None
    table_mode: Optional[str] = None  # "door_schedule" | "hw_summary" | "material"

    for row in rows:
        cells = [("" if c is None else str(c).strip()) for c in row]
        non_empty = [c for c in cells if c]
        if not non_empty:
            continue

        joined = " | ".join(non_empty[:8])
        if len(text_lines) < 80:
            text_lines.append(joined)

        row_lower = " ".join(non_empty).lower()

        # 1. Explicit summary row such as ['TOTAL DOORS', 21, 45934]
        if any(k in row_lower for k in ("total doors", "total door", "total openings", "total qty of doors")):
            nums = []
            for idx, c in enumerate(cells):
                if not c:
                    continue
                if any(tok in c.lower() for tok in ("total", "door", "opening")):
                    continue
                val = extract_positive_int(c) if re.fullmatch(r"\d+(?:\.0+)?", c.replace(",", "")) else None
                if val is not None and val < 100000:
                    nums.append(val)
            if nums:
                # In summary tables like ['TOTAL DOORS', 21, 45934], the door count is the first/smaller integer
                explicit_door_total = nums[0]
                table_mode = None
                continue

        # 2. Detect table header rows
        lower_cells = [c.lower() for c in cells]
        found_qty = next(
            (i for i, c in enumerate(lower_cells) if re.search(r"\b(qty|quantity|nos\.?|count)\b", c) and "unit" not in c),
            None,
        )
        found_door = next(
            (i for i, c in enumerate(lower_cells) if re.search(r"\b(door\s*type|door\s*no|door\s*id|door\s*tag|door\s*ref)\b", c)),
            None,
        )
        found_hw = next(
            (i for i, c in enumerate(lower_cells) if re.search(r"\bhardware\s*sets?\b", c)),
            None,
        )
        found_desc = next(
            (i for i, c in enumerate(lower_cells) if re.search(r"\b(description|product|item|material)\b", c)),
            None,
        )

        if found_qty is not None and found_door is not None:
            table_mode = "door_schedule"
            door_col_idx = found_door
            qty_col_idx = found_qty
            continue
        if found_qty is not None and found_hw is not None:
            table_mode = "hw_summary"
            door_col_idx = found_hw
            qty_col_idx = found_qty
            continue
        if found_qty is not None and found_desc is not None:
            table_mode = "material"
            desc_col_idx = found_desc
            qty_col_idx = found_qty
            continue

        # 3. Accumulate data rows according to active table mode
        if qty_col_idx is not None and qty_col_idx < len(cells):
            qty_raw = cells[qty_col_idx]
            qty_val = extract_positive_int(qty_raw) if re.fullmatch(r"\d+(?:\.0+)?", qty_raw.replace(",", "")) else None

            if table_mode == "door_schedule" and qty_val is not None:
                label = cells[door_col_idx] if door_col_idx is not None and door_col_idx < len(cells) else ""
                if label and not any(s in label.lower() for s in ("total", "sub-total", "subtotal")):
                    door_schedule_sum += qty_val
                    door_schedule_rows += 1
            elif table_mode == "hw_summary" and qty_val is not None:
                label = cells[door_col_idx] if door_col_idx is not None and door_col_idx < len(cells) else ""
                l_low = label.lower()
                # Skip master key / airfreight / general charges rows
                if label and not any(s in l_low for s in ("total", "gmk", "mk", "af", "freight", "discount", "vat")):
                    hw_summary_sum += qty_val
                    hw_summary_rows += 1
            elif table_mode == "material" and qty_val is not None:
                desc = cells[desc_col_idx] if desc_col_idx is not None and desc_col_idx < len(cells) else ""
                if desc and not any(s in desc.lower() for s in ("total", "sub-total", "subtotal", "discount", "vat", "net sale")):
                    item_breakdown.append({"item": desc[:120], "quantity": qty_val})

    # Choose best door quantity from table structure
    calculated_qty: Optional[int] = None
    if explicit_door_total is not None and explicit_door_total > 0:
        calculated_qty = explicit_door_total
    elif door_schedule_sum > 0:
        calculated_qty = door_schedule_sum
    elif hw_summary_sum > 0:
        calculated_qty = hw_summary_sum

    detected_count = max(door_schedule_rows, hw_summary_rows, len(item_breakdown))
    return calculated_qty, detected_count, item_breakdown, "\n".join(text_lines)


def _parse_excel_bytes(raw: bytes, filename: str) -> Dict[str, Any]:
    import openpyxl

    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    all_rows: List[List[Any]] = []
    sheet_count = 0

    if ext == "xlsx":
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        sheet_count = len(wb.sheetnames)
        for name in wb.sheetnames:
            ws = wb[name]
            for row in ws.iter_rows(values_only=True):
                all_rows.append(list(row))
    else:
        import pandas as pd

        xl = pd.ExcelFile(io.BytesIO(raw))
        sheet_count = len(xl.sheet_names)
        for name in xl.sheet_names:
            df = xl.parse(name, header=None)
            all_rows.extend(df.values.tolist())

    qty, detected_count, breakdown, text_snippet = _analyze_tabular_rows(all_rows)
    specs = extract_specs_from_text(text_snippet)
    if qty is None:
        qty = specs.get("door_quantity")

    return {
        "filename": filename,
        "pageCount": max(1, sheet_count),
        "detectedItemsCount": detected_count or len(breakdown),
        "calculatedDoorQuantity": qty,
        "itemBreakdown": breakdown[:25],
        "specs": specs,
    }


def _parse_csv_bytes(raw: bytes, filename: str) -> Dict[str, Any]:
    import pandas as pd

    df = pd.read_csv(io.BytesIO(raw), header=None)
    rows = df.values.tolist()
    qty, detected_count, breakdown, text_snippet = _analyze_tabular_rows(rows)
    specs = extract_specs_from_text(text_snippet)
    if qty is None:
        qty = specs.get("door_quantity")
    return {
        "filename": filename,
        "pageCount": 1,
        "detectedItemsCount": detected_count or len(breakdown),
        "calculatedDoorQuantity": qty,
        "itemBreakdown": breakdown[:25],
        "specs": specs,
    }


def _parse_pdf_bytes(raw: bytes, filename: str) -> Dict[str, Any]:
    import pdfplumber

    all_rows: List[List[Any]] = []
    text_parts: List[str] = []
    page_count = 1

    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        page_count = max(1, len(pdf.pages))
        for page in pdf.pages:
            txt = page.extract_text() or ""
            if txt:
                text_parts.append(txt)
            for table in (page.extract_tables() or []):
                all_rows.extend(table)

    qty, detected_count, breakdown, table_text = _analyze_tabular_rows(all_rows)
    combined_text = "\n".join(text_parts) + "\n" + table_text
    specs = extract_specs_from_text(combined_text)
    if qty is None:
        qty = specs.get("door_quantity")

    return {
        "filename": filename,
        "pageCount": page_count,
        "detectedItemsCount": detected_count or (1 if qty else 0),
        "calculatedDoorQuantity": qty,
        "itemBreakdown": breakdown[:25],
        "specs": specs,
    }


def _parse_text_bytes(raw: bytes, filename: str) -> Dict[str, Any]:
    text = raw.decode("utf-8", errors="ignore")
    specs = extract_specs_from_text(text)
    qty = specs.get("door_quantity")
    return {
        "filename": filename,
        "pageCount": 1,
        "detectedItemsCount": 1 if qty else 0,
        "calculatedDoorQuantity": qty,
        "itemBreakdown": [],
        "specs": specs,
    }


def analyze_project_inputs(
    project_type: str,
    description: str = "",
    door_quantity: Optional[int] = None,
    files: Optional[List[Tuple[str, bytes]]] = None,
) -> Dict[str, Any]:
    """
    Compute the actual door quantity and hardware specifications from:
      1. Explicit user-provided door_quantity (if > 0)
      2. Uploaded dataset files (.xlsx, .xls, .csv, .pdf, .txt, .json)
      3. Project description text
    Never falls back to a hardcoded number like 48.
    """
    explicit_qty = extract_positive_int(door_quantity)
    desc_specs = extract_specs_from_text(description or "")

    files_meta: List[Dict[str, Any]] = []
    dataset_qty_total = 0
    dataset_qty_found = False
    dataset_sources: List[str] = []
    combined_breakdown: List[Dict[str, Any]] = []
    merged_specs: Dict[str, Any] = {}

    for filename, raw in (files or []):
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        try:
            if ext in ("xlsx", "xls"):
                parsed = _parse_excel_bytes(raw, filename)
            elif ext == "csv":
                parsed = _parse_csv_bytes(raw, filename)
            elif ext == "pdf":
                parsed = _parse_pdf_bytes(raw, filename)
            elif ext in ("txt", "md", "json"):
                parsed = _parse_text_bytes(raw, filename)
            else:
                parsed = {
                    "filename": filename,
                    "pageCount": 1,
                    "detectedItemsCount": 0,
                    "calculatedDoorQuantity": None,
                    "itemBreakdown": [],
                    "specs": {},
                }
        except Exception as exc:
            parsed = {
                "filename": filename,
                "pageCount": 1,
                "detectedItemsCount": 0,
                "calculatedDoorQuantity": None,
                "itemBreakdown": [],
                "specs": {},
                "error": str(exc),
            }

        files_meta.append({
            "filename": parsed["filename"],
            "pageCount": parsed["pageCount"],
            "detectedItemsCount": parsed["detectedItemsCount"],
            "calculatedDoorQuantity": parsed["calculatedDoorQuantity"],
        })

        if parsed.get("calculatedDoorQuantity"):
            dataset_qty_total += int(parsed["calculatedDoorQuantity"])
            dataset_qty_found = True
            dataset_sources.append(filename)

        combined_breakdown.extend(parsed.get("itemBreakdown") or [])
        for k, v in (parsed.get("specs") or {}).items():
            if k != "door_quantity" and k not in merged_specs and v:
                merged_specs[k] = v

    # Description specs override/fill any remaining extracted specs
    for k, v in desc_specs.items():
        if k != "door_quantity" and v:
            merged_specs[k] = v

    # Determine authoritative door quantity (never 48 unless actually calculated as 48)
    calculated_qty: Optional[int] = None
    quantity_source = "Not Specified"
    if explicit_qty is not None:
        calculated_qty = explicit_qty
        quantity_source = "Project Input"
    elif dataset_qty_found and dataset_qty_total > 0:
        calculated_qty = dataset_qty_total
        quantity_source = f"Dataset ({', '.join(dataset_sources)})"
    elif desc_specs.get("door_quantity"):
        calculated_qty = int(desc_specs["door_quantity"])
        quantity_source = "Project Description"

    dataset_summary = {
        "calculated_door_quantity": calculated_qty,
        "quantity_source": quantity_source,
        "item_breakdown": combined_breakdown[:25],
        "files_analyzed": [f["filename"] for f in files_meta],
    }

    return {
        "project_type": project_type,
        "calculated_door_quantity": calculated_qty,
        "quantity_source": quantity_source,
        "extracted_specs": {
            "fireRating": merged_specs.get("fireRating"),
            "doorType": merged_specs.get("doorType"),
            "securityLevel": merged_specs.get("securityLevel"),
            "finish": merged_specs.get("finish"),
        },
        "dataset_summary": dataset_summary,
        "files_meta": files_meta,
    }
