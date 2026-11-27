"""The game-concept → real-data mapping for Canada, in one place.

Each yield is defined once here and exported to the browser (nation.json), so the UI and the Almanac describe exactly
what was computed. As in the U.S. build, Gold is GDP and the other yields count workers by industry where they live:
the employed labour force of the 2021 Census by NAICS sector (tables 98-10-0456 for provinces and census divisions,
98-10-0455 for CMAs and CAs). Where an area has no published figure (GDP of census divisions and census
agglomerations, for example) the value is null and shown as "Pending", never estimated.
"""

from __future__ import annotations

from ..core.region import HEX_RADIUS_KM

HEX_AREA_KM2 = 3 * 3 ** 0.5 / 2 * HEX_RADIUS_KM ** 2  # pointy-top hex

# NAICS 2017 sector code (as the census tables and table 36-10-0711 print it) → industry key and label. The keys are
# the U.S. build's, so the browser's icons and panels work unchanged; the labels are Canada's NAICS titles.
INDUSTRIES = {
    "agriculture": ("11", "Agriculture, forestry, fishing & hunting"),
    "mining": ("21", "Mining, quarrying, oil & gas"),
    "construction": ("23", "Construction"),
    "manufacturing": ("31-33", "Manufacturing"),
    "wholesale": ("41", "Wholesale trade"),
    "retail": ("44-45", "Retail trade"),
    "transportation": ("48-49", "Transportation & warehousing"),
    "utilities": ("22", "Utilities"),
    "information": ("51", "Information & cultural industries"),
    "finance": ("52", "Finance & insurance"),
    "real_estate": ("53", "Real estate, rental & leasing"),
    "professional": ("54", "Professional, scientific & technical"),
    "management": ("55", "Management of companies"),
    "admin": ("56", "Administrative & waste services"),
    "education": ("61", "Educational services"),
    "health": ("62", "Health care & social assistance"),
    "arts": ("71", "Arts, entertainment & recreation"),
    "accommodation": ("72", "Accommodation & food services"),
    "other": ("81", "Other services"),
    "public_admin": ("91", "Public administration"),
}
INDUSTRY_LABELS = {k: lab for k, (_, lab) in INDUSTRIES.items()}
CODE_TO_KEY = {code: k for k, (code, _) in INDUSTRIES.items()}
JOBS_SRC = ("Statistics Canada, 2021 Census: employed labour force by industry sector (NAICS 2017), place of "
            "residence (tables 98-10-0456 and 98-10-0455)")

_WORKERS = "employed people aged 15+ counted where they live (2021 Census, reference week in May 2021; tables " \
           "98-10-0456 and 98-10-0455)"
YIELDS = [
    {
        "key": "food", "source": "Statistics Canada, 2021 Census", "icon": "y-food", "emoji": "🌾", "label": "Food",
        "color": "#7fbf3f", "unit": "workers", "industries": ["agriculture"],
        "description": f"Workers in agriculture, forestry, fishing & hunting (NAICS 11): {_WORKERS}.",
    },
    {
        "key": "production", "source": "Statistics Canada, 2021 Census", "icon": "y-production", "emoji": "⚙️",
        "label": "Production", "color": "#d9823b", "unit": "workers",
        "industries": ["manufacturing", "construction", "mining"],
        "description": f"Workers in manufacturing, construction and mining, quarrying & oil and gas (NAICS 31-33, 23 "
        f"and 21): {_WORKERS}.",
    },
    {
        "key": "gold", "source": "Statistics Canada, tables 36-10-0711 and 36-10-0468", "icon": "y-gold", "emoji": "💰",
        "label": "Gold", "color": "#f2c94c", "unit": "cad", "industries": [],
        "description": "GDP at basic prices, current dollars: provinces and territories from table 36-10-0711 (latest "
        "year), census metropolitan areas from table 36-10-0468 (latest year, 2016 CMA boundaries). Statistics Canada "
        "publishes no GDP for census divisions or census agglomerations, so their Gold is Pending.",
    },
    {
        "key": "science", "source": "Statistics Canada, 2021 Census", "icon": "y-science", "emoji": "🔬",
        "label": "Science", "color": "#4fa3e0", "unit": "workers", "industries": ["professional", "information"],
        "description": f"Workers in professional, scientific & technical services and in information & cultural "
        f"industries (NAICS 54 and 51): {_WORKERS}.",
    },
    {
        "key": "culture", "source": "Statistics Canada, 2021 Census", "icon": "y-culture", "emoji": "🎭",
        "label": "Culture", "color": "#b07ce0", "unit": "workers", "industries": ["arts"],
        "description": f"Workers in arts, entertainment & recreation (NAICS 71): {_WORKERS}.",
    },
]
YIELD_KEYS = [y["key"] for y in YIELDS]


def jobs_by_industry(rec: dict | None) -> dict[str, int | None] | None:
    """{industry key: workers} from a statcan_tables `jobs` record ({"sectors": {"11 Agriculture...": n}}), or None."""
    if not rec or not rec.get("sectors"):
        return None
    out: dict[str, int | None] = {k: None for k in INDUSTRIES}
    for label, v in rec["sectors"].items():
        key = CODE_TO_KEY.get(label.split(" ", 1)[0])
        if key and v is not None:
            out[key] = int(v)
    return out


def worker_yields(jobs: dict | None) -> dict[str, int | None]:
    """The four worker yields of a jobs dict (None where any industry it needs is missing). Gold is set by the caller."""
    out: dict[str, int | None] = {}
    for y in YIELDS:
        if y["key"] == "gold":
            continue
        vals = [jobs.get(k) if jobs else None for k in y["industries"]]
        out[y["key"]] = None if any(v is None for v in vals) else sum(vals)
    return out


def gdp_by_industry(rows: dict | None) -> dict[str, float | None] | None:
    """Province GDP by sector (table 36-10-0711 labels end in "[code]") keyed like `jobs`."""
    if not rows:
        return None
    by_code = {}
    for label, v in rows.items():
        if label.endswith("]"):
            by_code[label.rsplit("[", 1)[1][:-1]] = v
    out = {k: by_code.get(code) for k, (code, _) in INDUSTRIES.items()}
    return out if any(v is not None for v in out.values()) else None
