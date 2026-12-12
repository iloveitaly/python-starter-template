"""
Static data for various tests that does not rely on a database or network connection.

Faker is great, but often creates data that is not realistic (i.e. invalid zip codes). This can be problematic for ensuring
that the system works properly in production.
"""

from random import choice

from pydantic import BaseModel as PydanticBaseModel

# Realistic zip codes to use in tests, faker does not generate correct zip codes
REAL_ZIP_CODES = [
    "40145",
    "31078",
    "91202",
    "81019",
    "58205",
    "13459",
    "05766",
    "36320",
    "61491",
    "02493",
    "29353",
    "59715",
    "36016",
    "33715",
    "26349",
    "11949",
    "97476",
    "31090",
    "57117",
    "48206",
    "02873",
    "38901",
    "48640",
    "32653",
    "18915",
    "77327",
    "59911",
    "23668",
    "60448",
    "70605",
    "25661",
    "80310",
    "36441",
    "42732",
    "39563",
    "61012",
    "12870",
    "54930",
    "14714",
    "45897",
    "11590",
    "74425",
    "49969",
    "81227",
    "66943",
    "53572",
    "21655",
    "73736",
    "18230",
    "75435",
    "62533",
    "79096",
    "15301",
    "55025",
    "84733",
    "99840",
    "30741",
    "13417",
    "24260",
    "00953",
    "49854",
    "75232",
    "25705",
    "90631",
    "48080",
    "48658",
    "46049",
    "43402",
    "13041",
    "43731",
    "53598",
    "25901",
    "44136",
    "13346",
    "34109",
    "76053",
    "98286",
    "69221",
    "15864",
    "50041",
    "06387",
    "15647",
    "37416",
    "59821",
    "97536",
    "04464",
    "16922",
    "88353",
    "67576",
    "05663",
    "57047",
    "47177",
    "94548",
    "23237",
    "95972",
    "38666",
    "75759",
    "19043",
    "33023",
    "08723",
]


def real_zip_code():
    "return a random real zip code from the list"

    # fixture selection, not a cryptographic value
    return choice(REAL_ZIP_CODES)  # nosec B311


class _RealLocation(PydanticBaseModel):
    # location is (longitude, latitude)
    location: tuple[float, float]
    city: str
    state: str
    zip_code: str


REAL_LOCATIONS = [
    _RealLocation(
        location=(-74.006, 40.7128),
        city="New York",
        state="NY",
        zip_code="10001",
    ),
    _RealLocation(
        location=(-118.2437, 34.0522),
        city="Los Angeles",
        state="CA",
        zip_code="90210",
    ),
    _RealLocation(
        location=(-122.4194, 37.7749),
        city="San Francisco",
        state="CA",
        zip_code="94101",
    ),
    _RealLocation(
        location=(-104.9903, 39.7589),
        city="Denver",
        state="CO",
        zip_code="80201",
    ),
    _RealLocation(
        location=(-112.0740, 33.4483),
        city="Phoenix",
        state="AZ",
        zip_code="85001",
    ),
]


def random_geolocation_point():
    "return a random real location as a GeolocationPoint"

    from app.models.data.geolocation_point import GeolocationPoint

    # fixture selection, not a cryptographic value
    location_data = choice(REAL_LOCATIONS)  # nosec B311
    lon, lat = location_data.location

    return GeolocationPoint(
        lat=lat,
        lon=lon,
        city=location_data.city,
        state=location_data.state,
        postal_code=location_data.zip_code,
    )
