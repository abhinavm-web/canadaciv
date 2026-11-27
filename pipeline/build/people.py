"""Per-area people figures beyond population: age, low income, commuting, faith, veterans, home values and wellbeing.

One object wraps the processed Statistics Canada tables so economy.py can ask for a census division, a province or a
CMA/CA by DGUID and get the same figures and fact rows everywhere. Every number is a published census or survey
figure, or a stated arithmetic of published figures (a share of two counts, a population-weighted mean); nothing is
modelled or imputed.
"""

from __future__ import annotations

import math

CENSUS_SRC = "Statistics Canada, 2021 Census of Population"
CAN = "2021A000011124"

# Religion: the 25 categories of table 98-10-0354 grouped for the "largest tradition" lens. "Christian" itself is the
# parent total of the Christian rows and is not used.
FAITH_CATEGORIES = [
    {"id": "catholic", "name": "Catholic", "color": "#e3b23c", "members": ["Catholic"],
     "description": "Catholic (Roman, Ukrainian and other Catholic churches)."},
    {"id": "united", "name": "United Church", "color": "#4f7cc0", "members": ["United Church"],
     "description": "The United Church of Canada."},
    {"id": "anglican", "name": "Anglican", "color": "#2f9e95", "members": ["Anglican"],
     "description": "Anglican Church of Canada and other Anglican churches."},
    {"id": "other_christian", "name": "Other Christian", "color": "#c8643b",
     "members": ["Christian, n.o.s.", "Anabaptist", "Baptist", "Christian Orthodox", "Jehovah's Witness",
                 "Latter Day Saints", "Lutheran", "Methodist and Wesleyan (Holiness)",
                 "Pentecostal and other Charismatic", "Presbyterian", "Reformed",
                 "Other Christian and Christian-related traditions"],
     "description": "Every other Christian answer: Christian not otherwise specified, Baptist, Lutheran, Orthodox, "
     "Pentecostal, Presbyterian, Mennonite and other Anabaptist, and more."},
    {"id": "muslim", "name": "Muslim", "color": "#3e9b5a", "members": ["Muslim"], "description": "Muslim."},
    {"id": "hindu", "name": "Hindu", "color": "#e07b39", "members": ["Hindu"], "description": "Hindu."},
    {"id": "sikh", "name": "Sikh", "color": "#d4a017", "members": ["Sikh"], "description": "Sikh."},
    {"id": "jewish", "name": "Jewish", "color": "#5b6fd6", "members": ["Jewish"], "description": "Jewish."},
    {"id": "buddhist", "name": "Buddhist", "color": "#b0763c", "members": ["Buddhist"], "description": "Buddhist."},
    {"id": "indigenous", "name": "Indigenous spirituality", "color": "#8a5bb5",
     "members": ["Traditional (North American Indigenous) spirituality"],
     "description": "Traditional (North American Indigenous) spirituality."},
    {"id": "other", "name": "Other religions", "color": "#9a9aa8",
     "members": ["Other religions and spiritual traditions"],
     "description": "Other religions and spiritual traditions (Baha'i, Jain, Zoroastrian, pagan and others)."},
    {"id": "none", "name": "No religion", "color": "#cfc8b8", "members": ["No religion and secular perspectives"],
     "description": "No religion and secular perspectives (atheist, agnostic, humanist, spiritual but no religion)."},
]
FAITH_NONE = len(FAITH_CATEGORIES) - 1

# Wellbeing index: the shares that stand in for the U.S. build's CDC PLACES measures (frequent mental distress,
# depression, fair or poor general health), plus life satisfaction (counted the other way round).
WELL_BAD = ["mental_fair_poor", "mood_disorder", "health_fair_poor"]
WELL_GOOD = ["life_satisfied"]
WELL_COVER = 0.5  # a division needs at least half its people in health regions with published estimates


def _r(v, nd=4):
    return round(v, nd) if v is not None else None


