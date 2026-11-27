"""The game-concept → real-data mapping for Canada, in one place.

Each yield is defined once here and exported to the browser (nation.json), so the UI and the Almanac describe exactly
what was computed. Every yield is a published figure or a mapped quantity; where an area has no published figure
(census-division and census-agglomeration GDP, for example) the value is null and shown as "Pending", never estimated.
"""

from __future__ import annotations

from ..core.region import HEX_RADIUS_KM

HEX_AREA_KM2 = 3 * 3 ** 0.5 / 2 * HEX_RADIUS_KM ** 2  # pointy-top hex

YIELDS = [
    {
        "key": "food", "source": "ESA WorldCover 2021", "icon": "y-food", "emoji": "🌾", "label": "Food",
        "color": "#7fbf3f", "unit": "km² of cropland", "industries": [],
        "description": "Cropland area in km² (ESA WorldCover 2021, 10 m satellite land cover, sampled on a 1 km "
        "lattice in each hex). Provinces and census divisions sum their hexes; a city counts the hexes inside its CMA "
        "or CA. A land measure, not farm output.",
    },
    {
        "key": "production", "source": "WRI Global Power Plant Database v1.3 (2021)", "icon": "y-production",
        "emoji": "⚙️", "label": "Production", "color": "#d9823b", "unit": "MW", "industries": [],
        "description": "Power-plant capacity in megawatts located in the area, nuclear included (WRI Global Power "
        "Plant Database, last updated 2021; plants built since are missing). A city counts the plants in its own "
        "hexes.",
    },
    {
        "key": "gold", "source": "Statistics Canada, tables 36-10-0711 and 36-10-0468", "icon": "y-gold", "emoji": "💰",
        "label": "Gold", "color": "#f2c94c", "unit": "cad", "industries": [],
        "description": "GDP at basic prices, current dollars: provinces and territories from table 36-10-0711 (latest "
        "year), census metropolitan areas from table 36-10-0468 (latest year, 2016 CMA boundaries). Statistics Canada "
        "publishes no GDP for census divisions or census agglomerations, so their Gold is Pending.",
    },
    {
        "key": "science", "source": "Wikidata (queried at build)", "icon": "y-science", "emoji": "🔬",
        "label": "Science", "color": "#4fa3e0", "unit": "universities", "industries": [],
        "description": "Universities with a Wikipedia article in at least 8 languages (Wikidata), counted where their "
        "main campus is. A rough signal of research prominence, not a measure of output.",
    },
    {
        "key": "culture", "source": "UNESCO World Heritage List via Wikidata (queried at build)", "icon": "y-culture",
        "emoji": "🎭", "label": "Culture", "color": "#b07ce0", "unit": "sites", "industries": [],
        "description": "UNESCO World Heritage properties (Wikidata), counted where they are. Parts of one property "
        "inscribed the same year and within 40 km of each other count once.",
    },
]
YIELD_KEYS = [y["key"] for y in YIELDS]
