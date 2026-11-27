"""Directory of Federal Real Property (Treasury Board of Canada Secretariat): the Department of National Defence's
military properties.

The directory lists every property the federal government owns or leases, with its custodian, primary use, land area
and a representative point. This source keeps the properties whose custodian is National Defence (DND) and whose
primary use is "Military": bases, stations, training areas, ranges, armouries and North Warning System sites.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile

from ..core.source import Source, SourceInfo

URL = "https://map-carte.tbs-sct.gc.ca/dfrp-rbif/oddo/dfrp-rbif.zip"
FILE = "dfrp-rbif.zip"


class DirectoryOfFederalRealProperty(Source):
    info = SourceInfo(
        id="dfrp",
        title="Directory of Federal Real Property: National Defence military properties",
        publisher="Treasury Board of Canada Secretariat",
        homepage="https://open.canada.ca/data/en/dataset/08013e71-101a-457c-af76-c7b13a08ff64",
        license="Open Government Licence – Canada",
        description="Every federal property in the directory whose custodian is the Department of National Defence and "
        "whose primary use is military, with its name, interest (Crown-owned or leased), land area of all parcels and "
        "representative point.",
        used_for=["Military layer", "Encampment districts"],
    )

    def fetch(self, force=False):
        self.download(URL, FILE, force=force)

    def process(self):
        out = []
        updated = None
        with zipfile.ZipFile(self.raw_dir / FILE) as z:
            name = next(n for n in z.namelist() if n.endswith(".xml"))
            with z.open(name) as f:
                for _, el in ET.iterparse(f):
                    if el.tag != "Property":
                        continue
                    cust = el.find("Custodian")
                    use = el.find("Primary_Use_E")
                    if cust is not None and cust.get("code") == "DND" and use is not None and use.text == "Military":
                        loc = el.find(".//Location")
                        try:
                            lat, lon = float(loc.findtext("Latitude")), float(loc.findtext("Longitude"))
                        except (TypeError, ValueError, AttributeError):
                            lat = lon = None
                        area_ha = sum(float(p.findtext("Land_Area") or 0) for p in el.iter("Parcel"))
                        out.append({
                            "number": el.findtext("Property_Number"), "name": (el.findtext("Property_Name_E") or "").strip(),
                            "interest": el.findtext("Interest_Type_E"), "area_km2": round(area_ha / 100, 3),
                            "lat": lat, "lon": lon, "csd": loc.get("sgc") if loc is not None else None,
                            "province": loc.findtext("Province_E") if loc is not None else None,
                        })
                        mod = el.get("lastModifiedDate")
                        if mod and (updated is None or mod > updated):
                            updated = mod
                    el.clear()
        print(f"    {len(out)} DND military properties; last modified {updated[:10] if updated else '?'}")
        return {"vintage": f"Directory of Federal Real Property (records to {updated[:10] if updated else '?'})",
                "_files": [FILE], "properties": out}
