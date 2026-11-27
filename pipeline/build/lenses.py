"""Lenses: one value per hex for the map's colour overlays (see docs/DATA_CONTRACTS.md, lenses.json).

District values are spread to hexes in proportion to how much of each district the hex covers (its 7 samples),
weighted by population for rates. State values (income per person) colour every hex of the state. Earthquakes count USGS
epicentres near each hex. Land lenses come from world.json's WorldCover shares.
"""

from __future__ import annotations

import math
from collections import Counter

from ..core.geo import MapProjection
from ..core.hexgrid import HexGrid
from ..core.store import load_interim, write_web
from .people import FAITH_CATEGORIES
from .yields import HEX_AREA_KM2

REQUIRES = ["_world", "_economy", "usgs_quakes", "states.json"]
PRODUCES = ["lenses.json"]

GROUPS = [
    {"id": "people", "name": "People"},
    {"id": "prosperity", "name": "Prosperity"},
    {"id": "knowledge", "name": "Knowledge"},
    {"id": "health", "name": "Housing"},
    {"id": "life", "name": "Daily life"},
    {"id": "faith", "name": "Faith"},
    {"id": "hazards", "name": "Hazards"},
    {"id": "land", "name": "Land"},
]
QUAKE_RADIUS_KM = 50.0
DOMAIN_NOTE = " Colours span the 2nd–98th percentile of hexes; values beyond are drawn at the end colours."


def nice(v: float, up: bool) -> float:
    if v == 0:
        return 0
    mag = 10 ** (math.floor(math.log10(abs(v))) - 1)
    return round((math.ceil if up else math.floor)(v / mag) * mag, 10)


def percentile_domain(values: list, log: bool) -> list[float] | None:
    vals = sorted(v for v in values if v is not None and (v > 0 or not log))
    if not vals:
        return None
    lo, hi = vals[int(0.02 * (len(vals) - 1))], vals[int(0.98 * (len(vals) - 1))]
    lo, hi = nice(lo, False), nice(hi, True)
    return [lo, hi] if hi > lo else [lo, nice(vals[-1], True)]


LAND_LENSES = {
    "forest": (["forest"], {
        "name": "Forest", "icon": "l-forest", "emoji": "🌲",
        "ramp": ["#0b1f0f", "#14401c", "#1f6b2b", "#3a9443", "#7fc07a", "#d5efcd"],
        "description": "Share of the hex's land covered by trees (ESA WorldCover 2021).",
    }),
    "farmland": (["crop", "pasture"], {
        "name": "Farmland", "icon": "l-farmland", "emoji": "🚜",
        "ramp": ["#141d05", "#2f4510", "#557019", "#84a02a", "#b8cf55", "#eef7b8"],
        "description": "Share of the hex's land that is cropland (ESA WorldCover 2021). WorldCover has no "
        "separate pasture class; grazed prairie counts as grassland.",
    }),
    "developed": (["developed"], {
        "name": "Built-up", "icon": "l-developed", "emoji": "🏙️",
        "ramp": ["#121218", "#2c2c3c", "#4b4b66", "#727294", "#a3a3c2", "#e2e2f0"],
        "description": "Share of the hex's land that is built-up (ESA WorldCover 2021): buildings, roads and "
        "other sealed surfaces.",
    }),
}


