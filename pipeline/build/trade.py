"""Trade routes: the largest freight flows between provinces, as caravan routes between cities (the U.S. build's
trade.json, from the Canadian Freight Analysis Framework).

Statistics Canada's Canadian Freight Analysis Framework (table 23-10-0142) estimates freight shipped between 25 zones:
the largest census metropolitan areas, the rest of their province, and whole provinces and territories, by mode
(for-hire truck, rail, air; water and pipeline are not covered) and commodity group, with exports to the United
States and Mexico and to other countries. Here:

* Only flows between zones in different provinces count (interprovincial trade), both directions summed.
* A route needs its two zones' anchors at least MIN_KM apart; the TOP_N largest by value are kept.
* Each CMA zone is anchored on its city's banner cell; a rest-of-province or province zone on the largest city whose
  banner stands in that province and that is not a zone of its own.
* Each route has a `path` of neighbouring cells along the road and rail links in infrastructure.json: the framework
  says where freight starts and ends, not which way it went, so the path is a drawing aid, not data.
"""

from __future__ import annotations

import heapq
import json
import math
import re
from collections import defaultdict
from pathlib import Path

from ..core.hexgrid import HexGrid
from ..core.paths import WEB_DATA
from ..core.store import load_interim, write_web

REQUIRES = ["_world", "statcan_tables", "statcan_boundaries", "cities.json", "infrastructure.json"]
PRODUCES = ["trade.json"]

TOP_N = 30
MIN_KM = 250
PARTNERS = 5
FOREIGN = {"United States and Mexico", "Other international"}
MODES = [("truck", "Truck (for-hire)"), ("rail", "Rail"), ("air", "Air")]
MODE_OF = {"Truck (for-hire)": "truck", "Rail": "rail", "Air": "air"}
STEP_COST = {"interstate": 1.0, "major": 1.4, "rail": 1.8, "land": 4.0, "water": 10.0}
RULE = (f"The {TOP_N} largest freight flows by value between Canadian Freight Analysis Framework zones in different "
        f"provinces or territories, between zones whose anchors are at least {MIN_KM} km apart. Both directions are "
        f"summed. Values are Statistics Canada's estimates for 2017 (table 23-10-0142), in million current Canadian "
        f"dollars and thousand tonnes, for for-hire trucking, rail and air; shipments by water, pipeline and private "
        f"trucks are not in the framework.")
PATH_NOTE = ("The framework gives a shipment's start and end zones, not its route: any line drawn between the two anchor "
             "cities is a drawing aid, not the way the goods travel.")


def com_id(name: str) -> str:
    return re.sub(r"[^a-z]+", "_", name.split(" [")[0].lower()).strip("_")


def road_graph(infra: dict | None) -> dict:
    cost = {}
    if not infra:
        return cost
    classes = [c["id"] for c in infra.get("road_classes", [])]
    for a, b, *_ in infra.get("rail", []):
        cost[(a, b) if a < b else (b, a)] = STEP_COST["rail"]
    for a, b, cls, *_ in infra.get("roads", []):
        k = (a, b) if a < b else (b, a)
        cost[k] = min(cost.get(k, 99), STEP_COST.get(classes[cls] if cls < len(classes) else "major", 1.4))
    return cost


def shortest_path(grid: HexGrid, owner: list, links: dict, src: int, dst: int) -> list[int]:
    def h(c):
        x0, y0 = grid.center(*grid.col_row(c))
        x1, y1 = grid.center(*grid.col_row(dst))
        return math.hypot(x1 - x0, y1 - y0) / (math.sqrt(3) * grid.radius) * STEP_COST["interstate"]

    best, prev = {src: 0.0}, {}
    heap = [(h(src), 0.0, src)]
    while heap:
        _, d, c = heapq.heappop(heap)
        if c == dst:
            break
        if d > best.get(c, math.inf):
            continue
        for nb in grid.neighbours(c):
            key = (c, nb) if c < nb else (nb, c)
            step = links.get(key)
            if step is None:
                step = STEP_COST["land"] if owner[nb] >= 0 else STEP_COST["water"]
            nd = d + step
            if nd < best.get(nb, math.inf):
                best[nb] = nd
                prev[nb] = c
                heapq.heappush(heap, (nd + h(nb), nd, nb))
    if dst not in best:
        return [src, dst] if src == dst else []
    path = [dst]
    while path[-1] != src:
        path.append(prev[path[-1]])
    return path[::-1]


