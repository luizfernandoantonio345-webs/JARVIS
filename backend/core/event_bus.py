import asyncio, logging, time
from typing import Callable, Any
log = logging.getLogger("jarvis.eventbus")

class EventBus:
    def __init__(self):
        self._handlers: dict[str, list[Callable]] = {}
        self._history: list[dict] = []
        self._max_history = 1000

    def on(self, event: str, handler: Callable):
        self._handlers.setdefault(event, []).append(handler)
        return self

    async def emit(self, event: str, data: Any = None):
        entry = {"event": event, "data": data, "ts": time.time()}
        self._history.append(entry)
        if len(self._history) > self._max_history:
            self._history.pop(0)
        for h in self._handlers.get(event, []) + self._handlers.get("*", []):
            try:
                if asyncio.iscoroutinefunction(h):
                    asyncio.create_task(h(data))
                else:
                    h(data)
            except Exception as e:
                log.error("[EVENT_BUS] Erro em %s: %s", event, e)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Event loop onde os handlers assincronos rodam (definido no startup)."""
        self._loop = loop

    def emit_threadsafe(self, event: str, data: Any = None) -> None:
        """
        Emite de qualquer thread, sem bloquear quem chama.

        O laco de agente e os agentes de papel rodam em threads, fora do event
        loop, e nao podem chamar `await emit()`. Sem loop vinculado o evento
        so entra no historico.
        """
        loop = getattr(self, "_loop", None)
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.emit(event, data)))
                return
            except RuntimeError:
                pass
        self._history.append({"event": event, "data": data, "ts": time.time()})
        if len(self._history) > self._max_history:
            self._history.pop(0)

    def get_history(self, event: str = None, limit: int = 50) -> list:
        h = [e for e in self._history if not event or e["event"] == event]
        return h[-limit:]

    def get_stats(self) -> dict:
        from collections import Counter
        counts = Counter(e["event"] for e in self._history)
        return {"total_events": len(self._history), "by_type": dict(counts)}

_bus = None
def get_event_bus() -> EventBus:
    # Este arquivo e importado ora como `core.event_bus`, ora como
    # `backend.core.event_bus` (os dois estilos convivem no projeto), e cada
    # nome vira um modulo separado. O barramento e um so: o de `core`.
    if __name__ != "core.event_bus":
        try:
            import importlib
            return importlib.import_module("core.event_bus").get_event_bus()
        except ImportError:
            pass
    global _bus
    if _bus is None:
        _bus = EventBus()
    return _bus