def build() -> None:
    import json
    from ..core.paths import WEB_DATA

    world = load_interim("_world")
    eco = load_interim("_economy")
    quakes = load_interim("usgs_quakes")["quakes"]
    states = json.loads((WEB_DATA / "states.json").read_text())
    proj, grid = MapProjection(**world["projection"]), HexGrid(**world["grid"])
    owner, samples = world["owner"], world["county_samples"]
    n = grid.size
    density_c = eco["county_density"]

    def spread(per_county, weight_by_people):
        """District values onto hexes: the mean over the districts the hex covers (its 7 samples), weighted by
        how much of the hex each covers, and for rates also by population density."""
        out = [None] * n
        for i, smp in enumerate(samples):
            if owner[i] < 0 or not smp:
                continue
            parts = Counter(k for k in smp if k is not None and k >= 0)
            # Northern divisions publish a density of 0.0 (one decimal): a floor keeps them in the weighting.
            vals = [(per_county[k], h * (max(density_c[k] or 0, 0.01) if weight_by_people else 1))
                    for k, h in parts.items() if per_county[k] is not None]
            w = sum(x for _, x in vals)
            if w:
                out[i] = round(sum(v * x for v, x in vals) / w, 4)
        return out

    density = spread(density_c, False)
    est_year = eco.get("est_year", "")

    def cd(key, weight=True):
        return spread(eco.get(f"county_{key}", [None] * len(density_c)), weight)

    pr_unemp = [None] * n
    pr_vet = [None] * n
    for i, o in enumerate(owner):
        if o >= 0:
            pr_unemp[i] = states[o].get("unemployment")
            pr_vet[i] = states[o].get("veterans")

    # Largest religious answer: each division's counts, in proportion to how much of the division the hex covers.
    fc, land = eco["county_faith_counts"], eco["county_land_km2"]
    tradition = [None] * n
    for i, smp in enumerate(samples):
        if owner[i] < 0 or not smp:
            continue
        tot = [0.0] * len(FAITH_CATEGORIES)
        for k, h in Counter(k for k in smp if k is not None and k >= 0).items():
            if fc[k] and land[k]:
                share = min(1.0, h / len(smp) * HEX_AREA_KM2 / land[k])
                for t, c in enumerate(fc[k]):
                    tot[t] += c * share
        if sum(tot) > 0:
            tradition[i] = max(range(len(tot)), key=lambda t: (tot[t], -t))

    # Earthquakes within QUAKE_RADIUS_KM of the hex centre.
    qxy = [(*proj(q["lon"], q["lat"]), q["mag"]) for q in quakes]
    count = [None] * n
    maxmag = [None] * n
    for i in range(n):
        if owner[i] < 0:
            continue
        cx, cy = grid.center(*grid.col_row(i))
        near = [m for x, y, m in qxy if abs(x - cx) <= QUAKE_RADIUS_KM and abs(y - cy) <= QUAKE_RADIUS_KM
                and math.hypot(x - cx, y - cy) <= QUAKE_RADIUS_KM]
        count[i] = len(near)
        maxmag[i] = max(near) if near else None

    GOLD = ["#2a1a05", "#5a3a0a", "#8f6414", "#c59a2a", "#e8c95a", "#fff1b0"]
    BAD = ["#10241a", "#1f4a33", "#3f7a4f", "#c9a45c", "#d9703a", "#ff5a3a"]
    PURPLE = ["#1b1035", "#4b2377", "#9a3b8a", "#e0645e", "#f9b24a", "#fff3a8"]
    TEAL = ["#14201a", "#25403a", "#3a6a63", "#5f9a92", "#9cc9c0", "#e3f4ef"]
    VIOLET = ["#2a1030", "#55205a", "#7f3f86", "#a86fb0", "#d1a8d6", "#f5e6f7"]
    BLUE = ["#0b1630", "#17305e", "#24508f", "#3c78bd", "#79aee0", "#cfe6fb"]
    CD_NOTE = " By census division (2021 boundaries), averaged over the divisions the hex covers."
    lenses = [
        {
            "id": "density", "group": "people", "name": "Population", "icon": "l-people", "emoji": "👥",
            "unit": "people / km²", "format": "int", "scale": "log", "ramp": PURPLE, "higher_is": "neutral",
            "source": "statcan_tables",
            "description": "Residents per km² at the 2021 Census." + CD_NOTE,
            "values": density,
        },
        {
            "id": "growth", "group": "people", "name": "Growth", "icon": "l-people", "emoji": "📈",
            "unit": f"population change, July 2021 to July {est_year}", "format": "pct", "scale": "linear",
            "ramp": ["#8e2a2a", "#c96a4a", "#e8c9a0", "#a9cf8a", "#4f9a4a", "#1f5f2a"], "higher_is": "neutral",
            "source": "statcan_tables",
            "description": f"Change in population between Statistics Canada's July 1 estimates for 2021 and {est_year} "
            "(table 17-10-0152, one vintage, 2021 boundaries)." + CD_NOTE,
            "values": cd("growth"),
        },
        {
            "id": "french", "group": "people", "name": "French", "icon": "l-people", "emoji": "🗣️",
            "unit": "mother tongue French (2021)", "format": "pct", "scale": "linear", "ramp": BLUE,
            "higher_is": "neutral", "source": "statcan_tables",
            "description": "Share of people whose mother tongue is French only (2021 Census, table 98-10-0220)." + CD_NOTE,
            "values": cd("french"),
        },
        {
            "id": "immigrants", "group": "people", "name": "Immigrants", "icon": "l-people", "emoji": "🌍",
            "unit": "share of people who are immigrants (2021)", "format": "pct", "scale": "linear", "ramp": TEAL,
            "higher_is": "neutral", "source": "statcan_tables",
            "description": "Share of people who are, or have ever been, landed immigrants or permanent residents (2021 "
            "Census, table 98-10-0348)." + CD_NOTE,
            "values": cd("immigrants"),
        },
        {
            "id": "indigenous", "group": "people", "name": "Indigenous", "icon": "l-people", "emoji": "🪶",
            "unit": "Indigenous identity (2021)", "format": "pct", "scale": "linear", "ramp": VIOLET,
            "higher_is": "neutral", "source": "statcan_tables",
            "description": "Share of people with an Indigenous identity: First Nations, Métis or Inuk (Inuit) (2021 "
            "Census, table 98-10-0266)." + CD_NOTE,
            "values": cd("indigenous"),
        },
        {
            "id": "income", "group": "prosperity", "name": "Household income", "icon": "l-income", "emoji": "💵",
            "unit": "median household total income, 2020 ($)", "format": "cad", "scale": "linear", "ramp": GOLD,
            "higher_is": "good", "source": "statcan_tables",
            "description": "Median total income of households in 2020, reported at the 2021 Census (table 98-10-0057). "
            "2020 incomes include pandemic benefits." + CD_NOTE,
            "values": cd("median_income"),
        },
        {
            "id": "degree", "group": "knowledge", "name": "Degrees", "icon": "l-degrees", "emoji": "🎓",
            "unit": "bachelor's degree or higher, aged 25-64 (2021)", "format": "pct", "scale": "linear",
            "ramp": VIOLET, "higher_is": "good", "source": "statcan_tables",
            "description": "Share of people aged 25 to 64 with a bachelor's degree or higher (2021 Census, table "
            "98-10-0387)." + CD_NOTE,
            "values": cd("degree"),
        },
        {
            "id": "unemployment", "group": "prosperity", "name": "Unemployment", "icon": "unemployment", "emoji": "😐",
            "unit": f"unemployment rate, {eco.get('lfs_month', '')}", "format": "pct", "scale": "linear", "ramp": BAD,
            "higher_is": "bad", "source": "statcan_tables",
            "description": "Unemployment rate from the Labour Force Survey, latest month, seasonally adjusted (table "
            "14-10-0287), by province and territory. The territories are three-month moving averages.",
            "note": "Province-wide values: every hex of a province has the same colour.",
            "values": pr_unemp,
        },
        {
            "id": "unaffordable", "group": "health", "name": "Housing cost", "icon": "l-home", "emoji": "🏠",
            "unit": "households spending 30%+ of income on shelter (2021)", "format": "pct", "scale": "linear",
            "ramp": BAD, "higher_is": "bad", "source": "statcan_tables",
            "description": "Share of households spending 30% or more of their total income on shelter costs (2021 "
            "Census, table 98-10-0259)." + CD_NOTE,
            "values": cd("unaffordable"),
        },
        {
            "id": "core_need", "group": "health", "name": "Core housing need", "icon": "l-home", "emoji": "🏚️",
            "unit": "households in core housing need (2021)", "format": "pct", "scale": "linear", "ramp": BAD,
            "higher_is": "bad", "source": "statcan_tables",
            "description": "Share of households in core housing need: their home is unaffordable, crowded or needs "
            "major repairs, and they could not afford an acceptable one nearby (2021 Census, table 98-10-0259)."
            + CD_NOTE,
            "values": cd("core_need"),
        },
        {
            "id": "owners", "group": "health", "name": "Homeowners", "icon": "l-home", "emoji": "🔑",
            "unit": "households that own their home (2021)", "format": "pct", "scale": "linear", "ramp": TEAL,
            "higher_is": "neutral", "source": "statcan_tables",
            "description": "Owner households as a share of all private households (2021 Census, table 98-10-0259)."
            + CD_NOTE,
            "values": cd("owner_share"),
        },
        {
            "id": "home", "group": "prosperity", "name": "Home value", "icon": "l-home", "emoji": "🏠",
            "unit": "median value of dwellings, owner-estimated ($)", "format": "cad", "scale": "log", "ramp": GOLD,
            "higher_is": "neutral", "source": "statcan_profile",
            "description": "Median value of owner-occupied dwellings as estimated by their owners at the 2021 Census "
            "(Census Profile, characteristic 1474)." + CD_NOTE,
            "values": cd("home_value"),
        },
        {
            "id": "poverty", "group": "prosperity", "name": "Low income", "icon": "l-poverty", "emoji": "🥣",
            "unit": "share of people in low income (LIM-AT)", "format": "pct", "scale": "linear", "ramp": BAD,
            "higher_is": "bad", "source": "statcan_tables",
            "description": "Prevalence of low income based on the Low-income measure, after tax (LIM-AT): people in "
            "households whose after-tax income, adjusted for household size, is under half the national median "
            "(2020 incomes, 2021 Census, table 98-10-0103). Canada has no official poverty line in the census; the "
            "Market Basket Measure is the official one but its thresholds are set by region, so the LIM-AT is used "
            "to compare places." + CD_NOTE,
            "note": "2020 incomes include temporary pandemic benefits, which lowered low income that year.",
            "values": cd("low_income"),
        },
        {
            "id": "age", "group": "people", "name": "Median age", "icon": "l-age", "emoji": "🎂",
            "unit": "years", "format": "years", "scale": "linear", "ramp": PURPLE, "higher_is": "neutral",
            "source": "statcan_tables",
            "description": "Median age of residents (2021 Census, table 98-10-0022). A hex mixing several divisions "
            "shows the population-weighted mean of their medians, an approximation of the true median." + CD_NOTE,
            "values": cd("median_age"),
        },
        {
            "id": "veterans", "group": "people", "name": "Veterans", "icon": "l-veterans", "emoji": "🎖️",
            "unit": "share of people aged 17+ who are veterans", "format": "pct", "scale": "linear", "ramp": TEAL,
            "higher_is": "neutral", "source": "statcan_tables",
            "description": "Veterans of the Canadian Armed Forces (Regular Force or Primary Reserve, no longer "
            "serving) as a share of people aged 17 and over in private households (2021 Census, the first to ask, "
            "table 98-10-0144), by province and territory.",
            "note": "Province-wide values: the census publishes military service for provinces and CMAs, not for "
            "census divisions.",
            "values": pr_vet,
        },
        {
            "id": "broadband", "group": "knowledge", "name": "Broadband", "icon": "l-broadband", "emoji": "📡",
            "unit": "households where 50/10 Mbps internet is available", "format": "pct", "scale": "linear",
            "ramp": BLUE, "higher_is": "good", "source": "ised_broadband",
            "description": "Share of occupied private dwellings where internet service of at least 50 Mbps download "
            "and 10 Mbps upload is available from any wired or wireless provider: ISED's National Broadband Data, "
            "evaluated at its pseudo-household points for the 2021 Census population and summed by census division "
            f"(Canada: {(eco.get('broadband_national') or 0) * 100:.1f}%). The census does not ask about subscriptions, "
            "so this is availability, not uptake." + CD_NOTE,
            "note": "Availability of 50/10 Mbps service, the federal target, not the share of households that subscribe.",
            "values": cd("broadband"),
        },
        {
            "id": "commute", "group": "life", "name": "Commute", "icon": "l-commute", "emoji": "🚗",
            "unit": "average minutes to work, one way", "format": "minutes", "scale": "linear", "ramp": BAD,
            "higher_is": "bad", "source": "statcan_tables",
            "description": "Average one-way commuting duration of employed people with a usual place of work or no "
            "fixed workplace address, in May 2021 (2021 Census, table 98-10-0458). People who worked at home are "
            "not in it; many were, during the pandemic." + CD_NOTE,
            "values": cd("commute"),
        },
        {
            "id": "amenities", "group": "life", "name": "Wellbeing", "icon": "l-amenities", "emoji": "🎭",
            "unit": "index (100 = average census division)", "format": "float", "scale": "linear",
            "ramp": ["#3b1414", "#7a2e22", "#b8642e", "#d9b35a", "#8fc06a", "#3f9a55"], "higher_is": "good",
            "source": "statcan_health",
            "description": f"A health and wellbeing index (standing in for the strategy-game Amenities) from the "
            f"Canadian Community Health Survey, {eco.get('health_period', '')} (table 13-10-0972), adults 18+: 100 − 10 "
            f"× the mean z-score of four shares: mental health fair or poor, a diagnosed mood disorder, general health "
            f"fair or poor, and satisfied with life (counted the other way round). Health regions are mapped to "
            f"census divisions by their 2021 population (dissemination-block correspondence, 82-402-X); each z-score "
            f"compares the division with the mean ± standard deviation of all mapped divisions "
            f"({eco.get('wellbeing_stats', '')}). Null where under half a division's people live in health regions "
            f"with published estimates: never imputed." + CD_NOTE,
            "note": "Self-reported survey estimates, not a happiness measure. Nunavik and the Cree territory of James "
            "Bay are not surveyed.",
            "values": cd("wellbeing"),
        },
        {
            "id": "faith", "group": "faith", "name": "Faith", "icon": "l-faith", "emoji": "🕍", "unit":
            "share of people reporting a religion", "format": "pct", "scale": "linear", "domain": [0, 1],
            "ramp": ["#1a1033", "#3d2466", "#6b3d8f", "#a5649c", "#d99a8f", "#f7dca0"], "higher_is": "neutral",
            "source": "statcan_tables",
            "description": "Share of people in private households who gave a religion, rather than \"no religion "
            "and secular perspectives\", when asked their religion at the 2021 Census (table 98-10-0354). This is what "
            "people say about themselves, whether or not they attend a place of worship."
            + CD_NOTE,
            "note": "Self-identification at the 2021 Census (25% sample), not attendance.",
            "values": cd("faith"),
        },
        {
            "id": "faith_tradition", "group": "faith", "name": "Largest tradition", "icon": "l-faith-tradition",
            "emoji": "⛪", "unit": "largest religious answer", "format": "category", "scale": "linear",
            "categories": [{k: v for k, v in c.items() if k != "members"} for c in FAITH_CATEGORIES],
            "ramp": [c["color"] for c in FAITH_CATEGORIES], "domain": [0, len(FAITH_CATEGORIES) - 1],
            "higher_is": "neutral", "source": "statcan_tables",
            "description": "The most common answer to the 2021 Census religion question (table 98-10-0354, 25 "
            "categories grouped into 12), summing each answer over the census divisions in the hex in proportion to "
            "how much of each division the hex covers. \"No religion\" counts as an answer. 'Largest' can mean a "
            "plurality of a small share.",
            "note": "Self-identification at the 2021 Census, not attendance.",
            "values": tradition,
        },
        {
            "id": "disasters", "group": "hazards", "name": "Disasters", "icon": "l-disasters", "emoji": "🌪️",
            "unit": "natural disasters recorded", "format": "int", "scale": "linear",
            "ramp": ["#1a1414", "#3d2420", "#6e3326", "#a8452a", "#dc6a2e", "#ffb35a"], "higher_is": "bad",
            "source": "cdd",
            "description": f"Natural disasters in the Canadian Disaster Database (Public Safety Canada) from "
            f"{(eco.get('disaster_window') or ['', ''])[0]} to {(eco.get('disaster_window') or ['', ''])[1]} located in "
            f"each census division: floods, wildfires, storms, tornadoes, heat waves, landslides, earthquakes and "
            f"more, epidemics excluded ({eco.get('disaster_events', 0)} events). An event recorded as a point counts "
            f"for the division it falls in; one recorded as an area counts for every division with a hex centre "
            f"inside it. A hex shows the population-weighted mean of its divisions, rounded to a whole number.",
            "note": "The database lists significant disasters (10+ deaths, 100+ affected or evacuated, or a call for "
            "assistance), not every event; the open extract ends in 2022.",
            "values": [round(v) if v is not None else None for v in cd("disasters")],
        },
        {
            "id": "quakes", "group": "hazards", "name": "Earthquakes", "icon": "l-disasters", "emoji": "🌋",
            "unit": "quakes of M5.5+ since 1900", "format": "int", "scale": "linear",
            "ramp": ["#1a1414", "#3d2420", "#6e3326", "#a8452a", "#dc6a2e", "#ffb35a"], "higher_is": "bad",
            "source": "usgs_quakes",
            "description": f"Earthquakes of magnitude 5.5 or more since 1900 (USGS catalogue) with an epicentre within "
            f"{QUAKE_RADIUS_KM:.0f} km of the hex centre.",
            "note": "Early-20th-century records are incomplete; zero means none recorded, not no risk.",
            "values": count,
        },
        {
            "id": "quake_max", "group": "hazards", "name": "Strongest quake", "icon": "l-disasters", "emoji": "📉",
            "unit": "magnitude", "format": "float", "scale": "linear", "domain": [5.5, 8.0],
            "ramp": ["#2a2018", "#5a3a20", "#8f5226", "#c2692a", "#e8873a", "#ffc06a"], "higher_is": "bad",
            "source": "usgs_quakes",
            "description": f"The largest magnitude among M5.5+ earthquakes since 1900 within {QUAKE_RADIUS_KM:.0f} km "
            "of the hex centre (USGS catalogue). Hexes with none are shown as \"none recorded\": that is a finding, "
            "not missing data.",
            "null_label": "none recorded", "null_color": "#17120d",
            "values": maxmag,
        },
    ]
    pct, cover = world["pct"], world["cover"]
    for lid, (keys, meta) in LAND_LENSES.items():
        values = [round(sum(pct[k][i] for k in keys) / 100, 2) if owner[i] >= 0 and cover[i] else None
                  for i in range(n)]
        lenses.append({"id": lid, "group": "land", **meta, "unit": "share of land", "format": "pct",
                       "scale": "linear", "higher_is": "neutral", "source": "worldcover", "values": values})

    for lens in lenses:
        if "domain" in lens:
            continue
        lens["domain"] = percentile_domain(lens["values"], lens["scale"] == "log")
        lens["description"] += DOMAIN_NOTE
    groups = [g for g in GROUPS if any(l["group"] == g["id"] for l in lenses)]
    write_web("lenses.json", {"vintage": "Census 2021", "groups": groups, "lenses": lenses})
    print(f"    {len(lenses)} lenses; hex area {HEX_AREA_KM2:.0f} km²")
