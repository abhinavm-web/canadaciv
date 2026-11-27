"""Military layer: National Defence's military properties as forts, serving members and veterans by province, and the
Encampment tier for cities. Writes web/data/military.json (the U.S. build's file, from Canadian sources).

* Installations: Directory of Federal Real Property, custodian National Defence, primary use "Military", with a
  representative point and the land area of all parcels. No per-base headcount is published, so `tier` comes from
  area: 'major' at MAJOR_KM2 or more, 'base' at BASE_KM2 or more or a named base or station (CFB, CFS, Canadian
  Forces Base, dockyard, garrison) of NAMED_KM2 or more. Smaller properties (armouries, radio sites) are left out.
  The directory does not say which service uses a property, so every installation is the Canadian Armed Forces'.
* Provinces and the nation: serving members (Regular Force and Primary Reserve) and veterans aged 17+ in private
  households, 2021 Census (table 98-10-0144).
* Cities: an Encampment when a CMA/CA has an installation on or next to its hexes and its serving members are at
  least GARRISON of residents 17+ (or GARRISON_MIN people and GARRISON_LOW): 'fortress' at FORTRESS or more,
  otherwise 'garrison'.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..core.geo import MapProjection
from ..core.hexgrid import HexGrid
from ..core.paths import WEB_DATA
from ..core.store import load_interim, write_web

REQUIRES = ["_world", "dfrp", "statcan_tables", "statcan_boundaries", "cities.json"]
PRODUCES = ["military.json"]

MAJOR_KM2 = 100.0
BASE_KM2 = 1.0
NAMED_KM2 = 0.1
NAMED = re.compile(r"\bCF[BS]\b|Canadian Forces (Base|Station)|Dockyard|Garrison", re.I)
FORTRESS, GARRISON, GARRISON_LOW, GARRISON_MIN = 0.03, 0.01, 0.003, 1000
NATION = "2021A000011124"
COMPONENTS = [{"id": "caf", "name": "Canadian Armed Forces", "codes": ["DND"]}]
RULE = (f"A city gets an Encampment when a National Defence military property of tier 'major' or 'base' lies on or "
        f"next to its hexes, and serving members of the Canadian Armed Forces (Regular Force and Primary Reserve, "
        f"2021 Census, by place of residence) are at least {GARRISON:.0%} of its residents aged 17 and over, or at "
        f"least {GARRISON_MIN:,} and {GARRISON_LOW:.1%}. Tier: 'fortress' at {FORTRESS:.0%} or more, otherwise "
        f"'garrison'.")


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def build() -> None:
    world = load_interim("_world")
    props = load_interim("dfrp")["properties"]
    T = load_interim("statcan_tables")
    bounds = load_interim("statcan_boundaries")
    cities = json.loads((WEB_DATA / "cities.json").read_text())
    proj, grid = MapProjection(**world["projection"]), HexGrid(**world["grid"])
    owner = world["owner"]
    smeta = {s["fips"]: s for s in bounds["states"]}
    abbr_of_name = {s["name"]: s["abbr"] for s in bounds["states"]}

    inst, seen = [], set()
    for p in sorted(props, key=lambda p: -(p["area_km2"] or 0)):
        if p["lat"] is None or p["name"].lower().startswith("former"):
            continue
        a = p["area_km2"] or 0
        tier = "major" if a >= MAJOR_KM2 else "base" if a >= BASE_KM2 or (NAMED.search(p["name"]) and a >= NAMED_KM2) \
            else None
        if tier is None:
            continue
        x, y = proj(p["lon"], p["lat"])
        cell = grid.cell_at(x, y)
        if cell is None or cell < 0 or owner[cell] < 0:
            continue
        pid = slug(p["name"]) + "-" + p["number"]
        if pid in seen:
            continue
        seen.add(pid)
        st = abbr_of_name.get(p["province"]) or smeta[world["states"][owner[cell]]]["abbr"]
        inst.append({"id": pid, "name": p["name"], "component": "caf", "joint": False, "status": "act", "tier": tier,
                     "curated": False, "area_km2": round(a, 1), "interest": p["interest"], "cells": [cell],
                     "x": round(x, 1), "y": round(y, 1), "cell": cell, "county": (p["csd"] or "")[:4] or None,
                     "cbsa": None, "state": st, "state_filed": st, "property_number": p["number"]})

    # cities: installations on or next to the footprint; serving members from the census
    nat = T["veterans"].get(NATION) or {}
    out_cities = {}
    for c in cities:
        fp = set(c.get("footprint") or [c["cell"]])
        near = fp | {nb for f in fp if f >= 0 for nb in grid.neighbours(f)}
        mine = [i for i in inst if i["cell"] in near]
        for i in mine:
            i["cbsa"] = i["cbsa"] or c["id"]
        dg = {"CMA": f"2021S0503{c['id']}", "CA": f"2021S0504{c['id']}"}.get(c.get("kind"))
        v = T["veterans"].get(dg) if dg else None
        if not mine or not v or v.get("serving") is None:
            continue
        share, n = v["serving"], v["serving"] * v["universe"]
        if not (share >= GARRISON or (n >= GARRISON_MIN and share >= GARRISON_LOW)):
            continue
        out_cities[c["id"]] = {"tier": "fortress" if share >= FORTRESS else "garrison", "armed_forces": round(n),
                               "share": round(share, 4), "naval": False,
                               "installations": [i["id"] for i in mine], "installation_count": len(mine)}

    def people(dg):
        v = T["veterans"].get(dg) or {}
        if not v:
            return None
        return {"serving": round(v["serving"] * v["universe"]) if v.get("serving") is not None else None,
                "veterans": v.get("veteran_count"), "serving_share": v.get("serving"),
                "veteran_share": v.get("veterans"), "universe": v.get("universe")}

    states = {s["abbr"]: {"personnel": people(f"2021A0002{f}")} for f, s in smeta.items()}
    doc = {
        "version": 1,
        "vintage": {"installations": load_interim("dfrp").get("vintage", "Directory of Federal Real Property"),
                    "personnel": "2021 Census of Population (table 98-10-0144)"},
        "sources": ["dfrp", "statcan_tables"],
        "rule": RULE,
        "rules": {"tier": f"No per-base headcount is published, so size comes from the land area of the property's "
                          f"parcels: 'major' = {MAJOR_KM2:g} km² or more; 'base' = {BASE_KM2:g} km² or more, or a named "
                          f"base or station (CFB, CFS, dockyard, garrison) of {NAMED_KM2:g} km² or more. Armouries and "
                          f"smaller sites are left out."},
        "flagships": [],
        "caveats": "Installation points and areas: Directory of Federal Real Property (National Defence custodian, "
                   "military use); the point is the property's representative location and the area includes leased "
                   "ranges. The directory does not say which service uses a property. Serving members and veterans "
                   "are counted where they live, in private households, by the 2021 Census.",
        "components": COMPONENTS,
        "installations": inst,
        "ranges": [],
        "states": states,
        "national": {"personnel": people(NATION), "personnel_scope": "Canada, 2021 Census (private households, 17+)",
                     "veterans": nat.get("veteran_count")},
        "cities": out_cities,
    }
    write_web("military.json", doc)
    tiers = {}
    for i in inst:
        tiers[i["tier"]] = tiers.get(i["tier"], 0) + 1
    print(f"    {len(inst)} installations {tiers}; {len(out_cities)} cities with an Encampment")


def check(web_dir) -> list[tuple[str, str]]:
    p = Path(web_dir) / "military.json"
    if not p.exists():
        return [("NOTE", "military.json: missing (optional, skipped)")]
    doc = json.loads(p.read_text())
    bad = [i["id"] for i in doc["installations"] if not isinstance(i.get("cell"), int) or i["tier"] not in ("major", "base")]
    if bad:
        return [("FAIL", f"military.json: bad installations {bad[:5]}")]
    return [("PASS", f"military.json: {len(doc['installations'])} installations, {len(doc['cities'])} encampments")]