def build() -> None:
    world = load_interim("_world")
    grid, owner = HexGrid(**world["grid"]), world["owner"]
    T = load_interim("statcan_tables")
    cfaf = T["cfaf"]
    states = load_interim("statcan_boundaries")["states"]
    abbr_of = {s["name"]: s["abbr"] for s in states}
    cities = json.loads((WEB_DATA / "cities.json").read_text())
    ipath = WEB_DATA / "infrastructure.json"
    infra = json.loads(ipath.read_text()) if ipath.exists() else None
    by_id = {c["id"]: c for c in cities}
    smeta = {s["fips"]: s["abbr"] for s in states}
    prov_of_state_idx = [smeta[f] for f in world["states"]]  # owner index → province abbreviation

    # zones
    dg_of = {}
    for key, rec in cfaf.items():
        dg_of.setdefault(key.split("|")[0], rec["dguid"])
    zones = {}
    for name, dg in dg_of.items():
        if name in FOREIGN:
            continue
        prov = name.split(", ", 1)[1] if ", " in name else name.replace("Rest of ", "")
        abbr = abbr_of.get(prov)
        kind = "metro" if dg.startswith("2016S0503") else "rest_of_province" if name.startswith("Rest of") else "province"
        zid = dg[9:] if kind == "metro" else f"pr-{abbr}" + ("-rest" if kind == "rest_of_province" else "")
        zones[name] = {"id": zid, "faf": [name], "name": name, "short": None, "kind": kind,
                       "states": [abbr] if abbr else [], "cities": [], "anchor": None}
    metro_ids = {z["id"] for z in zones.values() if z["kind"] == "metro"}
    for z in zones.values():
        if z["kind"] == "metro":
            c = by_id.get(z["id"])
        else:
            c = next((c for c in cities if z["states"] and c.get("cell", -1) >= 0 and owner[c["cell"]] >= 0
                      and prov_of_state_idx[owner[c["cell"]]] == z["states"][0] and c["id"] not in metro_ids), None)
        if c:
            z["cities"] = [c["id"]]
            z["anchor"] = {"cell": c["cell"], "x": c["x"], "y": c["y"], "city": c["id"]}
            z["short"] = c["name"] if z["kind"] == "metro" else z["name"]
        else:
            z["short"] = z["name"]

    # flows
    route = defaultdict(lambda: {"modes": defaultdict(lambda: [0.0, 0.0]), "com": defaultdict(float)})
    partner = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    totals = defaultdict(lambda: defaultdict(float))
    commodities = {}
    for key, rec in cfaf.items():
        o, d = key.split("|")
        if o not in zones:
            continue
        for mode, coms in rec["flows"].items():
            m = MODE_OF.get(mode, "other")
            for cname, v in coms.items():
                val = v.get("value") or 0.0
                kg = v.get("kg") or 0.0
                commodities[com_id(cname)] = cname.split(" [")[0]
                if d in FOREIGN:
                    totals[zones[o]["id"]]["export"] += val
                    continue
                if d not in zones:
                    continue
                if o == d:
                    totals[zones[o]["id"]]["within"] += val
                    continue
                za, zb = zones[o]["id"], zones[d]["id"]
                partner[za][zb][m] += val
                partner[zb][za][m] += val
                if zones[o]["states"] == zones[d]["states"]:
                    continue
                k = (za, zb) if za < zb else (zb, za)
                r = route[k]
                r["modes"][m][0] += val
                r["modes"][m][1] += kg
                r["com"][com_id(cname)] += val
    zone_by_id = {z["id"]: z for z in zones.values()}
    cands = []
    for (a, b), r in route.items():
        za, zb = zone_by_id[a], zone_by_id[b]
        if not za["anchor"] or not zb["anchor"]:
            continue
        dist = math.dist((za["anchor"]["x"], za["anchor"]["y"]), (zb["anchor"]["x"], zb["anchor"]["y"]))
        if dist < MIN_KM:
            continue
        value = sum(v[0] for v in r["modes"].values())
        if value > 0:
            cands.append((value, dist, a, b, r))
    cands.sort(key=lambda t: (-t[0], t[2], t[3]))
    links = road_graph(infra)
    mode_ids = [m for m, _ in MODES]
    routes, used = [], set()
    for rank, (value, dist, a, b, r) in enumerate(cands[:TOP_N], 1):
        shares = {m: round(r["modes"][m][0] / value, 4) if m in r["modes"] else 0.0 for m in mode_ids}
        top_c = max(r["com"].items(), key=lambda kv: kv[1])[0] if r["com"] else None
        used.add(top_c)
        path = shortest_path(grid, owner, links, zone_by_id[a]["anchor"]["cell"], zone_by_id[b]["anchor"]["cell"])
        routes.append({"a": a, "b": b, "rank": rank, "value_musd": round(value / 1e6, 1),
                       "tons_k": round(sum(v[1] for v in r["modes"].values()) / 1e6, 1), "tmiles_m": None,
                       "modes": shares, "top_mode": max(mode_ids, key=lambda m: shares[m]), "top_commodity": top_c,
                       "dist_km": round(dist), "path": path})
    for z in zone_by_id.values():
        ps = [[o, round(sum(ms.values()) / 1e6, 1), max(ms, key=ms.get)] for o, ms in partner[z["id"]].items()
              if sum(ms.values()) > 0]
        ps.sort(key=lambda p: (-p[1], p[0]))
        z["partners"] = ps[:PARTNERS]
        t = totals[z["id"]]
        z["totals_musd"] = {"within": round(t["within"] / 1e6, 1),
                            "other_zones": round(sum(sum(ms.values()) for ms in partner[z["id"]].values()) / 1e6, 1),
                            "import": None, "export": round(t["export"] / 1e6, 1)}
        z["counties"] = None
    doc = {
        "version": 1, "vintage": "Canadian Freight Analysis Framework, 2017 (table 23-10-0142)", "year": 2017,
        "sources": ["statcan_tables"], "rule": RULE, "path_note": PATH_NOTE,
        "units": {"value_musd": "million current Canadian dollars", "tons_k": "thousand tonnes", "tmiles_m": None},
        "currency": "CAD", "bow": "north", "modes": [{"id": m, "name": nm} for m, nm in MODES],
        "commodities": {k: v for k, v in commodities.items() if k in used},
        "national_musd": {"domestic": round(sum(t["within"] for t in totals.values()) / 1e6
                                            + sum(sum(sum(ms.values()) for ms in p.values()) for p in partner.values())
                                            / 2e6, 1),
                          "import": None, "export": round(sum(t["export"] for t in totals.values()) / 1e6, 1)},
        "zones": sorted(zone_by_id.values(), key=lambda z: z["id"]),
        "routes": routes,
    }
    write_web("trade.json", doc)
    if routes:
        print(f"    {len(zone_by_id)} zones, {len(cands)} interprovincial pairs ≥ {MIN_KM} km, {len(routes)} routes; top: "
              f"{zone_by_id[routes[0]['a']]['short']} – {zone_by_id[routes[0]['b']]['short']} "
              f"${routes[0]['value_musd'] / 1e3:.1f}B")


def check(web_dir) -> list[tuple[str, str]]:
    p = Path(web_dir) / "trade.json"
    if not p.exists():
        return [("NOTE", "trade.json: missing (optional, skipped)")]
    doc = json.loads(p.read_text())
    ids = {z["id"] for z in doc["zones"]}
    bad = [r for r in doc["routes"] if r["a"] not in ids or r["b"] not in ids or not r["path"]]
    if bad:
        return [("FAIL", f"trade.json: {len(bad)} routes with unknown zones or no path")]
    return [("PASS", f"trade.json: {len(doc['routes'])} routes between {len(ids)} zones")]
