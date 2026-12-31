"""
document_generator.py — Jinja2-based quotation document generator.
Produces a professional HTML quotation file. No AI credits needed.
"""
import os
import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional
from jinja2 import Environment, FileSystemLoader


TEMPLATES_DIR = Path(__file__).parent / "templates"
EXPORTS_DIR   = Path(__file__).parent / "exports" / "quotations"


def ensure_dirs():
    TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)


def generate_quotation_html(
    quotation_id: int,
    project_name: str,
    client_name: str,
    items: List[Dict[str, Any]],
    cost_summary: Dict[str, Any],
    prepared_by: str = "Mekatron System",
    notes: Optional[str] = None,
) -> Dict[str, str]:
    """
    Render quotation data into an HTML document using the Jinja2 template.

    Args:
        quotation_id:  ID of the quotation record.
        project_name:  Name of the project.
        client_name:   Customer/contractor name.
        items:         List of line items (product_name, sku, quantity, unit_price, margin, subtotal).
        cost_summary:  Dict with material_cost, labor, markup, total_price.
        prepared_by:   Name of the user/system generating the document.
        notes:         Optional additional notes to include.

    Returns:
        Dict with 'document_path' (absolute path) and 'preview_url'.
    """
    ensure_dirs()

    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    template = env.get_template("quotation.html.j2")

    context = {
        "quotation_id": quotation_id,
        "project_name": project_name,
        "client_name": client_name,
        "prepared_by": prepared_by,
        "date": datetime.date.today().strftime("%d %B %Y"),
        "items": items,
        "cost_summary": cost_summary,
        "notes": notes or "",
        "mekatron_version": "1.0.0",
    }

    rendered_html = template.render(**context)

    filename = f"quotation_{quotation_id}_{datetime.date.today().isoformat()}.html"
    output_path = EXPORTS_DIR / filename

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(rendered_html)

    return {
        "document_path": str(output_path.resolve()),
        "filename": filename,
        "preview_url": f"http://localhost:8000/api/quotations/{quotation_id}/preview",
    }


try:
    from fpdf import FPDF
except ImportError:
    FPDF = object  # type: ignore

class QuotationPDF(FPDF):
    def header(self):
        self.set_font("helvetica", "B", 20)
        self.set_text_color(41, 128, 185) # Blue
        self.cell(0, 10, "MEKATRON", border=0, align="L", new_x="LMARGIN", new_y="NEXT")
        self.set_font("helvetica", "I", 12)
        self.set_text_color(128, 128, 128)
        self.cell(0, 10, "Professional Quotation", border=0, align="L", new_x="LMARGIN", new_y="NEXT")
        self.ln(5)

    def footer(self):
        self.set_y(-15)
        self.set_font("helvetica", "I", 8)
        self.set_text_color(128, 128, 128)
        self.cell(0, 10, f"Page {self.page_no()}", align="C")