class PeopleData:
    def __init__(self, T: dict, profile: dict, health: dict):
        self.T = T
        self.profile = profile.get("dwelling_value", {})
        self.health = health
        self.cats = T.get("religion_categories", [])
        self._well = None

    # ---- simple census figures -----------------------------------------------------------------------------------
    def median_age(self, dg):
        return (self.T["age"].get(dg) or {}).get("median")

    def age_bands(self, dg):
        return (self.T["age"].get(dg) or {}).get("bands")

    def low_income(self, dg):
        return (self.T["low_income"].get(dg) or {}).get("lim_at")

    def commute_minutes(self, dg):
        return (self.T["commute"].get(dg) or {}).get("average_minutes")

    def commute_mode_share(self, dg, *modes):
        c = self.T["commute"].get(dg) or {}
        tot = c.get("total")
        vals = [c.get("modes", {}).get(m) for m in modes]
        if not tot or any(v is None for v in vals):
            return None
        return _r(sum(vals) / tot)

    def work_home_share(self, dg):
        j = self.T["jobs"].get(dg) or {}
        return _r(j["home"] / j["total"]) if j.get("home") is not None and j.get("total") else None

    def home_value(self, dg):
        v = (self.profile.get(dg) or {}).get("median_value")
        if v is None:
            v = (self.T["dwelling_value"].get(dg) or {}).get("median_value")
        return v

    def veterans(self, dg):
        return (self.T["veterans"].get(dg) or {}).get("veterans")

    # ---- faith ---------------------------------------------------------------------------------------------------
    def faith_counts(self, dg):
        r = self.T["religion"].get(dg)
        if not r:
            return None
        out = []
        for cat in FAITH_CATEGORIES:
            vals = [r.get(m) for m in cat["members"]]
            if any(v is None for v in vals):
                return None
            out.append(sum(vals))
        return out

    def faith_share(self, dg):
        """Share of people reporting a religion (anything but "No religion and secular perspectives")."""
        c = self.faith_counts(dg)
        if not c or not sum(c):
            return None
        return _r(1 - c[FAITH_NONE] / sum(c))

    def tradition(self, dg):
        c = self.faith_counts(dg)
        if not c or not sum(c):
            return None
        return max(range(len(c)), key=lambda i: (c[i], -i))

    # ---- wellbeing -----------------------------------------------------------------------------------------------
    def _region_values(self):
        latest = self.health["latest"]
        return {d[9:]: per[latest] for d, per in self.health["regions"].items()
                if d.startswith("2023A0007") and latest in per}

    def wellbeing_shares(self, cduid):
        """Population-weighted mean of each indicator over the health regions the division overlaps."""
        regions = self._region_values()
        parts = self.health["cd_hr"].get(cduid) or {}
        total = sum(parts.values())
        if not total:
            return None
        out = {}
        for key in WELL_BAD + WELL_GOOD:
            num = w = 0.0
            for hr, pop in parts.items():
                v = (regions.get(hr) or {}).get(key)
                if v is not None:
                    num += v * pop
                    w += pop
            if w / total < WELL_COVER:
                return None
            out[key] = num / w
        return out

    def wellbeing_index(self, cduids):
        """{cduid: index} for the divisions given: 100 − 10 × the mean z-score of the four shares (life
        satisfaction reversed), each z-score against the mean ± standard deviation of all mapped divisions."""
        shares = {g: self.wellbeing_shares(g) for g in cduids}
        have = {g: s for g, s in shares.items() if s}
        stats = {}
        for key in WELL_BAD + WELL_GOOD:
            vals = [s[key] for s in have.values()]
            mu = sum(vals) / len(vals)
            sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals)) or 1.0
            stats[key] = (mu, sd)
        out = {}
        for g in cduids:
            s = shares.get(g)
            if not s:
                out[g] = None
                continue
            zs = [(s[k] - stats[k][0]) / stats[k][1] for k in WELL_BAD] + \
                 [-(s[k] - stats[k][0]) / stats[k][1] for k in WELL_GOOD]
            out[g] = round(100 - 10 * sum(zs) / len(zs), 1)
        self._well = stats
        return out

    def well_stats_text(self):
        if not self._well:
            return ""
        names = {"mental_fair_poor": "mental health fair or poor", "mood_disorder": "mood disorder",
                 "health_fair_poor": "general health fair or poor", "life_satisfied": "satisfied with life"}
        return "; ".join(f"{names[k]} {mu * 100:.1f}% ± {sd * 100:.1f}" for k, (mu, sd) in self._well.items())

    # ---- fact rows -----------------------------------------------------------------------------------------------
    def facts(self, dg, fact):
        """'Daily life' fact rows for an area (fact = economy.fact)."""
        out = [
            fact("median_age", "Median age", self.median_age(dg), self.median_age(CAN), "years", "neutral", "2021"),
            fact("low_income", "In low income (LIM-AT, 2020 incomes)", self.low_income(dg), self.low_income(CAN),
                 "pct", "bad", "2020"),
            fact("commute", "Average commute, one way", self.commute_minutes(dg), self.commute_minutes(CAN),
                 "minutes", "bad", "2021", note="workers with a usual place of work or no fixed workplace address"),
            fact("transit", "Commuters taking public transit", self.commute_mode_share(dg, "Public transit"),
                 self.commute_mode_share(CAN, "Public transit"), "pct", "neutral", "2021"),
            fact("work_home", "Employed who worked at home", self.work_home_share(dg), self.work_home_share(CAN),
                 "pct", "neutral", "May 2021"),
            fact("religious", "Report a religion", self.faith_share(dg), self.faith_share(CAN), "pct", "neutral",
                 "2021"),
        ]
        t = self.tradition(dg)
        if t is not None:
            c = self.faith_counts(dg)
            out.append(fact("tradition", f"Largest answer: {FAITH_CATEGORIES[t]['name']}", _r(c[t] / sum(c)), None,
                            "pct", "neutral", "2021"))
        v = self.veterans(dg)
        if v is not None:
            out.append(fact("veterans", "Veterans of the Canadian Armed Forces (17+)", v, self.veterans(CAN), "pct",
                            "neutral", "2021"))
        return [f for f in out if f["value"] is not None]

    def health_facts(self, dg_or_cduid, fact, source):
        """CCHS shares for a province (DGUID) or a census division (CDUID, population-weighted over its regions)."""
        if len(dg_or_cduid) == 4:
            s = self.wellbeing_shares(dg_or_cduid)
        else:
            s = (self.health["regions"].get(dg_or_cduid) or {}).get(self.health["latest"])
        nat = (self.health["regions"].get(CAN) or {}).get(self.health["latest"]) or {}
        if not s:
            return []
        yr = self.health["latest"]
        rows = [("mental_fair_poor", "Adults rating their mental health fair or poor", "bad"),
                ("mood_disorder", "Adults with a mood disorder (diagnosed)", "bad"),
                ("health_fair_poor", "Adults rating their health fair or poor", "bad"),
                ("life_satisfied", "Adults satisfied with life", "good")]
        return [fact(k, lab, _r(s.get(k)), _r(nat.get(k)), "pct", hi, yr, source) for k, lab, hi in rows
                if s.get(k) is not None]
