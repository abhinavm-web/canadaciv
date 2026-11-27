"""Canadian Disaster Database (Public Safety Canada): significant disasters in Canada since 1900.

The open-data extract is an .xlsx workbook with one row per event: its type, dates, people killed, injured and
evacuated, estimated costs, the provinces affected and a location (a point, or a polygon for widespread events). The
pipeline uses only the standard library, so the workbook is read with a minimal Office Open XML reader.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta

from ..core.source import Source, SourceInfo

URL = ("https://open.canada.ca/data/dataset/1c3d15f9-9cfa-4010-8462-0d67e493d9b9/resource/"
       "c701e05e-4554-4c96-b7c9-0ec4a845fe91/download/cdd-extract-1.xlsx")
FILE = "cdd-extract.xlsx"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
TYPES = {"FL": "Flood", "WF": "Wildfire", "ST": "Storm (unspecified/other)", "SW": "Winter storm", "SO": "Storm surge",
         "TO": "Tornado", "HU": "Hurricane / typhoon / tropical storm", "HE": "Heat event", "LS": "Landslide",
         "EQ": "Earthquake", "AV": "Avalanche", "DR": "Drought", "TS": "Tsunami", "SS": "Storm (thunderstorm)",
         "EP": "Epidemic", "IN": "Infestation", "PA": "Pandemic", "VO": "Volcano", "CE": "Cold event",
         "GE": "Geomagnetic storm", "HA": "Hail", "IC": "Ice storm"}


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(path) -> list[list]:
    """Rows of the first worksheet: shared strings resolved, numbers as float, blanks as None."""
    with zipfile.ZipFile(path) as z:
        strings = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
                strings.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
        sheet = next(n for n in sorted(z.namelist()) if n.startswith("xl/worksheets/sheet"))
        rows = []
        for row in ET.fromstring(z.read(sheet)).iter(f"{{{NS['m']}}}row"):
            out = []
            for c in row.findall("m:c", NS):
                i = _col(c.get("r"))
                while len(out) < i:
                    out.append(None)
                v = c.find("m:v", NS)
                t = c.get("t")
                if t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{{{NS['m']}}}t"))
                elif v is None:
                    val = None
                elif t == "s":
                    val = strings[int(v.text)]
                elif t in ("str", "b", "e"):
                    val = v.text
                else:
                    try:
                        val = float(v.text)
                    except ValueError:
                        val = v.text
                out.append(val)
            rows.append(out)
    return rows


def _date(v):
    if isinstance(v, float):
        return (date(1899, 12, 30) + timedelta(days=int(v))).isoformat()
    if isinstance(v, str) and re.match(r"\d{4}-\d\d-\d\d", v):
        return v[:10]
    return None


def _num(v):
    if isinstance(v, float):
        return v
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _geom(wkt):
    if not isinstance(wkt, str):
        return None
    nums = lambda s: [[float(a), float(b)] for a, b in (p.split()[:2] for p in s.split(","))]  # noqa: E731
    if wkt.startswith("POINT"):
        x, y = wkt[wkt.index("(") + 1:wkt.rindex(")")].split()[:2]
        return {"type": "Point", "coordinates": [float(x), float(y)]}
    if wkt.startswith(("POLYGON", "MULTIPOLYGON")):
        rings = [nums(r) for r in re.findall(r"\(([^()]+)\)", wkt)]
        return {"type": "Polygon", "rings": rings} if rings else None
    return None


class CanadianDisasterDatabase(Source):
    info = SourceInfo(
        id="cdd",
        title="Canadian Disaster Database (open-data extract)",
        publisher="Public Safety Canada",
        homepage="https://open.canada.ca/data/en/dataset/1c3d15f9-9cfa-4010-8462-0d67e493d9b9",
        license="Open Government Licence – Canada",
        description="Significant disasters in Canada since 1900 that meet the database's criteria (10 or more people "
        "killed, 100 or more affected or evacuated, a call for national or international assistance, historical "
        "significance, or damage that interrupted essential services), with type, dates, casualties, estimated costs "
        "and location.",
        used_for=["Disasters lens", "Disasters layer"],
    )

    def fetch(self, force=False):
        self.download(URL, FILE, force=force, expect_binary=True)

    def process(self):
        rows = read_xlsx(self.raw_dir / FILE)
        head = [str(h or "").strip() for h in rows[0]]
        events = []
        for r in rows[1:]:
            rec = dict(zip(head, r + [None] * (len(head) - len(r))))
            if rec.get("EVENT_ID") is None:
                continue
            geom = _geom(rec.get("GEOG_OBJ"))
            start = _date(rec.get("EVENT_START_DATE"))
            if not start:
                continue
            prov = next((v for k, v in rec.items() if k.startswith("PROVINCES_AFFECTED")), None)
            events.append({
                "id": int(rec["EVENT_ID"]), "category": rec.get("EVENT_CATEGORY_NAME"),
                "group": rec.get("EVENT_GROUP_NAME"), "subgroup": rec.get("EVENT_SUBGROUP_NAME"),
                "type": rec.get("EVENT_TYPE"), "type_name": rec.get("EVENT_TYPE_DESCRIPTION")
                or TYPES.get(rec.get("EVENT_TYPE"), rec.get("EVENT_TYPE")),
                "start": start, "end": _date(rec.get("EVENT_END_DATE")), "place": rec.get("PLACE"),
                "dead": _num(rec.get("DEAD")), "injured": _num(rec.get("INJURED")),
                "evacuated": _num(rec.get("EVACUATED")), "cost": _num(rec.get("TOTAL_COST")),
                "provinces": (prov or "").split(), "geom": geom,
            })
        last = max(e["start"] for e in events)
        print(f"    {len(events)} events, {events[0]['start'][:4]} to {last}")
        return {"vintage": f"Canadian Disaster Database extract (events to {last})", "_files": [FILE], "last": last,
                "events": events}