def sanitize(text: str) -> str:
    if not text:
        return ""
    text = str(text)
    replacements = {
        '—': '-', '–': '-', '•': '*', '“': '"', '”': '"', '‘': "'", '’': "'",
        '™': '(TM)', '©': '(c)', '®': '(R)', '…': '...'
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    # encode to ascii and decode back to remove any other unicode chars
    return text.encode('latin-1', 'replace').decode('latin-1')


def _copy_cell_style(src, dst):
    """Copy cell font, fill, border, alignment, and number format."""
    from copy import copy
    if src.has_style:
        dst.font = copy(src.font)
        dst.fill = copy(src.fill)
        dst.border = copy(src.border)
        dst.alignment = copy(src.alignment)
        dst.number_format = src.number_format


def _clear_cell(cell):
    """Clear cell value and visual styling."""
    from openpyxl.styles import PatternFill, Border
    cell.value = None
    cell.fill = PatternFill(fill_type=None)
    cell.border = Border()


def _postprocess_xlsx(xlsx_path: Path, template_path: Path, cached_values: Dict[str, Dict[str, float]]):
    """
    Post-process the openpyxl-saved .xlsx archive:
      1. Populate cached <v> values on formula cells so non-evaluating viewers
         read the exact calculated numbers alongside live Excel formulas.
      2. Restore the original template's drawings and media parts untouched
         (openpyxl re-serializes drawingML and duplicates media in ways that
         trigger Microsoft Excel's drawing repair dialog).
    """
    import zipfile
    import xml.etree.ElementTree as ET

    NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ET.register_namespace("", NS_MAIN)
    ET.register_namespace("r", NS_REL)

    # Read pristine drawing & media parts from the original template
    template_drawing_parts: Dict[str, bytes] = {}
    with zipfile.ZipFile(template_path, "r") as ztmpl:
        for name in ztmpl.namelist():
            if (
                name.startswith("xl/drawings/")
                or name.startswith("xl/media/")
            ):
                template_drawing_parts[name] = ztmpl.read(name)

    tmp_path = xlsx_path.with_suffix(".xlsx.tmp")
    with zipfile.ZipFile(xlsx_path, "r") as zin:
        # Map sheet name -> target worksheet XML path inside archive
        wb_xml = ET.fromstring(zin.read("xl/workbook.xml"))
        rels_xml = ET.fromstring(zin.read("xl/_rels/workbook.xml.rels"))
        rel_map = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in rels_xml
        }
        target_to_sheet = {}
        for sheet_el in wb_xml.findall(f".//{{{NS_MAIN}}}sheet"):
            name = sheet_el.attrib.get("name")
            rid = sheet_el.attrib.get(f"{{{NS_REL}}}id")
            target = rel_map.get(rid, "").lstrip("/")
            if target and not target.startswith("xl/"):
                target = f"xl/{target}"
            if name in cached_values and target:
                target_to_sheet[target] = name

        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                # Skip openpyxl-rewritten drawings/media; we copy pristine ones from template
                if item.filename.startswith("xl/drawings/") or item.filename.startswith("xl/media/"):
                    continue
                data = zin.read(item.filename)
                if item.filename in target_to_sheet:
                    sheet_name = target_to_sheet[item.filename]
                    cell_map = cached_values[sheet_name]
                    root = ET.fromstring(data)
                    for c_el in root.findall(f".//{{{NS_MAIN}}}c"):
                        ref = c_el.attrib.get("r")
                        if ref in cell_map and c_el.find(f"{{{NS_MAIN}}}f") is not None:
                            v_el = c_el.find(f"{{{NS_MAIN}}}v")
                            if v_el is None:
                                v_el = ET.SubElement(c_el, f"{{{NS_MAIN}}}v")
                            v_el.text = str(cell_map[ref])
                    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                zout.writestr(item, data)

            for name, data in template_drawing_parts.items():
                zout.writestr(name, data)

    tmp_path.replace(xlsx_path)


