_ALPHABET = "0123456789bcdefghjkmnpqrstuvwxyz"


def encode(latitude: float, longitude: float, precision: int) -> str:
    lat_range = [-90.0, 90.0]
    lon_range = [-180.0, 180.0]
    code: list[str] = []
    value = bits = 0
    use_longitude = True
    while len(code) < precision:
        span, x = (lon_range, longitude) if use_longitude else (lat_range, latitude)
        middle = (span[0] + span[1]) / 2
        if x >= middle:
            value = value * 2 + 1
            span[0] = middle
        else:
            value *= 2
            span[1] = middle
        use_longitude = not use_longitude
        bits += 1
        if bits == 5:
            code.append(_ALPHABET[value])
            value = bits = 0
    return "".join(code)


def centre(geohash: str) -> tuple[float, float]:
    # (longitude, latitude) of the cell centre, the GeoJSON order.
    lat_range = [-90.0, 90.0]
    lon_range = [-180.0, 180.0]
    use_longitude = True
    for char in geohash:
        value = _ALPHABET.index(char)
        for shift in range(4, -1, -1):
            span = lon_range if use_longitude else lat_range
            middle = (span[0] + span[1]) / 2
            if (value >> shift) & 1:
                span[0] = middle
            else:
                span[1] = middle
            use_longitude = not use_longitude
    return (lon_range[0] + lon_range[1]) / 2, (lat_range[0] + lat_range[1]) / 2
