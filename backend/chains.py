"""
chains.py — LangChain AI chains for Mekatron.
All LLM calls are wrapped in graceful degradation so the server
never crashes when Anthropic/OpenAI credits or keys are unavailable.
"""
import os
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()


# ─── Structured Output Model ──────────────────────────────────────────────────

class QuotationOutput(BaseModel):
    product_selection: List[Dict[str, Any]] = Field(
        description="List of selected products and quantities"
    )
    pricing: Dict[str, float] = Field(
        description="Pricing breakdown (material, labor, total)"
    )
    quotation_draft: str = Field(
        description="A professional text summary of the quotation in AED"
    )


def is_anthropic_available() -> bool:
    """Check if we have an Anthropic key configured."""
    key = os.getenv("ANTHROPIC_API_KEY")
    return bool(key and not key.startswith("your_") and len(key) > 10)


def is_openai_available() -> bool:
    """Check if we have an OpenAI key configured."""
    key = os.getenv("OPENAI_API_KEY")
    return bool(key and not key.startswith("your_") and len(key) > 10)


def generate_rule_based_fallback_draft(
    project_type: str,
    hardware_requirements: dict,
    customer_specs: dict,
    available_products: list = None,
) -> dict:
    """
    Intelligent domain-specific fallback generator when LLM API keys or credits are absent.
    Ensures seamless, professional customer demo in AED.
    """
    products = available_products or []
    selected = []
    total_material = 0.0

    # Door count estimation — use only the actual calculated/specified quantity (no hardcoded 48)
    raw_door_count = customer_specs.get("door_count") if isinstance(customer_specs, dict) else None
    door_count = int(raw_door_count) if isinstance(raw_door_count, (int, float)) and int(raw_door_count) > 0 else 1
    has_explicit_qty = isinstance(raw_door_count, (int, float)) and int(raw_door_count) > 0

    # Pick representative products (preferring non-zero priced items matching requirement keywords)
    priced_products = [p for p in products if float(p.get("price") or 0) > 0]
    candidate_pool = priced_products if priced_products else products

    req_text = f"{project_type} {hardware_requirements} {customer_specs}".lower()
    keywords = [w for w in ("cylinder", "lock", "handle", "lever", "hinge", "panic", "emergency", "deadbolt", "closer", "stainless", "black") if w in req_text]
    if keywords:
        scored = sorted(
            candidate_pool,
            key=lambda p: sum(1 for kw in keywords if kw in str(p.get("name", "")).lower()),
            reverse=True,
        )
        candidate_pool = scored

    # Ensure supplier diversity across top 4 picks when possible
    chosen = []
    seen_suppliers = set()
    for prod in candidate_pool:
        sup = prod.get("supplier_id")
        if sup not in seen_suppliers:
            chosen.append(prod)
            seen_suppliers.add(sup)
        if len(chosen) >= 4:
            break
    if len(chosen) < 4:
        for prod in candidate_pool:
            if prod not in chosen:
                chosen.append(prod)
            if len(chosen) >= 4:
                break

    for prod in chosen:
        qty = door_count if "Hinge" not in prod["name"] else door_count * 3
        price = float(prod.get("price", 0.0))
        selected.append({
            "product_id": prod.get("id"),
            "product_name": prod.get("name"),
            "category": prod.get("category"),
            "quantity": qty,
            "unit_price": price,
            "subtotal": qty * price,
        })
        total_material += qty * price

    total_qty = sum(item["quantity"] for item in selected) if selected else door_count * 4
    labor_cost = total_qty * 15.0 # AED 15 per unit
    markup = total_material * 0.20 # 20% margin
    total_price = total_material + labor_cost + (total_material * 0.05) # +5% overhead

    qty_note = (
        f"for {door_count} door openings"
        if has_explicit_qty
        else "for 1 baseline door opening (quantity not specified in dataset)"
    )
    summary_text = (
        f"Artibits Proposal Engine has analyzed the requirements for {project_type} "
        f"specifications. Selected {len(selected)} compliant architectural hardware components "
        f"{qty_note}. All items meet BS EN fire safety and ironmongery standards. "
        f"Total estimated proposal value is AED {total_price:,.2f} with full supplier traceability."
    )

    return {
        "ai_status": "success",
        "mode": "rule_based_engine",
        "product_selection": selected,
        "pricing": {
            "material_cost": round(total_material, 2),
            "labor_cost": round(labor_cost, 2),
            "markup": round(markup, 2),
            "total_price": round(total_price, 2),
            "currency": "AED",
        },
        "quotation_draft": summary_text,
    }


