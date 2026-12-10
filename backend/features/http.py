"""
Cliente HTTP para APIs externas da v6.

Toda chamada a servico de terceiros (USGS, NASA, Open-Meteo, GitHub...) passa
por aqui, nunca pelo navegador. O contrato:

    timeout de 5 s, uma nova tentativa curta, cache em memoria com TTL,
    e falha silenciosa: quem chama recebe SourceUnavailable e mostra
    "indisponivel" so naquele widget/camada; o resto do app segue.

O projeto nao usa Redis, entao o cache e um dicionario com TTL e teto de
entradas (o mais antigo sai primeiro).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict
from typing import Any

import httpx

log = logging.getLogger("jarvis.features.http")

TIMEOUT_S = 5.0
RETRIES = 1            # uma nova tentativa apos a primeira falha
RETRY_DELAY_S = 0.4
CACHE_MAX_ENTRIES = 512
USER_AGENT = "JARVIS-assistant/6 (uso pessoal; httpx)"


class SourceUnavailable(Exception):
    """A fonte externa nao respondeu a tempo ou respondeu com erro."""


class _TTLCache:
    def __init__(self, max_entries: int = CACHE_MAX_ENTRIES) -> None:
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._max = max_entries

    def get(self, key: str) -> Any | None:
        item = self._data.get(key)
        if item is None:
            return None
        expires, value = item
        if expires < time.monotonic():
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return value

    def set(self, key: str, value: Any, ttl: float) -> None:
        self._data[key] = (time.monotonic() + ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)


cache = _TTLCache()


def _cache_key(method: str, url: str, params: dict | None, body: Any) -> str:
    return json.dumps([method, url, params or {}, body], sort_keys=True, default=str)


async def request(
    method: str,
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    json_body: Any = None,
    data: Any = None,
    ttl: float = 0,
    parse: str = "json",
    timeout: float = TIMEOUT_S,
) -> Any:
    """
    Faz a chamada com timeout, retry e cache.

    ttl > 0 guarda a resposta (so para GET/POST idempotentes, como consultas).
    parse: "json" | "text" | "bytes".
    Levanta SourceUnavailable em timeout, erro de rede ou status >= 400.
    """
    key = _cache_key(method, url, params, json_body if json_body is not None else data)
    if ttl > 0:
        hit = cache.get(key)
        if hit is not None:
            return hit

    hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
    last_exc: Exception | None = None
    for attempt in range(RETRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
                resp = await client.request(method, url, params=params, headers=hdrs,
                                            json=json_body, data=data)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise SourceUnavailable(f"HTTP {resp.status_code}")
            if resp.status_code >= 400:
                # erro do lado de quem pediu: repetir nao ajuda
                raise SourceUnavailable(f"HTTP {resp.status_code}: {resp.text[:200]}")
            if parse == "json":
                value: Any = resp.json()
            elif parse == "text":
                value = resp.text
            else:
                value = resp.content
            if ttl > 0:
                cache.set(key, value, ttl)
            return value
        except SourceUnavailable as exc:
            last_exc = exc
            if "HTTP 4" in str(exc) and "HTTP 429" not in str(exc):
                break
        except (httpx.HTTPError, ValueError) as exc:
            last_exc = exc
        if attempt < RETRIES:
            await asyncio.sleep(RETRY_DELAY_S)

    host = httpx.URL(url).host
    log.info("[V6-HTTP] %s %s indisponivel: %s", method, host, last_exc)
    raise SourceUnavailable(f"{host}: {last_exc}")


async def get_json(url: str, *, params: dict | None = None, headers: dict | None = None,
                   ttl: float = 0) -> Any:
    return await request("GET", url, params=params, headers=headers, ttl=ttl)


async def get_text(url: str, *, params: dict | None = None, headers: dict | None = None,
                   ttl: float = 0) -> str:
    return await request("GET", url, params=params, headers=headers, ttl=ttl, parse="text")
