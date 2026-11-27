"""The country this map draws, in one place.

Everything that was "the lower 48" in usaciv is read from here, so the builders do not hard-code a country.
"""

COUNTRY = "Canada"
COUNTRY_ISO3 = "CAN"
COUNTRY_ISO2 = "CA"
COUNTRY_WIKIDATA = "Q16"
CAPITAL = "Ottawa"
CURRENCY = "CAD"

# Statistics Canada's Albers equal-area conic (standard parallels 50 N and 70 N, origin 40 N, 96 W), the projection
# of its own national maps.
ALBERS = {"lat1": 50.0, "lat2": 70.0, "lat0": 40.0, "lon0": -96.0}

# lon/lat window holding the whole projected map rectangle (Alaska to Greenland, the northern US, the Arctic
# Ocean up to the limit of the elevation tiles), so every hex has elevation and land-cover samples.
BBOX = (-180.0, 31.0, -7.0, 85.0)

HEX_RADIUS_KM = 25.0
MARGIN_KM = 250.0
