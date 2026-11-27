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
import re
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


_OCC = "Occupation - Broad category - National Occupational Classification (NOC) 2021 (11)"
_NAICS21 = "Industry - Sectors - North American Industry Classification System (NAICS) 2017 (21)"
_NAICS122 = "Industry - Subsectors - North American Industry Classification System (NAICS) 2017 (122)"
_SECTOR = re.compile(r"^\d\d(-\d\d)? ")  # a two-digit NAICS sector ("31-33 Manufacturing"), not a subsector
_SUBSECTOR = re.compile(r"^\d{3} ")  # a three-digit NAICS subsector ("336 Transportation equipment manufacturing")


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
    # --- 2021 Census, added to match the U.S. build (jobs, age, low income, faith, commuting, veterans) ---
    "98100456": ("Place of work status by industry sector, occupation and gender: census divisions",
                 lambda r: _tot(r["Gender (3)"]) and r["Statistics (3)"] == "Count"
                 and (_tot(r[_OCC]) or _tot(r[_NAICS21]))),
    "98100455": ("Place of work status by industry subsector, occupation, age and gender: CMAs and CAs",
                 lambda r: _tot(r["Gender (3)"]) and _tot(r["Age (15A)"]) and r["Statistics (3)"] == "Count"
                 and (_tot(r[_NAICS122]) or _tot(r[_OCC]))),
    "98100022": ("Age (single years), average and median age: census divisions",
                 lambda r: r["Census year (2)"] == "2021"),
    "98100020": ("Age (single years), average and median age: CMAs and CAs",
                 lambda r: r["Census year (2)"] == "2021"),
    "98100103": ("Low-income status by age and gender: census divisions",
                 lambda r: _tot(r["Gender (3a)"]) and r["Year (2)"] == "2020" and _tot(r["Age (8)"])),
    "98100102": ("Low-income status by age, gender and year: CMAs and CAs",
                 lambda r: _tot(r["Gender (3a)"]) and r["Year (2)"] == "2020" and _tot(r["Age (15)"])),
    "98100354": ("Religion by gender and age: census divisions",
                 lambda r: _tot(r["Age (15C)"]) and _tot(r["Gender (3)"])),
    "98100342": ("Religion by visible minority and generation status: CMAs and CAs",
                 lambda r: _tot(r["Generation status (4)"]) and _tot(r["Age (15C)"]) and _tot(r["Gender (3)"])
                 and r["Statistics (3)"] == "Count"),
    "98100458": ("Main mode of commuting by commuting duration: census divisions",
                 lambda r: _tot(r["Time leaving for work (7)"]) and _tot(r["Age (15A)"]) and _tot(r["Gender (3)"])
                 and r["Statistics (3)"] == "Count"),
    "98100457": ("Main mode of commuting by commuting duration: CMAs and CAs",
                 lambda r: _tot(r["Time leaving for work (7)"]) and _tot(r["Age (15A)"]) and _tot(r["Gender (3)"])
                 and r["Statistics (3)"] == "Count"),
    "98100386": ("Highest level of education by age and gender: CMAs and CAs",
                 lambda r: r["Statistics (6B)"] == "Count" and _tot(r["Gender (3)"])
                 and r["Age (15A)"] in ("Total - Age", "25 to 64 years", "65 years and over")),
    "98100347": ("Immigrant status and period of immigration: CMAs and CAs",
                 lambda r: _tot(r["Age (15C)"]) and _tot(r["Gender (3)"])),
    "98100144": ("Military service status and low-income status: provinces, CMAs and CAs",
                 lambda r: _tot(r["Economic family characteristics of persons (13)"])
                 and _tot(r["Highest certificate, diploma or degree (12)"]) and _tot(r["Age (15D)"])
                 and _tot(r["Gender (3)"]) and r["Statistics (3)"] == "Count"
                 and _tot(r["Individual low-income status (15)"])),
    "23100253": ("Air passenger traffic at Canadian airports, annual",
                 lambda r: r["REF_DATE"] >= "2022" and r["Air passenger traffic"] in (
                     "Passengers enplaned", "Total, passengers enplaned and deplaned")),
    "23100254": ("Air cargo traffic at Canadian airports, annual",
                 lambda r: r["REF_DATE"] >= "2022" and r["Air cargo traffic"] == "Total, cargo loaded and unloaded"),
    "23100142": ("Origin and destination of transported commodities, Canadian Freight Analysis Framework",
                 lambda r: r["REF_DATE"] == "2017" and r["Characteristics"] in ("Value", "Weight")),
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


