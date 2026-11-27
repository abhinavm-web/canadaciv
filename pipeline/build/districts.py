"""Districts: real industry specialisation as strategy-game districts, per CMA/CA (the U.S. build's districts.json).

The U.S. build counts jobs at employers (BLS QCEW). Canada has no county-by-industry establishment count in open
data; the nearest systematic source is the 2021 Census employed labour force by NAICS subsector (3 digits, 122
categories) for every CMA and CA (table 98-10-0455). It counts workers where they live, which within a metropolitan
area is close to where they work. Pay and year-on-year change are not in the census table, so they are null.

Location quotient (LQ) = (the city's workers in the district's industries ÷ its employed) ÷ (the same ratio for
Canada). The rule is the U.S. build's (published in the file as `rule`):
* A district **appears** when that LQ is at least MIN_LQ with at least MIN_JOBS workers or MIN_SHARE of the city's
  employed ("broad"), or when one of its listed specialities has an LQ of at least SPECIALTY_LQ with at least
  SPECIALTY_JOBS workers or SPECIALTY_SHARE of the employed, never under MIN_JOBS ("specialty").
* Districts are ranked by workers above the national norm (emp − emp ÷ LQ); up to MAX_PER_CITY are kept. Harbor
  needs a footprint hex on or next to water or on a mapped river.
* The Encampment comes from the census, not from industries: the Canadian Armed Forces are counted inside federal
  public administration (NAICS 911), so they are subtracted from it (city and nation), and a city has an Encampment when its share of residents 17+ who are serving
  members (table 98-10-0144) is at least MIL_SHARE, or at least MIL_MIN people and MIL_SHARE_LOW. Its LQ is that
  share over Canada's.
* The city type `badge` comes from the strongest district, unless another listed district is extreme (LQ ≥ BADGE_LQ
  and ≥ BADGE_SHARE of the employed).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..core.hexgrid import HexGrid
from ..core.paths import WEB_DATA
from ..core.store import load_interim, write_web

REQUIRES = ["statcan_tables", "_world", "cities.json", "world.json"]
PRODUCES = ["districts.json"]

MIN_LQ = 1.25
MIN_JOBS = 500
MIN_SHARE = 0.01
SPECIALTY_LQ = 3.0
SPECIALTY_JOBS = 2500
SPECIALTY_SHARE = 0.005
MAX_PER_CITY = 5
TOP_INDUSTRIES = 8
BADGE_LQ = 6.0
BADGE_SHARE = 0.03
MIL_SHARE = 0.01
MIL_MIN, MIL_SHARE_LOW = 1000, 0.003
NATION = "2021A000011124"
SRC = "2021 Census of Population, table 98-10-0455 (employed labour force by NAICS subsector, place of residence)"

RULE_TEXT = (
    f"A district appears when its industries' share of the city's employed residents is at least {MIN_LQ:g}× "
    f"Canada's share (the location quotient) with at least {MIN_JOBS:,} workers or {MIN_SHARE:.0%} of the employed, "
    f"or when one of its listed specialities is at least {SPECIALTY_LQ:g}× with at least {SPECIALTY_JOBS:,} workers "
    f"or {SPECIALTY_SHARE:.1%} of the employed. Districts are ranked by workers above the national norm (workers "
    f"minus workers divided by the quotient); up to {MAX_PER_CITY} per city. A Harbor also needs a city hex on or "
    f"next to water or a mapped river. Workers are counted where they live, by the 2021 Census (May 2021). The "
    f"Encampment comes from the census count of serving members of the Canadian Armed Forces (at least "
    f"{MIL_SHARE:.0%} of residents 17 and over, or {MIL_MIN:,} and {MIL_SHARE_LOW:.1%}). The city type is named "
    f"after the strongest district, or after one with a quotient of at least {BADGE_LQ:g} and {BADGE_SHARE:.0%} of "
    f"the employed when there is one."
)


def _d(id, name, color, naics, sub, badge, labels, description, caveat=None):
    return {"id": id, "name": name, "icon": "d-" + id.replace("_", "-"), "color": color, "naics": naics, "own": [],
            "sub": sub, "badge": {"id": badge[0], "label": badge[1], "labels": labels}, "description": description,
            "caveat": caveat}


MFG = [str(c) for c in (311, 312, 313, 314, 315, 316, 321, 322, 323, 324, 325, 326, 327, 331, 332, 333, 334, 335,
                        336, 337, 339)]
CATALOG = [
    _d("campus", "Campus", "#4a7bd0", ["541", "611", "518"],
       {"611": "Schools, colleges & universities", "541": "Professional, scientific & technical services",
        "518": "Data processing & hosting"},
       ("scientific", "Knowledge city"),
       {"611": "College town", "541": "Knowledge city", "518": "Tech city"},
       "Knowledge work: professional, scientific and technical services (engineering, research, computer design, "
       "law, accounting), schools, colleges and universities, and data processing and hosting.",
       "Census subsectors are three-digit NAICS: universities are counted with all schools."),
    _d("commercial_hub", "Commercial hub", "#d0a23a", ["521", "522", "523", "524", "526"],
       {"523": "Securities & investment", "524": "Insurance", "522": "Banking & credit"},
       ("commercial", "Finance city"), {"523": "Finance capital", "524": "Insurance city", "522": "Banking city"},
       "Finance and insurance: banks and credit unions, securities and investment, insurers and funds."),
    _d("industrial_zone", "Industrial zone", "#c2643a", [*MFG, "211", "212"],
       {"336": "Transportation equipment", "324": "Petroleum refining", "331": "Primary metals",
        "321": "Wood products", "322": "Paper", "325": "Chemicals & pharmaceuticals", "311": "Food processing",
        "211": "Oil & gas", "212": "Mining"},
       ("industrial", "Factory town"),
       {"336": "Motor city", "324": "Refinery town", "331": "Steel town", "321": "Mill town", "322": "Paper town",
        "325": "Chemical city", "311": "Food town", "211": "Oil town", "212": "Mining town"},
       "Manufacturing plus oil and gas extraction and mining (the strategy-game home of power plants)."),
    _d("harbor", "Harbor", "#2f8fb0", ["483"], {"483": "Water transportation"},
       ("maritime", "Port city"), {"483": "Port city"},
       "Water transport: shipping and ferry lines.", "Only for cities with a hex on or next to water or a mapped "
       "river. Port and harbour services are in a broader census subsector (488) and are left out."),
    _d("theater_square", "Theater square", "#a15bc4", ["711", "512", "515"],
       {"711": "Performing arts & sports", "512": "Film & recording", "515": "Broadcasting"},
       ("cultural", "Arts city"), {"711": "Arts city", "512": "Film capital", "515": "Media city"},
       "Culture and media: theatres, orchestras, spectator sports, film and music studios, broadcasters."),
    _d("entertainment_complex", "Entertainment complex", "#d0508a", ["713", "721"],
       {"713": "Amusement, gambling & recreation", "721": "Hotels & resorts"},
       ("entertainment", "Resort city"), {"713": "Resort city", "721": "Resort city"},
       "Leisure: ski hills, golf, casinos, amusement parks and fitness, plus hotels and resorts."),
    _d("aerodrome", "Aerodrome", "#6a8fb8", ["481"], {"481": "Airlines"},
       ("aviation", "Air hub"), {"481": "Air hub"},
       "Aviation: airlines.", "Aerospace manufacturing is in a broader census subsector (336, transportation "
       "equipment) and counts in the Industrial zone."),
    _d("government_plaza", "Government plaza", "#8a9a5b", ["911", "912", "914"],
       {"911": "Federal government", "912": "Provincial & territorial government",
        "914": "Indigenous public administration"},
       ("governmental", "Government town"),
       {"911": "Government town", "912": "Seat of government", "914": "Government town"},
       "Federal, provincial and territorial and Indigenous public administration. Local government is in every "
       "city and is left out.",
       "The census codes serving members of the Canadian Armed Forces to federal public administration; they are "
       "taken out here (census count of serving members, table 98-10-0144) and form the Encampment."),
    _d("encampment", "Encampment", "#8a4a3a", [], {"caf": "Canadian Armed Forces"},
       ("militaristic", "Military town"), {"caf": "Military town"},
       "Serving members of the Canadian Armed Forces (Regular Force and Primary Reserve) living in the city.",
       "From the census military service question (98-10-0144), not from industries."),
    _d("aqueduct", "Aqueduct & dam", "#3aa0a0", ["221"], {"221": "Utilities"},
       ("utility", "Utility town"), {"221": "Utility town"},
       "Utilities: electric power generation and distribution, water, sewage and natural gas."),
]
BY_ID = {d["id"]: d for d in CATALOG}
CAPITAL_LABEL = "Capital city"


def _r(x, nd=3):
    return None if x is None else round(x, nd)


def lq(emp, total, n_emp, n_total):
    if emp is None or not total or not n_emp or not n_total:
        return None
    return (emp / total) / (n_emp / n_total)


def excess(emp, q) -> float:
    return emp * (1 - 1 / q) if emp and q and q > 1 else 0.0


def subsectors(rec: dict | None) -> dict[str, float]:
    return {k.split(" ", 1)[0]: v for k, v in ((rec or {}).get("subsectors") or {}).items() if v is not None}


def without_forces(sub: dict, serving: float | None) -> dict:
    """Subsector counts with the serving members of the Armed Forces taken out of federal public administration
    (911, where the census codes them), so they count once, in the Encampment."""
    if not serving or "911" not in sub:
        return sub
    return {**sub, "911": max(0.0, sub["911"] - serving)}


def evaluate(sub: dict, total: float, nat: dict, nat_total: float, mil: dict | None, wet: bool) -> list[dict]:
    out = []
    sub = without_forces(sub, (mil or {}).get("serving_count"))
    nat = without_forces(nat, (mil or {}).get("nat_serving_count"))
    for d in CATALOG:
        if d["id"] == "harbor" and not wet:
            continue
        if d["id"] == "encampment":
            if not mil or mil.get("serving") is None or not mil.get("nat_serving"):
                continue
            share, cnt = mil["serving"], mil["serving_count"]
            if not (share >= MIL_SHARE or (cnt >= MIL_MIN and share >= MIL_SHARE_LOW)):
                continue
            q = share / mil["nat_serving"]
            out.append({"id": "encampment", "lq": _r(q, 2), "emp": round(cnt), "share": _r(cnt / total, 4), "avg_pay": None,
                        "sub": "caf", "sub_lq": _r(q, 2), "sub_emp": round(cnt), "sub_lower_bound": False,
                        "via": "census", "strength": round(excess(cnt, q)), "suppressed": 0, "lower_bound": False})
            continue
        emp = sum(sub.get(c, 0) for c in d["naics"])
        n_emp = sum(nat.get(c, 0) for c in d["naics"])
        dlq = lq(emp, total, n_emp, nat_total)
        share = emp / total
        broad = dlq is not None and dlq >= MIN_LQ and (emp >= MIN_JOBS or share >= MIN_SHARE)
        subs = []
        for code in d["sub"]:
            s = sub.get(code)
            if s is None or s < MIN_JOBS:
                continue
            slq = lq(s, total, nat.get(code), nat_total)
            if slq is not None and slq > 1:
                subs.append((code, slq, s, excess(s, slq)))
        special = [x for x in subs if x[1] >= SPECIALTY_LQ and (x[2] >= SPECIALTY_JOBS or x[2] >= SPECIALTY_SHARE * total)]
        best = max(special or subs, key=lambda x: x[3], default=None)
        if not (broad or special):
            continue
        strength = max(excess(emp, dlq) if broad else 0, best[3] if special else 0)
        out.append({"id": d["id"], "lq": _r(dlq, 2), "emp": round(emp), "share": _r(share, 4), "avg_pay": None,
                    "sub": best[0] if best else None, "sub_lq": _r(best[1], 2) if best else None,
                    "sub_emp": round(best[2]) if best else None, "sub_lower_bound": False if best else None,
                    "via": "broad" if broad else "specialty", "strength": round(strength), "suppressed": 0,
                    "lower_bound": False})
    out.sort(key=lambda r: -r["strength"])
    return out[:MAX_PER_CITY]


def badge_for(dists: list[dict], capital: bool, province_capital: bool) -> dict | None:
    if not dists:
        return None
    extreme = [d for d in dists if d["lq"] is not None and d["lq"] >= BADGE_LQ and (d["share"] or 0) >= BADGE_SHARE]
    best = max(extreme, key=lambda d: d["strength"]) if extreme else dists[0]
    d = BY_ID[best["id"]]
    sub = best["sub"]
    use_sub = sub is not None and best["sub_lq"] is not None and best["sub_lq"] >= SPECIALTY_LQ
    label = d["badge"]["labels"].get(sub, d["badge"]["label"]) if use_sub else d["badge"]["label"]
    if d["id"] == "government_plaza":
        if capital:
            label = CAPITAL_LABEL
        elif label == "Seat of government" and not province_capital:
            label = "Government town"
    if use_sub:
        text = f"{d['sub'][sub]}: {best['sub_lq']:.1f}× the national share of workers"
    else:
        text = f"{d['name']}: {best['lq']:.1f}× the national share of workers"
    return {"id": d["badge"]["id"], "label": label, "district": d["id"], "text": text, "basis": "census"}


def wet_cities(cities, world_i, world) -> set[str]:
    grid = HexGrid(**world_i["grid"])
    water = world_i["water"]
    river_cells = set()
    for r in world.get("rivers") or []:
        pts = r.get("pts") or []
        for i in range(0, len(pts) - 2, 2):
            x0, y0, x1, y1 = pts[i], pts[i + 1], pts[i + 2], pts[i + 3]
            n = max(1, int(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 / 4))
            for k in range(n + 1):
                c = grid.cell_at(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n)
                if c is not None and 0 <= c < len(water):
                    river_cells.add(c)
    out = set()
    for c in cities:
        for cell in c.get("footprint") or [c["cell"]]:
            if cell < 0:
                continue
            if cell in river_cells or any(water[n] > 0 for n in [cell, *grid.neighbours(cell)]):
                out.add(c["id"])
                break
    return out


def dguid_of(c):
    return {"CMA": f"2021S0503{c['id']}", "CA": f"2021S0504{c['id']}"}.get(c.get("kind"))


def build() -> None:
    T = load_interim("statcan_tables")
    world_i = load_interim("_world")
    cities = json.loads((WEB_DATA / "cities.json").read_text())
    world = json.loads((WEB_DATA / "world.json").read_text())
    wet = wet_cities(cities, world_i, world)
    nat_rec = T["jobs"][NATION]
    nat = subsectors(nat_rec)
    nat_total = nat_rec["total"]
    if not nat:
        raise ValueError("statcan_tables has no subsector jobs (re-fetch 98100455)")
    nat_vet = T["veterans"].get(NATION) or {}
    titles = {k.split(" ", 1)[0]: re.sub(r"^\d+ ", "", k) for k in (nat_rec.get("subsectors") or {})}
    if "911" in titles:
        titles["911"] += " (without the Armed Forces: see Encampment)"
    industries = {c: {"title": t, "national_emp": round(nat[c]), "us_emp": round(nat[c])} for c, t in titles.items()}

    out = {}
    n_with = 0
    for c in cities:
        dg = dguid_of(c)
        rec = T["jobs"].get(dg) if dg else None
        sub = subsectors(rec)
        if not rec or not sub or not rec.get("total"):
            out[c["id"]] = None
            continue
        total = rec["total"]
        v = T["veterans"].get(dg) or {}
        mil = {"serving": v.get("serving"), "serving_count": (v.get("serving") or 0) * (v.get("universe") or 0),
               "nat_serving": nat_vet.get("serving"),
               "nat_serving_count": (nat_vet.get("serving") or 0) * (nat_vet.get("universe") or 0)}
        top = []
        sub_top = without_forces(sub, mil["serving_count"])
        nat_top = without_forces(nat, mil["nat_serving_count"])
        for code, emp in sub_top.items():
            if emp < MIN_JOBS:
                continue
            q = lq(emp, total, nat_top.get(code), nat_total)
            if q is None:
                continue
            top.append({"naics": code, "emp": round(emp), "lq": _r(q, 2), "avg_pay": None, "oty_pct": None,
                        "suppressed": 0, "lower_bound": False})
        top.sort(key=lambda r: -r["lq"])
        dists = evaluate(sub, total, nat, nat_total, mil, c["id"] in wet)
        out[c["id"]] = {"emp": round(total), "avg_pay": None, "counties": None, "top": top[:TOP_INDUSTRIES],
                        "districts": dists,
                        "badge": badge_for(dists, bool(c.get("capital")), bool(c.get("province_capital")))}
        n_with += 1
    catalog = [dict(d, naics=list(d["naics"])) for d in CATALOG]
    doc = {
        "version": 1, "vintage": "2021 Census of Population (May 2021)", "year": 2021, "sources": ["statcan_tables"],
        "rule": {"min_lq": MIN_LQ, "min_jobs": MIN_JOBS, "min_share": MIN_SHARE, "specialty_lq": SPECIALTY_LQ,
                 "specialty_jobs": SPECIALTY_JOBS, "specialty_share": SPECIALTY_SHARE, "max_per_city": MAX_PER_CITY,
                 "harbor_needs_water": True, "badge_lq": BADGE_LQ, "badge_share": BADGE_SHARE, "mil_share": MIL_SHARE,
                 "text": RULE_TEXT, "source": SRC,
                 "count_note": "Workers by place of residence (census), not jobs at employers: pay and change over "
                               "the year are not published, so those columns are blank."},
        "catalog": catalog, "industries": industries,
        "national": {"emp": round(nat_total), "avg_pay": None},
        "cities": out, "counties": {},
    }
    write_web("districts.json", doc)
    badges = {}
    for v in out.values():
        if v and v["badge"]:
            badges[v["badge"]["label"]] = badges.get(v["badge"]["label"], 0) + 1
    print(f"    {n_with} cities with districts; badges {dict(sorted(badges.items(), key=lambda kv: -kv[1]))}")


def check(web_dir) -> list[tuple[str, str]]:
    p = Path(web_dir) / "districts.json"
    if not p.exists():
        return [("NOTE", "districts.json: missing (optional, skipped)")]
    doc = json.loads(p.read_text())
    ids = {d["id"] for d in doc["catalog"]}
    bad = [cid for cid, v in doc["cities"].items() if v and any(d["id"] not in ids for d in v["districts"])]
    if bad:
        return [("FAIL", f"districts.json: unknown district ids in {bad[:5]}")]
    n = sum(1 for v in doc["cities"].values() if v)
    return [("PASS", f"districts.json: {n} cities, catalog of {len(ids)}")]
