"""
API do globo: /api/globe/*  (FEATURE_GLOBE)

Todo dado externo passa por aqui (proxy): timeout de 5 s para quem pede,
retry curto, cache com TTL por camada e falha silenciosa ("indisponivel"
so naquela camada). Chaves ficam no .env e nunca vao para o navegador.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Query, Request

from features.http import SourceUnavailable

from . import cache, layers, sources
from . import tools as _tools  # noqa: F401  registra as ferramentas
from . import voice as _voice  # noqa: F401  registra os comandos de voz

router = APIRouter(prefix="/api/globe", tags=["v6 globo"])


@router.get("/layers")
def layer_list() -> dict:
    return {"layers": layers.catalog(), "poi_tipos": sources.POI_TIPOS}


@router.get("/geocode")
async def geocode(q: str = Query(..., min_length=2, max_length=160)) -> dict:
    try:
        items, _ts, _st = await cache.swr(f"geo?{q.strip().lower()}", 86400,
                                          lambda t: sources.geocode(t, q.strip()))
    except SourceUnavailable as exc:
        raise HTTPException(503, f"Busca de lugares indisponível: {exc}") from exc
    return {"items": items, "atribuicao": "© OpenStreetMap contributors (Nominatim)"}


@router.get("/cep/{numero}")
async def cep(numero: str) -> dict:
    if not re.fullmatch(r"\d{5}-?\d{3}", numero):
        raise HTTPException(422, "CEP deve ter 8 dígitos")
    try:
        data, _ts, _st = await cache.swr(f"cep?{numero}", 86400, lambda t: sources.cep(t, numero))
    except SourceUnavailable as exc:
        raise HTTPException(404, str(exc)) from exc
    return {**data, "atribuicao": "ViaCEP; © OpenStreetMap contributors"}


@router.get("/forecast")
async def weather_at(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)) -> dict:
    lat, lon = round(lat, 2), round(lon, 2)
    try:
        data, ts, stale = await cache.swr(f"wx?{lat},{lon}", 900, lambda t: sources.weather_at(t, lat, lon))
    except SourceUnavailable as exc:
        raise HTTPException(503, "Clima indisponível no momento") from exc
    return {**data, "updated": ts, "stale": stale, "atribuicao": "Open-Meteo.com (CC BY 4.0)"}


@router.get("/{layer_id}")
async def layer(layer_id: str, request: Request) -> dict:
    if layer_id not in layers.LAYERS:
        raise HTTPException(404, f"Camada desconhecida. Use: {', '.join(layers.LAYERS)}")
    try:
        return await layers.load(layer_id, dict(request.query_params))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
