"""
hardware_set_matcher.py — Hardware Set Matching Engine for Mekatron.

Given extracted project requirements (project_type + specifications dict),
this engine scores every hardware set in the database and returns:
  - exact_matches: sets with score >= 70 (directly usable)
  - closest_match: the best scoring set below 70 (needs customisation)
  - customisation_plan: what to add / remove to bring closest_match to spec
  - all_scored: full ranked list for transparency

No AI credits required — pure keyword/rule-based scoring.
"""
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session
import models


# --- Component Keyword Map ---
# Maps requirement key/value patterns to expected hardware component terms.
REQUIREMENT_TO_COMPONENTS = {
    "60min":  ["fire-rated", "60 min", "60min", "fire door", "intumescent"],
    "90min":  ["fire-rated", "90 min", "90min", "fire door", "intumescent"],
    "120min": ["fire-rated", "120 min", "120min", "fire door", "intumescent"],
    "high":         ["mortise lock", "mortise", "high security", "grade 1", "deadbolt"],
    "medium":       ["lever set", "lever", "standard lock"],
    "low":          ["lever", "knob", "passage"],
    "main entry":   ["mortise lock", "closer", "panic bar", "3 hinges"],
    "interior":     ["lever set", "2 hinges"],
    "fire exit":    ["panic bar", "fire-rated", "closer", "3 hinges"],
    "front door":   ["deadbolt", "lever", "3 hinges"],
    "double leaf":  ["coordinator", "flush bolts", "meeting stile"],
    "sliding":      ["floor spring", "patch fitting"],
    "glass":        ["patch fitting", "floor spring", "pull handle"],
    "self-closing": ["closer", "floor spring", "overhead closer"],
    "closer":       ["closer", "floor spring"],
    "satin stainless": ["satin stainless", "sss", "stainless steel"],
    "polished chrome":  ["polished chrome", "cp"],
    "matt black":       ["matt black", "ral9005"],
    "pvd gold":         ["pvd gold", "gold"],
    "panic":       ["panic bar", "panic device", "push bar", "emergency exit"],
    "emergency":   ["panic bar", "emergency exit"],
    "commercial":  ["commercial", "mortise", "closer", "panic"],
    "residential": ["residential", "lever", "deadbolt"],
    "healthcare":  ["ligature resistant", "closer", "lever", "privacy"],
    "education":   ["closer", "lever set", "deadbolt"],
}

SPEC_COMPONENT_KEYWORDS = [
    "mortise lock", "mortise", "lever set", "lever", "deadbolt", "knob",
    "closer", "floor spring", "overhead closer",
    "hinge", "hinges",
    "panic bar", "panic device", "push bar",
    "coordinator", "flush bolts",
    "pull handle", "patch fitting",
    "surface bolt", "cabin hook",
    "electric strike", "electromagnetic",
    "access control",
    "fire-rated", "intumescent", "fire door",
    "sss", "stainless steel", "chrome", "matt black",
]


def _score_hardware_set(hw, project_type, specifications, required_components):
    score = 0
    reasons = []
    spec_text = (hw.specifications or "").lower()

    if hw.category and project_type.lower() in hw.category.lower():
        score += 40
        reasons.append(f"Category '{hw.category}' matches project type '{project_type}'")

    door_type_req = (
        specifications.get("door_type") or
        specifications.get("doorType") or
        specifications.get("door_form") or ""
    ).lower()
    hw_door = (hw.door_type or "").lower()

    if door_type_req and hw_door:
        if door_type_req in hw_door or hw_door in door_type_req:
            score += 30
            reasons.append(f"Door type '{hw.door_type}' matches requirement '{door_type_req}'")
        elif any(word in hw_door for word in door_type_req.split()):
            score += 15
            reasons.append(f"Partial door type match: '{hw.door_type}'")

    component_hits = []
    for comp in required_components:
        if comp.lower() in spec_text:
            component_hits.append(comp)
            score += 3
    if component_hits:
        reasons.append(f"Components found in spec: {', '.join(component_hits)}")

    score = min(score, 100)

    return {
        "id": hw.id,
        "name": hw.name,
        "door_type": hw.door_type,
        "category": hw.category,
        "specifications": hw.specifications,
        "score": score,
        "match_pct": score,
        "is_exact_match": score >= 70,
        "reasons": reasons,
        "component_hits": component_hits,
    }


def _resolve_required_components(project_type, specifications):
    components = set()
    for term in REQUIREMENT_TO_COMPONENTS.get(project_type.lower(), []):
        components.add(term)
    for key, value in specifications.items():
        val_str = str(value).lower().strip() if value else ""
        key_str = key.lower().strip()
        for pattern, comps in REQUIREMENT_TO_COMPONENTS.items():
            if pattern in val_str or pattern in key_str:
                for c in comps:
                    components.add(c)
    return list(components)


