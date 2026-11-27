"""Provinces and territories, census divisions, census metropolitan areas / agglomerations and population centres of
Canada: Statistics Canada's 2021 Census cartographic boundary files.

Read from Statistics Canada's own map service (geo.statcan.gc.ca, the ArcGIS REST service behind its boundary file
pages), which serves the same 2021 cartographic boundary layers (`lpr_000b21s_e`, `lcd_000b21s_e`, `lcma000b21s_e`,
`lpc_000b21s_e`) as GeoJSON in lon/lat. The service simplifies each outline to about 500 m (maxAllowableOffset), the
same detail the hex map can show; the download pages of the boundary files themselves cannot be reached from the
build machine.

* Provinces and territories: 13, keyed by their Standard Geographical Classification code (PRUID: 10 NL ... 62 NU).
* Census divisions: 293 (counties, regional districts, regional municipalities and their equivalents), keyed by CDUID.
* Census metropolitan areas and census agglomerations: the 2021 delineation (CMATYPE B = CMA, K / D = CA), keyed by
  CMAPUID (province + CMAUID, since a CMA that crosses a provincial border, Ottawa - Gatineau, has one part in each).
* Population centres: 1,030 (small, medium and large), keyed by PCUID; used to place cities.
"""

from __future__ import annotations

import json
import math
import time
import urllib.parse
import urllib.request

from ..core.fetch import record
from ..core.geo import geojson_rings
from ..core.source import Source, SourceInfo

SERVICE = "https://geo.statcan.gc.ca/geo_wa/rest/services/2021/Cartographic_boundary_files/MapServer"
LAYERS = {"provinces": 0, "divisions": 4, "cmas": 6, "popcentres": 7}
OFFSET_DEG = {"provinces": 0.006, "divisions": 0.005, "cmas": 0.003, "popcentres": 0.002}
PAGE = 200
SIMPLIFY_DEG = 0.005

# Standard Geographical Classification province codes -> ISO 3166-2:CA, and the names used on the map.
PROV = {"10": ("NL", "Newfoundland and Labrador"), "11": ("PE", "Prince Edward Island"), "12": ("NS", "Nova Scotia"),
        "13": ("NB", "New Brunswick"), "24": ("QC", "Quebec"), "35": ("ON", "Ontario"), "46": ("MB", "Manitoba"),
        "47": ("SK", "Saskatchewan"), "48": ("AB", "Alberta"), "59": ("BC", "British Columbia"),
        "60": ("YT", "Yukon"), "61": ("NT", "Northwest Territories"), "62": ("NU", "Nunavut")}
CD_TYPES = {"CDR": "Census division", "CT": "County", "CTY": "County", "CU": "United counties", "DIS": "District",
            "DM": "District municipality", "MRC": "Regional county municipality", "RD": "Regional district",
            "REG": "Region", "RM": "Regional municipality", "TÉ": "Territory equivalent", "TER": "Territory",
            "UC": "United counties"}


def _get(url):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "canadaciv-pipeline"}),
                                        timeout=180) as r:
                return json.load(r)
        except Exception:
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))


def _simplify(ring):
    if len(ring) < 8:
        return ring
    out = [ring[0]]
    for p in ring[1:-1]:
        if math.dist(p, out[-1]) >= SIMPLIFY_DEG:
            out.append(p)
    out.append(ring[-1])
    return out if len(out) >= 4 else ring


MIN_RING_DEG = 0.03  # islets smaller than about 3 km across are dropped (the hexes are 25 km); a feature keeps its
# largest ring whatever its size


def _rings(geom):
    rings = [r for r in (_simplify(r) for r in geojson_rings(geom)) if len(r) >= 4]
    if len(rings) <= 1:
        return rings

    def span(r):
        xs, ys = [p[0] for p in r], [p[1] for p in r]
        return max(max(xs) - min(xs), max(ys) - min(ys))

    big = max(rings, key=span)
    return [r for r in rings if r is big or span(r) >= MIN_RING_DEG]