ALL_LEVELS = {"98100002", "36100468", "98100456", "23100253", "23100254", "23100142"}  # municipalities (capitals that are not CMAs or CAs: Iqaluit); CMA GDP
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
                    h["unaffordable"] = round(tot / 100, 4) if tot is not None else None
                    h["unaffordable_renters"] = round(rent / 100, 4) if rent is not None else None
                elif ind == "Percent of households in core housing need":
                    h["core_need"] = round(tot / 100, 4) if tot is not None else None
                elif ind == "Percent of households in unsuitable housing":
                    h["crowded"] = round(tot / 100, 4) if tot is not None else None
                elif ind == "Percent of households in inadequate housing":
                    h["repairs"] = round(tot / 100, 4) if tot is not None else None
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
                lab.setdefault(d, {})[key] = round(v / 100, 4) if key.endswith(("ment", "pation", "rate")) and key != "employed" else v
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
                        mt.setdefault(d, {})[key] = round(v / 100, 4)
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
            edu[d] = {"degree": round(b / 100, 4) if b is not None else None,
                      "no_diploma": round(nod / 100, 4) if nod is not None else None}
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
                    lfs.setdefault(d, {}).setdefault(row[0], {})[key] = round(v / 100, 4) if key != "employment" else v * 1000
        out["lfs"] = lfs
        # ---- jobs: employed residents by industry sector and by occupation (2021 Census, place of residence) --------
        POW = ("total", "Total - Place of work status"), ("home", "Worked at home"), ("abroad", "Worked outside Canada"), \
              ("no_fixed", "No fixed workplace address"), ("usual", "Usual place of work")
        jobs = {}
        for pid, ind_col in (("98100456", _NAICS21), ("98100455", _NAICS122)):
            for head, row in self._rows(pid):
                d = g(head, row)
                occ, ind = row[head.index(_OCC)], row[head.index(ind_col)]
                vals = {k: n(row[self._col(head, f"(5):{c}[")]) for k, c in POW}
                j = jobs.setdefault(d, {"sectors": {}, "occupations": {}})
                if _tot(occ) and _tot(ind):
                    j.update(vals)
                elif _tot(occ) and _SECTOR.match(ind):
                    j["sectors"][ind] = vals["total"]
                elif _tot(occ) and _SUBSECTOR.match(ind):
                    j.setdefault("subsectors", {})[ind] = vals["total"]
                elif _tot(ind) and not _tot(occ):
                    j["occupations"][occ] = vals["total"]
        out["jobs"] = jobs
        # ---- age: median, average and the four age bands of the citizens panel ---------------------------------------
        BANDS = {"child": ["0 to 14 years", "15", "16", "17"], "young": [str(a) for a in range(18, 35)],
                 "midlife": [str(a) for a in range(35, 65)], "elder": ["65 years and over"]}
        band_of = {a: b for b, lst in BANDS.items() for a in lst}
        age = {}
        for pid in ("98100022", "98100020"):
            for head, row in self._rows(pid):
                d = g(head, row)
                a = row[head.index("Age (in single years), average age and median age (128)")].strip()
                v = n(row[self._col(head, "Total - Gender[1]")])
                r = age.setdefault(d, {"bands": dict.fromkeys(BANDS, 0.0)})
                if v is None:
                    continue
                if a == "Median age":
                    r["median"] = v
                elif a == "Average age":
                    r["average"] = v
                elif a == "Total - Age":
                    r["total"] = v
                elif a in band_of:
                    r["bands"][band_of[a]] += v
        out["age"] = age
        # ---- low income (LIM-AT, 2020 incomes) ------------------------------------------------------------------------
        low = {}
        for pid in ("98100103", "98100102"):
            for head, row in self._rows(pid):
                d = g(head, row)
                v = n(row[self._col(head, "Prevalence of low income (LIM-AT) (%)")])
                cnt = n(row[self._col(head, "In low income (LIM-AT)[2]")])
                tot = n(row[self._col(head, "(LIM-AT)[1]")])
                if v is not None:
                    low[d] = {"lim_at": round(v / 100, 4), "in_low_income": cnt, "universe": tot}
        out["low_income"] = low
        # ---- religion (counts by the 25 categories of table 98-10-0354) ----------------------------------------------
        rel = {}
        names_25 = []
        for head, row in self._rows("98100354"):
            if not names_25:
                names_25 = [h.split(":", 1)[1].rsplit("[", 1)[0] for h in head if h.startswith("Religion (25):")]
            if "Counts" not in row[head.index("Statistics (2)")]:
                continue
            d = g(head, row)
            rel[d] = {nm: n(row[self._col(head, f"Religion (25):{nm}[")]) for nm in names_25}
        wanted = set(names_25)
        for head, row in self._rows("98100342"):
            nm = row[head.index("Religion (168)")]
            if nm not in wanted:
                continue
            d = g(head, row)
            rel.setdefault(d, {})[nm] = n(row[self._col(head, "Total - Visible minority[1]")])
        out["religion"] = rel
        out["religion_categories"] = names_25
        # ---- commuting: workers by main mode, duration bands and average minutes ------------------------------------
        com = {}
        for pid in ("98100458", "98100457"):
            for head, row in self._rows(pid):
                d = g(head, row)
                mode = row[self._col(head, "Main mode of commuting (")]
                c = com.setdefault(d, {"modes": {}})
                c["modes"][mode] = n(row[self._col(head, "Total - Commuting duration[1]")])
                if _tot(mode):
                    c["total"] = c["modes"][mode]
                    c["average_minutes"] = n(row[self._col(head, "Average commuting duration (in minutes)")])
                    c["bands"] = {k: n(row[self._col(head, f"(7):{k}[")]) for k in (
                        "Less than 15 minutes", "15 to 29 minutes", "30 to 44 minutes", "45 to 59 minutes",
                        "60 minutes and over")}
        out["commute"] = com
        # ---- education of adults 25+ (CMAs), counts by highest certificate ------------------------------------------
        ed25 = {}
        for head, row in self._rows("98100386"):
            a = row[head.index("Age (15A)")]
            if a == "Total - Age":
                continue
            d = g(head, row)
            r = ed25.setdefault(d, {})
            for h in head:
                if h.startswith("Highest certificate, diploma or degree (16):"):
                    k = h.split(":", 1)[1].rsplit("[", 1)[0]
                    v = n(row[head.index(h)])
                    if v is not None:
                        r[k] = r.get(k, 0.0) + v
        out["education_25"] = ed25
        # ---- immigrant status counts (CMAs; census divisions come from 98-10-0348) -----------------------------------
        imc = {}
        for pid in ("98100347", "98100348"):
            for head, row in self._rows(pid):
                if "Counts" not in row[head.index("Statistics (2)")]:
                    continue
                d = g(head, row)
                imc[d] = {h.split(":", 1)[1].rsplit("[", 1)[0]: n(row[head.index(h)]) for h in head
                          if h.startswith("Immigrant status and period of immigration (9):")}
        out["immigrant_counts"] = imc
        # ---- veterans (aged 17+ in private households; provinces and CMAs/CAs) ----------------------------------------
        vet = {}
        for head, row in self._rows("98100144"):
            if (row[head.index("Economic family characteristics of persons (13)")]
                    != "Total - Persons by selected economic family characteristics"
                    or row[head.index("Individual low-income status (15)")] != "Total - Individual MBM poverty status"):
                continue
            d = g(head, row)
            tot = n(row[self._col(head, "Total - Military service status[1]")])
            v = n(row[self._col(head, "Veteran[3]")])
            srv = n(row[self._col(head, "Currently serving member[2]")])
            if tot:
                vet[d] = {"veterans": round(v / tot, 4) if v is not None else None, "veteran_count": v,
                          "serving": round(srv / tot, 4) if srv is not None else None, "universe": tot}
        out["veterans"] = vet
        # ---- airports: passengers enplaned, all passengers and cargo tonnes, by year ---------------------------------
        air = {}
        for pid, col in (("23100253", "Air passenger traffic"), ("23100254", "Air cargo traffic")):
            for head, row in self._rows(pid):
                v = n(row[head.index("VALUE")])
                if v is None:
                    continue
                kind = {"Passengers enplaned": "enplaned", "Total, passengers enplaned and deplaned": "passengers",
                        "Total, cargo loaded and unloaded": "cargo_t"}[row[head.index(col)]]
                air.setdefault(row[1], {}).setdefault(row[0], {})[kind] = v
        out["airports"] = air
        # ---- freight between Canadian Freight Analysis Framework zones (value $ and weight kg, by mode, commodity) ---
        cfaf = {}
        for head, row in self._rows("23100142"):
            v = n(row[head.index("VALUE")])
            if v is None:
                continue
            o = row[1].replace(", origin of shipments", "")
            dst = row[head.index("Geography, destination of shipments")].replace(", destination of shipments", "")
            key = f"{o}|{dst}"
            mode, com = row[head.index("Mode of transportation")], row[head.index("Commodity group")]
            ch = "value" if row[head.index("Characteristics")] == "Value" else "kg"
            cfaf.setdefault(key, {"dguid": row[2], "year": row[0], "flows": {}})
            f = cfaf[key]["flows"].setdefault(mode, {}).setdefault(com, {})
            f[ch] = f.get(ch, 0.0) + v
        out["cfaf"] = cfaf
        out["names"] = geo
        latest_q = max(k for v in quarterly.values() for k in v)
        latest_est = max(k for v in est.values() for k in v)
        latest_lfs = max(k for v in lfs.values() for k in v)
        print(f"    {len(geo)} geographies; estimates to July {latest_est}, quarterly to {latest_q}, LFS to {latest_lfs}; "
              f"{len(inc)} with income, {len(gdp_cma)} with CMA GDP")
        return {"vintage": f"Statistics Canada tables (2021 Census; estimates to {latest_est}; LFS to {latest_lfs})",
                "_files": [f"{p}.csv" for p in TABLES], "tables": {p: t for p, (t, _) in TABLES.items()},
                "latest_estimate": latest_est, "latest_quarter": latest_q, "latest_lfs": latest_lfs, **out}