def _build_customisation_plan(hw, required_components):
    spec_text = (hw.get("specifications") or "").lower()
    add = []
    for comp in required_components:
        if comp.lower() not in spec_text:
            add.append(comp)
    remove = []
    for kw in SPEC_COMPONENT_KEYWORDS:
        if kw in spec_text:
            covered = any(kw in rc.lower() or rc.lower() in kw for rc in required_components)
            if not covered:
                remove.append(kw)
    rationale_parts = []
    if add:
        rationale_parts.append(f"Add {len(add)} component(s) to meet spec: {', '.join(add)}")
    if remove:
        rationale_parts.append(f"Review {len(remove)} component(s) not required: {', '.join(remove)}")
    if not add and not remove:
        rationale_parts.append("Minor adjustments only — set is near-spec.")
    return {"add": add, "remove": remove, "rationale": ". ".join(rationale_parts)}


def get_next_hardware_set_name(db: Session) -> str:
    """Generate the next standardized name: 'Hardware set #{THE SET NUMBER}' (e.g. Hardware set #05)."""
    import re
    all_sets = db.query(models.HardwareSet).all()
    numbers = []
    for s in all_sets:
        m = re.search(r'Hardware\s+set\s+#?\s*(\d+)', s.name or '', re.IGNORECASE)
        if m:
            numbers.append(int(m.group(1)))
    next_num = (max(numbers) + 1) if numbers else (len(all_sets) + 1)
    return f"Hardware set #{next_num:02d}"


def create_hybrid_hardware_set(db: Session, project_type: str, specifications: Dict[str, Any], closest_match: Dict[str, Any], customisation_plan: Dict[str, Any]) -> Dict[str, Any]:
    """
    Creates a new hybrid hardware set and pushes it to the database
    under the name 'Hardware set #{THE SET NUMBER}'.
    """
    add_comps = customisation_plan.get("add", [])
    base_spec = closest_match.get("specifications") or ""
    door_type = (
        specifications.get("door_type") or
        specifications.get("doorType") or
        specifications.get("door_form") or
        closest_match.get("door_type") or
        "Standard Commercial"
    )
    add_str = f" + Additions: {', '.join(add_comps)}" if add_comps else ""
    hybrid_spec = f"Hybrid adaptation of {closest_match['name']}: {base_spec}{add_str} (Engineered for {project_type})"
    
    # Check if an identical hybrid set already exists to avoid redundant inserts
    existing = db.query(models.HardwareSet).filter(
        models.HardwareSet.specifications == hybrid_spec
    ).first()
    
    if existing:
        return {
            "id": existing.id,
            "name": existing.name,
            "door_type": existing.door_type,
            "specifications": existing.specifications,
            "category": existing.category,
            "is_new": False,
        }
    
    set_name = get_next_hardware_set_name(db)
    new_hw = models.HardwareSet(
        name=set_name,
        door_type=door_type,
        specifications=hybrid_spec,
        category=project_type,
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
        "is_new": True,
    }


def match_hardware_sets(db, project_type, specifications):
    all_hw = db.query(models.HardwareSet).all()
    if not all_hw:
        return {"exact_matches": [], "closest_match": None, "customisation_plan": None, "hybrid_set": None, "all_scored": [], "message": "No hardware sets found in the database."}

    required_components = _resolve_required_components(project_type, specifications)
    scored = []
    for hw in all_hw:
        result = _score_hardware_set(hw, project_type, specifications, required_components)
        scored.append(result)
    scored.sort(key=lambda x: x["score"], reverse=True)

    exact_matches = [s for s in scored if s["is_exact_match"]]
    below_threshold = [s for s in scored if not s["is_exact_match"]]
    closest_match = below_threshold[0] if below_threshold and not exact_matches else None
    customisation_plan = None
    hybrid_set = None

    if closest_match:
        customisation_plan = _build_customisation_plan(closest_match, required_components)
        # Automatically generate and persist hybrid hardware set to DB
        hybrid_set = create_hybrid_hardware_set(db, project_type, specifications, closest_match, customisation_plan)

    return {
        "exact_matches": exact_matches,
        "closest_match": closest_match,
        "customisation_plan": customisation_plan,
        "hybrid_set": hybrid_set,
        "required_components": required_components,
        "all_scored": scored,
        "summary": (
            f"{len(exact_matches)} exact match(es) found for {project_type} project."
            if exact_matches else
            f"No exact match. Created hybrid set '{hybrid_set['name']}' based on '{closest_match['name']}'."
            if hybrid_set else
            "No hardware sets available."
        ),
    }
