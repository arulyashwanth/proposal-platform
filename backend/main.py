"""
main.py — Mekatron FastAPI Application
AI-Assisted Proposal Preparation System
"""
from fastapi import FastAPI, HTTPException, Depends, Query, UploadFile, File, Form
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
import datetime
import uvicorn
import os
from dotenv import load_dotenv

load_dotenv()

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload
from database import engine, get_db
import models
from pricing_engine import optimize_pricing, validate_requirements_against_template
from chains import generate_quotation_draft, get_openai_embeddings
from dataset_analyzer import analyze_project_inputs, extract_positive_int

from fastapi.middleware.cors import CORSMiddleware
from seed_mock_data import seed_database

# Ensure all tables exist on startup and seed if empty
try:
    models.Base.metadata.create_all(bind=engine)
    seed_database()
except Exception as e:
    print(f"[WARN] Startup DB init notice (server will still run): {e}")

app = FastAPI(
    title="Mekatron — AI-Assisted Proposal Preparation System",
    version="1.0.0",
    description=(
        "Backend API for Mekatron Proposal Platform with AED currency support, "
        "dynamic pricing margin optimizer, and automated quotation documents."
    ),
)

# Enable CORS for Next.js frontend (local dev and preview)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ═══════════════════════════════════════════════════════════════════════════════
# REQUEST / RESPONSE MODELS
# ═══════════════════════════════════════════════════════════════════════════════

class EnquiryCreate(BaseModel):
    project_type: str
    stage: str
    requirements: Dict[str, Any] = {}
    client_name: Optional[str] = None
    requirements_list: Optional[List[Dict[str, Any]]] = None
    dataset_summary: Optional[Dict[str, Any]] = None

class EnquiryRequirementsUpdate(BaseModel):
    estimated_door_quantity: Optional[int] = None
    requirements: Optional[List[Dict[str, Any]]] = None
    dataset_summary: Optional[Dict[str, Any]] = None

class QuotationGenerate(BaseModel):
    enquiry_id: int
    generate_type: str = "full"
    requirements: Optional[Dict[str, Any]] = None
    preferred_supplier_ids: Optional[List[int]] = None

class QuotationItemAdd(BaseModel):
    product_id: int
    quantity: int
    unit_price: float
    margin: float = 0.0

class PricingOptimize(BaseModel):
    items: List[Dict[str, Any]]   # [{product_id, quantity, supplier_id?}]
    margin_target: float = 0.20

class RequirementsValidate(BaseModel):
    project_type: str
    specifications: Dict[str, Any]

class SupplierCreate(BaseModel):
    name: str
    contact: Optional[str] = None

class SupplierPricingUpdate(BaseModel):
    supplier_id: int
    price_list_data: List[Dict[str, Any]]   # [{product_id, price, effective_date?}]

class ProductCreate(BaseModel):
    name: str
    sku: str
    category: str
    supplier_id: Optional[int] = None
    base_price: float = 0.00

