WMO_CODES = {
    0: "despejado",
    1: "mayormente despejado",
    2: "parcialmente nublado",
    3: "nublado",
    45: "niebla",
    48: "niebla con escarcha",
    51: "llovizna débil",
    53: "llovizna moderada",
    55: "llovizna densa",
    56: "llovizna helada débil",
    57: "llovizna helada densa",
    61: "lluvia débil",
    63: "lluvia moderada",
    65: "lluvia fuerte",
    66: "lluvia helada débil",
    67: "lluvia helada fuerte",
    71: "nevada débil",
    73: "nevada moderada",
    75: "nevada fuerte",
    77: "granos de nieve",
    80: "chubascos débiles",
    81: "chubascos moderados",
    82: "chubascos violentos",
    85: "chubascos de nieve débiles",
    86: "chubascos de nieve fuertes",
    95: "tormenta eléctrica",
    96: "tormenta con granizo leve",
    99: "tormenta con granizo fuerte",
}
COMPASS = ("N", "NE", "E", "SE", "S", "SO", "O", "NO")
REACH_NAMES = {
    "alto_magdalena": "Alto Magdalena",
    "medio_magdalena": "Magdalena Medio",
    "bajo_magdalena": "Bajo Magdalena",
}


def describe(code: int | None) -> str:
    """Spanish label of a WMO weather code (Open-Meteo weather_code)."""
    if code is None:
        return "estado del cielo sin dato"
    return WMO_CODES.get(code, f"código WMO {code}")


def compass(degrees: float | None) -> str:
    """Eight-point compass, Spanish letters; the direction wind comes from."""
    if degrees is None:
        return "dirección sin dato"
    return COMPASS[int(((degrees % 360) + 22.5) // 45) % 8]


def reach_name(code: str) -> str:

    return REACH_NAMES.get(code, code)
