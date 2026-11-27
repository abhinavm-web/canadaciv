"""Cities (census metropolitan areas and agglomerations), provinces and territories, census divisions and the nation.

Everything comes from Statistics Canada: the 2021 Census for counts and characteristics, the official July 1
population estimates (2021 boundaries) for population today and growth, GDP by province and by CMA, and the Labour
Force Survey for current unemployment. Where a figure is not published for an area (GDP for census divisions and for
census agglomerations, for example) it is null and listed under Pending, never estimated.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict

from ..core.geo import MapProjection, Shape, ShapeIndex
from ..core.hexgrid import HexGrid
from ..core.store import load_interim, save_interim, write_web
from .labels import label_anchor
from .yields import HEX_AREA_KM2, YIELD_KEYS, YIELDS

REQUIRES = ["_world", "statcan_boundaries", "statcan_tables", "geonames", "wikidata_sites", "wri_power_plants"]
PRODUCES = ["cities.json", "states.json", "nation.json", "counties.json", "_economy", "_pending"]

CENSUS_YEAR = 2021
PEERS = 5
PCT_KEYS = ["forest", "crop", "pasture", "grass", "shrub", "wetland", "developed"]
CAN = "2021A000011124"
WHS_MERGE_KM = 40.0
EXCLUDED_FUELS: set[str] = set()  # every power plant counts (India left nuclear out; Canada does not)
GROWTH_CAP = 0.35
CENSUS_SRC = "Statistics Canada, 2021 Census of Population"
EST_SRC = "Statistics Canada, population estimates for July 1 (tables 17-10-0009, 17-10-0148, 17-10-0152)"
LFS_SRC = "Statistics Canada, Labour Force Survey (tables 14-10-0287, 14-10-0459), seasonally adjusted"
GDP_PR_SRC = "Statistics Canada, GDP at basic prices by industry, provinces and territories (table 36-10-0711)"
GDP_CMA_SRC = "Statistics Canada, GDP at basic prices by census metropolitan area (table 36-10-0468; 2016 CMA boundaries)"
SECTORS = [("Agriculture, forestry, fishing and hunting [11]", "Agriculture, forestry, fishing & hunting"),
           ("Mining, quarrying, and oil and gas extraction [21]", "Mining, quarrying, oil & gas"),
           ("Manufacturing [31-33]", "Manufacturing"), ("Construction [23]", "Construction"),
           ("Real estate and rental and leasing [53]", "Real estate"),
           ("Finance and insurance [52]", "Finance & insurance"),
           ("Health care and social assistance [62]", "Health care & social assistance"),
           ("Public administration [91]", "Public administration")]


def dg_pr(f):
    return f"2021A0002{f}"


def dg_cd(g):
    return f"2021A0003{g}"


def dg_cma(c, ptype="B"):
    return f"2021S0503{c}" if ptype == "B" else f"2021S0504{c}"


def ratio(a, b, nd=4):
    return round(a / b, nd) if a is not None and b else None


def ring_search(grid, start, max_rings):
    seen, frontier = {start}, [start]
    yield start
    for _ in range(max_rings):
        nxt = []
        for c in frontier:
            for nb in grid.neighbours(c):
                if nb not in seen:
                    seen.add(nb)
                    nxt.append(nb)
                    yield nb
        frontier = nxt


def land_cell(grid, owner, x, y, taken=None, max_rings=6):
    c = grid.cell_at(x, y)
    if c < 0:
        return -1
    for k in ring_search(grid, c, max_rings):
        if owner[k] >= 0 and (taken is None or k not in taken):
            return k
    return -1


def whs_properties(whs):
    groups = []
    for s in sorted(whs, key=lambda s: (s.get("year") or 9999, s["name"])):
        for g in groups:
            if g[0].get("year") == s.get("year") and s.get("year") and any(
                    math.dist((s["lon"], s["lat"]), (o["lon"], o["lat"])) * 111 < WHS_MERGE_KM for o in g):
                g.append(s)
                break
        else:
            groups.append([s])
    return groups


def norm(s: str) -> str:
    s = s.lower().replace("st.", "saint").replace("ste-", "sainte-").replace("st-", "saint-")
    s = re.sub(r"[àâä]", "a", re.sub(r"[éèêë]", "e", re.sub(r"[îï]", "i", re.sub(r"[ôö]", "o", re.sub(r"[ûùü]", "u", s)))))
    s = s.replace("ç", "c")
    return re.sub(r"[^a-z]", "", s)


def fact(key, label, value, national=None, fmt="int", hi=None, year=None, source=CENSUS_SRC, **extra):
    return {"key": key, "label": label, "value": value, "national": national, "format": fmt, "higher_is": hi,
            "year": year, "source": source, **extra}


def build() -> None:
    world = load_interim("_world")
    bounds = load_interim("statcan_boundaries")
    T = load_interim("statcan_tables")
    places = load_interim("geonames")["places"]
    sites = load_interim("wikidata_sites")
    plants = load_interim("wri_power_plants")["plants"]
    proj, grid = MapProjection(**world["projection"]), HexGrid(**world["grid"])
    owner, cover, pct = world["owner"], world["cover"], world["pct"]
    cell_county = world.get("county") or [max(set(s), key=s.count) if s else -1 for s in world["county_samples"]]
    geoids = world["counties"]
    gindex = {g: k for k, g in enumerate(geoids)}
    cmeta = {c["geoid"]: c for c in bounds["counties"]}
    smeta = {s["fips"]: s for s in bounds["states"]}
    fips_list = world["states"]
    fips_index = {f: i for i, f in enumerate(fips_list)}
    pending = defaultdict(list)
    EST = T["latest_estimate"]
    est, cpop = T["estimates"], T["census_pop"]
    quarterly = T["quarterly"]
    latest_q = T["latest_quarter"]
    nat_pop = cpop[CAN]
    lfs_month = T["latest_lfs"]
    _q = T["quarterly"].get(CAN) or {}
    nat_growth_ref = [round(_q[f"{T['latest_estimate']}-07-01"] / _q[f"{CENSUS_YEAR}-07-01"] - 1, 4)
                      if _q.get(f"{T['latest_estimate']}-07-01") and _q.get(f"{CENSUS_YEAR}-07-01") else None]

    def growth(dg):
        e = est.get(dg) or {}
        a, b = e.get(str(CENSUS_YEAR)), e.get(EST)
        if not a or not b:
            return None
        gr = b / a - 1
        return round(gr, 4) if abs(gr) <= GROWTH_CAP else None

    def series(dg):
        e = est.get(dg)
        return {y: round(v) for y, v in sorted(e.items()) if y >= "2016"} if e else None

    # ---- per-cell point yields (Production, Science, Culture) and cropland (Food) ---------------------------------
    n = grid.size
    cell_y = {k: [0.0] * n for k in ("production", "science", "culture")}

    def put(key, lon, lat, v=1.0):
        if lon is None or lat is None:
            return None
        c = land_cell(grid, owner, *proj(lon, lat), max_rings=2)
        if c >= 0:
            cell_y[key][c] += v
        return c

    for p in plants:
        if p["mw"]:
            put("production", p["lon"], p["lat"], p["mw"])
    for u in sites["universities"]:
        put("science", u["lon"], u["lat"])
    for g in whs_properties(sites["whs"]):
        put("culture", g[0]["lon"], g[0]["lat"])
    for cat in sites.get("pending", []):
        pending["sources"].append({"what": f"Wikidata {cat}", "why": "query did not return (rate limit)"})
    crop_pct = pct.get("crop") if isinstance(pct, dict) else None

    def cropland_km2(cells):
        if not crop_pct:
            return None
        return round(sum((crop_pct[c] or 0) / 100 * HEX_AREA_KM2 for c in cells if owner[c] >= 0))

    def sum_cells(cells):
        return {**{k: round(sum(cell_y[k][c] for c in cells), 1) for k in cell_y}, "food": cropland_km2(cells)}

    # ---- facts --------------------------------------------------------------------------------------------------
    nat_inc, nat_h, nat_lab = T["income"].get(CAN, {}), T["housing"].get(CAN, {}), T["labour_census"].get(CAN, {})
    nat_mt, nat_imm, nat_ind = T["mother_tongue"].get(CAN, {}), T["immigrants"].get(CAN, {}), T["indigenous"].get(CAN, {})
    nat_edu = T["education"].get(CAN, {})

    def people_facts(dg, pop_row=None):
        p = pop_row or cpop.get(dg) or {}
        out = [fact("population", "Population, 2021", p.get("pop2021"), nat_pop["pop2021"]),
               fact("change_2016", "Change since 2016", ratio(p.get("change"), 100), ratio(nat_pop["change"], 100),
                    "pct", "neutral", "2016-2021"),
               fact("density", "People per km²", p.get("density"), nat_pop["density"], "float", "neutral"),
               fact("dwellings", "Private dwellings", p.get("dwellings"), nat_pop["dwellings"])]
        mt = T["mother_tongue"].get(dg)
        if mt:
            out += [fact("french", "Mother tongue French", mt.get("french"), nat_mt.get("french"), "pct", "neutral"),
                    fact("other_lang", "Mother tongue neither English nor French", mt.get("other"),
                         nat_mt.get("other"), "pct", "neutral")]
        im = T["immigrants"].get(dg)
        if im:
            out += [fact("immigrants", "Immigrants", im.get("immigrants"), nat_imm.get("immigrants"), "pct", "neutral"),
                    fact("recent", "  arrived 2016-2021", im.get("recent"), nat_imm.get("recent"), "pct", "neutral")]
        ind = T["indigenous"].get(dg)
        if ind:
            out += [fact("indigenous", "Indigenous identity", ind.get("indigenous"), nat_ind.get("indigenous"), "pct",
                         "neutral")]
        ed = T["education"].get(dg)
        if ed:
            out += [fact("degree", "Bachelor's degree or higher (aged 25-64)", ed.get("degree"), nat_edu.get("degree"),
                         "pct", "good")]
        return [f for f in out if f["value"] is not None]

    def money_facts(dg):
        inc, h, lab = T["income"].get(dg, {}), T["housing"].get(dg, {}), T["labour_census"].get(dg, {})
        val, sh = T["dwelling_value"].get(dg, {}), T["shelter_cost"].get(dg, {})
        out = [fact("median_income", "Median household income (2020)", inc.get("median_total"),
                    nat_inc.get("median_total"), "cad", "good", "2020"),
               fact("median_after_tax", "  after tax", inc.get("median_after_tax"), nat_inc.get("median_after_tax"),
                    "cad", "good", "2020"),
               fact("home_value", "Median home value (owner's estimate)", val.get("median_value"),
                    T["dwelling_value"].get(CAN, {}).get("median_value"), "cad", "neutral", "2021"),
               fact("rent", "Median monthly shelter cost, renters", sh.get("median_renter"),
                    T["shelter_cost"].get(CAN, {}).get("median_renter"), "cad", "neutral", "2021"),
               fact("owners", "Households that own their home", h.get("owner_share"), nat_h.get("owner_share"), "pct",
                    "neutral"),
               fact("unaffordable", "Households spending 30%+ of income on shelter", h.get("unaffordable"),
                    nat_h.get("unaffordable"), "pct", "bad"),
               fact("core_need", "Households in core housing need", h.get("core_need"), nat_h.get("core_need"), "pct",
                    "bad"),
               fact("unemployment_2021", "Unemployment rate (census, May 2021)", lab.get("unemployment"),
                    nat_lab.get("unemployment"), "pct", "bad", "2021")]
        return [f for f in out if f["value"] is not None]

    def now_facts(dg, kind):
        e = est.get(dg) or {}
        out = []
        if e.get(EST):
            out.append(fact("pop_est", f"Population, 1 July {EST} (estimate)", round(e[EST]),
                            round(_q[f"{EST}-07-01"]) if _q.get(f"{EST}-07-01") else None, year=EST, source=EST_SRC))
        g = growth(dg)
        if g is not None:
            out.append(fact("growth", f"Growth since 2021 (to July {EST})", g, nat_growth_ref[0], "pct", "neutral",
                            f"2021-{EST}", EST_SRC))
        l = (T["lfs"].get(dg) or {}).get(lfs_month)
        if l:
            out.append(fact("unemployment", f"Unemployment rate ({lfs_month})", l.get("unemployment"),
                            (T["lfs"].get(CAN) or {}).get(lfs_month, {}).get("unemployment"), "pct", "bad", lfs_month,
                            LFS_SRC + (" (three-month moving average)" if kind == "cma" else "")))
        return out

    # ---- districts (census divisions) ---------------------------------------------------------------------------
    cells_of_county = defaultdict(list)
    for i, k in enumerate(cell_county):
        if k is not None and k >= 0 and owner[i] >= 0:
            cells_of_county[k].append(i)
    county_rows = []
    for k, g in enumerate(geoids):
        m = cmeta[g]
        dg = dg_cd(g)
        p = cpop.get(dg) or {}
        cells = cells_of_county.get(k, [])
        land_cells = [c for c in cells if cover[c]]
        if not p:
            pending["districts"].append({"district": m["name"], "state": smeta[m["state_fips"]]["name"],
                                         "why": "not in the census tables"})
        inc, h = T["income"].get(dg, {}), T["housing"].get(dg, {})
        lab = T["labour_census"].get(dg, {})
        county_rows.append({
            "geoid": g, "name": m["name"], "type": m.get("type"), "state": smeta[m["state_fips"]]["abbr"],
            "si": fips_index[m["state_fips"]], "population": p.get("pop2021"),
            "pop_est": round(est[dg][EST]) if est.get(dg, {}).get(EST) else None,
            "growth": growth(dg), "change_2016": ratio(p.get("change"), 100),
            "households": p.get("households"), "land_km2": p.get("land_km2") or m.get("land_km2"),
            "density": p.get("density"),
            "median_income": inc.get("median_total"), "median_after_tax": inc.get("median_after_tax"),
            "unemployment": lab.get("unemployment"), "participation": lab.get("participation"),
            "unaffordable": h.get("unaffordable"), "core_need": h.get("core_need"), "owner_share": h.get("owner_share"),
            "french": (T["mother_tongue"].get(dg) or {}).get("french"),
            "immigrants": (T["immigrants"].get(dg) or {}).get("immigrants"),
            "indigenous": (T["indigenous"].get(dg) or {}).get("indigenous"),
            "degree": (T["education"].get(dg) or {}).get("degree"),
            "land": {kk: (round(sum(pct[kk][c] for c in land_cells) / len(land_cells) / 100, 4) if land_cells else None)
                     for kk in PCT_KEYS},
            "cells": cells, "cell": cells[len(cells) // 2] if cells else -1,
            "yields": {**sum_cells(cells), "gold": None},
            "facts": {"People · Census 2021": people_facts(dg), f"Today · estimates to {EST}": now_facts(dg, "cd"),
                      "Income & housing · Census 2021": money_facts(dg)},
        })
    pending["district_gdp"] = [{"what": "GDP of census divisions", "why": "Statistics Canada publishes GDP for "
                                "provinces and for census metropolitan areas, not for census divisions"}]

    # ---- provinces and territories ------------------------------------------------------------------------------
    gdp_pr = T["gdp_province"]
    gdp_year = max(y for v in gdp_pr.values() for y in v)
    nat_gdp_rows = gdp_pr.get(CAN) or {}
    cells_of_state = defaultdict(list)
    for i, o in enumerate(owner):
        if o >= 0:
            cells_of_state[o].append(i)
    by_state = defaultdict(list)
    for r in county_rows:
        by_state[r["si"]].append(r)

    def gdp_facts(rows, total):
        out = []
        for key, label in SECTORS:
            v = rows.get(key)
            if v is not None and total:
                out.append(fact(re.sub(r"[^a-z]+", "_", label.lower()).strip("_"), label, round(v / total, 4), None,
                                "pct", "neutral", gdp_year, GDP_PR_SRC + ", current dollars"))
        return out

    states = []
    for si, f in enumerate(fips_list):
        m = smeta[f]
        dg = dg_pr(f)
        p = cpop.get(dg) or {}
        rows = (gdp_pr.get(dg) or {}).get(gdp_year, {})
        gdp = rows.get("All industries [T001]")
        if gdp is None:
            pending["state_gdp"].append({"state": m["name"], "why": f"no {gdp_year} GDP in table 36-10-0711"})
        cells = cells_of_state[si]
        land_cells = [c for c in cells if cover[c]]
        q = quarterly.get(dg) or {}
        inc, h = T["income"].get(dg, {}), T["housing"].get(dg, {})
        lfs = (T["lfs"].get(dg) or {}).get(lfs_month, {})
        states.append({
            "fips": f, "abbr": m["abbr"], "iso": m["iso"], "name": m["name"], "name_fr": m.get("name_fr"),
            "wikidata": None, "population": p.get("pop2021"), "population_year": CENSUS_YEAR,
            "pop_now": round(q[latest_q]) if q.get(latest_q) else None, "pop_now_date": latest_q,
            "employed": lfs.get("employment"),
            "yields": {**sum_cells(cells), "gold": gdp},
            "jobs": {}, "median_income": inc.get("median_total"), "median_rent": None,
            "home_value": None, "unemployment": lfs.get("unemployment"), "rent_burden": h.get("unaffordable"),
            "facts": {"People · Census 2021": people_facts(dg), f"Today · estimates to {latest_q[:7]}":
                      [*([fact("pop_now", f"Population, {latest_q}", round(q[latest_q]),
                               round(quarterly[CAN][latest_q]) if quarterly.get(CAN, {}).get(latest_q) else None,
                               year=latest_q, source=EST_SRC)] if q.get(latest_q) else []), *now_facts(dg, "pr")],
                      "Income & housing · Census 2021": money_facts(dg),
                      f"Economy by sector · {gdp_year}": gdp_facts(rows, gdp)},
            "gdp": gdp, "gdp_year": gdp_year,
            "gdp_by_sector": {lab: rows.get(k) for k, lab in SECTORS if rows.get(k) is not None} or None,
            "gdp_series": {y: v.get("All industries [T001]") for y, v in sorted((gdp_pr.get(dg) or {}).items())
                           if v.get("All industries [T001]")},
            "growth": growth(dg), "growth_years": [CENSUS_YEAR, int(EST)],
            "pop_series": series(dg) or {str(CENSUS_YEAR): p.get("pop2021")},
            "households": p.get("households"), "ranks": {},
            "label": label_anchor(grid, owner, si, m["name"]),
            "land": ({k: round(sum(pct[k][c] for c in land_cells) / len(land_cells) / 100, 3) for k in PCT_KEYS}
                     if land_cells else None),
            "energy": None, "land_km2": p.get("land_km2"), "districts": len(by_state[si]),
        })
    # quarterly series as July 1 values for provinces (2021 boundaries do not matter at this level)
    for s in states:
        q = quarterly.get(dg_pr(s["fips"])) or {}
        jul = {d[:4]: round(v) for d, v in sorted(q.items()) if d.endswith("-07-01") and d >= "2016"}
        if jul:
            s["pop_series"] = jul
            a, b = jul.get(str(CENSUS_YEAR)), jul.get(EST)
            s["growth"] = round(b / a - 1, 4) if a and b else s["growth"]

    # ---- cities: CMAs and CAs -----------------------------------------------------------------------------------
    cma_parts = defaultdict(list)
    for c in bounds["cmas"]:
        cma_parts[c["cma"]].append(c)
    county_idx = ShapeIndex([Shape([[proj(lon, lat) for lon, lat in r] for r in cmeta[g]["rings"]]) for g in geoids],
                            cell_km=60)
    by_name = defaultdict(list)
    for p in places:
        by_name[norm(p["name"])].append(p)
        by_name[norm(p["ascii"])].append(p)
    pcs = bounds["popcentres"]
    caps = [{**c, "iso": iso} for iso, lst in (sites.get("capitals") or {}).items() for c in lst]
    cities, taken = [], set()
    raw = []
    for cid, parts in cma_parts.items():
        dg = dg_cma(cid, parts[0]["type"])
        p = cpop.get(dg)
        if not p or not p.get("pop2021"):
            pending["cities"].append({"name": parts[0]["name"], "why": "not in the census population table"})
            continue
        raw.append((p["pop2021"], cid, parts, dg, p))
    raw.sort(key=lambda r: -r[0])
    for pop21, cid, parts, dg, p in raw:
        name = parts[0]["name"]
        shapes = [Shape([[proj(lon, lat) for lon, lat in r] for r in part["rings"]]) for part in parts]
        lead = name.split(" - ")[0].split(" (")[0]
        cands = [pl for pl in by_name.get(norm(lead), []) if any(sh.contains(*proj(pl["lon"], pl["lat"])) for sh in shapes)]
        how = "GeoNames place of the same name inside the CMA/CA"
        if cands:
            pt = max(cands, key=lambda pl: pl["pop"])
            lon, lat = pt["lon"], pt["lat"]
        else:
            pcs_in = [pc for pc in pcs if norm(pc["name"].split(" (")[0]) == norm(lead)]
            if pcs_in:
                lon, lat, how = pcs_in[0]["lon"], pcs_in[0]["lat"], "population centre of the same name"
            else:
                pts = [pt for part in parts for r in part["rings"] for pt in r]
                lon, lat, how = sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts), "outline centre"
        x, y = proj(lon, lat)
        cell = land_cell(grid, owner, x, y)
        if cell < 0:
            pending["cities"].append({"name": name, "why": "no land hex near its point"})
            continue
        free = land_cell(grid, owner, x, y, taken=taken, max_rings=2)
        cell = free if free >= 0 else cell
        taken.add(cell)
        fp = sorted({i for i in range(n) if owner[i] >= 0 and any(sh.contains(*grid.center(*grid.col_row(i))) for sh in shapes)}
                    | {cell}) if len(shapes) else [cell]
        ptype = parts[0]["type"]
        si = owner[cell]
        provs = sorted({smeta[part["state_fips"]]["abbr"] for part in parts},
                       key=lambda a: -sum(1 for part in parts if smeta[part["state_fips"]]["abbr"] == a))
        k = county_idx.locate(x, y)
        inc, h = T["income"].get(dg, {}), T["housing"].get(dg, {})
        lfs = (T["lfs"].get(dg) or {}).get(lfs_month, {})
        val, sh = T["dwelling_value"].get(dg, {}), T["shelter_cost"].get(dg, {})
        gdp_series = {}
        for gdg, s in T["gdp_cma"].items():
            if gdg[4:9] == "S0503" and gdg.endswith(cid):
                gdp_series = s
        gyear = max(gdp_series) if gdp_series else None
        ys = sum_cells(fp)
        city = {
            "id": cid, "name": lead, "full": f"{name}, {' / '.join(provs)}", "census_name": name,
            "kind": "CMA" if ptype == "B" else "CA", "located_by": how,
            "states": provs, "metro": ptype == "B", "capital": False, "province_capital": False,
            "x": round(x, 1), "y": round(y, 1), "cell": cell, "lon": lon, "lat": lat,
            "population": pop21, "population_year": CENSUS_YEAR,
            "pop_est": round(est[dg][EST]) if est.get(dg, {}).get(EST) else None,
            "employed": lfs.get("employment"), "households": p.get("households"),
            "yields": {**ys, "gold": gdp_series.get(gyear) if gyear else None},
            "jobs": {}, "median_income": inc.get("median_total"), "median_rent": sh.get("median_renter"),
            "home_value": val.get("median_value"), "unemployment": lfs.get("unemployment"),
            "rent_burden": h.get("unaffordable_renters"),
            "gdp": gdp_series.get(gyear) if gyear else None, "gdp_year": int(gyear) if gyear else None,
            "gdp_by_industry": None, "gdp_undisclosed": None, "gdp_estimated": None,
            "growth": growth(dg), "growth_years": [CENSUS_YEAR, int(EST)],
            "counties": [geoids[k]] if k >= 0 else [], "footprint": fp, "pop_series": series(dg),
            "ranks": {}, "peers": [],
            "facts": {"People · Census 2021": people_facts(dg, p), f"Today · estimates to {EST}": now_facts(dg, "cma"),
                      "Income & housing · Census 2021": money_facts(dg),
                      **({f"Economy · GDP {gyear}": [fact("gdp", "GDP at basic prices", gdp_series[gyear], None,
                                                          "cad", "good", gyear, GDP_CMA_SRC + ", current dollars")]}
                         if gyear else {})},
        }
        if not gyear and ptype == "B":
            pending["city_gdp"].append({"name": lead, "why": "not in table 36-10-0468"})
        cities.append(city)
    pending["always"] = [
        {"what": "GDP of census agglomerations (cities under 100,000)",
         "why": "Statistics Canada publishes GDP for census metropolitan areas only"},
        {"what": "Census 2021 counts after 2021", "why": "the next census (2026) has not released results; "
         "population today uses Statistics Canada's official estimates instead"},
    ]

    # national and provincial capitals: the city whose point is nearest the capital's Wikidata point
    for cap in caps:
        cx, cy = proj(cap["lon"], cap["lat"])
        best = min(cities, key=lambda c: math.dist((c["x"], c["y"]), (cx, cy)), default=None)
        if best and math.dist((best["x"], best["y"]), (cx, cy)) <= 30:
            if cap["iso"] == "CA":
                best["capital"] = True
            else:
                best["province_capital"] = True
                best.setdefault("capital_of", []).append(cap["iso"].split("-")[1])
        elif cap["iso"] != "CA":
            # a capital that is not a CMA or CA (Iqaluit): mapped with its municipality's census count
            csd = [d for d, v in T["names"].items() if d.startswith("2021A0005") and norm(v.split(",")[0]) ==
                   norm(cap["name"])]
            p = cpop.get(csd[0]) if csd else None
            if not p:
                pending["state_capitals"].append({"state": cap["iso"], "why": f"{cap['name']}: no census count"})
                continue
            cell = land_cell(grid, owner, cx, cy, taken=taken, max_rings=4)
            if cell < 0:
                continue
            taken.add(cell)
            cities.append({
                "id": f"CSD{csd[0][-7:]}", "name": cap["name"], "full": f"{cap['name']}, {cap['iso'].split('-')[1]}",
                "census_name": cap["name"], "kind": "municipality", "located_by": "Wikidata capital point",
                "states": [cap["iso"].split("-")[1]], "metro": False, "capital": False, "province_capital": True,
                "capital_of": [cap["iso"].split("-")[1]],
                "x": round(cx, 1), "y": round(cy, 1), "cell": cell, "lon": cap["lon"], "lat": cap["lat"],
                "population": p["pop2021"], "population_year": CENSUS_YEAR, "pop_est": None, "employed": None,
                "households": p.get("households"), "yields": {**sum_cells([cell]), "gold": None}, "jobs": {},
                "median_income": None, "median_rent": None, "home_value": None, "unemployment": None,
                "rent_burden": None, "gdp": None, "gdp_year": None, "gdp_by_industry": None, "gdp_undisclosed": None,
                "gdp_estimated": None, "growth": None, "growth_years": [CENSUS_YEAR, int(EST)],
                "counties": [], "footprint": [cell], "pop_series": {"2016": p.get("pop2016"), "2021": p["pop2021"]},
                "ranks": {}, "peers": [], "facts": {"People · Census 2021": people_facts(csd[0], p)}})
    have_cap = {cap["iso"] for cap in caps}
    for f, m in smeta.items():
        if m["iso"] not in have_cap:
            pending["state_capitals"].append({"state": m["name"], "why": "Wikidata did not return its capital (P36)"})
    cities.sort(key=lambda c: -c["population"])

    # ranks & peers
    rank_keys = ["population", "gdp", "gdp_per_capita", "growth"] + YIELD_KEYS

    def value(c, key):
        if key == "gdp_per_capita":
            return c["gdp"] / c["population"] if c["gdp"] and c["population"] else None
        return c["yields"][key] if key in YIELD_KEYS else c[key]

    for key in rank_keys:
        ranked = sorted((c for c in cities if value(c, key) is not None), key=lambda c: (-value(c, key), -c["population"]))
        for r, c in enumerate(ranked, 1):
            c["ranks"][key] = r
        for c in cities:
            c["ranks"].setdefault(key, None)
    for c in cities:
        others = sorted((o for o in cities if o is not c), key=lambda o: abs(math.log(o["population"] / c["population"])))
        c["peers"] = [o["id"] for o in others[:PEERS]]
    for key in YIELD_KEYS:
        ranked = sorted((s for s in states if s["yields"][key] is not None), key=lambda s: -s["yields"][key])
        for r, s in enumerate(ranked, 1):
            s["ranks"][key] = r
        for s in states:
            s["ranks"].setdefault(key, None)
    city_of_county = {}
    for c in cities:
        for g in c["counties"]:
            city_of_county.setdefault(g, c["id"])

    # ---- nation -------------------------------------------------------------------------------------------------
    nat_lfs = (T["lfs"].get(CAN) or {}).get(lfs_month, {})
    nat_q = quarterly.get(CAN) or {}
    nat_series = {d[:4]: round(v) for d, v in sorted(nat_q.items()) if d.endswith("-07-01") and d >= "2016"}
    nat_growth = (round(nat_series[EST] / nat_series[str(CENSUS_YEAR)] - 1, 4)
                  if nat_series.get(EST) and nat_series.get(str(CENSUS_YEAR)) else None)
    nat_gdp = nat_gdp_rows.get(gdp_year, {}).get("All industries [T001]")
    gdp_note = f"GDP at basic prices, {gdp_year} (table 36-10-0711)"
    if nat_gdp is None and all(s["gdp"] for s in states):
        nat_gdp = sum(s["gdp"] for s in states)  # the table has no Canada row: the 13 provinces and territories
        gdp_note = f"Sum of the 13 provinces' and territories' GDP at basic prices, {gdp_year} (table 36-10-0711)"
    nation = {
        "vintage": f"Census {CENSUS_YEAR}; estimates to {latest_q}", "year": int(EST),
        "gdp_vintage": gdp_note,
        "nation": {
            "population": nat_pop["pop2021"], "population_year": CENSUS_YEAR,
            "pop_now": round(quarterly[CAN][latest_q]) if quarterly.get(CAN, {}).get(latest_q) else None,
            "pop_now_date": latest_q, "employed": nat_lfs.get("employment"), "jobs": {},
            "yields": {"food": sum(s["yields"]["food"] or 0 for s in states), "gold": nat_gdp,
                       **{k: round(sum(s["yields"][k] for s in states), 1) for k in ("production", "science", "culture")}},
            "median_income": nat_inc.get("median_total"), "median_rent": T["shelter_cost"].get(CAN, {}).get("median_renter"),
            "home_value": T["dwelling_value"].get(CAN, {}).get("median_value"),
            "unemployment": nat_lfs.get("unemployment"), "rent_burden": nat_h.get("unaffordable_renters"),
            "gdp": nat_gdp, "gdp_year": gdp_year, "gdp_by_industry": None, "gdp_undisclosed": None,
            "gdp_estimated": None, "growth": nat_growth, "growth_years": [CENSUS_YEAR, int(EST)],
            "pop_series": nat_series, "lfs_month": lfs_month,
        },
        "yields": YIELDS,
        "industries": {},
        "jobs_source": None,
        "country": "Canada",
        "currency": "CAD",
    }

    # ---- counties.json -------------------------------------------------------------------------------------------
    fields = [
        ("geoid", "Census division code", "text", None, "neutral", "statcan_boundaries", "CDUID (province + 2 digits)."),
        ("name", "Census division", "text", None, "neutral", "statcan_boundaries", "Census division name."),
        ("type", "Type", "text", None, "neutral", "statcan_boundaries", "Census division type (county, regional "
         "district, regional county municipality ...)."),
        ("state", "Province", "text", None, "neutral", "statcan_boundaries", "ISO 3166-2:CA code."),
        ("population", "Population (2021)", "int", "people", "neutral", "statcan_tables", "2021 Census."),
        ("pop_est", f"Population (July {EST})", "int", "people", "neutral", "statcan_tables",
         "Official estimate, table 17-10-0152 (2021 boundaries)."),
        ("growth", f"Growth 2021-{EST}", "pct", None, "neutral", "statcan_tables",
         "Change between the July 1 estimates of 2021 and the latest year, same vintage."),
        ("change_2016", "Change 2016-2021 (census)", "pct", None, "neutral", "statcan_tables", "2021 Census."),
        ("households", "Households", "int", "households", "neutral", "statcan_tables", "2021 Census."),
        ("land_km2", "Land area", "km2", "km²", "neutral", "statcan_tables", "2021 Census."),
        ("density", "Density", "float", "people / km²", "neutral", "statcan_tables", "2021 Census."),
        ("median_income", "Median household income (2020)", "cad", "$", "good", "statcan_tables",
         "Median total income of households, 2020, table 98-10-0057."),
        ("median_after_tax", "Median after-tax household income (2020)", "cad", "$", "good", "statcan_tables",
         "Table 98-10-0057."),
        ("unemployment", "Unemployment rate (May 2021)", "pct", None, "bad", "statcan_tables",
         "2021 Census, reference week in May 2021 (pandemic), table 98-10-0485."),
        ("participation", "Participation rate (2021)", "pct", None, "good", "statcan_tables", "2021 Census."),
        ("unaffordable", "Spending 30%+ on shelter", "pct", None, "bad", "statcan_tables",
         "Share of households spending 30% or more of income on shelter, table 98-10-0259."),
        ("core_need", "Core housing need", "pct", None, "bad", "statcan_tables", "Table 98-10-0259."),
        ("owner_share", "Homeowners", "pct", None, "neutral", "statcan_tables", "Owner households ÷ households."),
        ("french", "French mother tongue", "pct", None, "neutral", "statcan_tables", "Table 98-10-0220."),
        ("immigrants", "Immigrants", "pct", None, "neutral", "statcan_tables", "Table 98-10-0348."),
        ("indigenous", "Indigenous identity", "pct", None, "neutral", "statcan_tables", "Table 98-10-0266."),
        ("degree", "Bachelor's or higher (25-64)", "pct", None, "good", "statcan_tables", "Table 98-10-0387."),
        ("forest", "Forest", "pct", None, "neutral", "worldcover", "Share of land that is tree cover."),
        ("crop", "Cropland", "pct", None, "neutral", "worldcover", "Share of land that is cropland."),
        ("developed", "Built-up", "pct", None, "neutral", "worldcover", "Share of land that is built-up."),
        ("cbsa", "City", "text", None, "neutral", "statcan_boundaries", "The CMA/CA whose point is in the division."),
        ("cell", "Map cell", "int", None, "neutral", "statcan_boundaries", "A representative land hex of the division."),
    ]
    columns = [f[0] for f in fields]
    rows = [[{**r, **{k: r["land"][k] for k in ("forest", "crop", "developed")},
              "cbsa": city_of_county.get(r["geoid"])}.get(c) for c in columns] for r in county_rows]
    counties_doc = {"vintage": f"Census {CENSUS_YEAR} and estimates to {EST}",
                    "fields": [{"key": k, "label": lab, "format": fmt, "unit": unit, "higher_is": hi, "source": src,
                                "description": desc} for k, lab, fmt, unit, hi, src, desc in fields],
                    "columns": columns, "rows": rows,
                    "facts": {r["geoid"]: r["facts"] for r in county_rows}}
    nation["pending"] = dict(pending)
    write_web("cities.json", cities)
    write_web("states.json", states)
    write_web("nation.json", nation)
    write_web("counties.json", counties_doc)
    save_interim("_economy", {
        **{f"county_{k}": [r[k] for r in county_rows] for k in (
            "density", "growth", "median_income", "unemployment", "unaffordable", "core_need", "owner_share",
            "french", "immigrants", "indigenous", "degree", "change_2016")},
        "est_year": EST, "lfs_month": lfs_month,
    })
    save_interim("_pending", dict(pending))
    print(f"    {len(cities)} cities ({sum(1 for c in cities if c['metro'])} CMAs), {len(states)} provinces/territories, "
          f"{len(county_rows)} census divisions; pending: { {k: len(v) for k, v in pending.items()} }")
