"""Globo como ferramentas dos agentes (so leitura de dados publicos)."""
from __future__ import annotations

import asyncio
import json

from core.tool_registry import tool

from . import cache, layers, sources


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _run(coro):
    from .voice import _run as run
    return run(coro, timeout=8.0)


@tool(name="globe_layer", read_only=True,
      description=("Dados publicos do mundo agora: earthquakes (min_mag, period=day|week), fires, disasters, "
                   "flights, satellites, weather, radio, poi (lat, lon, type), streetview/webcams (lat, lon). "
                   "Devolve os itens mais relevantes."),
      parameters={"type": "object", "properties": {
          "layer": {"type": "string", "enum": list(layers.LAYERS)},
          "min_mag": {"type": "number"}, "period": {"type": "string"},
          "lat": {"type": "number"}, "lon": {"type": "number"},
          "type": {"type": "string", "enum": list(sources.POI_TIPOS)}}, "required": ["layer"]})
def globe_layer(layer: str, **params) -> str:
    if layer not in layers.LAYERS:
        return f"ERRO: camada desconhecida; use {', '.join(layers.LAYERS)}"
    try:
        res = _run(layers.load(layer, {k: str(v) for k, v in params.items() if v is not None}))
    except ValueError as exc:
        return f"ERRO: {exc}"
    except asyncio.TimeoutError:
        return "ERRO: a fonte demorou demais"
    top = [{"label": i["label"], "lat": i["lat"], "lon": i["lon"], **i["info"]} for i in res["items"][:15]]
    return _j({"status": res["status"], "count": res["count"], "fonte": res["atribuicao"], "top": top,
               "message": res.get("message")})


@tool(name="geocode_place", read_only=True,
      description="Acha as coordenadas de um lugar pelo nome (OpenStreetMap).",
      parameters={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
def geocode_place(query: str) -> str:
    try:
        items, _ts, _st = _run(cache.swr(f"geo?{query.strip().lower()}", 86400,
                                         lambda t: sources.geocode(t, query.strip())))
    except Exception as exc:
        return f"ERRO: busca indisponivel ({type(exc).__name__})"
    return _j(items[:5])