class ProductUpdate(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    base_price: Optional[float] = None

class HardwareSetCreate(BaseModel):
    name: Optional[str] = None
    door_type: str = "Standard"
    specifications: Optional[str] = None
    category: str = "Commercial"

class DoorFormCreate(BaseModel):
    form_type: str
    door_set_id: Optional[int] = None
    specifications: Optional[str] = None
    json_config: Optional[Dict[str, Any]] = None

class ExportItem(BaseModel):
    product_name: str
    sku: str
    category: str
    quantity: int
    unit_price: float
    subtotal: float

class ExportCostSummary(BaseModel):
    material_cost: float
    labor: float = 0.0
    markup: float = 0.0
    total_price: float = 0.0
    discount_percent: Optional[float] = None
    discount_amount: Optional[float] = None
    tax_percent: Optional[float] = None
    tax_amount: Optional[float] = None

class ExportQuotation(BaseModel):
    reference_id: str
    project_name: str
    client_name: str
    items: List[ExportItem]
    cost_summary: ExportCostSummary
    notes: Optional[str] = None
    matched_hardware_set: Optional[Dict[str, Any]] = None

# ═══════════════════════════════════════════════════════════════════════════════
# HEALTH CHECK
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/", tags=["Health"])
async def root():
    return {
        "service": "Mekatron API",
        "version": "1.0.0",
        "status": "running",
        "ai_status": {
            "anthropic": "requires_credits",
            "openai_embeddings": "requires_credits",
            "pinecone_search": "sql_keyword_fallback_active",
        },
        "docs": "/docs",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# ENQUIRIES
# ═══════════════════════════════════════════════════════════════════════════════

def _resolve_door_count_from_dict(reqs: Optional[Dict[str, Any]]) -> Optional[int]:
    """Extract a positive integer door count from requirement dict keys without defaulting to 48."""
    if not isinstance(reqs, dict):
        return None
    for key in ("doorQuantity", "door_count", "estimatedDoorQuantity", "calculated_door_quantity", "total_doors"):
        qty = extract_positive_int(reqs.get(key))
        if qty is not None:
            return qty
    return None


def _upsert_project_metadata(
    db: Session,
    enquiry_id: int,
    estimated_door_quantity: Optional[int] = None,
    requirements_json: Optional[Any] = None,
    dataset_summary_json: Optional[Dict[str, Any]] = None,
):
    """Create or update ProjectMetadata for an enquiry."""
    try:
        meta = (
            db.query(models.ProjectMetadata)
            .filter(models.ProjectMetadata.enquiry_id == enquiry_id)
            .first()
        )
        if not meta:
            meta = models.ProjectMetadata(enquiry_id=enquiry_id)
            db.add(meta)
        if estimated_door_quantity is not None:
            meta.estimated_door_quantity = estimated_door_quantity
        if requirements_json is not None:
            meta.requirements_json = requirements_json
        if dataset_summary_json is not None:
            meta.dataset_summary_json = dataset_summary_json
        meta.updated_at = datetime.datetime.utcnow()
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"[WARN] Could not persist project metadata for enquiry {enquiry_id}: {exc}")


@app.post("/api/projects/analyze-inputs", tags=["Enquiries"])
async def analyze_project_inputs_endpoint(
    project_type: str = Form("Commercial"),
    description: str = Form(""),
    door_quantity: Optional[str] = Form(None),
    files: List[UploadFile] = File(default=[]),
):
    """
    Analyze uploaded project files (Excel, CSV, PDF, text) and description
    to calculate the actual door quantity and extract hardware specs.
    """
    file_tuples = []
    for f in files:
        content = await f.read()
        if f.filename:
            file_tuples.append((f.filename, content))

    explicit_qty = extract_positive_int(door_quantity)
    return analyze_project_inputs(
        project_type=project_type,
        description=description,
        door_quantity=explicit_qty,
        files=file_tuples,
    )


@app.post("/api/enquiries/create", tags=["Enquiries"])
async def create_enquiry(enquiry: EnquiryCreate, db: Session = Depends(get_db)):
    """Create a new project + enquiry record in Supabase."""
    new_project = models.Project(
        name=f"{enquiry.client_name or 'New'} — {enquiry.project_type} Project",
        type=enquiry.project_type,
        status="draft",
    )
    db.add(new_project)
    db.commit()
    db.refresh(new_project)

    new_enquiry = models.Enquiry(
        project_id=new_project.id,
        stage=enquiry.stage,
        entry_point="API",
        status="processing",
    )
    db.add(new_enquiry)
    db.commit()
    db.refresh(new_enquiry)

    door_qty = _resolve_door_count_from_dict(enquiry.requirements)
    reqs_payload = enquiry.requirements_list if enquiry.requirements_list is not None else enquiry.requirements
    _upsert_project_metadata(
        db,
        enquiry_id=new_enquiry.id,
        estimated_door_quantity=door_qty,
        requirements_json=reqs_payload,
        dataset_summary_json=enquiry.dataset_summary,
    )

    return {
        "project_id": new_project.id,
        "enquiry_id": new_enquiry.id,
        "project_name": new_project.name,
        "estimated_door_quantity": door_qty,
        "processing_status": "saved_to_supabase",
    }


@app.put("/api/enquiries/{enquiry_id}/requirements", tags=["Enquiries"])
async def update_enquiry_requirements(
    enquiry_id: int,
    payload: EnquiryRequirementsUpdate,
    db: Session = Depends(get_db),
):
    """Persist updated requirements and estimated door quantity for an enquiry."""
    enquiry = db.query(models.Enquiry).filter(models.Enquiry.id == enquiry_id).first()
    if not enquiry:
        raise HTTPException(status_code=404, detail="Enquiry not found")

    qty = extract_positive_int(payload.estimated_door_quantity)
    if qty is None and payload.requirements:
        for req_item in payload.requirements:
            if isinstance(req_item, dict) and req_item.get("key") in ("doorQuantity", "door_count"):
                qty = extract_positive_int(req_item.get("value"))
                if qty is not None:
                    break

    _upsert_project_metadata(
        db,
        enquiry_id=enquiry_id,
        estimated_door_quantity=qty,
        requirements_json=payload.requirements,
        dataset_summary_json=payload.dataset_summary,
    )
    return {"enquiry_id": enquiry_id, "estimated_door_quantity": qty, "status": "updated"}


@app.get("/api/enquiries", tags=["Enquiries"])
async def list_enquiries(
    status: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """List all enquiries with project and latest quotation summaries."""
    query = db.query(models.Enquiry).options(
        joinedload(models.Enquiry.project),
        joinedload(models.Enquiry.quotations).joinedload(models.Quotation.cost_summary),
        joinedload(models.Enquiry.quotations).joinedload(models.Quotation.items).joinedload(models.QuotationItem.product).joinedload(models.Product.supplier),
    )
    if status:
        query = query.filter(models.Enquiry.status == status)
    enquiries = query.order_by(models.Enquiry.id.desc()).all()

    meta_map: Dict[int, models.ProjectMetadata] = {}
    try:
        enquiry_ids = [e.id for e in enquiries]
        if enquiry_ids:
            metas = (
                db.query(models.ProjectMetadata)
                .filter(models.ProjectMetadata.enquiry_id.in_(enquiry_ids))
                .all()
            )
            meta_map = {m.enquiry_id: m for m in metas}
    except Exception:
        meta_map = {}

    out = []
    for e in enquiries:
        latest_q = max(e.quotations, key=lambda q: q.id) if e.quotations else None
        q_items = []
        if latest_q:
            for item in latest_q.items:
                q_items.append({
                    "id": item.id,
                    "product_id": item.product_id,
                    "product_name": item.product.name if item.product else "",
                    "sku": item.product.sku if item.product else "",
                    "supplier_id": item.product.supplier_id if item.product else None,
                    "supplier_name": item.product.supplier.name if item.product and item.product.supplier else "Supplier",
                    "quantity": item.quantity or 1,
                    "unit_price": float(item.unit_price or 0),
                })

        meta = meta_map.get(e.id)
        est_qty = meta.estimated_door_quantity if meta and meta.estimated_door_quantity else None
        if est_qty is None and q_items:
            non_hinge_qtys = [
                it["quantity"]
                for it in q_items
                if "hinge" not in (it.get("product_name") or "").lower() and (it.get("quantity") or 0) > 0
            ]
            if non_hinge_qtys:
                est_qty = non_hinge_qtys[0]

        out.append({
            "id": e.id,
            "project_id": e.project_id,
            "project_name": e.project.name if e.project else None,
            "project_type": e.project.type if e.project else "Commercial",
            "project_status": e.project.status if e.project else "draft",
            "created_at": str(e.project.created_at) if e.project and e.project.created_at else None,
            "stage": e.stage,
            "entry_point": e.entry_point,
            "status": e.status,
            "estimated_door_quantity": est_qty,
            "requirements": meta.requirements_json if meta else None,
            "dataset_summary": meta.dataset_summary_json if meta else None,
            "latest_quotation": {
                "id": latest_q.id,
                "draft_status": latest_q.draft_status,
                "user_approved": latest_q.user_approved,
                "total_price": float(latest_q.cost_summary.total_price) if latest_q and latest_q.cost_summary and latest_q.cost_summary.total_price else 0.0,
                "items": q_items,
            } if latest_q else None,
        })
    return out


@app.get("/api/enquiries/{enquiry_id}", tags=["Enquiries"])
async def get_enquiry(enquiry_id: int, db: Session = Depends(get_db)):
    """Get a single enquiry by ID."""
    enquiry = db.query(models.Enquiry).filter(models.Enquiry.id == enquiry_id).first()
    if not enquiry:
        raise HTTPException(status_code=404, detail="Enquiry not found")
    return {
        "id": enquiry.id,
        "project_id": enquiry.project_id,
        "project_name": enquiry.project.name if enquiry.project else None,
        "stage": enquiry.stage,
        "status": enquiry.status,
        "quotations": [{"id": q.id, "draft_status": q.draft_status} for q in enquiry.quotations],
    }


@app.delete("/api/enquiries/{enquiry_id}", tags=["Enquiries"])
async def delete_enquiry(enquiry_id: int, db: Session = Depends(get_db)):
    """Delete an enquiry, its quotations/cost summaries, and its parent project."""
    enquiry = db.query(models.Enquiry).filter(models.Enquiry.id == enquiry_id).first()
    if not enquiry:
        raise HTTPException(status_code=404, detail="Enquiry not found")

    project_id = enquiry.project_id
    db.query(models.ProjectMetadata).filter(models.ProjectMetadata.enquiry_id == enquiry_id).delete()
    for q in list(enquiry.quotations):
        db.query(models.CostSummary).filter(models.CostSummary.quotation_id == q.id).delete()
        db.query(models.QuotationItem).filter(models.QuotationItem.quotation_id == q.id).delete()
        db.delete(q)

    db.delete(enquiry)
    if project_id:
        proj = db.query(models.Project).filter(models.Project.id == project_id).first()
        if proj:
            db.delete(proj)
    db.commit()
    return {"deleted": True, "enquiry_id": enquiry_id}


# ═══════════════════════════════════════════════════════════════════════════════
# QUOTATIONS
# ═══════════════════════════════════════════════════════════════════════════════

@app.post("/api/quotations/generate", tags=["Quotations"])
async def generate_quotation(req: QuotationGenerate, db: Session = Depends(get_db)):
    """
    AI-powered quotation draft generation via Claude (Anthropic).
    Returns graceful 'ai_status: unavailable' if credits are exhausted.
    A quotation record is always created in the DB regardless.
    """
    enquiry = db.query(models.Enquiry).filter(models.Enquiry.id == req.enquiry_id).first()
    if not enquiry:
        raise HTTPException(status_code=404, detail="Enquiry not found")

    # Always create a quotation record
    new_quotation = models.Quotation(enquiry_id=req.enquiry_id, draft_status="ai_pending")
    db.add(new_quotation)
    db.commit()
    db.refresh(new_quotation)

    # Fetch real products (with supplier eager-loaded) and filter by preferred suppliers if specified
    prod_query = (
        db.query(models.Product)
        .options(joinedload(models.Product.supplier))
        .filter(models.Product.base_price > 0)
    )
    if req.preferred_supplier_ids:
        prod_query = prod_query.filter(models.Product.supplier_id.in_(req.preferred_supplier_ids))
    all_products = prod_query.order_by(models.Product.id).all()
    if not all_products:
        fallback_q = db.query(models.Product).options(joinedload(models.Product.supplier))
        if req.preferred_supplier_ids:
            fallback_q = fallback_q.filter(models.Product.supplier_id.in_(req.preferred_supplier_ids))
        all_products = fallback_q.all()

    # Round-robin across suppliers so AI/fallback gets varied real hardware items
    by_supplier: Dict[int, list] = {}
    for p in all_products:
        by_supplier.setdefault(p.supplier_id or 0, []).append(p)
    diversified = []
    buckets = list(by_supplier.values())
    idx_b = 0
    while len(diversified) < 60 and any(buckets):
        b = buckets[idx_b % len(buckets)]
        if b:
            diversified.append(b.pop(0))
        else:
            buckets.pop(idx_b % len(buckets))
            continue
        idx_b += 1

    available_products = [
        {
            "id": p.id,
            "name": p.name,
            "sku": p.sku,
            "category": p.category or "Architectural Hardware",
            "supplier_id": p.supplier_id,
            "supplier_name": p.supplier.name if p.supplier else "Supplier",
            "price": float(p.base_price or 0),
        }
        for p in diversified
    ]

    # Attempt AI generation (gracefully handles credit errors)
    project_type = enquiry.project.type if enquiry.project else "General"
    reqs = req.requirements or {}

    meta = None
    try:
        meta = (
            db.query(models.ProjectMetadata)
            .filter(models.ProjectMetadata.enquiry_id == req.enquiry_id)
            .first()
        )
    except Exception:
        meta = None

    door_count = _resolve_door_count_from_dict(reqs)
    if door_count is None and meta:
        door_count = meta.estimated_door_quantity
        if door_count is None and isinstance(meta.requirements_json, dict):
            door_count = _resolve_door_count_from_dict(meta.requirements_json)

    dataset_summary = reqs.get("datasetSummary") or reqs.get("dataset_summary")
    if dataset_summary is None and meta and meta.dataset_summary_json:
        dataset_summary = meta.dataset_summary_json
    if isinstance(dataset_summary, dict) and door_count is not None:
        dataset_summary = {**dataset_summary, "calculated_door_quantity": door_count}

    customer_specs: Dict[str, Any] = {"budget": "standard"}
    if door_count is not None:
        customer_specs["door_count"] = door_count
    if dataset_summary is not None:
        customer_specs["dataset_summary"] = dataset_summary

    ai_result = generate_quotation_draft(
        project_type=project_type,
        hardware_requirements={
            "door_type": reqs.get("doorType", "Main Entry"),
            "fire_rating": reqs.get("fireRating", "120 minutes"),
            "security_level": reqs.get("securityLevel", "High"),
            "finish": reqs.get("finish", "Stainless Steel"),
        },
        customer_specs=customer_specs,
        available_products=available_products,
    )

    status = "ai_draft" if ai_result.get("ai_status") == "success" else "manual_required"
    new_quotation.draft_status = status

    if status == "ai_draft":
        enriched_selection = []
        prod_by_id = {p.id: p for p in all_products}
        for item in ai_result.get("product_selection", []):
            prod_name = str(item.get("product_name", "")).lower()
            prod_id = item.get("id") or item.get("product_id")

            # Fuzzy match by name if AI omitted ID
            if not prod_id or prod_id not in prod_by_id:
                prod_id = None
                for p in all_products:
                    if p.name and (p.name.lower() in prod_name or prod_name in p.name.lower()):
                        prod_id = p.id
                        break

            if not prod_id and diversified:
                prod_id = diversified[0].id

            if prod_id and prod_id in prod_by_id:
                db_prod = prod_by_id[prod_id]
                qty = max(1, int(item.get("quantity", 1)))
                db_price = float(db_prod.base_price or 0.0)
                unit_price = db_price if db_price > 0 else float(item.get("unit_price", 0.0))

                new_item = models.QuotationItem(
                    quotation_id=new_quotation.id,
                    product_id=prod_id,
                    quantity=qty,
                    unit_price=unit_price,
                    margin=0.20,
                )
                db.add(new_item)
                enriched_selection.append({
                    "product_id": db_prod.id,
                    "product_name": db_prod.name,
                    "sku": db_prod.sku,
                    "category": db_prod.category or "Architectural Hardware",
                    "supplier_id": db_prod.supplier_id,
                    "supplier_name": db_prod.supplier.name if db_prod.supplier else "Supplier",
                    "quantity": qty,
                    "unit_price": unit_price,
                    "subtotal": round(qty * unit_price, 2),
                })

        if enriched_selection:
            ai_result["product_selection"] = enriched_selection
            mat_cost = round(sum(float(it["subtotal"]) for it in enriched_selection), 2)
            total_qty = sum(int(it["quantity"]) for it in enriched_selection)
            labor_cost = round(total_qty * 15.0, 2)
            overhead_cost = round(mat_cost * 0.05, 2)
            markup_cost = round(mat_cost * 0.20, 2)
            total_price = round(mat_cost + labor_cost + overhead_cost, 2)
            ai_result["pricing"] = {
                "material_cost": mat_cost,
                "labor_cost": labor_cost,
                "markup": markup_cost,
                "total_price": total_price,
                "currency": "AED",
            }

        # Save cost summary to the database using authoritative catalog totals
        pricing = ai_result.get("pricing", {})
        cs = models.CostSummary(
            quotation_id=new_quotation.id,
            material_cost=float(pricing.get("material_cost", pricing.get("material_subtotal", 0))),
            labor=float(pricing.get("labor_cost", pricing.get("labor", 0))),
            markup=float(pricing.get("markup", pricing.get("miscellaneous_fees", 0))),
            total_price=float(pricing.get("total", pricing.get("total_price", 0)))
        )
        db.add(cs)

    db.commit()

    return {
        "quotation_id": new_quotation.id,
        "enquiry_id": req.enquiry_id,
        "draft_status": status,
        "quotation_draft": ai_result,
        "editable_fields": ["margin", "quantities", "unit_price"],
        "next_step": (
            f"POST /api/quotations/{new_quotation.id}/items to add line items manually"
            if status == "manual_required" else
            "Review AI draft, then GET /api/quotations/{id}/download-pdf to see it"
        ),
    }


@app.get("/api/quotations/{quotation_id}", tags=["Quotations"])
async def get_quotation(quotation_id: int, db: Session = Depends(get_db)):
    """Retrieve a quotation with its line items and cost summary."""
    q = db.query(models.Quotation).filter(models.Quotation.id == quotation_id).first()
    if not q:
        raise HTTPException(status_code=404, detail="Quotation not found")

    items = []
    for item in q.items:
        items.append({
            "id": item.id,
            "product_id": item.product_id,
            "product_name": item.product.name if item.product else None,
            "sku": item.product.sku if item.product else None,
            "category": item.product.category if item.product else None,
            "quantity": item.quantity,
            "unit_price": float(item.unit_price) if item.unit_price else 0.0,
            "margin": float(item.margin) if item.margin else 0.0,
            "subtotal": float(item.unit_price or 0) * (item.quantity or 0),
        })

    summary = None
    if q.cost_summary:
        cs = q.cost_summary
        summary = {
            "material_cost": float(cs.material_cost or 0),
            "labor": float(cs.labor or 0),
            "markup": float(cs.markup or 0),
            "total_price": float(cs.total_price or 0),
        }

    return {
        "id": q.id,
        "enquiry_id": q.enquiry_id,
        "draft_status": q.draft_status,
        "generated_at": str(q.generated_at),
        "user_approved": q.user_approved,
        "items": items,
        "cost_summary": summary,
    }


@app.post("/api/quotations/{quotation_id}/items", tags=["Quotations"])
async def add_quotation_item(
    quotation_id: int,
    item: QuotationItemAdd,
    db: Session = Depends(get_db),
):
    """Add a line item to an existing quotation."""
    q = db.query(models.Quotation).filter(models.Quotation.id == quotation_id).first()
    if not q:
        raise HTTPException(status_code=404, detail="Quotation not found")

    product = db.query(models.Product).filter(models.Product.id == item.product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail=f"Product {item.product_id} not found")

    new_item = models.QuotationItem(
        quotation_id=quotation_id,
        product_id=item.product_id,
        quantity=item.quantity,
        unit_price=item.unit_price,
        margin=item.margin,
    )
    db.add(new_item)
    db.commit()
    db.refresh(new_item)

    # Recalculate cost summary
    _recalculate_cost_summary(db, quotation_id)

    return {
        "item_id": new_item.id,
        "quotation_id": quotation_id,
        "product_name": product.name,
        "sku": product.sku,
        "quantity": item.quantity,
        "unit_price": item.unit_price,
        "subtotal": item.unit_price * item.quantity,
    }


@app.get("/api/quotations/{quotation_id}/preview", tags=["Quotations"])
async def preview_quotation(quotation_id: str, db: Session = Depends(get_db)):
    """Generate and serve the HTML quotation document."""
    from document_generator import generate_quotation_html

    if quotation_id.lower() == "latest":
        q = db.query(models.Quotation).order_by(models.Quotation.id.desc()).first()
    elif quotation_id.lower().startswith("enquiry_"):
        eid = int(quotation_id.split("_")[1])
        q = db.query(models.Quotation).filter(models.Quotation.enquiry_id == eid).order_by(models.Quotation.id.desc()).first()
    else:
        q = db.query(models.Quotation).filter(models.Quotation.id == int(quotation_id)).first()

    if not q:
        raise HTTPException(status_code=404, detail="Quotation not found")

    quotation_id_int = q.id
    project_name = q.enquiry.project.name if q.enquiry and q.enquiry.project else "Unnamed Project"

    items = []
    for it in q.items:
        items.append({
            "product_name": it.product.name if it.product else f"Product #{it.product_id}",
            "sku": it.product.sku if it.product else "",
            "category": it.product.category if it.product else "",
            "quantity": it.quantity or 0,
            "unit_price": float(it.unit_price or 0),
            "margin": float(it.margin or 0),
            "subtotal": float(it.unit_price or 0) * (it.quantity or 0),
        })

    cs = q.cost_summary
    cost_summary = {
        "material_cost": float(cs.material_cost or 0) if cs else 0,
        "labor":         float(cs.labor or 0) if cs else 0,
        "markup":        float(cs.markup or 0) if cs else 0,
        "total_price":   float(cs.total_price or 0) if cs else 0,
    }

    doc = generate_quotation_html(
        quotation_id=quotation_id_int,
        project_name=project_name,
        client_name="Valued Client",
        items=items,
        cost_summary=cost_summary,
    )

    return FileResponse(
        path=doc["document_path"],
        media_type="text/html",
        filename=doc["filename"],
    )


@app.get("/api/quotations/{quotation_id}/download-pdf", tags=["Quotations"])
async def download_quotation_pdf(quotation_id: str, db: Session = Depends(get_db)):
    """Generate and serve an Excel quotation document (originally PDF)."""
    from document_generator import generate_quotation_excel

    if quotation_id.lower() == "latest":
        q = db.query(models.Quotation).order_by(models.Quotation.id.desc()).first()
    elif quotation_id.lower().startswith("enquiry_"):
        eid = int(quotation_id.split("_")[1])
        q = db.query(models.Quotation).filter(models.Quotation.enquiry_id == eid).order_by(models.Quotation.id.desc()).first()
    else:
        q = db.query(models.Quotation).filter(models.Quotation.id == int(quotation_id)).first()
        
    if not q:
        raise HTTPException(status_code=404, detail="Quotation not found")
    
    # ensure we pass an int to the generator
    quotation_id_int = q.id


    project_name = q.enquiry.project.name if q.enquiry and q.enquiry.project else "Unnamed Project"

    items = []
    for it in q.items:
        items.append({
            "product_name": it.product.name if it.product else f"Product #{it.product_id}",
            "sku": it.product.sku if it.product else "",
            "category": it.product.category if it.product else "",
            "quantity": it.quantity or 0,
            "unit_price": float(it.unit_price or 0),
            "margin": float(it.margin or 0),
            "subtotal": float(it.unit_price or 0) * (it.quantity or 0),
        })

    cs = q.cost_summary
    cost_summary = {
        "material_cost": float(cs.material_cost or 0) if cs else 0,
        "labor":         float(cs.labor or 0) if cs else 0,
        "markup":        float(cs.markup or 0) if cs else 0,
        "total_price":   float(cs.total_price or 0) if cs else 0,
    }

    doc = generate_quotation_excel(
        quotation_ref=str(quotation_id_int),
        project_name=project_name,
        client_name="Valued Client",
        items=items,
        cost_summary=cost_summary,
    )

    return FileResponse(
        path=doc["document_path"],
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=doc["filename"],
    )

@app.post("/api/quotations/export-excel", tags=["Quotations"])
async def export_quotation_excel(req: ExportQuotation, db: Session = Depends(get_db)):
    """Generate Excel directly from frontend state to ensure 100% match."""
    from document_generator import generate_quotation_excel

    matched_hw = dict(req.matched_hardware_set) if req.matched_hardware_set else None
    if matched_hw and not matched_hw.get("components"):
        spec_text = str(matched_hw.get("specifications") or "")
        # Pull structured components + unit prices from the base template set in hardware_sets
        all_hw = db.query(models.HardwareSet).all()
        for hw in all_hw:
            if hw.name and hw.name in spec_text and hw.name != matched_hw.get("name"):
                # Read JSONB components column directly via SQLAlchemy text query
                from sqlalchemy import text as _sa_text
                row = db.execute(
                    _sa_text("SELECT components FROM hardware_sets WHERE id = :id"),
                    {"id": hw.id},
                ).fetchone()
                if row and row[0]:
                    matched_hw["components"] = row[0]
                    break

    doc = generate_quotation_excel(
        quotation_ref=req.reference_id,
        project_name=req.project_name,
        client_name=req.client_name,
        items=[it.dict() for it in req.items],
        cost_summary=req.cost_summary.dict(),
        notes=req.notes,
        matched_hardware_set=matched_hw,
    )

    return FileResponse(
        path=doc["document_path"],
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=doc["filename"],
    )

@app.post("/api/quotations/optimize-pricing", tags=["Quotations"])
async def optimize_pricing_endpoint(req: PricingOptimize, db: Session = Depends(get_db)):
    """
    Pure-math pricing optimizer — no AI needed.
    Given a list of items and a target margin, returns optimized sell prices and cost breakdown.
    """
    result = optimize_pricing(db, req.items, req.margin_target)
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# PRODUCTS
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/api/products", tags=["Products"])
async def list_products(
    category: Optional[str] = None,
    supplier_id: Optional[int] = None,
    limit: Optional[int] = None,
    offset: int = 0,
    db: Session = Depends(get_db),
):
    """List products with optional filters (eager-loaded supplier)."""
    query = db.query(models.Product).options(joinedload(models.Product.supplier))
    if category:
        query = query.filter(models.Product.category.ilike(f"%{category}%"))
    if supplier_id:
        query = query.filter(models.Product.supplier_id == supplier_id)
    query = query.order_by(models.Product.id)
    if offset:
        query = query.offset(offset)
    if limit:
        query = query.limit(limit)
    products = query.all()
    return [
        {
            "id": p.id,
            "name": p.name,
            "sku": p.sku,
            "category": p.category or "Architectural Hardware",
            "supplier_id": p.supplier_id,
            "supplier_name": p.supplier.name if p.supplier else None,
            "base_price": float(p.base_price) if p.base_price else 0.0,
        }
        for p in products
    ]


@app.post("/api/products", tags=["Products"])
async def create_product(product: ProductCreate, db: Session = Depends(get_db)):
    """Create a new product."""
    existing = db.query(models.Product).filter(models.Product.sku == product.sku).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"Product with SKU '{product.sku}' already exists (id={existing.id})")

    new_product = models.Product(
        name=product.name,
        sku=product.sku,
        category=product.category,
        supplier_id=product.supplier_id,
        base_price=product.base_price,
    )
    db.add(new_product)
    db.commit()
    db.refresh(new_product)
    return {"id": new_product.id, "name": new_product.name, "sku": new_product.sku}


@app.get("/api/products/search", tags=["Products"])
async def search_products(
    query: str,
    project_type: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """
    Semantic product search.
    Uses Pinecone + OpenAI embeddings when credits available.
    Falls back to SQL keyword search automatically.
    """
    embeddings = get_openai_embeddings()

    if embeddings is not None:
        # ── AI PATH: Pinecone semantic search ──
        try:
            from langchain_pinecone import PineconeVectorStore
            vectorstore = PineconeVectorStore(
                index_name="products",
                embedding=embeddings,
                namespace="products",
            )
            filter_dict = {"type": project_type} if project_type else None
            results = vectorstore.similarity_search(query, k=5, filter=filter_dict)
            matched_products = [
                {"content": doc.page_content, "metadata": doc.metadata, "source": "pinecone"}
                for doc in results
            ]
            return {"matched_products": matched_products, "search_mode": "semantic_pinecone", "status": "success"}
        except Exception:
            pass  # Fall through to SQL fallback

    # ── FALLBACK PATH: SQL keyword search ──
    sql_query = db.query(models.Product).options(joinedload(models.Product.supplier)).filter(
        models.Product.name.ilike(f"%{query}%") |
        models.Product.category.ilike(f"%{query}%") |
        models.Product.sku.ilike(f"%{query}%")
    )
    if project_type:
        sql_query = sql_query.filter(models.Product.category.ilike(f"%{project_type}%"))

    products = sql_query.limit(25).all()
    matched_products = [
        {
            "content": f"{p.name} — {p.category or 'Hardware'} (SKU: {p.sku})",
            "metadata": {
                "product_id": p.id,
                "name": p.name,
                "sku": p.sku,
                "category": p.category or "Architectural Hardware",
                "base_price": float(p.base_price) if p.base_price else 0.0,
                "supplier_id": p.supplier_id,
                "supplier_name": p.supplier.name if p.supplier else None,
            },
            "source": "sql_keyword_fallback",
        }
        for p in products
    ]
    return {
        "matched_products": matched_products,
        "search_mode": "sql_keyword_fallback",
        "status": "success",
        "note": "Semantic search unavailable -- OpenAI credits exhausted. Using keyword search.",
    }


@app.get("/api/products/{product_id}", tags=["Products"])
async def get_product(product_id: int, db: Session = Depends(get_db)):
    """Get a single product by ID."""
    p = db.query(models.Product).filter(models.Product.id == product_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Product not found")
    return {
        "id": p.id,
        "name": p.name,
        "sku": p.sku,
        "category": p.category,
        "supplier_id": p.supplier_id,
        "supplier_name": p.supplier.name if p.supplier else None,
        "base_price": float(p.base_price) if p.base_price else 0.0,
        "price_history": [
            {
                "supplier_id": pl.supplier_id,
                "price": float(pl.price),
                "effective_date": str(pl.effective_date),
            }
            for pl in p.price_lists
        ],
    }


@app.put("/api/products/{product_id}", tags=["Products"])
async def update_product(product_id: int, update: ProductUpdate, db: Session = Depends(get_db)):
    """Update product fields."""
    p = db.query(models.Product).filter(models.Product.id == product_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Product not found")
    if update.name is not None:
        p.name = update.name
    if update.category is not None:
        p.category = update.category
    if update.base_price is not None:
        p.base_price = update.base_price
    db.commit()
    db.refresh(p)
    return {"id": p.id, "name": p.name, "category": p.category, "base_price": float(p.base_price or 0)}




# ═══════════════════════════════════════════════════════════════════════════════
# SUPPLIERS
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/api/suppliers", tags=["Suppliers"])
async def list_suppliers(db: Session = Depends(get_db)):
    """List all suppliers with aggregated product counts and latest effective date."""
    prod_counts = dict(
        db.query(models.Product.supplier_id, func.count(models.Product.id))
        .group_by(models.Product.supplier_id)
        .all()
    )
    latest_dates = dict(
        db.query(models.SupplierPriceList.supplier_id, func.max(models.SupplierPriceList.effective_date))
        .group_by(models.SupplierPriceList.supplier_id)
        .all()
    )
    suppliers = db.query(models.Supplier).order_by(models.Supplier.id).all()
    return [
        {
            "id": s.id,
            "name": s.name,
            "contact": s.contact,
            "product_count": prod_counts.get(s.id, 0),
            "latest_effective_date": str(latest_dates[s.id]) if latest_dates.get(s.id) else None,
        }
        for s in suppliers
    ]


@app.get("/api/libraries/documents", tags=["Knowledge"])
async def list_knowledge_documents():
    """Return real supplier price list documents ingested from backend/DATA."""
    import json
    import datetime as dt
    from pathlib import Path

    data_dir = Path(__file__).resolve().parent / "DATA"
    report_path = data_dir / "extract_report.json"
    report_map = {}
    if report_path.exists():
        try:
            report_data = json.loads(report_path.read_text(encoding="utf-8"))
            for sup_name, info in report_data.items():
                for f in info.get("files", []):
                    report_map[(sup_name, f.get("file"))] = f
        except Exception:
            pass

    docs = []
    if data_dir.exists():
        for sup_dir in sorted(d for d in data_dir.iterdir() if d.is_dir()):
            for fp in sorted(sup_dir.iterdir()):
                if not fp.is_file():
                    continue
                stat = fp.stat()
                rep = report_map.get((sup_dir.name, fp.name), {})
                rows_count = rep.get("rows_inserted", 0)
                status = "Processed" if rep.get("status") == "ok" and rows_count > 0 else (
                    "Skipped" if rep.get("status") == "skipped" else "Indexed (0 rows)"
                )
                docs.append({
                    "id": f"{sup_dir.name}/{fp.name}",
                    "filename": fp.name,
                    "supplier": sup_dir.name,
                    "type": fp.suffix.lstrip(".").upper(),
                    "category": "Supplier Price Lists",
                    "size": stat.st_size,
                    "uploadDate": dt.date.fromtimestamp(stat.st_mtime).isoformat(),
                    "status": status,
                    "rowsExtracted": rows_count,
                })
    return {"documents": docs, "count": len(docs)}


@app.post("/api/suppliers", tags=["Suppliers"])
async def create_supplier(supplier: SupplierCreate, db: Session = Depends(get_db)):
    """Create a new supplier."""
    new_supplier = models.Supplier(name=supplier.name, contact=supplier.contact)
    db.add(new_supplier)
    db.commit()
    db.refresh(new_supplier)
    return {"id": new_supplier.id, "name": new_supplier.name}


@app.post("/api/libraries/supplier-pricing/update", tags=["Suppliers"])
async def update_supplier_pricing(req: SupplierPricingUpdate, db: Session = Depends(get_db)):
    """
    Upsert supplier price list entries.
    Each entry in price_list_data: {product_id, price, effective_date (optional)}.
    """
    import datetime as dt

    upserted = 0
    errors = []

    for entry in req.price_list_data:
        product_id = entry.get("product_id")
        price = entry.get("price")
        effective_date_str = entry.get("effective_date")

        if product_id is None or price is None:
            errors.append(f"Skipped entry — missing product_id or price: {entry}")
            continue

        effective_date = (
            dt.date.fromisoformat(effective_date_str)
            if effective_date_str
            else dt.date.today()
        )

        # Check for existing entry on same date
        existing = (
            db.query(models.SupplierPriceList)
            .filter(
                models.SupplierPriceList.supplier_id == req.supplier_id,
                models.SupplierPriceList.product_id == product_id,
                models.SupplierPriceList.effective_date == effective_date,
            )
            .first()
        )
        if existing:
            existing.price = price
        else:
            db.add(models.SupplierPriceList(
                supplier_id=req.supplier_id,
                product_id=product_id,
                price=price,
                effective_date=effective_date,
            ))
        upserted += 1

    db.commit()
    return {
        "update_status": "success",
        "affected_rows": upserted,
        "errors": errors,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# HARDWARE SETS & DOOR FORMS LIBRARY
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/api/hardware-sets", tags=["Hardware Library"])
async def list_hardware_sets(
    category: Optional[str] = None,
    door_type: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """List all hardware sets."""
    query = db.query(models.HardwareSet)
    if category:
        query = query.filter(models.HardwareSet.category.ilike(f"%{category}%"))
    if door_type:
        query = query.filter(models.HardwareSet.door_type.ilike(f"%{door_type}%"))
    hw_sets = query.order_by(models.HardwareSet.id).all()
    return [
        {
            "id": h.id,
            "name": h.name,
            "door_type": h.door_type,
            "category": h.category,
            "specifications": h.specifications,
        }
        for h in hw_sets
    ]


@app.post("/api/hardware-sets", tags=["Hardware Library"])
async def create_hardware_set(hw: HardwareSetCreate, db: Session = Depends(get_db)):
    """Create a new hardware set. If name is not provided, automatically names it 'Hardware set #{THE SET NUMBER}'."""
    from hardware_set_matcher import get_next_hardware_set_name
    set_name = hw.name if hw.name and hw.name.strip() else get_next_hardware_set_name(db)
    new_hw = models.HardwareSet(
        name=set_name,
        door_type=hw.door_type,
        specifications=hw.specifications,
        category=hw.category,
    )
    db.add(new_hw)
    db.commit()
    db.refresh(new_hw)
    return {
        "id": new_hw.id,
        "name": new_hw.name,
        "door_type": new_hw.door_type,
        "specifications": new_hw.specifications,
        "category": new_hw.category,
    }


class HardwareSetMatchRequest(BaseModel):
    project_type: str
    specifications: Dict[str, Any]


@app.post("/api/hardware-sets/match", tags=["Hardware Library"])
async def match_hardware_sets_endpoint(req: HardwareSetMatchRequest, db: Session = Depends(get_db)):
    """
    Score all hardware sets against project requirements and return:
    - exact_matches (score >= 70): can be used as-is
    - closest_match (best below 70): needs customisation
    - customisation_plan: what components to add/remove
    """
    from hardware_set_matcher import match_hardware_sets
    return match_hardware_sets(db, req.project_type, req.specifications)


@app.get("/api/libraries/door-sets", tags=["Hardware Library"])
async def get_door_sets(
    filter_type: Optional[str] = None,
    project_type: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Retrieve door form configurations from the library."""
    query = db.query(models.DoorFormsLibrary)
    if filter_type:
        query = query.filter(models.DoorFormsLibrary.form_type.ilike(f"%{filter_type}%"))
    forms = query.order_by(models.DoorFormsLibrary.id).all()
    return {
        "door_forms": [
            {
                "id": f.id,
                "form_type": f.form_type,
                "door_set_id": f.door_set_id,
                "specifications": f.specifications,
                "json_config": f.json_config,
            }
            for f in forms
        ],
        "count": len(forms),
    }


@app.post("/api/libraries/door-sets", tags=["Hardware Library"])
async def create_door_form(form: DoorFormCreate, db: Session = Depends(get_db)):
    """Add a new door form to the library."""
    new_form = models.DoorFormsLibrary(
        form_type=form.form_type,
        door_set_id=form.door_set_id,
        specifications=form.specifications,
        json_config=form.json_config,
    )
    db.add(new_form)
    db.commit()
    db.refresh(new_form)
    return {"id": new_form.id, "form_type": new_form.form_type}


# ═══════════════════════════════════════════════════════════════════════════════
# REQUIREMENTS VALIDATION
# ═══════════════════════════════════════════════════════════════════════════════

@app.post("/api/requirements/validate", tags=["Requirements"])
async def validate_requirements(req: RequirementsValidate, db: Session = Depends(get_db)):
    """
    Rule-based requirements validator.
    Checks specifications against the requirements_templates table. No AI needed.
    """
    result = validate_requirements_against_template(db, req.project_type, req.specifications)
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# INTERNAL HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

def _recalculate_cost_summary(db: Session, quotation_id: int):
    """Recalculate and upsert cost_summary for a quotation after items change."""
    items = (
        db.query(models.QuotationItem)
        .filter(models.QuotationItem.quotation_id == quotation_id)
        .all()
    )
    total_material = sum((float(i.unit_price or 0) * (i.quantity or 0)) for i in items)
    total_qty = sum(i.quantity or 0 for i in items)
    labor = total_qty * 15.0       # AED 15 labor per unit
    overhead = total_material * 0.05
    avg_margin = (
        sum(float(i.margin or 0) for i in items) / len(items) if items else 0.0
    )
    total = total_material + labor + overhead

    cs = (
        db.query(models.CostSummary)
        .filter(models.CostSummary.quotation_id == quotation_id)
        .first()
    )
    if cs:
        cs.material_cost = total_material
        cs.labor = labor
        cs.markup = avg_margin
        cs.total_price = total
    else:
        db.add(models.CostSummary(
            quotation_id=quotation_id,
            material_cost=total_material,
            labor=labor,
            markup=avg_margin,
            total_price=total,
        ))
    db.commit()


# ═══════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
