"""Broadband availability: households where 50/10 Mbps internet service is available (ISED National Broadband Data).

The Census of Canada does not ask about internet subscriptions, so this map uses availability instead: Innovation,
Science and Economic Development Canada's National Broadband Data evaluates, at every pseudo-household point
(PHH, its representative points for the 2021 Census population), which speeds are available from wired and wireless
providers. `fetch` joins the speeds file to the pseudo-household file (2021 occupied private dwellings and dissemination
block of each point) and keeps the dwellings per census division at each threshold, which is all `process` needs.
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections import defaultdict

from ..core.fetch import record
from ..core.source import Source, SourceInfo

BASE = "https://ised-isde.canada.ca/app/scr/sittibc/web/api/openData/"
PHH_URL, SPEEDS_URL = BASE + "PHH_2021_CSV.zip", BASE + "NBD_PHH_Speeds.zip"
FILE = "broadband_by_cd.csv"
SPEEDS_CURRENT = "PHH_Speeds_Current-PHH_Vitesses_Actuelles.csv"  # speeds available today (the national file)
COLS = {"combined_50_10": "Combined_50_10_Combine", "wired_50_10": "Wired_50_10_Filaire",
        "combined_25_5": "Combined_25_5_Combine", "lte": "Avail_LTE_Mobile_Dispo"}


def _csv_rows(zpath, want):
    """Rows of every CSV member of the zip whose name passes `want`."""
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            if name.lower().endswith(".csv") and want(name.rsplit("/", 1)[-1]):
                yield from csv.DictReader(io.TextIOWrapper(z.open(name), encoding="utf-8-sig", errors="replace"))


class IsedBroadband(Source):
    info = SourceInfo(
        id="ised_broadband",
        title="National Broadband Data: speeds available at pseudo-households",
        publisher="Innovation, Science and Economic Development Canada",
        homepage="https://open.canada.ca/data/en/dataset/00a331db-121b-445d-b119-35dbbe3eedd9",
        license="Open Government Licence – Canada",
        description="For every pseudo-household point of the 2021 Census population, whether 50/10 Mbps (and 25/5 Mbps) "
        "internet service is available from any wired or wireless provider, joined to the pseudo-household file "
        "(2021 occupied private dwellings, dissemination block) and summed by census division.",
        used_for=["Broadband lens"],
    )

    def fetch(self, force=False):
        dest = self.raw_dir / FILE
        phh = self.download(PHH_URL, "PHH_2021_CSV.zip", force=force)
        spd = self.download(SPEEDS_URL, "NBD_PHH_Speeds.zip", force=force)
        if dest.exists() and not force:
            return
        where = {}
        for r in _csv_rows(phh, lambda n: n.startswith("PHH-")):  # one file per province
            try:
                dw = float(r.get("URDwell2021_RH2021") or 0)
            except ValueError:
                dw = 0.0
            db = r.get("DBUID_Ididu") or ""
            if dw > 0 and len(db) >= 4:
                where[r["PHH_ID"]] = (db[:4], dw)
        print(f"      {len(where):,} pseudo-households with occupied dwellings", flush=True)
        tot = defaultdict(lambda: defaultdict(float))
        matched = 0
        for r in _csv_rows(spd, lambda n: n == SPEEDS_CURRENT):
            w = where.get(r.get("PHH_ID"))
            if not w:
                continue
            matched += 1
            cd, dw = w
            t = tot[cd]
            t["dwellings"] += dw
            for k, col in COLS.items():
                if (r.get(col) or "").strip() == "1":
                    t[k] += dw
        with open(dest, "w", encoding="utf-8", newline="") as o:
            wr = csv.writer(o)
            wr.writerow(["CDUID", "dwellings", *COLS])
            for cd in sorted(tot):
                wr.writerow([cd, round(tot[cd]["dwellings"]), *(round(tot[cd][k]) for k in COLS)])
        record(self.id, FILE, f"{SPEEDS_URL} joined to {PHH_URL}",
               note=f"{matched:,} pseudo-households matched; occupied private dwellings summed by census division")
        print(f"      {matched:,} matched; {len(tot)} census divisions", flush=True)

    def process(self):
        out = {}
        with open(self.raw_dir / FILE, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                dw = float(r["dwellings"])
                if dw > 0:
                    out[r["CDUID"]] = {"dwellings": dw, **{k: round(float(r[k]) / dw, 4) for k in COLS}}
        allw = sum(v["dwellings"] for v in out.values())
        nat = {k: round(sum(v[k] * v["dwellings"] for v in out.values()) / allw, 4) for k in COLS} if allw else {}
        print(f"    {len(out)} census divisions; Canada: 50/10 available to {nat.get('combined_50_10', 0):.1%} of "
              f"households")
        return {"vintage": "ISED National Broadband Data (current release) with 2021 pseudo-households",
                "_files": [FILE], "cd": out, "national": nat}
