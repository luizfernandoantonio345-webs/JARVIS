"""Registro das camadas: nome, fonte, TTL, atribuicao exigida e parametros aceitos."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from features.http import SourceUnavailable

from . import cache, sources


@dataclass(frozen=True)
class Layer:
    id: str
    nome: str
    fonte: str
    atribuicao: str
    ttl: float
    fetch: Callable[..., Awaitable[list[dict]]]
    params: dict[str, Callable[[str], Any]] = field(default_factory=dict)
    ponto: bool = False                 # exige lat/lon (consulta local)
    chave: str | None = None            # variavel do .env necessaria
    cor: str = "#00e5ff"


def _period(v: str) -> str:
    if v not in ("hour", "day", "week"):
        raise ValueError("period: hour, day ou week")
    return v


def _lat(v: str) -> float:
    x = float(v)
    if not -90 <= x <= 90:
        raise ValueError("lat fora do intervalo")
    return round(x, 4)


def _lon(v: str) -> float:
    x = float(v)
    if not -180 <= x <= 180:
        raise ValueError("lon fora do intervalo")
    return round(x, 4)


def _mag(v: str) -> float:
    x = float(v)
    if not 0 <= x <= 10:
        raise ValueError("min_mag entre 0 e 10")
    return x


def _kind(v: str) -> str:
    if v not in sources.POI_TIPOS:
        raise ValueError(f"type: {', '.join(sources.POI_TIPOS)}")
    return v


def _group(v: str) -> str:
    if v not in sources._GRUPOS:
        raise ValueError(f"group: {', '.join(sources._GRUPOS)}")
    return v


PONTO = {"lat": _lat, "lon": _lon}

LAYERS: dict[str, Layer] = {lay.id: lay for lay in [
    Layer("earthquakes", "Terremotos", "USGS", "Dados: U.S. Geological Survey", 120, sources.earthquakes,
          {"min_mag": _mag, "period": _period}, cor="#ff6b35"),
    Layer("fires", "Incêndios", "NASA FIRMS", "Dados: NASA FIRMS (VIIRS), agregados em 0,5°", 1800, sources.fires,
          {"days": lambda v: max(1, min(3, int(v)))}, chave="FIRMS_MAP_KEY", cor="#ff2a4a"),
    Layer("disasters", "Desastres", "GDACS", "Dados: GDACS (ONU / Comissão Europeia)", 900, sources.disasters,
          cor="#ffb020"),
    Layer("flights", "Voos", "OpenSky", "Dados: The OpenSky Network (opensky-network.org)", 120, sources.flights,
          cor="#9ad0ff"),
    Layer("satellites", "Satélites", "CelesTrak", "Órbitas: CelesTrak; posição calculada com satellite.js",
          6 * 3600, sources.satellites, {"group": _group}, cor="#c08bff"),
    Layer("weather", "Clima", "Open-Meteo", "Tempo: Open-Meteo.com (CC BY 4.0)", 1800, sources.weather,
          cor="#38d39f"),
    Layer("radio", "Rádios", "Radio Browser", "Rádios: radio-browser.info", 6 * 3600, sources.radio, cor="#ffd166"),
    Layer("poi", "Lugares próximos", "OpenStreetMap", "© OpenStreetMap contributors (Overpass API)", 3600,
          sources.poi, {**PONTO, "type": _kind, "radius": lambda v: max(200, min(5000, int(v)))}, ponto=True,
          cor="#7ee787"),
    Layer("streetview", "Fotos de rua", "Mapillary", "Imagens: Mapillary (CC BY-SA)", 3600, sources.streetview,
          dict(PONTO), ponto=True, chave="MAPILLARY_TOKEN", cor="#05cb63"),
    Layer("webcams", "Webcams", "Windy", "Webcams: Windy.com", 1800, sources.webcams, dict(PONTO), ponto=True,
          chave="WINDY_WEBCAMS_KEY", cor="#4fc3f7"),
]}


def catalog() -> list[dict]:
    return [{"id": lay.id, "nome": lay.nome, "fonte": lay.fonte, "atribuicao": lay.atribuicao, "cor": lay.cor,
             "ponto": lay.ponto, "params": list(lay.params), "chave": lay.chave,
             "disponivel": not lay.chave or bool(os.getenv(lay.chave, "").strip())} for lay in LAYERS.values()]


def parse_params(layer: Layer, raw: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, conv in layer.params.items():
        if name in raw and raw[name] != "":
            try:
                out[name] = conv(raw[name])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{name}: {exc}") from exc
    if layer.ponto and not {"lat", "lon"} <= out.keys():
        raise ValueError("esta camada precisa de lat e lon (escolha um ponto no globo)")
    return out


async def load(layer_id: str, raw: dict[str, str] | None = None) -> dict:
    """Resposta uniforme; nunca levanta por falha da fonte (falha silenciosa)."""
    layer = LAYERS[layer_id]
    params = parse_params(layer, raw or {})
    key = layer_id + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
    base = {"layer": layer_id, "nome": layer.nome, "fonte": layer.fonte, "atribuicao": layer.atribuicao,
            "cor": layer.cor, "params": params}
    try:
        items, ts, stale = await cache.swr(key, layer.ttl, lambda timeout: layer.fetch(timeout, **params))
    except sources.NeedsKey as exc:
        return {**base, "status": "needs_key", "message": str(exc), "items": [], "count": 0}
    except cache.Loading as exc:
        return {**base, "status": "loading", "message": str(exc), "items": [], "count": 0}
    except SourceUnavailable:
        return {**base, "status": "unavailable", "message": f"{layer.fonte} indisponível no momento",
                "items": [], "count": 0}
    return {**base, "status": "stale" if stale else "ok", "updated": ts, "items": items, "count": len(items)}
