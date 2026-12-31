import json
import re
import sys
from pathlib import Path

import openpyxl
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from database import engine


def extract_hardware_sets(template_dir: Path) -> list[dict]:
    hw_sets = []
    for f in sorted(template_dir.glob("*.xlsx")):
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        if len(wb.sheetnames) < 2:
            continue
        ws = wb[wb.sheetnames[1]]
        rows = list(ws.iter_rows(values_only=True))
        i = 0
        while i < len(rows):
            row = rows[i]
            first = str(row[0] or "").strip()
            if re.match(r"^HARDWARE\s+SET[\s.#]*\d+", first, re.I):
                set_title = re.sub(r"\s+", " ", first)
                door_type = "Single Leaf Door"
                rooms = []
                components = []
                j = i + 1
                in_items = False
                while j < len(rows):
                    r = rows[j]
                    c0 = str(r[0] or "").strip()
                    if re.match(r"^HARDWARE\s+SET[\s.#]*\d+", c0, re.I):
                        break
                    if re.match(r"^#\s*SETS", c0, re.I):
                        break
                    if not in_items:
                        if c0 and ("DOOR" in c0.upper()) and "DOOR TYPE" not in c0.upper():
                            door_type = c0.title()
                        elif c0.upper() == "ITEM" and len(r) > 1 and str(r[1] or "").strip().upper() == "ITEM CODE":
                            in_items = True
                        elif len(r) > 2 and r[2] and str(r[2]).strip() not in ("(TO) ROOM NAME", "-"):
                            rooms.append(str(r[2]).strip())
                    else:
                        if c0 and any(r[1:6]):
                            unit_price = 0.0
                            if len(r) > 6 and isinstance(r[6], (int, float)):
                                unit_price = round(float(r[6]), 2)
                            components.append({
                                "item": c0,
                                "item_code": str(r[1] or "").strip(),
                                "description": str(r[2] or "").strip(),
                                "brand": str(r[3] or "").strip(),
                                "unit": str(r[4] or "").strip(),
                                "qty": r[5] if isinstance(r[5], (int, float)) else 1,
                                "unit_price": unit_price,
                            })
                    j += 1
                if components:
                    room_str = ", ".join(dict.fromkeys(rooms[:3]))
                    tpl_tag = f.stem.split("_")[0]
                    full_name = f"{tpl_tag} - {set_title}" + (f" ({room_str})" if room_str else "")
                    spec_summary = "; ".join(
                        f"{c['item']}: {c['item_code']} ({c['description'][:60]})"
                        for c in components
                    )
                    hw_sets.append({
                        "name": full_name[:255],
                        "door_type": door_type[:100],
                        "category": "Commercial",
                        "specifications": spec_summary,
                        "components": json.dumps(components),
                    })
                i = j
            else:
                i += 1
    return hw_sets


if __name__ == "__main__":
    d = Path("D:/3. Internships/ArtiBits/Mekatron_Product/Doorsets_template")
    hw_sets = extract_hardware_sets(d)
    print(f"Extracted {len(hw_sets)} hardware sets:")
    for h in hw_sets:
        print(" -", h["name"], "|", h["door_type"], "|", len(json.loads(h["components"])), "components")

    with engine.begin() as conn:
        for h in hw_sets:
            existing = conn.execute(
                text("SELECT id FROM hardware_sets WHERE name = :name LIMIT 1"),
                {"name": h["name"]},
            ).fetchone()
            if existing:
                conn.execute(
                    text(
                        "UPDATE hardware_sets SET door_type=:door_type, category=:category, "
                        "specifications=:specifications, components=CAST(:components AS jsonb) WHERE id=:id"
                    ),
                    {**h, "id": existing[0]},
                )
            else:
                conn.execute(
                    text(
                        "INSERT INTO hardware_sets (name, door_type, category, specifications, components) "
                        "VALUES (:name, :door_type, :category, :specifications, CAST(:components AS jsonb))"
                    ),
                    h,
                )
    print("Inserted/updated hardware_sets in Supabase!")
