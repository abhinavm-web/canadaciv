"""Statistics Canada data tables: the 2021 Census, population estimates, GDP and the Labour Force Survey.

Every table is downloaded as Statistics Canada publishes it (www150.statcan.gc.ca/n1/tbl/csv/<pid>-eng.zip). The
2021 Census tables also cover census subdivisions and finer areas, so `fetch` keeps only the rows this map uses:
Canada, the provinces and territories, census divisions and census metropolitan areas / agglomerations, at the
"total" of every dimension it does not show (all ages, all genders and so on). The reduced CSV is saved with the
table's own header; `process` reads only those files.

Geographic identifiers are Statistics Canada's DGUIDs: 2021A000011124 Canada, 2021A0002<PR> province, 2021A0003<CD>
census division, 2021S0503<CMAUID> census metropolitan area, 2021S0504<CMAUID> census agglomeration (the CMA GDP
table uses the DGUID vintage each CMA was last redrawn in).
"""

from __future__ import annotations

import csv
import io
import os
import tempfile
import urllib.request
import zipfile

from ..core.fetch import record
from ..core.source import Source, SourceInfo

URL = "https://www150.statcan.gc.ca/n1/tbl/csv/{pid}-eng.zip"
LEVELS = ("2021A000011124", "2021A0002", "2021A0003", "2021S0503", "2021S0504", "2016A000011124", "2016A0002",
          "2016S0503")


def _tot(v: str) -> bool:
    return v.startswith("Total")


# pid -> (title, filter(row dict) -> keep?)
TABLES = {
    "98100001": ("Population and dwelling counts: Canada, provinces and territories", None),
    "98100007": ("Population and dwelling counts: Canada and census divisions", None),
    "98100003": ("Population and dwelling counts: CMAs, CAs and census subdivisions", None),
    "98100002": ("Population and dwelling counts: Canada and census subdivisions (municipalities)", None),
    "17100009": ("Population estimates, quarterly", None),
    "17100152": ("Population estimates, July 1, by census division, 2021 boundaries",
                 lambda r: _tot(r["Gender"]) and r["Age group"] == "All ages"),
    "17100148": ("Population estimates, July 1, by CMA and CA, 2021 boundaries",
                 lambda r: _tot(r["Gender"]) and r["Age group"] == "All ages"),
    "98100057": ("Household income statistics by household type: provinces, census divisions",
                 lambda r: _tot(r["Household size (7)"]) and _tot(r["Household type including census family structure  (11)"])),
    "98100061": ("Household income statistics by dwelling and household characteristics: CMAs and CAs",
                 lambda r: _tot(r["Household type including census family structure (11)"])
                 and _tot(r["Structural type of dwelling (9)"])),
    "98100259": ("Housing indicators by tenure: provinces, census divisions", lambda r: r["Census year (2)"] == "2021"),
    "98100258": ("Housing indicators by tenure: CMAs and CAs", lambda r: r["Census year (2)"] == "2021"),
    "98100485": ("Labour force status by age and gender: provinces, census divisions", lambda r: _tot(r["Age (15A)"])),
    "98100266": ("Indigenous identity: provinces, census divisions",
                 lambda r: _tot(r["Registered or Treaty Indian status (3)"]) and _tot(r["Gender (3)"])
                 and _tot(r["Age (20)"])),
    "98100265": ("Indigenous identity: CMAs and CAs",
                 lambda r: _tot(r["Registered or Treaty Indian status (3)"]) and _tot(r["Gender (3)"])
                 and _tot(r["Age (20)"])),
    "98100348": ("Immigrant status and period of immigration: census divisions",
                 lambda r: _tot(r["Age (15C)"]) and _tot(r["Gender (3)"])),
    "98100220": ("Mother tongue by age: provinces, census divisions", lambda r: _tot(r["Age (13B)"])),
    "98100219": ("Mother tongue by age: CMAs and CAs", lambda r: _tot(r["Age (13B)"])),
    "98100387": ("Highest level of education: census divisions",
                 lambda r: r["Age (15A)"] == "25 to 64 years" and _tot(r["Gender (3)"])),
    "98100256": ("Value (owner-estimated) of dwelling: CMAs and CAs",
                 lambda r: _tot(r["Condominium status (3)"]) and _tot(r["Age of primary household maintainer (15)"])
                 and _tot(r["Presence of mortgage payments (3)"]) and _tot(r["Number of bedrooms (6)"])
                 and r["Value (owner-estimated) of dwelling (16)"].startswith(("Median", "Average"))),
    "98100253": ("Shelter cost by tenure: CMAs and CAs",
                 lambda r: _tot(r["Shelter-cost-to-income ratio (9)"])
                 and _tot(r["Household type including census family structure (16)"])
                 and _tot(r["Household total income groups (14)"])
                 and r["Shelter cost (12)"] in ("Median shelter cost", "Average shelter cost")),
    "36100711": ("GDP at basic prices, by industry, provinces and territories",
                 lambda r: r["Prices"] == "Current dollars" and r["REF_DATE"] >= "2015"),
    "36100468": ("GDP at basic prices, by census metropolitan area", None),
    "14100459": ("Labour force characteristics by CMA, three-month moving average, seasonally adjusted",
                 lambda r: r["Statistics"] == "Estimate" and r["Data type"] == "Seasonally adjusted"
                 and r["REF_DATE"] >= "2024-01"),
    "14100292": ("Labour force characteristics by territory, three-month moving average",
                 lambda r: r.get("Statistics", "Estimate") == "Estimate" and r.get("Data type") == "Seasonally adjusted"
                 and r.get("Gender", "Total - Gender") == "Total - Gender"
                 and r.get("Age group", "15 years and over") == "15 years and over" and r["REF_DATE"] >= "2024-01"),
    "14100287": ("Labour force characteristics, monthly, seasonally adjusted, provinces",
                 lambda r: r.get("Statistics") == "Estimate" and r.get("Data type") == "Seasonally adjusted"
                 and r.get("Gender") == "Total - Gender" and r.get("Age group") == "15 years and over"
                 and r["REF_DATE"] >= "2024-01"),
}


