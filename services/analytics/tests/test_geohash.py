import pytest

from app import geohash


@pytest.mark.parametrize(
    ("lat", "lon", "precision", "expected"),
    [
        (42.6, -5.6, 5, "ezs42"),  # the example on geohash.org
        (4.0512, 9.7064, 6, "s0wzhc"),  # Douala, as in the contract example
    ],
)
def test_encode(lat: float, lon: float, precision: int, expected: str) -> None:
    assert geohash.encode(lat, lon, precision) == expected


def test_centre_of_a_cell_encodes_back_to_the_cell() -> None:
    lon, lat = geohash.centre("s0wzhc")
    assert geohash.encode(lat, lon, 6) == "s0wzhc"
    assert (round(lon, 4), round(lat, 4)) == (9.7064, 4.0512)
