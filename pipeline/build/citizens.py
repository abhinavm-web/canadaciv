"""Citizens: each city's mix of people for the City View's person icons, from the 2021 Census of Canada.

Five rows per CMA/CA, as in the U.S. build: workers by occupation (NOC 2021 broad categories, table 98-10-0455),
people by age (98-10-0020, median age too), how workers get to work (98-10-0457, plus those who worked at home from
98-10-0455), adults 25+ by highest certificate (98-10-0386) and people by immigrant status (98-10-0347). Workers and
commuters are counted where they live, in the census reference week of May 2021.

Icon counts (`figures`) are computed here with largest-remainder rounding, so each row's figures add up exactly to
its icon count and the frontend only draws them. A row the census tables leave out is null (never zeros); a city
with no row at all (a territorial capital that is not a CMA or CA) is null.

`specialists` lists the categories whose share is at least SPECIALIST_HIGH or at most SPECIALIST_LOW times the
national share (up to MAX_HIGH over-represented, strongest first, then up to MAX_LOW under-represented; categories
under MIN_SHARE in both the city and the nation are skipped as noise). `reliable` is false for census agglomerations
under 30,000 people, whose 25%-sample counts are rounded and noisy.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from ..core.paths import WEB_DATA
from ..core.store import load_interim, write_web

REQUIRES = ["statcan_tables", "cities.json"]
PRODUCES = ["citizens.json"]

FIGURES = {"workforce": 20, "age": 10, "commute": 10}
SPECIALIST_HIGH = 1.5
SPECIALIST_LOW = 0.67
MIN_SHARE = 0.01
MAX_HIGH, MAX_LOW = 4, 2
RELIABLE_POP = 30000
NATION = "2021A000011124"


def _g(key, label, icon, lines):
    return {"key": key, "label": label, "icon": icon, "lines": lines}


NOC = "98-10-0455 NOC 2021 broad category"
GROUPS = {
    "workforce": [
        _g("executive", "Legislators & senior managers", "c-executive", f"{NOC} 0"),
        _g("engineer", "Engineers, coders, scientists & technicians", "c-engineer", f"{NOC} 2"),
        _g("scholar", "Education, law, government, art, culture & sport", "c-scholar", f"{NOC} 4 + 5"),
        _g("healer", "Health workers", "c-healer", f"{NOC} 3"),
        _g("service", "Sales & service workers", "c-service", f"{NOC} 6"),
        _g("clerk", "Business, finance & administration", "c-clerk", f"{NOC} 1"),
        _g("farmer", "Farming, forestry, fishing, mining & oil and gas", "c-farmer", f"{NOC} 8"),
        _g("builder", "Trades, transport & equipment operators", "c-builder", f"{NOC} 7"),
        _g("maker", "Manufacturing & utilities", "c-maker", f"{NOC} 9"),
    ],
    "age": [
        _g("child", "Children (under 18)", "c-child", "98-10-0020 ages 0-17"),
        _g("young", "Young adults (18-34)", "c-young", "98-10-0020 ages 18-34"),
        _g("midlife", "Middle-aged (35-64)", "c-midlife", "98-10-0020 ages 35-64"),
        _g("elder", "Elders (65+)", "c-elder", "98-10-0020 65 years and over"),
    ],
    "commute": [
        _g("drove_alone", "Drive alone", "c-car", "98-10-0457 Driver (only worker in vehicle)"),
        _g("carpool", "Carpool (driver with workers, or passenger)", "c-carpool",
           "98-10-0457 Car, truck or van − Driver (only worker in vehicle)"),
        _g("transit", "Public transit", "c-transit", "98-10-0457 Public transit"),
        _g("walk", "Walk", "c-walk", "98-10-0457 Walked"),
        _g("other", "Bicycle & other", "c-bike", "98-10-0457 Bicycle + Other method"),
        _g("home", "Worked at home", "c-home", "98-10-0455 place of work status: Worked at home"),
    ],
    "education": [
        _g("less_than_hs", "No certificate, diploma or degree", "c-edu0", "98-10-0386 No certificate, diploma or degree"),
        _g("high_school", "High school diploma", "c-edu1", "98-10-0386 High (secondary) school diploma"),
        _g("some_college", "Trades, college, CEGEP or university below bachelor's", "c-edu2",
           "98-10-0386 Postsecondary certificate or diploma below bachelor level"),
        _g("bachelors", "Bachelor's degree", "c-edu3", "98-10-0386 Bachelor's degree"),
        _g("graduate", "Above bachelor's: master's, medicine, doctorate, certificates", "c-edu4",
           "98-10-0386 University certificate above bachelor level + medicine, dentistry, veterinary, optometry + "
           "master's + doctorate"),
    ],
    "nativity": [
        _g("canadian", "Non-immigrants (Canadian citizens by birth)", "c-local", "98-10-0347 Non-immigrants"),
        _g("immigrant", "Immigrants who arrived before 2016", "c-immigrant", "98-10-0347 Immigrants − 2016 to 2021"),
        _g("recent_immigrant", "Immigrants who arrived 2016-2021", "c-newcomer", "98-10-0347 2016 to 2021"),
        _g("temporary", "Non-permanent residents (work or study permits, asylum claimants)", "c-abroad",
           "98-10-0347 Non-permanent residents"),
    ],
}
TOTAL_LABELS = {
    "workforce": "Employed people 15+ by occupation (May 2021, where they live)",
    "age": "Residents by age (2021)",
    "commute": "Employed people 15+ by how they got to work, or worked at home (May 2021)",
    "education": "Adults 25+ by highest certificate, diploma or degree (2021)",
    "nativity": "Residents by immigrant status (2021)",
}


def largest_remainder(values: dict[str, float], n: int) -> dict[str, int]:
    """Integer counts summing exactly to n, proportional to `values` (Hamilton's method)."""
    keys = list(values)
    vals = [max(0.0, float(values[k] or 0)) for k in keys]
    total = sum(vals)
    if total <= 0 or n <= 0:
        return {k: 0 for k in keys}
    quotas = [v * n / total for v in vals]
    base = [math.floor(q) for q in quotas]
    left = n - sum(base)
    order = sorted(range(len(keys)), key=lambda i: (-(quotas[i] - base[i]), -vals[i], i))
    for i in order[:left]:
        base[i] += 1
    return dict(zip(keys, base))


def counts_for(T: dict, dg: str) -> dict[str, dict | None]:
    """{row: {key: count}} for one DGUID; a row is None when its table has no complete record."""
    out: dict[str, dict | None] = {}
    j = T["jobs"].get(dg) or {}
    occ = {k.split(" ", 1)[0]: v for k, v in (j.get("occupations") or {}).items()}
    if all(occ.get(str(i)) is not None for i in range(10)):
        out["workforce"] = {"executive": occ["0"], "engineer": occ["2"], "scholar": occ["4"] + occ["5"],
                            "healer": occ["3"], "service": occ["6"], "clerk": occ["1"], "farmer": occ["8"],
                            "builder": occ["7"], "maker": occ["9"]}
    else:
        out["workforce"] = None
    a = (T["age"].get(dg) or {}).get("bands")
    out["age"] = dict(a) if a and sum(a.values()) > 0 else None
    c = (T["commute"].get(dg) or {}).get("modes") or {}
    need = ["Car, truck or van", "Driver (only worker in vehicle)", "Public transit", "Walked", "Bicycle", "Other method"]
    if all(c.get(k) is not None for k in need) and j.get("home") is not None:
        out["commute"] = {"drove_alone": c["Driver (only worker in vehicle)"],
                          "carpool": c["Car, truck or van"] - c["Driver (only worker in vehicle)"],
                          "transit": c["Public transit"], "walk": c["Walked"],
                          "other": c["Bicycle"] + c["Other method"], "home": j["home"]}
    else:
        out["commute"] = None
    e = T["education_25"].get(dg) or {}
    grad = ["University certificate or diploma above bachelor level",
            "Degree in medicine, dentistry, veterinary medicine or optometry", "Master's degree", "Earned doctorate"]
    keys = ["No certificate, diploma or degree", "High (secondary) school diploma or equivalency certificate",
            "Postsecondary certificate or diploma below bachelor level", "Bachelor's degree", *grad]
    if all(e.get(k) is not None for k in keys):
        out["education"] = {"less_than_hs": e[keys[0]], "high_school": e[keys[1]], "some_college": e[keys[2]],
                            "bachelors": e[keys[3]], "graduate": sum(e[k] for k in grad)}
    else:
        out["education"] = None
    im = T["immigrant_counts"].get(dg) or {}
    if all(im.get(k) is not None for k in ("Non-immigrants", "Immigrants", "2016 to 2021", "Non-permanent residents")):
        out["nativity"] = {"canadian": im["Non-immigrants"], "immigrant": im["Immigrants"] - im["2016 to 2021"],
                           "recent_immigrant": im["2016 to 2021"], "temporary": im["Non-permanent residents"]}
    else:
        out["nativity"] = None
    return out


def row(counts: dict | None, name: str, T: dict, dg: str) -> dict | None:
    if not counts:
        return None
    counts = {k: max(0, round(v)) for k, v in counts.items()}
    total = sum(counts.values())
    if total <= 0:
        return None
    out = {"total": total, "counts": counts, "shares": {k: round(v / total, 3) for k, v in counts.items()}}
    if name in FIGURES:
        out["figures"] = largest_remainder(counts, FIGURES[name])
    if name == "age":
        med = (T["age"].get(dg) or {}).get("median")
        out["median"] = round(med, 1) if med is not None else None
    if name == "education":
        out["bachelors_plus"] = round((counts["bachelors"] + counts["graduate"]) / total, 4)
    if name == "nativity":
        out["foreign_born"] = round((counts["immigrant"] + counts["recent_immigrant"]) / total, 3)  # immigrants
    return out


def specialists(r: dict, nat: dict) -> list[dict]:
    hi, lo = [], []
    for name in GROUPS:
        a, b = r.get(name), nat.get(name)
        if not a or not b:
            continue
        for k, n in a["counts"].items():
            s, ns = n / a["total"], b["counts"][k] / b["total"]
            if not ns or (s < MIN_SHARE and ns < MIN_SHARE):
                continue
            ratio = s / ns
            item = {"row": name, "key": k, "share": round(s, 3), "national": round(ns, 3), "ratio": round(ratio, 2)}
            if ratio >= SPECIALIST_HIGH:
                hi.append(item)
            elif ratio <= SPECIALIST_LOW:
                lo.append(item)
    hi.sort(key=lambda x: -x["ratio"])
    lo.sort(key=lambda x: x["ratio"])
    return hi[:MAX_HIGH] + lo[:MAX_LOW]


def full_row(T: dict, dg: str, nat: dict | None, reliable: bool) -> dict | None:
    c = counts_for(T, dg)
    parts = {name: row(c.get(name), name, T, dg) for name in GROUPS}
    if all(v is None for v in parts.values()):
        return None
    if nat is not None:
        parts["specialists"] = specialists(parts, nat)
    parts["reliable"] = reliable
    return parts


def dguid_of(c: dict) -> str | None:
    if c.get("kind") == "CMA":
        return f"2021S0503{c['id']}"
    if c.get("kind") == "CA":
        return f"2021S0504{c['id']}"
    return None


def build() -> None:
    T = load_interim("statcan_tables")
    cities = json.loads((WEB_DATA / "cities.json").read_text())
    national = full_row(T, NATION, None, True)
    if national is None:
        raise ValueError("statcan_tables has no national row for the citizen tables (run: pipeline fetch statcan_tables)")
    national.pop("reliable", None)
    national["specialists"] = []
    out = {}
    for c in cities:
        dg = dguid_of(c)
        out[c["id"]] = full_row(T, dg, national, (c.get("population") or 0) >= RELIABLE_POP) if dg else None
    doc = {
        "version": 1,
        "vintage": "2021 Census of Population (25% sample)",
        "year": 2021,
        "sources": ["statcan_tables"],
        "figures": dict(FIGURES),
        "rows": dict(TOTAL_LABELS),
        "groups": GROUPS,
        "rule": {
            "specialist_high": SPECIALIST_HIGH, "specialist_low": SPECIALIST_LOW, "min_share": MIN_SHARE,
            "max_high": MAX_HIGH, "max_low": MAX_LOW,
            "text": f"Figures are rounded with the largest-remainder method so each row adds up exactly. A specialist "
                    f"is a category whose share is at least {SPECIALIST_HIGH:g}× or at most {SPECIALIST_LOW:g}× the "
                    f"national share (categories under {MIN_SHARE:.0%} both here and nationally are skipped); up to "
                    f"{MAX_HIGH} over- and {MAX_LOW} under-represented are listed. Census agglomerations under "
                    f"{RELIABLE_POP:,} people are marked less reliable: 25%-sample counts are rounded to 5. Workers and "
                    f"commuters are counted where they live, in the census week of May 2021, when many worked at home.",
        },
        "national": national,
        "cities": out,
    }
    write_web("citizens.json", doc)
    n = sum(1 for v in out.values() if v)
    print(f"    {n} of {len(out)} cities with citizen rows")


# ---------------------------------------------------------------------------------------------- check


def check(web_dir) -> list[tuple[str, str]]:
    p = Path(web_dir) / "citizens.json"
    if not p.exists():
        return [("NOTE", "citizens.json: missing (optional, skipped)")]
    doc = json.loads(p.read_text())
    out = []
    for cid, r in [("national", doc["national"]), *doc["cities"].items()]:
        if not r:
            continue
        for name in GROUPS:
            v = r.get(name)
            if not v:
                continue
            keys = [g["key"] for g in GROUPS[name]]
            if list(v["counts"]) != keys:
                out.append(("FAIL", f"citizens.json {cid}: {name} categories differ from groups"))
            if sum(v["counts"].values()) != v["total"]:
                out.append(("FAIL", f"citizens.json {cid}: {name} counts do not add up to the total"))
            if name in FIGURES and sum(v["figures"].values()) != FIGURES[name]:
                out.append(("FAIL", f"citizens.json {cid}: {name} figures must sum to {FIGURES[name]}"))
    if not out:
        n = sum(1 for v in doc["cities"].values() if v)
        out.append(("PASS", f"citizens.json: {n} of {len(doc['cities'])} cities with rows; counts and figures add up"))
    return out[:30]
