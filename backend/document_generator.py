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


def generate_quotation_excel(
    quotation_ref: str,
    project_name: str,
    client_name: str,
    items: List[Dict[str, Any]],
    cost_summary: Dict[str, Any],
    prepared_by: str = "Mekatron System",
    notes: Optional[str] = None,
) -> Dict[str, str]:
    """
    Generate a professional Excel quotation with 4 sheets.
    """
    ensure_dirs()
    import shutil
    from openpyxl import load_workbook
    from pathlib import Path
    import time
    import datetime

    # Use the East Coast Factory file as our template to preserve all themes/logos/styles perfectly
    template_path = Path(__file__).parent / "East Coast Factory 01-MA Arena - RAL9005 Finish-Rev. 03.xlsx"
    
    filename = f"quotation_{quotation_ref}_{datetime.date.today().isoformat()}_{int(time.time())}.xlsx"
    output_path = EXPORTS_DIR / filename
    
    if not template_path.exists():
        # Fallback if template is missing
        return {"error": "Template file not found."}
        
    shutil.copy(template_path, output_path)
    wb = load_workbook(output_path)
    
    material = cost_summary.get("material_cost", 0)
    markup = cost_summary.get("markup", 0)
    total_val = material + markup
    discount = total_val * 0.05
    subtotal = total_val - discount
    vat = subtotal * 0.05
    net_total = subtotal + vat

    # --- 1. COVER LETTER ---
    if "COVER LETTER" in wb.sheetnames:
        ws_cover = wb["COVER LETTER"]
        ws_cover["C4"] = f"REF.No.: {quotation_ref}"
        ws_cover["H4"] = f"Date: {datetime.date.today().strftime('%d.%m.%Y')}"
        ws_cover["B7"] = f"Mr. {client_name}"
        ws_cover["B10"] = f"M/S. {client_name}"
        ws_cover["B19"] = f"Ironmongery Quotation for {project_name}"
        
        ws_cover["D23"] = total_val
        ws_cover["D24"] = discount
        ws_cover["D25"] = subtotal
        ws_cover["D26"] = vat
        ws_cover["D27"] = net_total

    # --- 2. HWS SCHEDULE ---
    if "HWS - FOR ELIE " in wb.sheetnames:
        ws_hw = wb["HWS - FOR ELIE "]
        ws_hw["C3"] = f"PROJECT NAME: {project_name}"
        ws_hw["H3"] = f"DATE: {datetime.date.today().strftime('%d.%m.%Y')}"
        ws_hw["C4"] = f"REF.No.: {quotation_ref}"
        
        # We will just clear rows 10-14 in the summary table and write our summary
        # Then we could ideally inject rows for hardware sets.
        # Since generating complex merged ranges is hard, we will populate the first HW set.
        ws_hw["C10"] = "HARDWARE SET - MAIN"
        ws_hw["D10"] = 1
        ws_hw["E10"] = total_val
        ws_hw["G10"] = total_val
        
        # Clear other summary rows
        for r in range(11, 15):
            for c in ["B", "C", "D", "E", "G"]:
                ws_hw[f"{c}{r}"] = ""
                
        ws_hw["D15"] = 1
        ws_hw["G15"] = total_val
        
        # Populate the first HW Set table (row 25 onwards in template)
        start_row = 25
        for idx, item in enumerate(items):
            r = start_row + idx
            if r > 29: break # Only 5 slots in template before the total row
            qty = item.get("quantity", 0)
            up = float(item.get("unit_price", 0))
            ws_hw[f"A{r}"] = sanitize(str(item.get("category", "")))
            ws_hw[f"B{r}"] = sanitize(str(item.get("sku", "")))
            ws_hw[f"C{r}"] = sanitize(str(item.get("product_name", "")))
            ws_hw[f"D{r}"] = "Mekatron"
            ws_hw[f"E{r}"] = "Nos."
            ws_hw[f"F{r}"] = qty
            ws_hw[f"G{r}"] = up
            ws_hw[f"H{r}"] = qty * up
            
        ws_hw["G30"] = total_val
        ws_hw["H30"] = total_val

    # --- 3. Sheet1 (Costing Breakdown) ---
    if "Sheet1" in wb.sheetnames:
        ws_cost = wb["Sheet1"]
        ws_cost["A1"] = f"{project_name} - Material Breakdown"
        
        start_row = 3
        for idx, item in enumerate(items):
            r = start_row + idx
            if r > 14: break
            qty = item.get("quantity", 0)
            up = float(item.get("unit_price", 0))
            ws_cost[f"A{r}"] = idx + 1
            ws_cost[f"B{r}"] = sanitize(str(item.get("sku", "")))
            ws_cost[f"C{r}"] = sanitize(str(item.get("product_name", "")))
            ws_cost[f"D{r}"] = "Mekatron"
            ws_cost[f"E{r}"] = "Nos."
            ws_cost[f"F{r}"] = qty
            ws_cost[f"G{r}"] = up
            ws_cost[f"H{r}"] = qty * up
            
        ws_cost["G15"] = total_val
        ws_cost["G16"] = discount
        ws_cost["G17"] = subtotal
        ws_cost["G18"] = vat
        ws_cost["G19"] = net_total
        
    wb.save(str(output_path))
    
    return {
        "document_path": str(output_path.resolve()),
        "filename": filename,
        "download_url": f"http://localhost:8000/api/quotations/{quotation_ref}/download-pdf",
    }
