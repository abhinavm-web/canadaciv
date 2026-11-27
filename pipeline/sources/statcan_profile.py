"""2021 Census Profile characteristics that no Statistics Canada data table carries for census divisions.

The Census Profile is published through Statistics Canada's SDMX web service (api.statcan.gc.ca/census-recensement/
profile/sdmx). This source asks it for a few characteristics, for every census division (dataflow DF_CD) and every
province and territory (DF_PR), all genders combined. Today that is the owner-estimated value of dwellings
(median and average, characteristics 1474 and 1475), which the data tables give only for CMAs and CAs.
"""

from __future__ import annotations

import csv

from ..core.source import Source, SourceInfo

API = "https://api.statcan.gc.ca/census-recensement/profile/sdmx/rest/data/STC_CP,{flow}/A5..1.{chars}.1?format=csv"
CHARS = {"1474": "median_value", "1475": "average_value"}
FLOWS = {"DF_CD": "profile_cd.csv", "DF_PR": "profile_pr.csv"}


class StatcanProfile(Source):
    info = SourceInfo(
        id="statcan_profile",
        title="2021 Census Profile (selected characteristics)",
        publisher="Statistics Canada",
        homepage="https://www12.statcan.gc.ca/census-recensement/2021/dp-pd/prof/index.cfm",
        license="Statistics Canada Open Licence",
        description="Median and average owner-estimated value of dwellings for every census division, province "
        "and territory, from the 2021 Census Profile SDMX web service (25% sample data).",
        used_for=["Home value lens", "District facts"],
    )

    def fetch(self, force=False):
        chars = "+".join(CHARS)
        for flow, name in FLOWS.items():
            self.download(API.format(flow=flow, chars=chars), name, force=force)

    def process(self):
        out: dict[str, dict] = {}
        for name in FLOWS.values():
            with open(self.raw_dir / name, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    key = CHARS.get(r["CHARACTERISTIC"])
                    if not key or r["GENDER"] != "1":
                        continue
                    try:
                        v = float(r["OBS_VALUE"])
                    except ValueError:
                        continue  # suppressed (x, F) or not available
                    out.setdefault(r["REF_AREA"], {})[key] = v
        print(f"    {len(out)} geographies with a dwelling value")
        return {"vintage": "2021 Census Profile (Statistics Canada SDMX service)", "_files": list(FLOWS.values()),
                "dwelling_value": out}
