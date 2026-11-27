# canadaciv: Canada as a strategy-game map, built from real data

**Live:** https://abhinavm-web.github.io/canadaciv/

A visualizer (not a game) that draws the **real** Canada like a turn-based 4X strategy map: hex terrain, provinces
and territories, census divisions, cities with yield banners, lenses, power plants, mines, oil and gas, ports,
airports and World Heritage sites. It is a port of Andrej Karpathy's [usaciv](https://karpathy.ai/usaciv/) (MIT), by
way of [indiaciv](https://github.com/abhinavm-web/indiaciv), which made the pipeline country-agnostic. The engine, art
and app are Karpathy's; the data pipeline here reads Canada's public data, almost all of it from Statistics Canada.

## The rule: no mock data

Every number comes from a public source that the pipeline downloads and processes itself, with the URL, date and
checksum recorded in `data/raw/<source>/manifest.json` and cited in the in-app **Almanac**. When no systematic source
has been found, the value is `null` (shown as "–") and listed on the Almanac's **Pending data** page (from
`nation.json` → `pending`). Nothing is typed in by hand, split by population or interpolated. Population today is
Statistics Canada's own official estimate, not a projection made here.

## What's in it (v1)

- **Map:** 2021 Census boundary files (provinces and territories, 293 census divisions, census metropolitan areas and
  agglomerations, population centres), projected with Statistics Canada's Albers conic; 25 km hexes; terrain from AWS
  Terrain Tiles; land cover from ESA WorldCover 2021.
- **Cities:** the 41 census metropolitan areas and 111 census agglomerations of 2021, plus territorial capitals that
  are neither (Iqaluit), each with its census population, July 2025 estimate, growth since 2021, median household
  income, median home value, median renter shelter cost, housing affordability, and for CMAs the latest Labour Force
  Survey unemployment rate and GDP.
- **Provinces and territories:** census counts, quarterly population estimates, GDP by industry, Labour Force Survey.
- **Census divisions:** population, density, growth 2021-2025, income, housing need, unemployment (May 2021), mother
  tongue, immigrants, Indigenous identity, education.
- **Lenses:** population, growth, French, immigrants, Indigenous identity, household income, degrees, unemployment,
  housing cost, core housing need, homeowners, earthquakes, forest, farmland, built-up.

## Sources

| Source | Used for | Notes |
| --- | --- | --- |
| [Statistics Canada 2021 Census boundary files](https://www12.statcan.gc.ca/census-recensement/2021/geo/sip-pis/boundary-limites/index2021-eng.cfm) | Provinces, census divisions, CMAs/CAs, population centres | Statistics Canada Open Licence; read from the geo.statcan.gc.ca map service |
| [Statistics Canada data tables](https://www150.statcan.gc.ca/n1/en/type/data) | 2021 Census (98-10 series), population estimates (17-10-0009, -0148, -0152), GDP (36-10-0711, 36-10-0468), Labour Force Survey (14-10-0287, 14-10-0459) | Statistics Canada Open Licence; full-table CSV downloads |
| [ESA WorldCover 2021](https://esa-worldcover.org/) | Land cover, Food (cropland) | CC BY 4.0 (needs `rasterio` at fetch) |
| [AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) | Elevation | |
| [Natural Earth](https://www.naturalearthdata.com/) | Neighbours, lakes, rivers, roads, rail, ports | Public domain |
| [WRI Global Power Plant Database](https://datasets.wri.org/dataset/globalpowerplantdatabase) | Power plants, Production | CC BY 4.0 |
| [Global Energy Monitor](https://globalenergymonitor.org/) | Coal and iron ore mines, oil and gas fields | CC BY 4.0 |
| [OurAirports](https://ourairports.com/countries/CA/) | Airports | Public domain |
| [GeoNames](https://www.geonames.org/) | City points | CC BY 4.0 |
| [Wikidata](https://www.wikidata.org/) | World Heritage sites, national parks, universities, capitals | CC0 |
| [USGS ComCat](https://earthquake.usgs.gov/earthquakes/search/) | Earthquakes | Public domain |

## Pending (v1)

See the Almanac's *Pending data* page for the live list. The main gaps: GDP for census divisions and census
agglomerations (Statistics Canada publishes GDP for provinces and CMAs only); census counts after 2021 (the 2026
Census has not released results).

## Build

```bash
uv run python -m pipeline all          # fetch + process + build + check
uv pip install rasterio numpy          # fetch only: WorldCover
uv run python -m pipeline serve        # http://127.0.0.1:8765
uv run python -m pipeline package      # the site to upload, with the source inside
```

## Licences

The code is MIT (see `LICENSE`). The data keeps its sources' licences, listed above and in the Almanac. Statistics
Canada data is used under the [Statistics Canada Open Licence](https://www.statcan.gc.ca/en/reference/licence).
