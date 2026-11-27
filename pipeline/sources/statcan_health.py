"""Self-reported health and wellbeing by health region (Canadian Community Health Survey), with the health regions'
correspondence to census geography.

Table 13-10-0972 gives two-year estimates for adults (18+) in each health region (September 2023 boundaries,
DGUID 2023A0007<HRUID>). `fetch` keeps both sexes, all adults, the "Percent" characteristic of the indicators the
wellbeing lens uses, for the latest periods. Health regions do not follow census-division lines everywhere, so the
dissemination-block correspondence file of the same boundaries (82-402-X, September 2023) is reduced to the 2021
population each census division has in each health region: a division's value is the population-weighted mean of
the regions it overlaps.
"""

from __future__ import annotations

import csv
import io
import os
import tempfile
import urllib.request
import zipfile
from collections import defaultdict

from ..core.fetch import record
from ..core.source import Source, SourceInfo

CCHS_URL = "https://www150.statcan.gc.ca/n1/tbl/csv/13100972-eng.zip"
CORR_URL = "https://www150.statcan.gc.ca/n1/pub/82-402-x/2024001/corr/COMPREHENSIVE_HR2023_21.csv"
INDICATORS = {
    "Perceived mental health, fair or poor": "mental_fair_poor",
    "Mood disorder": "mood_disorder",
    "Perceived health, fair or poor": "health_fair_poor",
    "Life satisfaction, satisfied or very satisfied": "life_satisfied",
}
CCHS_FILE, CORR_FILE = "13100972_wellbeing.csv", "hr2023_cd_population.csv"


def _get(url: str, dest: str) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "canadaciv-pipeline"})
    with urllib.request.urlopen(req, timeout=900) as r, open(dest, "wb") as out:
        while chunk := r.read(1 << 20):
            out.write(chunk)


class StatcanHealth(Source):
    info = SourceInfo(
        id="statcan_health",
        title="Canadian Community Health Survey by health region (table 13-10-0972) and health-region correspondence",
        publisher="Statistics Canada",
        homepage="https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=1310097201",
        license="Statistics Canada Open Licence",
        description="Two-year estimates of self-reported mental health, mood disorders, general health and life "
        "satisfaction for adults in each health region (September 2023 boundaries), and the population of every "
        "census division in each health region (Health Regions: Boundaries and Correspondence with Census Geography, "
        "82-402-X, dissemination-block file).",
        used_for=["Wellbeing lens"],
    )

    def fetch(self, force=False):
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        dest = self.raw_dir / CCHS_FILE
        if force or not dest.exists():
            fd, tmp = tempfile.mkstemp(suffix=".zip")
            os.close(fd)
            kept = 0
            try:
                print("    ↓ 13100972 Health characteristics, two-year period estimates", flush=True)
                _get(CCHS_URL, tmp)
                with zipfile.ZipFile(tmp) as z, open(dest.with_suffix(".part"), "w", encoding="utf-8", newline="") as o:
                    name = next(n for n in z.namelist() if n.endswith(".csv") and "MetaData" not in n)
                    rd = csv.DictReader(io.TextIOWrapper(z.open(name), encoding="utf-8-sig"))
                    w = csv.writer(o)
                    w.writerow(["REF_DATE", "GEO", "DGUID", "Indicators", "VALUE"])
                    for r in rd:
                        if (r["Indicators"] in INDICATORS and r["Characteristics"] == "Percent"
                                and r["Sex"] == "Both sexes" and r["Age group"] == "Total, 18 years and over"):
                            w.writerow([r["REF_DATE"], r["GEO"], r["DGUID"], r["Indicators"], r["VALUE"]])
                            kept += 1
                os.replace(dest.with_suffix(".part"), dest)
            finally:
                os.unlink(tmp)
            record(self.id, CCHS_FILE, CCHS_URL, note=f"{kept:,} rows: both sexes, 18+, percent, "
                   f"indicators {', '.join(INDICATORS)}")
        dest = self.raw_dir / CORR_FILE
        if force or not dest.exists():
            fd, tmp = tempfile.mkstemp(suffix=".csv")
            os.close(fd)
            try:
                print("    ↓ health region ↔ dissemination block correspondence (September 2023)", flush=True)
                _get(CORR_URL, tmp)
                pop = defaultdict(float)
                names = {}
                with open(tmp, encoding="utf-8-sig", errors="replace", newline="") as f:
                    for r in csv.DictReader(f):
                        db, hr = r.get("DBUID2021") or "", r.get("HRUID2023") or ""
                        if len(db) < 4 or not hr:
                            continue
                        try:
                            p = float(r.get("DBPOP2021") or 0)
                        except ValueError:
                            p = 0.0
                        pop[(db[:4], hr)] += p
                        names.setdefault(hr, r.get("ENGNAME", ""))
                with open(dest, "w", encoding="utf-8", newline="") as o:
                    w = csv.writer(o)
                    w.writerow(["CDUID", "HRUID2023", "HRNAME", "POP2021"])
                    for (cd, hr), p in sorted(pop.items()):
                        w.writerow([cd, hr, names.get(hr, ""), round(p)])
            finally:
                os.unlink(tmp)
            record(self.id, CORR_FILE, CORR_URL, note="2021 population summed by census division × health region")

    def process(self):
        hr = defaultdict(dict)
        names = {}
        periods = set()
        with open(self.raw_dir / CCHS_FILE, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                try:
                    v = float(r["VALUE"])
                except ValueError:
                    continue  # suppressed (F) or too unreliable to publish
                periods.add(r["REF_DATE"])
                hr[r["DGUID"]].setdefault(r["REF_DATE"], {})[INDICATORS[r["Indicators"]]] = v / 100
                names[r["DGUID"]] = r["GEO"]
        cd_hr = defaultdict(dict)
        with open(self.raw_dir / CORR_FILE, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                cd_hr[r["CDUID"]][r["HRUID2023"]] = float(r["POP2021"])
        latest = max(periods)
        n_hr = sum(1 for d in hr if d.startswith("2023A0007"))
        print(f"    {n_hr} health regions; periods {sorted(periods)}; {len(cd_hr)} census divisions mapped")
        return {"vintage": f"Canadian Community Health Survey {latest} (table 13-10-0972); health regions of "
                f"September 2023", "_files": [CCHS_FILE, CORR_FILE], "latest": latest, "periods": sorted(periods),
                "regions": dict(hr), "names": names, "cd_hr": dict(cd_hr)}