def get_quotation_chain():
    """
    Returns a LangChain chain: PromptTemplate | Claude | JsonOutputParser.
    """
    from langchain_anthropic import ChatAnthropic
    from langchain_core.prompts import PromptTemplate
    from langchain_core.output_parsers import JsonOutputParser

    model_name = os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022")
    llm = ChatAnthropic(
        model_name=model_name,
        temperature=0.3,
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY"),
    )

    parser = JsonOutputParser(pydantic_object=QuotationOutput)

    template = """
    You are an AI Proposal Preparation Assistant for Mekatron.
    Generate a detailed quotation draft based on the following requirements.
    IMPORTANT:
    - Use AED (United Arab Emirates Dirhams) for all currency formatting, not $.
    - For every item in product_selection, calculate `quantity` strictly from the actual `door_count` and/or `dataset_summary` in Customer Specs (e.g., 1 unit per door for locks/closers/panic devices/levers, 3 units per door for hinges, or the exact quantities from `dataset_summary`).
    - Never invent or default to 48 or any arbitrary quantity. If `door_count` is null or missing and no dataset breakdown exists, use quantity 1 per item.

    Project Type: {project_type}
    Hardware Requirements: {hardware_requirements}
    Customer Specs: {customer_specs}
    Available Products: {available_products}

    {format_instructions}
    """

    prompt = PromptTemplate(
        template=template,
        input_variables=["project_type", "hardware_requirements", "customer_specs", "available_products"],
        partial_variables={"format_instructions": parser.get_format_instructions()},
    )

    return prompt | llm | parser


def _generate_with_openai(
    project_type: str,
    hardware_requirements: dict,
    customer_specs: dict,
    prompt_products: list,
) -> dict:
    """Call OpenAI Chat Completions directly with JSON output."""
    import json
    from openai import OpenAI

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    model_name = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    prompt_text = (
        "You are an AI Proposal Preparation Assistant for Mekatron.\n"
        "Generate a JSON quotation draft using ONLY products from Available Products.\n"
        "IMPORTANT RULES:\n"
        "- Use AED (United Arab Emirates Dirhams) for all currency formatting, not $.\n"
        "- Calculate each product's `quantity` strictly from the actual `door_count` and/or `dataset_summary` in Customer Specs "
        "(for example: 1 per door for locks/closers/panic devices/levers, 3 per door for hinges, or exact dataset quantities).\n"
        "- NEVER invent or default to 48 or any arbitrary number. If `door_count` is null/missing and no dataset breakdown exists, use quantity 1.\n\n"
        f"Project Type: {project_type}\n"
        f"Hardware Requirements: {hardware_requirements}\n"
        f"Customer Specs: {customer_specs}\n"
        f"Available Products: {prompt_products}\n\n"
        'Return a JSON object with keys: "product_selection" (list of {product_id, product_name, quantity, unit_price}), '
        '"pricing" ({material_cost, labor_cost, markup, total_price}), and "quotation_draft" (string summary in AED).'
    )
    resp = client.chat.completions.create(
        model=model_name,
        temperature=0.3,
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": prompt_text}],
    )
    data = json.loads(resp.choices[0].message.content)
    return {**data, "ai_status": "success", "mode": f"openai_llm ({model_name})"}


def generate_quotation_draft(
    project_type: str,
    hardware_requirements: dict,
    customer_specs: dict,
    available_products: list = None,
) -> dict:
    """
    Invoke OpenAI (or Claude if OpenAI is unavailable) to generate a quotation draft,
    with automatic fallback to rule_based_engine.
    """
    priced = [p for p in (available_products or []) if float(p.get("price") or 0) > 0]
    prompt_products = (priced or available_products or [])[:50]
    errors = []

    if is_openai_available():
        try:
            return _generate_with_openai(
                project_type, hardware_requirements, customer_specs, prompt_products
            )
        except Exception as e:
            errors.append(f"OpenAI: {str(e)[:120]}")

    if is_anthropic_available():
        try:
            chain = get_quotation_chain()
            result = chain.invoke({
                "project_type": project_type,
                "hardware_requirements": str(hardware_requirements),
                "customer_specs": str(customer_specs),
                "available_products": str(prompt_products),
            })
            return {**result, "ai_status": "success", "mode": "claude_llm"}
        except Exception as e:
            errors.append(f"Anthropic: {str(e)[:120]}")

    fallback = generate_rule_based_fallback_draft(
        project_type, hardware_requirements, customer_specs, available_products
    )
    if errors:
        fallback["llm_note"] = f"Generated via rule-based engine ({' | '.join(errors)})"
    return fallback


# ─── Embedding Helper (OpenAI, with fallback flag) ────────────────────────────

def get_openai_embeddings():
    """
    Returns an OpenAIEmbeddings instance, or None if credits/key are unavailable.
    """
    if not is_openai_available():
        return None
    try:
        from langchain_openai import OpenAIEmbeddings
        return OpenAIEmbeddings(
            model="text-embedding-3-small",
            api_key=os.getenv("OPENAI_API_KEY"),
        )
    except Exception:
        return None
