"""
Widget de clima do Inicio (Open-Meteo, sem chave).

Cidade configuravel, salva em data/v6.db. Previsao em cache de 10 min; se a
fonte cair, devolve o ultimo valor marcado como "desatualizado" (stale).
Reaproveita globe.sources.weather_at (o mesmo usado pelo globo).
"""
from __future__ import annotations

import os
import time
from typing import Any

from features import storage as db
from features.http import SourceUnavailable, request
from globe.sources import weather_at

db.schema("""
CREATE TABLE IF NOT EXISTS qa_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
""")

TTL_S = 600
_cache: dict[tuple[float, float], tuple[float, dict]] = {}


def get_setting(key: str) -> str | None:
    r = db.one("SELECT value FROM qa_settings WHERE key = ?", (key,))
    return r["value"] if r else None


def set_setting(key: str, value: str) -> None:
    db.execute("INSERT INTO qa_settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               (key, value))


async def find_city(name: str) -> list[dict]:
    data = await request("GET", "https://geocoding-api.open-meteo.com/v1/search", ttl=86400,
                         params={"name": name.strip()[:80], "count": 5, "language": "pt", "format": "json"})
    return [{"nome": r["name"], "regiao": ", ".join(x for x in (r.get("admin1"), r.get("country")) if x),
             "lat": round(float(r["latitude"]), 4), "lon": round(float(r["longitude"]), 4)}
            for r in (data.get("results") or [])]


def city() -> dict | None:
    import json
    raw = get_setting("weather_city")
    return json.loads(raw) if raw else None


async def set_city(name: str) -> dict:
    import json
    found = await find_city(name)
    if not found:
        raise LookupError(f"cidade não encontrada: {name}")
    c = found[0]
    set_setting("weather_city", json.dumps(c, ensure_ascii=False))
    return c


async def forecast() -> dict[str, Any]:
    c = city()
    if c is None and os.getenv("JARVIS_CIDADE", "").strip():
        # a mesma cidade do comando de voz "como esta o clima"
        try:
            c = await set_city(os.getenv("JARVIS_CIDADE", ""))
        except (LookupError, SourceUnavailable):
            c = None
    if c is None:
        return {"status": "sem_cidade"}
    key = (c["lat"], c["lon"])
    hit = _cache.get(key)
    now = time.time()
    if hit and now - hit[0] < TTL_S:
        return {"status": "ok", "cidade": c, "ts": hit[0], **hit[1]}
    try:
        data = await weather_at(5.0, c["lat"], c["lon"], hourly=True)
    except SourceUnavailable:
        if hit:
            return {"status": "stale", "cidade": c, "ts": hit[0], **hit[1]}
        return {"status": "indisponivel", "cidade": c}
    _cache[key] = (now, data)
    return {"status": "ok", "cidade": c, "ts": now, **data}


def clear_cache() -> None:
    _cache.clear()