def generate_quotation_excel(
    quotation_ref: str,
    project_name: str,
    client_name: str,
    items: List[Dict[str, Any]],
    cost_summary: Dict[str, Any],
    prepared_by: str = "Mekatron System",
    notes: Optional[str] = None,
    matched_hardware_set: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """
    Generate a professional Excel quotation with 3 sheets, dynamically sized
    to match the current project's items and pricing summary.
    """
    ensure_dirs()
    import shutil
    import time
    import datetime
    from openpyxl import load_workbook

    # Use the East Coast Factory file as our template to preserve themes/logos/styles
    template_path = Path(__file__).parent / "East Coast Factory 01-MA Arena - RAL9005 Finish-Rev. 03.xlsx"

    filename = f"quotation_{quotation_ref}_{datetime.date.today().isoformat()}_{int(time.time())}.xlsx"
    output_path = EXPORTS_DIR / filename

    if not template_path.exists():
        return {"error": "Template file not found."}

    shutil.copy(template_path, output_path)
    wb = load_workbook(output_path)
    wb.calculation.calcMode = "auto"
    wb.calculation.fullCalcOnLoad = True

    # Strip orphaned external links and 12k+ stale defined names from the template
    # (none are referenced by the 3 quotation sheets, and openpyxl corrupts them on save)
    if hasattr(wb, "_external_links"):
        wb._external_links.clear()
    wb.defined_names.clear()
    for ws in wb.worksheets:
        ws.defined_names.clear()

    today = datetime.date.today()
    items_total = round(
        sum(float(it.get("quantity", 0) or 0) * float(it.get("unit_price", 0) or 0) for it in items),
        2,
    )

    material = float(cost_summary.get("material_cost", 0) or 0)
    labor = float(cost_summary.get("labor", 0) or 0)
    markup = float(cost_summary.get("markup", 0) or 0)
    raw_total = round(material + labor + markup, 2)
    total_val = raw_total if raw_total > 0 else items_total

    # Respect discount & tax from cost_summary (defaulting to 5% only when omitted)
    raw_disc_pct = cost_summary.get("discount_percent")
    raw_disc_amt = cost_summary.get("discount_amount")
    if raw_disc_amt is not None:
        discount = round(float(raw_disc_amt), 2)
        discount_pct = float(raw_disc_pct) if raw_disc_pct is not None else (
            round((discount / total_val) * 100, 4) if total_val else 0.0
        )
    elif raw_disc_pct is not None:
        discount_pct = float(raw_disc_pct)
        discount = round(total_val * discount_pct / 100.0, 2)
    else:
        discount_pct = 5.0
        discount = round(total_val * 0.05, 2)

    subtotal = round(total_val - discount, 2)

    raw_tax_pct = cost_summary.get("tax_percent")
    raw_tax_amt = cost_summary.get("tax_amount")
    if raw_tax_amt is not None:
        vat = round(float(raw_tax_amt), 2)
        tax_pct = float(raw_tax_pct) if raw_tax_pct is not None else (
            round((vat / subtotal) * 100, 4) if subtotal else 5.0
        )
    elif raw_tax_pct is not None:
        tax_pct = float(raw_tax_pct)
        vat = round(subtotal * tax_pct / 100.0, 2)
    else:
        tax_pct = 5.0
        vat = round(subtotal * 0.05, 2)

    net_total = round(subtotal + vat, 2)

    disc_label = f"{discount_pct:g}%"
    tax_label = f"{tax_pct:g}%"
    use_disc_formula = abs(round(total_val * discount_pct / 100.0, 2) - discount) < 0.01

    cached_values: Dict[str, Dict[str, float]] = {}

    # --- 1. COVER LETTER ---
    if "COVER LETTER" in wb.sheetnames:
        ws_cover = wb["COVER LETTER"]
        ws_cover["A4"] = f"REF.No.: {quotation_ref}"
        ws_cover["C4"] = None
        ws_cover["H4"] = f"Date: {today.strftime('%d.%m.%Y')}"

        ws_cover["B7"] = f"Mr. {client_name}"
        ws_cover["B8"] = "           Procurement Dept."
        ws_cover["B10"] = f"M/S. {client_name}"
        ws_cover["B11"] = None
        ws_cover["B12"] = None
        ws_cover["B13"] = None
        ws_cover["A15"] = f"Your ref.: Project Reference {quotation_ref}"
        ws_cover["B19"] = f"Ironmongery Quotation for {project_name}"

        ws_cover["B24"] = f"Discount - {disc_label}"
        ws_cover["B26"] = f"VAT - {tax_label}"

        ws_cover["D23"] = "='HWS - FOR ELIE '!G15"
        ws_cover["E23"] = None
        ws_cover["D24"] = f"=ROUND(D23*{discount_pct}/100, 2)" if use_disc_formula else discount
        ws_cover["D25"] = "=D23-D24"
        ws_cover["D26"] = f"=ROUND(D25*{tax_pct}/100, 2)"
        ws_cover["D27"] = "=D25+D26"

        cached_values["COVER LETTER"] = {
            "D23": total_val,
            "D24": discount,
            "D25": subtotal,
            "D26": vat,
            "D27": net_total,
        }

        valid_until = today + datetime.timedelta(days=30)
        ws_cover["B32"] = f"Validity : {valid_until.strftime('%b. %d, %Y')}"

    # --- 2. HWS SCHEDULE ---
    if "HWS - FOR ELIE " in wb.sheetnames:
        ws_hw = wb["HWS - FOR ELIE "]
        ws_hw["A3"] = f"PROJECT NAME: {project_name}"
        ws_hw["C3"] = None
        ws_hw["H3"] = f"DATE: {today.strftime('%d.%m.%Y')}"
        ws_hw["A4"] = f"REF.No.: {quotation_ref}"
        ws_hw["C4"] = None

        # Snapshot styles for item row (row 25) and # SETS row (row 30) before modifying rows
        hw_item_styles = [ws_hw.cell(25, c) for c in range(1, 9)]
        hw_item_height = ws_hw.row_dimensions[25].height
        from copy import copy as _copy
        hw_item_style_objs = [
            (_copy(cell.font), _copy(cell.fill), _copy(cell.border), _copy(cell.alignment), cell.number_format)
            for cell in hw_item_styles
        ]
        hw_sets_style_objs = [
            (_copy(ws_hw.cell(30, c).font), _copy(ws_hw.cell(30, c).fill), _copy(ws_hw.cell(30, c).border),
             _copy(ws_hw.cell(30, c).alignment), ws_hw.cell(30, c).number_format)
            for c in range(1, 9)
        ]
        hw_sets_height = ws_hw.row_dimensions[30].height

        # Unmerge any merged ranges in rows >= 25 (e.g. A30:E30 and leftover HW sets below)
        for rng in list(ws_hw.merged_cells.ranges):
            if rng.min_row >= 25:
                ws_hw.unmerge_cells(str(rng))

        # Clear all rows from 25 downward (removes truncated slots & leftover template sets 10, GMK/MK, AF, 11)
        old_hw_max = ws_hw.max_row
        for r in range(25, old_hw_max + 1):
            for c in range(1, 9):
                _clear_cell(ws_hw.cell(r, c))

        # Update Set #01 header & door row without leftover Martial Arts Arena data
        ws_hw["A18"] = "HARDWARE MAIN"
        ws_hw["A19"] = sanitize(f"{project_name} - HARDWARE MAIN (GENERATED PRODUCTS)")
        ws_hw["A22"] = "-"
        ws_hw["B22"] = "-"
        ws_hw["C22"] = sanitize(project_name)
        ws_hw["D22"] = "-"
        ws_hw["E22"] = "-"
        ws_hw["F22"] = "-"
        ws_hw["G22"] = "-"
        ws_hw["H22"] = 1

        def _apply_saved_style(cell, style_tuple):
            font, fill, border, alignment, num_fmt = style_tuple
            cell.font = _copy(font)
            cell.fill = _copy(fill)
            cell.border = _copy(border)
            cell.alignment = _copy(alignment)
            cell.number_format = num_fmt

        hw_cached: Dict[str, float] = {}
        start_row = 25
        for idx, item in enumerate(items):
            r = start_row + idx
            if hw_item_height is not None:
                ws_hw.row_dimensions[r].height = hw_item_height
            for c_idx in range(1, 9):
                _apply_saved_style(ws_hw.cell(r, c_idx), hw_item_style_objs[c_idx - 1])

            qty = item.get("quantity", 0) or 0
            up = float(item.get("unit_price", 0) or 0)
            line_total = round(qty * up, 2)
            ws_hw[f"A{r}"] = sanitize(str(item.get("category", "") or "Hardware"))
            ws_hw[f"B{r}"] = sanitize(str(item.get("sku", "")))
            ws_hw[f"C{r}"] = sanitize(str(item.get("product_name", "")))
            ws_hw[f"D{r}"] = sanitize(str(item.get("supplier_name", "") or "Mekatron"))
            ws_hw[f"E{r}"] = "Nos."
            ws_hw[f"F{r}"] = qty
            ws_hw[f"G{r}"] = up
            ws_hw[f"H{r}"] = f"=F{r}*G{r}"
            hw_cached[f"H{r}"] = line_total

        last_item_row = start_row + max(len(items), 1) - 1
        if not items:
            for c_idx in range(1, 9):
                _apply_saved_style(ws_hw.cell(start_row, c_idx), hw_item_style_objs[c_idx - 1])
            ws_hw[f"H{start_row}"] = 0

        sets_row = last_item_row + 1
        if hw_sets_height is not None:
            ws_hw.row_dimensions[sets_row].height = hw_sets_height
        for c_idx in range(1, 9):
            _apply_saved_style(ws_hw.cell(sets_row, c_idx), hw_sets_style_objs[c_idx - 1])
        ws_hw.merge_cells(f"A{sets_row}:E{sets_row}")
        ws_hw[f"A{sets_row}"] = "# SETS"
        ws_hw[f"F{sets_row}"] = 1
        ws_hw[f"G{sets_row}"] = f"=SUM(H{start_row}:H{last_item_row})"
        ws_hw[f"H{sets_row}"] = f"=F{sets_row}*G{sets_row}"

        # Populate Hardware Sets Summary table (rows 10-15) using live references to sets_row
        ws_hw["B10"] = 1
        ws_hw["C10"] = "HARDWARE MAIN"
        ws_hw["D10"] = f"=F{sets_row}"
        ws_hw["E10"] = f"=G{sets_row}"
        ws_hw["G10"] = "=D10*E10"

        for r in range(11, 15):
            for c in ["B", "C", "D", "E", "G"]:
                ws_hw[f"{c}{r}"] = None

        next_free_row = sets_row + 2
        hw2_total = 0.0
        if matched_hardware_set:
            # Append matched hardware set block right below HARDWARE MAIN
            hdr_r = next_free_row
            ws_hw.cell(hdr_r, 1, sanitize(str(matched_hardware_set.get("name", "Matched Hardware Set"))))
            ws_hw.cell(hdr_r + 1, 1, sanitize(str(matched_hardware_set.get("door_type", ""))))
            col_headers = ["ITEM", "ITEM CODE", "DESCRIPTION", "BRAND", "UNIT", "QTY", "UNIT PRICE", "TOTAL PRICE"]
            for c_idx, text_val in enumerate(col_headers, 1):
                cell = ws_hw.cell(hdr_r + 2, c_idx, text_val)
                _apply_saved_style(cell, hw_sets_style_objs[c_idx - 1])

            comps = matched_hardware_set.get("components") or []
            if not comps and matched_hardware_set.get("specifications"):
                comps = [
                    {"item": "Component", "item_code": "-", "description": part.strip(), "brand": "-", "unit": "Nos.", "qty": 1, "unit_price": 0.0}
                    for part in str(matched_hardware_set["specifications"]).split(";")
                    if part.strip()
                ]
            comp_start_r = hdr_r + 3
            comp_r = comp_start_r
            for comp in comps:
                if hw_item_height is not None:
                    ws_hw.row_dimensions[comp_r].height = hw_item_height
                for c_idx in range(1, 9):
                    _apply_saved_style(ws_hw.cell(comp_r, c_idx), hw_item_style_objs[c_idx - 1])
                if isinstance(comp, dict):
                    qty_val = comp.get("qty", 1) or 1
                    price_val = round(float(comp.get("unit_price", 0) or 0), 2)
                    line_val = round(qty_val * price_val, 2)
                    ws_hw.cell(comp_r, 1, sanitize(str(comp.get("item", "Component"))))
                    ws_hw.cell(comp_r, 2, sanitize(str(comp.get("item_code", "-"))))
                    ws_hw.cell(comp_r, 3, sanitize(str(comp.get("description", ""))))
                    ws_hw.cell(comp_r, 4, sanitize(str(comp.get("brand", "Mekatron"))))
                    ws_hw.cell(comp_r, 5, sanitize(str(comp.get("unit", "Nos."))))
                    ws_hw.cell(comp_r, 6, qty_val)
                    ws_hw.cell(comp_r, 7, price_val)
                    ws_hw.cell(comp_r, 8, f"=F{comp_r}*G{comp_r}")
                    hw_cached[f"H{comp_r}"] = line_val
                    hw2_total += line_val
                else:
                    ws_hw.cell(comp_r, 1, "Component")
                    ws_hw.cell(comp_r, 3, sanitize(str(comp)))
                    ws_hw.cell(comp_r, 5, "Nos.")
                    ws_hw.cell(comp_r, 6, 1)
                    ws_hw.cell(comp_r, 7, 0.0)
                    ws_hw.cell(comp_r, 8, f"=F{comp_r}*G{comp_r}")
                    hw_cached[f"H{comp_r}"] = 0.0
                comp_r += 1

            hw2_total = round(hw2_total, 2)
            hw2_last_r = max(comp_start_r, comp_r - 1)
            hw2_sets_r = comp_r
            if hw_sets_height is not None:
                ws_hw.row_dimensions[hw2_sets_r].height = hw_sets_height
            for c_idx in range(1, 9):
                _apply_saved_style(ws_hw.cell(hw2_sets_r, c_idx), hw_sets_style_objs[c_idx - 1])
            ws_hw.merge_cells(f"A{hw2_sets_r}:E{hw2_sets_r}")
            ws_hw[f"A{hw2_sets_r}"] = "# SETS"
            ws_hw[f"F{hw2_sets_r}"] = 1
            ws_hw[f"G{hw2_sets_r}"] = f"=SUM(H{comp_start_r}:H{hw2_last_r})"
            ws_hw[f"H{hw2_sets_r}"] = f"=F{hw2_sets_r}*G{hw2_sets_r}"
            hw_cached[f"G{hw2_sets_r}"] = hw2_total
            hw_cached[f"H{hw2_sets_r}"] = hw2_total

            ws_hw["B11"] = 2
            ws_hw["C11"] = sanitize(str(matched_hardware_set.get("name", "Matched Hardware Set")))
            ws_hw["D11"] = f"=F{hw2_sets_r}"
            ws_hw["E11"] = f"=G{hw2_sets_r}"
            ws_hw["G11"] = "=D11*E11"
            hw_cached["D11"] = 1
            hw_cached["E11"] = hw2_total
            hw_cached["G11"] = hw2_total

            next_free_row = hw2_sets_r + 1

        grand_hw_total = round(items_total + hw2_total, 2)
        ws_hw["C15"] = "TOTAL"
        ws_hw["D15"] = "=SUM(D10:D14)"
        ws_hw["G15"] = "=SUM(G10:G14)"

        hw_cached[f"G{sets_row}"] = items_total
        hw_cached[f"H{sets_row}"] = items_total
        hw_cached["D10"] = 1
        hw_cached["E10"] = items_total
        hw_cached["G10"] = items_total
        hw_cached["D15"] = 2 if matched_hardware_set else 1
        hw_cached["G15"] = grand_hw_total
        cached_values["HWS - FOR ELIE "] = hw_cached

        if "COVER LETTER" in wb.sheetnames and hw2_total > 0:
            new_disc = round(grand_hw_total * discount_pct / 100.0, 2) if use_disc_formula else discount
            new_sub = round(grand_hw_total - new_disc, 2)
            new_vat = round(new_sub * tax_pct / 100.0, 2)
            new_net = round(new_sub + new_vat, 2)
            cached_values["COVER LETTER"] = {
                "D23": grand_hw_total,
                "D24": new_disc,
                "D25": new_sub,
                "D26": new_vat,
                "D27": new_net,
            }

        if old_hw_max >= next_free_row:
            ws_hw.delete_rows(next_free_row, old_hw_max - next_free_row + 1)

    # --- 3. Sheet1 (Material Breakdown) ---
    if "Sheet1" in wb.sheetnames:
        ws_cost = wb["Sheet1"]
        ws_cost["A1"] = f"{project_name} - Material Breakdown"

        from copy import copy as _copy
        # Row 6 in the template has clean black non-strikethrough item styling
        # (rows 3-5 in the template had red strikethrough from superseded items)
        cost_item_style_objs = [
            (_copy(ws_cost.cell(6, c).font), _copy(ws_cost.cell(6, c).fill), _copy(ws_cost.cell(6, c).border),
             _copy(ws_cost.cell(6, c).alignment), ws_cost.cell(6, c).number_format)
            for c in range(1, 9)
        ]
        cost_item_height = ws_cost.row_dimensions[6].height
        cost_summary_style_objs = {}
        cost_summary_heights = {}
        for idx, tmpl_r in enumerate(range(15, 20)):
            cost_summary_heights[idx] = ws_cost.row_dimensions[tmpl_r].height
            cost_summary_style_objs[idx] = [
                (_copy(ws_cost.cell(tmpl_r, c).font), _copy(ws_cost.cell(tmpl_r, c).fill),
                 _copy(ws_cost.cell(tmpl_r, c).border), _copy(ws_cost.cell(tmpl_r, c).alignment),
                 ws_cost.cell(tmpl_r, c).number_format)
                for c in range(1, 9)
            ]

        # Unmerge everything below row 1 (summary merges & title stays intact)
        for rng in list(ws_cost.merged_cells.ranges):
            if rng.min_row >= 2:
                ws_cost.unmerge_cells(str(rng))

        # Clear unused internal cost/delivery headers & columns (I..N) and all rows >= 3
        old_cost_max = ws_cost.max_row
        old_cost_col_max = max(ws_cost.max_column, 14)
        for c in range(9, old_cost_col_max + 1):
            _clear_cell(ws_cost.cell(2, c))
        for r in range(3, old_cost_max + 1):
            for c in range(1, old_cost_col_max + 1):
                _clear_cell(ws_cost.cell(r, c))

        def _apply_cost_style(cell, style_tuple):
            font, fill, border, alignment, num_fmt = style_tuple
            cell.font = _copy(font)
            cell.fill = _copy(fill)
            cell.border = _copy(border)
            cell.alignment = _copy(alignment)
            cell.number_format = num_fmt

        cost_cached: Dict[str, float] = {}
        start_row = 3
        for idx, item in enumerate(items):
            r = start_row + idx
            if cost_item_height is not None:
                ws_cost.row_dimensions[r].height = cost_item_height
            for c_idx in range(1, 9):
                _apply_cost_style(ws_cost.cell(r, c_idx), cost_item_style_objs[c_idx - 1])

            qty = item.get("quantity", 0) or 0
            up = float(item.get("unit_price", 0) or 0)
            line_total = round(qty * up, 2)
            ws_cost[f"A{r}"] = idx + 1
            ws_cost[f"B{r}"] = sanitize(str(item.get("sku", "")))
            ws_cost[f"C{r}"] = sanitize(str(item.get("product_name", "")))
            ws_cost[f"D{r}"] = sanitize(str(item.get("supplier_name", "") or "Mekatron"))
            ws_cost[f"E{r}"] = "Nos."
            ws_cost[f"F{r}"] = qty
            ws_cost[f"G{r}"] = up
            ws_cost[f"H{r}"] = f"=F{r}*G{r}"
            cost_cached[f"H{r}"] = line_total

        last_item_row = start_row + max(len(items), 1) - 1
        sum_start = last_item_row + 1

        summary_defs = [
            ("Total Sale", f"=SUM(H{start_row}:H{last_item_row})", items_total),
            (f"Discount {disc_label}", f"=ROUND(G{sum_start}*{discount_pct}/100, 2)" if use_disc_formula else discount, discount),
            ("Sub-Total", f"=G{sum_start}-G{sum_start + 1}", subtotal),
            (f"VAT {tax_label}", f"=ROUND(G{sum_start + 2}*{tax_pct}/100, 2)", vat),
            ("NET Sale", f"=G{sum_start + 2}+G{sum_start + 3}", net_total),
        ]

        for idx, (label, val_or_formula, cached_num) in enumerate(summary_defs):
            r = sum_start + idx
            if cost_summary_heights[idx] is not None:
                ws_cost.row_dimensions[r].height = cost_summary_heights[idx]
            for c_idx in range(1, 9):
                _apply_cost_style(ws_cost.cell(r, c_idx), cost_summary_style_objs[idx][c_idx - 1])
            ws_cost.merge_cells(f"A{r}:B{r}")
            ws_cost.merge_cells(f"G{r}:H{r}")
            ws_cost[f"A{r}"] = label
            ws_cost[f"G{r}"] = val_or_formula
            if isinstance(val_or_formula, str) and val_or_formula.startswith("="):
                cost_cached[f"G{r}"] = cached_num

        cached_values["Sheet1"] = cost_cached

        last_summary_row = sum_start + len(summary_defs) - 1
        if old_cost_max > last_summary_row:
            ws_cost.delete_rows(last_summary_row + 1, old_cost_max - last_summary_row)

    wb.save(str(output_path))
    _postprocess_xlsx(output_path, template_path, cached_values)

    return {
        "document_path": str(output_path.resolve()),
        "filename": filename,
        "download_url": f"http://localhost:8000/api/quotations/{quotation_ref}/download-pdf",
    }