class StatcanBoundaries(Source):
    info = SourceInfo(
        id="statcan_boundaries",
        title="2021 Census cartographic boundary files (provinces, census divisions, CMAs/CAs, population centres)",
        publisher="Statistics Canada",
        homepage="https://www12.statcan.gc.ca/census-recensement/2021/geo/sip-pis/boundary-limites/index2021-eng.cfm",
        license="Statistics Canada Open Licence",
        description="Outlines of the 13 provinces and territories, the 293 census divisions, the census metropolitan "
        "areas and census agglomerations and the population centres of the 2021 Census, from Statistics Canada's "
        "map service (geo.statcan.gc.ca).",
        used_for=["Provinces", "Census divisions (the map's districts)", "Metro areas", "City positions"],
    )

    def fetch(self, force=False):
        for name, layer in LAYERS.items():
            rel = f"{name}.geojson"
            if (self.raw_dir / rel).exists() and not force:
                continue
            feats, offset = [], 0
            while True:
                q = {"where": "1=1", "outFields": "*", "returnGeometry": "true", "outSR": 4326,
                     "maxAllowableOffset": OFFSET_DEG[name], "f": "geojson", "orderByFields": "OBJECTID",
                     "resultOffset": offset, "resultRecordCount": PAGE}
                d = _get(f"{SERVICE}/{layer}/query?{urllib.parse.urlencode(q)}")
                feats += d.get("features") or []
                print(f"    ↓ {name}: {len(feats)}", flush=True)
                if len(d.get("features") or []) < PAGE:
                    break
                offset += PAGE
            self.raw_dir.mkdir(parents=True, exist_ok=True)
            (self.raw_dir / rel).write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
            record(self.id, rel, f"{SERVICE}/{layer}/query (outSR 4326, maxAllowableOffset {OFFSET_DEG[name]})",
                   note=f"{len(feats)} features, all pages")

    def _load(self, name):
        return json.loads((self.raw_dir / f"{name}.geojson").read_text())["features"]

    def process(self):
        states = []
        for f in self._load("provinces"):
            p = f["properties"]
            abbr, name = PROV[p["PRUID"]]
            states.append({"fips": p["PRUID"], "iso": f"CA-{abbr}", "abbr": abbr, "name": name,
                           "name_fr": p.get("PRFNAME"), "wikidata": None, "rings": _rings(f["geometry"])})
        states.sort(key=lambda s: s["fips"])
        counties = []
        for f in self._load("divisions"):
            p = f["properties"]
            counties.append({"geoid": p["CDUID"], "name": p["CDNAME"], "state_fips": p["PRUID"],
                             "type": CD_TYPES.get(p.get("CDTYPE"), p.get("CDTYPE")), "type_code": p.get("CDTYPE"),
                             "land_km2": p.get("LANDAREA"), "code": p["CDUID"], "wikidata": None,
                             "rings": _rings(f["geometry"])})
        counties.sort(key=lambda c: c["geoid"])
        cmas = []
        for f in self._load("cmas"):
            p = f["properties"]
            cmas.append({"id": p["CMAPUID"], "cma": p["CMAUID"], "name": p["CMANAME"], "type": p["CMATYPE"],
                         "state_fips": p["PRUID"], "land_km2": p.get("LANDAREA"), "rings": _rings(f["geometry"])})
        pcs = []
        for f in self._load("popcentres"):
            p = f["properties"]
            rings = _rings(f["geometry"])
            pts = [pt for r in rings for pt in r]
            if not pts:
                continue
            pcs.append({"id": p["PCUID"], "name": p["PCNAME"], "class": p.get("PCCLASS"), "type": p.get("PCTYPE"),
                        "state_fips": p["PRUID"], "lon": sum(x for x, _ in pts) / len(pts),
                        "lat": sum(y for _, y in pts) / len(pts), "rings": rings})
        print(f"    {len(states)} provinces/territories, {len(counties)} census divisions, {len(cmas)} CMA/CA parts, "
              f"{len(pcs)} population centres")
        return {"vintage": "Statistics Canada, 2021 Census cartographic boundary files",
                "_files": [f"{n}.geojson" for n in LAYERS], "states": states, "counties": counties,
                "cmas": cmas, "popcentres": pcs}
