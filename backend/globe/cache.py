"""
Cache das camadas do globo: stale-while-revalidate com prazo curto para quem pede.

- Dado dentro do TTL: devolve na hora.
- Dado vencido: devolve o antigo (stale=True) e renova em segundo plano.
- Sem dado: espera a busca por ate FAST_TIMEOUT_S (5 s, o contrato da v6).
  Fonte lenta (GDACS e FIRMS passam de 5 s) segue buscando em segundo plano
  com SLOW_TIMEOUT_S e a camada aparece como "carregando" ate chegar.

throttle(host, intervalo) respeita o limite de uso de cada servico
(Nominatim: 1 requisicao por segundo).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable

from features.http import SourceUnavailable

log = logging.getLogger("jarvis.globe.cache")

FAST_TIMEOUT_S = 5.0
SLOW_TIMEOUT_S = 25.0
MAX_KEYS = 300

Fetch = Callable[[float], Awaitable[Any]]

_store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
_inflight: dict[str, asyncio.Task] = {}
_errors: dict[str, str] = {}


class Loading(SourceUnavailable):
    """A fonte esta respondendo devagar; o dado chega em segundo plano."""


async def _refresh(key: str, fetch: Fetch) -> Any:
    try:
        value = await fetch(SLOW_TIMEOUT_S)
        _store[key] = (time.time(), value)
        _store.move_to_end(key)
        while len(_store) > MAX_KEYS:
            _store.popitem(last=False)
        _errors.pop(key, None)
        return value
    except Exception as exc:
        _errors[key] = str(exc)[:200]
        if not isinstance(exc, SourceUnavailable):  # bug, nao falha da fonte: precisa aparecer
            log.warning("[GLOBO] %s falhou com %s: %s", key.split("?")[0], type(exc).__name__, exc)
        raise
    finally:
        _inflight.pop(key, None)


def _consume(task: asyncio.Task) -> None:
    if not task.cancelled():
        task.exception()  # evita "Task exception was never retrieved"


async def swr(key: str, ttl: float, fetch: Fetch) -> tuple[Any, float, bool]:
    """(valor, quando foi obtido, stale). Levanta SourceUnavailable/Loading."""
    hit = _store.get(key)
    now = time.time()
    if hit and now - hit[0] < ttl:
        return hit[1], hit[0], False
    task = _inflight.get(key)
    if task is None:
        task = asyncio.get_running_loop().create_task(_refresh(key, fetch))
        task.add_done_callback(_consume)
        _inflight[key] = task
    if hit:
        return hit[1], hit[0], True
    try:
        value = await asyncio.wait_for(asyncio.shield(task), FAST_TIMEOUT_S)
    except asyncio.TimeoutError as exc:
        raise Loading("a fonte esta lenta; carregando em segundo plano") from exc
    except SourceUnavailable:
        raise
    except Exception as exc:
        raise SourceUnavailable(str(exc)[:200]) from exc
    return value, time.time(), False


_last_call: dict[str, float] = {}
_locks: dict[str, asyncio.Lock] = {}


async def throttle(host: str, interval: float) -> None:
    lock = _locks.setdefault(host, asyncio.Lock())
    async with lock:
        wait = _last_call.get(host, 0) + interval - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
        _last_call[host] = time.time()


def clear() -> None:
    _store.clear()
    _errors.clear()
