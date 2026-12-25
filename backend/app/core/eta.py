import math

CITY_CENTROIDS: dict[str, tuple[float, float]] = {
    "bengaluru": (12.96801, 77.58710),
    "bangalore": (12.96801, 77.58710),
    "chennai": (13.06893, 80.27467),
    "delhi": (28.62248, 77.21457),
    "hyderabad": (17.38923, 78.48036),
    "mumbai": (19.05897, 72.87822),
    "pune": (18.51159, 73.87447),
}


def get_city_coordinates(city: str) -> tuple[float, float]:
    return CITY_CENTROIDS.get(city.strip().lower(), CITY_CENTROIDS["bengaluru"])


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers between two lat/lng points."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def compute_travel_minutes(user_lat: float, user_lng: float, rest_lat: float, rest_lng: float) -> int:
    """Estimate road travel time in minutes (urban average ~24 km/h -> 2.5 min/km, min 4 min)."""
    dist_km = haversine_km(user_lat, user_lng, rest_lat, rest_lng)
    # Apply 1.25x urban road factor at ~25 km/h (~3 min/km)
    return max(4, int(round(dist_km * 3.0)))


def compute_delivery_eta(prep_minutes: int, user_lat: float, user_lng: float, rest_lat: float, rest_lng: float) -> int:
    """Delivery ETA = prep_minutes + distance-based travel time."""
    return int(prep_minutes) + compute_travel_minutes(user_lat, user_lng, rest_lat, rest_lng)
