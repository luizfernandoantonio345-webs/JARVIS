"""
Adaptadores das fontes publicas do globo. Cada camada devolve itens no mesmo
formato: {"lat", "lon", "label", "value", "info": {...}} (satelites levam
as linhas TLE para o navegador calcular a posicao com satellite.js).

Privacidade (regra da v6): so dados publicos e agregados.
- Voos: sem o identificador do aviao (icao24) e sem historico; o codigo do
  voo so aparece quando e de companhia aerea (ex.: TAM3054). Nada de busca
  por aeronave.
- Incendios: agregados numa grade de 0,5 grau.
- Rua (Mapillary) e webcams: so perto de um ponto escolhido, com limite.
Chaves (FIRMS, Mapillary, Windy, OpenSky) ficam no .env e nunca vao ao navegador.
"""
from __future__ import annotations

import csv
import io
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from features import http
from features.http import SourceUnavailable

from .cache import throttle

MAX_ITEMS = 5000


class NeedsKey(SourceUnavailable):
    def __init__(self, env: str, where: str):
        super().__init__(f"defina {env} no .env ({where})")
        self.env = env


def _key(env: str, where: str) -> str:
    value = os.getenv(env, "").strip()
    if not value:
        raise NeedsKey(env, where)
    return value


def _f(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ── terremotos: USGS ─────────────────────────────────────────────────────────
async def earthquakes(timeout: float, min_mag: float = 0.0, period: str = "day") -> list[dict]:
    level = "4.5" if min_mag >= 4.5 else "2.5" if min_mag >= 2.5 else "all"
    period = period if period in ("hour", "day", "week") else "day"
    feed = f"https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{level}_{period}.geojson"
    data = await http.request("GET", feed,
                              timeout=timeout)
    out = []
    for f in data.get("features", []):
        p, g = f.get("properties") or {}, (f.get("geometry") or {}).get("coordinates") or []
        mag = _f(p.get("mag"))
        if mag is None or mag < min_mag or len(g) < 2:
            continue
        out.append({"lat": g[1], "lon": g[0], "label": f"M{mag:.1f} {p.get('place') or ''}".strip(), "value": mag,
                    "info": {"magnitude": mag, "profundidade_km": g[2] if len(g) > 2 else None,
                             "local": p.get("place"), "quando": (p.get("time") or 0) / 1000,
                             "tsunami": bool(p.get("tsunami")), "alerta": p.get("alert"), "url": p.get("url")}})
    out.sort(key=lambda x: float(x["value"] or 0), reverse=True)
    return out[:MAX_ITEMS]


# ── incendios: NASA FIRMS (agregado) ─────────────────────────────────────────
async def fires(timeout: float, days: int = 1) -> list[dict]:
    key = _key("FIRMS_MAP_KEY", "chave gratuita em firms.modaps.eosdis.nasa.gov/api/map_key")
    days = max(1, min(3, int(days)))
    text = await http.request(
        "GET", f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/VIIRS_SNPP_NRT/world/{days}",
        parse="text", timeout=timeout)
    if not text.lstrip().lower().startswith("latitude"):
        raise SourceUnavailable("FIRMS recusou a chave ou o limite de uso")
    grid: dict[tuple[float, float], dict] = {}
    for row in csv.DictReader(io.StringIO(text)):
        lat, lon, frp = _f(row.get("latitude")), _f(row.get("longitude")), _f(row.get("frp")) or 0.0
        if lat is None or lon is None:
            continue
        cell = (round(lat * 2) / 2, round(lon * 2) / 2)
        g = grid.setdefault(cell, {"focos": 0, "frp_max": 0.0, "frp_total": 0.0})
        g["focos"] += 1
        g["frp_max"] = max(g["frp_max"], frp)
        g["frp_total"] += frp
    out = [{"lat": c[0], "lon": c[1], "label": f"{g['focos']} focos", "value": g["focos"],
            "info": {"focos": g["focos"], "potencia_max_mw": round(g["frp_max"], 1),
                     "potencia_total_mw": round(g["frp_total"], 1), "grade": "0,5 grau"}}
           for c, g in grid.items()]
    out.sort(key=lambda x: float(x["value"] or 0), reverse=True)
    return out[:MAX_ITEMS]


# ── desastres: GDACS (RSS) ───────────────────────────────────────────────────
_GDACS_TIPOS = {"EQ": "Terremoto", "TC": "Ciclone", "FL": "Enchente", "VO": "Vulcão", "DR": "Seca",
                "WF": "Incêndio florestal",
                "TS": "Tsunami"}
_NIVEL = {"green": 1, "orange": 2, "red": 3}


def _safe_xml(text: str) -> ET.Element:
    head = text[:4096].upper()
    if "<!DOCTYPE" in head or "<!ENTITY" in head:
        raise SourceUnavailable("XML com DTD recusado")
    return ET.fromstring(text)


async def disasters(timeout: float) -> list[dict]:
    text = await http.request("GET", "https://www.gdacs.org/xml/rss.xml", parse="text", timeout=timeout)
    root = _safe_xml(text)
    out: list[dict[str, Any]] = []
    for item in root.iter("item"):
        fields: dict[str, Any] = {}
        for child in item:
            tag = child.tag.split("}")[-1]
            fields.setdefault(tag, (child.text or "").strip())
            if tag == "severity":
                fields["severity_value"] = child.attrib.get("value")
        pt = (fields.get("point") or "").split()
        if len(pt) != 2:
            continue
        lat, lon = _f(pt[0]), _f(pt[1])
        if lat is None or lon is None:
            continue
        nivel = (fields.get("alertlevel") or "").lower()
        tipo = _GDACS_TIPOS.get(fields.get("eventtype", ""), fields.get("eventtype"))
        try:
            quando = parsedate_to_datetime(fields.get("fromdate", "")).timestamp()
        except (TypeError, ValueError):
            quando = None
        out.append({"lat": lat, "lon": lon, "label": fields.get("title") or tipo, "value": _NIVEL.get(nivel, 1),
                    "info": {"tipo": tipo, "nivel": nivel or None, "pais": fields.get("country") or None,
                             "severidade": fields.get("severity") or None, "desde": quando,
                             "atual": fields.get("iscurrent") == "true", "url": fields.get("link")}})
    out.sort(key=lambda x: float(x["value"] or 0), reverse=True)
    return out[:MAX_ITEMS]


# ── voos: OpenSky ────────────────────────────────────────────────────────────
_AIRLINE = re.compile(r"^[A-Z]{3}\d{1,4}[A-Z]{0,2}$")


async def _opensky_token(timeout: float) -> str | None:
    cid, secret = os.getenv("OPENSKY_CLIENT_ID", "").strip(), os.getenv("OPENSKY_CLIENT_SECRET", "").strip()
    if not (cid and secret):
        return None
    data = await http.request(
        "POST", "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token",
        data={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret},
        ttl=25 * 60, timeout=timeout)
    return data.get("access_token")


async def flights(timeout: float) -> list[dict]:
    token = await _opensky_token(timeout)
    headers = {"Authorization": f"Bearer {token}"} if token else None
    data = await http.request("GET", "https://opensky-network.org/api/states/all", headers=headers, timeout=timeout)
    out = []
    for s in data.get("states") or []:
        # [icao24, callsign, pais, t_pos, t_contato, lon, lat, alt_baro, no_solo, velocidade, rumo, ...]
        if len(s) < 11 or s[5] is None or s[6] is None or s[8]:
            continue
        callsign = (s[1] or "").strip()
        voo = callsign if _AIRLINE.match(callsign) else None
        out.append({"lat": s[6], "lon": s[5], "label": voo or "voo", "value": s[7] or 0,
                    "info": {"voo": voo, "pais_de_registro": s[2], "altitude_m": s[7],
                             "velocidade_kmh": round(s[9] * 3.6) if s[9] is not None else None,
                             "rumo": s[10]}})
    # amostra uniforme: o globo nao precisa de 10 mil avioes
    step = max(1, len(out) // 3000)
    return out[::step][:3000]


# ── satelites: CelesTrak (TLE; posicao calculada no navegador) ───────────────
_GRUPOS = {"stations": "Estações espaciais", "visual": "Mais brilhantes", "gps-ops": "GPS",
           "weather": "Meteorológicos", "science": "Científicos"}


async def satellites(timeout: float, group: str = "visual") -> list[dict]:
    group = group if group in _GRUPOS else "visual"
    text = await http.request("GET", "https://celestrak.org/NORAD/elements/gp.php",
                              params={"GROUP": group, "FORMAT": "tle"}, parse="text", timeout=timeout)
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    out = []
    for i in range(0, len(lines) - 2, 3):
        name, l1, l2 = lines[i].strip(), lines[i + 1], lines[i + 2]
        if not (l1.startswith("1 ") and l2.startswith("2 ")):
            continue
        out.append({"lat": None, "lon": None, "label": name, "value": 1,
                    "info": {"nome": name, "norad": l1[2:7].strip(), "grupo": _GRUPOS[group]}, "tle": [l1, l2]})
    return out[:600]


# ── clima: Open-Meteo em capitais ────────────────────────────────────────────
CIDADES: list[tuple[str, float, float]] = [
    ("São Paulo", -23.55, -46.63), ("Rio de Janeiro", -22.91, -43.17), ("Brasília", -15.79, -47.88),
    ("Salvador", -12.97, -38.50), ("Recife", -8.05, -34.88), ("Manaus", -3.12, -60.02),
    ("Porto Alegre", -30.03, -51.23), ("Belo Horizonte", -19.92, -43.94), ("Fortaleza", -3.73, -38.52),
    ("Curitiba", -25.43, -49.27), ("Buenos Aires", -34.60, -58.38), ("Santiago", -33.45, -70.67),
    ("Lima", -12.05, -77.04), ("Bogotá", 4.71, -74.07), ("Cidade do México", 19.43, -99.13),
    ("Nova York", 40.71, -74.01), ("Los Angeles", 34.05, -118.24), ("Toronto", 43.65, -79.38),
    ("Londres", 51.51, -0.13), ("Paris", 48.86, 2.35), ("Madri", 40.42, -3.70), ("Lisboa", 38.72, -9.14),
    ("Roma", 41.90, 12.50), ("Berlim", 52.52, 13.40), ("Moscou", 55.76, 37.62), ("Istambul", 41.01, 28.98),
    ("Cairo", 30.04, 31.24), ("Lagos", 6.52, 3.38), ("Nairóbi", -1.29, 36.82), ("Joanesburgo", -26.20, 28.05),
    ("Luanda", -8.84, 13.23), ("Dubai", 25.20, 55.27), ("Mumbai", 19.08, 72.88), ("Délhi", 28.61, 77.21),
    ("Bangkok", 13.76, 100.50), ("Singapura", 1.35, 103.82), ("Pequim", 39.90, 116.41), ("Xangai", 31.23, 121.47),
    ("Tóquio", 35.68, 139.69), ("Seul", 37.57, 126.98), ("Sydney", -33.87, 151.21), ("Auckland", -36.85, 174.76),
]


def describe_code(code: Any) -> str:
    try:
        from services.info_tempo_real import _CODIGOS as WEATHER_CODES  # tabela que ja existe
    except Exception:
        WEATHER_CODES = {}
    return WEATHER_CODES.get(code, f"código {code}") if code is not None else "—"


async def weather(timeout: float) -> list[dict]:
    data = await http.request("GET", "https://api.open-meteo.com/v1/forecast", timeout=timeout, params={
        "latitude": ",".join(str(c[1]) for c in CIDADES), "longitude": ",".join(str(c[2]) for c in CIDADES),
        "current": "temperature_2m,weather_code,wind_speed_10m,relative_humidity_2m", "timezone": "auto"})
    rows = data if isinstance(data, list) else [data]
    out = []
    for (nome, lat, lon), r in zip(CIDADES, rows):
        cur = r.get("current") or {}
        t = cur.get("temperature_2m")
        if t is None:
            continue
        out.append({"lat": lat, "lon": lon, "label": f"{nome} {t:.0f}°C", "value": t,
                    "info": {"cidade": nome, "temperatura_c": t, "condicao": describe_code(cur.get("weather_code")),
                             "vento_kmh": cur.get("wind_speed_10m"), "umidade": cur.get("relative_humidity_2m")}})
    return out


async def weather_at(timeout: float, lat: float, lon: float, hourly: bool = False) -> dict:
    """Tempo atual + 3 dias num ponto; hourly=True inclui as proximas 24 h (widget de clima)."""
    params = {
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 3,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m,is_day",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"}
    if hourly:
        params["hourly"] = "temperature_2m,precipitation_probability"
    data = await http.request("GET", "https://api.open-meteo.com/v1/forecast", timeout=timeout, params=params)
    cur, daily = data.get("current") or {}, data.get("daily") or {}
    days = []
    for i, d in enumerate(daily.get("time") or []):
        days.append({"dia": d, "max": (daily.get("temperature_2m_max") or [None])[i],
                     "min": (daily.get("temperature_2m_min") or [None])[i],
                     "chuva_pct": (daily.get("precipitation_probability_max") or [None])[i],
                     "condicao": describe_code((daily.get("weather_code") or [None])[i]),
                     "codigo": (daily.get("weather_code") or [None])[i]})
    return {"temperatura_c": cur.get("temperature_2m"), "sensacao_c": cur.get("apparent_temperature"),
            "condicao": describe_code(cur.get("weather_code")), "codigo": cur.get("weather_code"),
            "dia": bool(cur.get("is_day", 1)), "vento_kmh": cur.get("wind_speed_10m"),
            "umidade": cur.get("relative_humidity_2m"), "dias": days, "fuso": data.get("timezone"),
            "horas": _next_hours(data.get("hourly") or {}, cur.get("time"))}


def _next_hours(h: dict, now: str | None, n: int = 24) -> list[dict]:
    times = h.get("time") or []
    if not times:
        return []
    start = next((i for i, t in enumerate(times) if now and t >= now[:13]), 0)
    temps, rain = h.get("temperature_2m") or [], h.get("precipitation_probability") or []
    return [{"hora": times[i][11:16], "temp": temps[i] if i < len(temps) else None,
             "chuva_pct": rain[i] if i < len(rain) else None} for i in range(start, min(start + n, len(times)))]


# ── radios: Radio Browser ────────────────────────────────────────────────────
async def radio(timeout: float) -> list[dict]:
    url = "https://de1.api.radio-browser.info/json/stations/search"
    data = await http.request("GET", url, timeout=timeout, params={
        "has_geo_info": "true", "limit": 800, "order": "clickcount", "reverse": "true", "hidebroken": "true"})
    out = []
    for s in data:
        lat, lon, url = _f(s.get("geo_lat")), _f(s.get("geo_long")), s.get("url_resolved") or ""
        if lat is None or lon is None or not url.startswith(("https://", "http://")):
            continue
        out.append({"lat": lat, "lon": lon, "label": (s.get("name") or "").strip()[:80],
                    "value": s.get("clickcount") or 0,
                    "info": {"nome": (s.get("name") or "").strip()[:80], "pais": s.get("country"),
                             "generos": (s.get("tags") or "")[:120], "codec": s.get("codec"),
                             "bitrate": s.get("bitrate"), "stream": url, "site": s.get("homepage")}})
    return out


# ── pontos de interesse: Overpass (OpenStreetMap) ────────────────────────────
POI_TIPOS = {"hospital": "Hospitais", "pharmacy": "Farmácias", "police": "Polícia", "fire_station": "Bombeiros",
             "fuel": "Postos", "school": "Escolas", "charging_station": "Recarga de carro elétrico"}


async def poi(timeout: float, lat: float, lon: float, type: str = "hospital",  # noqa: A002 - nome do parametro da API
              radius: int = 3000) -> list[dict]:
    kind = type
    if kind not in POI_TIPOS:
        raise SourceUnavailable("tipo de lugar invalido")
    radius = max(200, min(5000, int(radius)))
    query = (f'[out:json][timeout:10];nwr["amenity"="{kind}"](around:{radius},{lat:.5f},{lon:.5f});'
             f"out center 200;")
    await throttle("overpass-api.de", 2.0)
    data = await http.request("POST", "https://overpass-api.de/api/interpreter", data={"data": query},
                              timeout=timeout)
    out = []
    for el in data.get("elements", []):
        center = el.get("center") or {}
        plat, plon = el.get("lat") or center.get("lat"), el.get("lon") or center.get("lon")
        if plat is None or plon is None:
            continue
        tags = el.get("tags") or {}
        out.append({"lat": plat, "lon": plon, "label": tags.get("name") or POI_TIPOS[kind], "value": 1,
                    "info": {"nome": tags.get("name"), "tipo": POI_TIPOS[kind], "telefone": tags.get("phone"),
                             "endereco": " ".join(x for x in (tags.get("addr:street"),
                                                              tags.get("addr:housenumber")) if x) or None,
                             "horario": tags.get("opening_hours")}})
    return out


# ── fotos de rua: Mapillary ──────────────────────────────────────────────────
async def streetview(timeout: float, lat: float, lon: float) -> list[dict]:
    token = _key("MAPILLARY_TOKEN", "token de cliente em mapillary.com/dashboard/developers")
    d = 0.005
    data = await http.request("GET", "https://graph.mapillary.com/images", timeout=timeout, params={
        "access_token": token, "fields": "id,thumb_256_url,captured_at,geometry",
        "bbox": f"{lon - d},{lat - d},{lon + d},{lat + d}", "limit": 30})
    out = []
    for im in data.get("data", []):
        c = (im.get("geometry") or {}).get("coordinates") or []
        if len(c) < 2 or not str(im.get("thumb_256_url", "")).startswith("https://"):
            continue
        out.append({"lat": c[1], "lon": c[0], "label": "foto de rua", "value": 1,
                    "info": {"imagem": im["thumb_256_url"], "data": (im.get("captured_at") or 0) / 1000,
                             "url": f"https://www.mapillary.com/app/?pKey={im.get('id')}"}})
    return out


# ── webcams: Windy ───────────────────────────────────────────────────────────
async def webcams(timeout: float, lat: float, lon: float) -> list[dict]:
    key = _key("WINDY_WEBCAMS_KEY", "chave em api.windy.com/keys")
    data = await http.request("GET", "https://api.windy.com/webcams/api/v3/webcams", timeout=timeout,
                              headers={"x-windy-api-key": key},
                              params={"nearby": f"{lat:.4f},{lon:.4f},50", "include": "images,location,urls",
                                      "limit": 30})
    out = []
    for w in data.get("webcams", []):
        loc = w.get("location") or {}
        img = ((w.get("images") or {}).get("current") or {}).get("preview")
        if loc.get("latitude") is None or not str(img or "").startswith("https://"):
            continue
        out.append({"lat": loc["latitude"], "lon": loc["longitude"], "label": w.get("title") or "webcam", "value": 1,
                    "info": {"titulo": w.get("title"), "cidade": loc.get("city"), "imagem": img,
                             "url": ((w.get("urls") or {}).get("detail"))}})
    return out


# ── busca de lugar: Nominatim e ViaCEP ───────────────────────────────────────
async def geocode(timeout: float, q: str) -> list[dict]:
    await throttle("nominatim.openstreetmap.org", 1.1)  # politica de uso: 1 req/s
    data = await http.request("GET", "https://nominatim.openstreetmap.org/search", timeout=timeout,
                              params={"q": q, "format": "jsonv2", "limit": 5, "accept-language": "pt-BR"})
    return [{"lat": float(r["lat"]), "lon": float(r["lon"]), "label": r.get("display_name", "")[:160],
             "value": r.get("importance") or 0, "info": {"tipo": r.get("type"), "categoria": r.get("category")}}
            for r in data if r.get("lat") and r.get("lon")]


async def cep(timeout: float, numero: str) -> dict:
    digits = re.sub(r"\D", "", numero)
    if len(digits) != 8:
        raise SourceUnavailable("CEP deve ter 8 digitos")
    data = await http.request("GET", f"https://viacep.com.br/ws/{digits}/json/", timeout=timeout)
    if data.get("erro"):
        raise SourceUnavailable("CEP nao encontrado")
    endereco = ", ".join(x for x in (data.get("logradouro"), data.get("bairro"), data.get("localidade"),
                                     data.get("uf")) if x)
    cidade = f"{data.get('localidade')}, {data.get('uf')}, Brasil"
    found = await geocode(timeout, f"{data.get('logradouro') or ''}, {cidade}")
    if not found:
        found = await geocode(timeout, cidade)
    return {"cep": data.get("cep"), "endereco": endereco, "local": found[0] if found else None}


def utcnow() -> float:
    return datetime.now(timezone.utc).timestamp()