ALL_LEVELS = {"98100002", "36100468"}  # municipalities (capitals that are not CMAs or CAs: Iqaluit); CMA GDP
# (its CMAs carry the DGUID of the vintage they were last redrawn in: 2011, 2016 or 2021)


def _level_ok(dguid: str) -> bool:
    return dguid.startswith(LEVELS)


class StatcanTables(Source):
    info = SourceInfo(
        id="statcan_tables",
        title="Statistics Canada data tables (2021 Census, population estimates, GDP, Labour Force Survey)",
        publisher="Statistics Canada",
        homepage="https://www150.statcan.gc.ca/n1/en/type/data",
        license="Statistics Canada Open Licence",
        description="2021 Census tables for provinces, census divisions and CMAs/CAs (population and dwellings, "
        "household income, housing, labour force, Indigenous identity, immigration, mother tongue, education, "
        "dwelling values, shelter costs); July 1 population estimates to 2025 and quarterly to 2026; GDP by "
        "province and industry and by CMA; Labour Force Survey estimates by province and CMA.",
        used_for=["Population", "Income", "Housing", "Jobs", "GDP", "District, city and province facts", "Lenses"],
    )

    def fetch(self, force=False):
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        for pid, (title, keep) in TABLES.items():
            dest = self.raw_dir / f"{pid}.csv"
            if dest.exists() and not force:
                continue
            url = URL.format(pid=pid)
            print(f"    ↓ {pid} {title[:60]}", flush=True)
            fd, tmp = tempfile.mkstemp(suffix=".zip")
            os.close(fd)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "canadaciv-pipeline"})
                with urllib.request.urlopen(req, timeout=900) as r, open(tmp, "wb") as out:
                    while chunk := r.read(1 << 20):
                        out.write(chunk)
                kept = total = 0
                with zipfile.ZipFile(tmp) as z:
                    name = next(n for n in z.namelist() if n.endswith(".csv") and "MetaData" not in n)
                    with z.open(name) as f, open(dest.with_suffix(".part"), "w", encoding="utf-8", newline="") as o:
                        rd = csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig"))
                        head = next(rd)
                        w = csv.writer(o)
                        w.writerow(head)
                        names = [h for h in head]
                        for row in rd:
                            total += 1
                            if len(row) < 3 or (pid not in ALL_LEVELS and not _level_ok(row[2])):
                                continue
                            if keep is not None:
                                rec = dict(zip(names, row))
                                try:
                                    if not keep(rec):
                                        continue
                                except KeyError:
                                    continue
                            w.writerow(row)
                            kept += 1
                os.replace(dest.with_suffix(".part"), dest)
            finally:
                os.unlink(tmp)
            record(self.id, dest.name, url, note=f"{title}; {kept:,} of {total:,} rows kept (Canada, provinces, "
                   "census divisions, CMAs/CAs; totals of dimensions not shown)")

    # ---- parsing helpers --------------------------------------------------------------------------------------
    def _rows(self, pid):
        with open(self.raw_dir / f"{pid}.csv", encoding="utf-8", newline="") as f:
            rd = csv.reader(f)
            head = next(rd)
            for row in rd:
                yield head, row

    @staticmethod
    def _num(v):
        try:
            return float(v.replace(",", ""))
        except (ValueError, AttributeError):
            return None

    def _col(self, head, prefix):
        for i, h in enumerate(head):
            if prefix in h:
                return i
        raise KeyError(prefix)

    def process(self):
        n = self._num
        geo, out = {}, {}

        def g(head, row):
            geo.setdefault(row[2], row[1])
            return row[2]

        # population and dwellings (census)
        pop = {}
        for pid in ("98100001", "98100007", "98100003", "98100002"):
            for head, row in self._rows(pid):
                d = g(head, row)
                c = lambda k: n(row[self._col(head, k)])  # noqa: E731
                pop[d] = {"pop2021": c("Population, 2021"), "pop2016": c("Population, 2016"),
                          "change": c("Population percentage change"), "dwellings": c("Total private dwellings, 2021"),
                          "households": c("occupied by usual residents, 2021"), "land_km2": c("Land area"),
                          "density": c("Population density")}
        out["census_pop"] = pop
        # July 1 estimates (CD, CMA) and quarterly (provinces)
        est = {}
        for pid in ("17100152", "17100148"):
            for head, row in self._rows(pid):
                d = g(head, row)
                v = n(row[head.index("VALUE")])
                if v is not None:
                    est.setdefault(d, {})[row[0][:4]] = v
        quarterly = {}
        for head, row in self._rows("17100009"):
            d = g(head, row)
            v = n(row[head.index("VALUE")])
            if v is not None:
                quarterly.setdefault(d, {})[row[0]] = v
        out["estimates"] = est
        out["quarterly"] = quarterly
        # household income
        inc = {}
        for head, row in self._rows("98100057"):
            d = g(head, row)
            inc[d] = {"median_total": n(row[self._col(head, "Median household total income (2020)")]),
                      "median_after_tax": n(row[self._col(head, "Median household after-tax income (2020)")]),
                      "median_total_2015": n(row[self._col(head, "Median household total income (2015)")]),
                      "households": n(row[self._col(head, "Number of households (2021)")])}
        for head, row in self._rows("98100061"):
            d = g(head, row)
            inc.setdefault(d, {}).update({
                "median_total": n(row[self._col(head, "Median total income of households ($) (2020)")]),
                "median_after_tax": n(row[self._col(head, "Median after-tax income of households ($) (2020)")]),
                "median_total_2015": n(row[self._col(head, "Median total income of households ($) (2015)")]),
                "average_total": n(row[self._col(head, "Average total income of households ($) (2020)")])})
        out["income"] = inc
        # housing indicators
        hous = {}
        for pid in ("98100259", "98100258"):
            for head, row in self._rows(pid):
                d = g(head, row)
                ind = row[head.index("Housing indicators (9)")]
                tot, own, rent = (n(row[self._col(head, k)]) for k in ("Total - Tenure", "Owner[", "Renter["))
                h = hous.setdefault(d, {})
                if ind.startswith("Total"):
                    h["households"] = tot
                    h["owner_share"] = round(own / tot, 4) if tot and own is not None else None
                    h["renter_share"] = round(rent / tot, 4) if tot and rent is not None else None
                elif ind == "Percent of households in unaffordable housing":
                    h["unaffordable"] = tot / 100 if tot is not None else None
                    h["unaffordable_renters"] = rent / 100 if rent is not None else None
                elif ind == "Percent of households in core housing need":
                    h["core_need"] = tot / 100 if tot is not None else None
                elif ind == "Percent of households in unsuitable housing":
                    h["crowded"] = tot / 100 if tot is not None else None
                elif ind == "Percent of households in inadequate housing":
                    h["repairs"] = tot / 100 if tot is not None else None
        out["housing"] = hous
        # labour force (census 2021)
        lab = {}
        for head, row in self._rows("98100485"):
            d = g(head, row)
            s = row[head.index("Labour force status (8)")]
            v = n(row[self._col(head, "Total - Gender")])
            key = {"Unemployment rate": "unemployment", "Participation rate": "participation",
                   "Employment rate": "employment_rate", "Employed": "employed", "In the labour force": "labour_force"}.get(s)
            if key and v is not None:
                lab.setdefault(d, {})[key] = v / 100 if key.endswith(("ment", "pation", "rate")) and key != "employed" else v
        out["labour_census"] = lab
        # Indigenous identity
        ind = {}
        for pid in ("98100266", "98100265"):
            for head, row in self._rows(pid):
                if not row[head.index("Statistics (3)")].startswith("Count"):
                    continue
                d = g(head, row)
                tot = n(row[self._col(head, "Total - Indigenous identity")])
                vals = {k: n(row[self._col(head, c)]) for k, c in (("indigenous", "Indigenous identity[2]"),
                        ("first_nations", "First Nations"), ("metis", "Métis"), ("inuit", "(Inuit)"))}
                if tot:
                    ind[d] = {k: round(v / tot, 4) for k, v in vals.items() if v is not None}
        out["indigenous"] = ind
        # immigrants (census divisions)
        imm = {}
        for head, row in self._rows("98100348"):
            if "Counts" not in row[head.index("Statistics (2)")]:
                continue
            d = g(head, row)
            tot = n(row[self._col(head, "Total - Immigrant status")])
            im = n(row[self._col(head, "Immigrants[3]")])
            rec = n(row[self._col(head, "2016 to 2021[8]")])
            npr = n(row[self._col(head, "Non-permanent residents[9]")])
            if tot:
                imm[d] = {"immigrants": round(im / tot, 4) if im is not None else None,
                          "recent": round(rec / tot, 4) if rec is not None else None,
                          "nonpermanent": round(npr / tot, 4) if npr is not None else None}
        out["immigrants"] = imm
        # mother tongue
        mt = {}
        for pid in ("98100220", "98100219"):
            for head, row in self._rows(pid):
                d = g(head, row)
                lang = row[head.index("Mother tongue (8)")]
                v = n(row[self._col(head, "% distribution")])
                if v is not None:
                    key = {"English": "english", "French": "french", "Non-official language": "other"}.get(lang)
                    if key:
                        mt.setdefault(d, {})[key] = v / 100
        out["mother_tongue"] = mt
        # education, 25 to 64
        edu = {}
        for head, row in self._rows("98100387"):
            st = row[head.index("Statistics (6B)")]
            if st != "(%) distribution":
                continue
            d = g(head, row)
            b = n(row[self._col(head, "Bachelor’s degree or higher")])
            nod = n(row[self._col(head, "No certificate, diploma or degree")])
            edu[d] = {"degree": b / 100 if b is not None else None, "no_diploma": nod / 100 if nod is not None else None}
        out["education"] = edu
        # dwelling value and shelter cost (CMAs)
        val = {}
        for head, row in self._rows("98100256"):
            d = g(head, row)
            kind = row[head.index("Value (owner-estimated) of dwelling (16)")]
            v = n(row[self._col(head, "Total - Structural type of dwelling")])
            if v is not None:
                val.setdefault(d, {})["median_value" if kind.startswith("Median") else "average_value"] = v
        shelter = {}
        for head, row in self._rows("98100253"):
            d = g(head, row)
            kind = "median" if row[head.index("Shelter cost (12)")].startswith("Median") else "average"
            s = shelter.setdefault(d, {})
            for k, c in (("all", "Total - Tenure"), ("owner", "Owner["), ("renter", "Renter[")):
                v = n(row[self._col(head, c)])
                if v is not None:
                    s[f"{kind}_{k}"] = v
        out["dwelling_value"] = val
        out["shelter_cost"] = shelter
        # GDP: provinces by industry (current dollars, millions), CMAs (millions)
        gdp_pr = {}
        for head, row in self._rows("36100711"):
            d = g(head, row)
            v = n(row[head.index("VALUE")])
            if v is not None:
                gdp_pr.setdefault(d, {}).setdefault(row[0], {})[
                    row[head.index("North American Industry Classification System (NAICS)")]] = v * 1e6
        gdp_cma = {}
        for head, row in self._rows("36100468"):
            d = g(head, row)
            v = n(row[head.index("VALUE")])
            if v is not None:
                gdp_cma.setdefault(d, {})[row[0]] = v * 1e6
        out["gdp_province"] = gdp_pr
        out["gdp_cma"] = gdp_cma
        # Labour Force Survey (latest months)
        lfs = {}
        for pid in ("14100459", "14100287", "14100292"):
            for head, row in self._rows(pid):
                d = g(head, row)
                ch = row[head.index("Labour force characteristics")]
                v = n(row[head.index("VALUE")])
                key = {"Unemployment rate": "unemployment", "Employment rate": "employment_rate",
                       "Participation rate": "participation", "Employment": "employment"}.get(ch)
                if key and v is not None:
                    lfs.setdefault(d, {}).setdefault(row[0], {})[key] = v / 100 if key != "employment" else v * 1000
        out["lfs"] = lfs
        out["names"] = geo
        latest_q = max(k for v in quarterly.values() for k in v)
        latest_est = max(k for v in est.values() for k in v)
        latest_lfs = max(k for v in lfs.values() for k in v)
        print(f"    {len(geo)} geographies; estimates to July {latest_est}, quarterly to {latest_q}, LFS to {latest_lfs}; "
              f"{len(inc)} with income, {len(gdp_cma)} with CMA GDP")
        return {"vintage": f"Statistics Canada tables (2021 Census; estimates to {latest_est}; LFS to {latest_lfs})",
                "_files": [f"{p}.csv" for p in TABLES], "tables": {p: t for p, (t, _) in TABLES.items()},
                "latest_estimate": latest_est, "latest_quarter": latest_q, "latest_lfs": latest_lfs, **out}
