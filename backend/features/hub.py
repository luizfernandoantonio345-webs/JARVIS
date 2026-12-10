"""
Canal de eventos em tempo real da v6: WebSocket /ws/v6.

Separado do /ws/jarvis de proposito: aquele socket carrega a conversa e o
estado do orb da v5, e nada da v6 deve mudar o que ele envia.

Protocolo (JSON):
    cliente -> {"op": "sub",   "topics": ["ui", "pc"]}
    cliente -> {"op": "unsub", "topics": ["pc"]}
    servidor -> {"topic": "ui", "type": "globe.layer", "data": {...}, "ts": 1.0}

Topicos:
    ui      comandos para a interface (abrir pagina, ligar camada do globo,
            timer acabou, lembrete disparou, ...)
    pc      saude do PC a cada 2 s (so enquanto alguem assina)
    office  atividade dos agentes, vinda do core.event_bus

Um modulo pode reagir a "primeiro assinante entrou / ultimo saiu" com
on_topic_change(), e assim so trabalha enquanto a pagina estiver aberta.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Awaitable, Callable

from fastapi import WebSocket, WebSocketDisconnect

log = logging.getLogger("jarvis.features.hub")

TopicListener = Callable[[str, int], Awaitable[None] | None]


class Hub:
    def __init__(self) -> None:
        self._clients: dict[WebSocket, set[str]] = {}
        self._listeners: list[TopicListener] = []
        self._loop: asyncio.AbstractEventLoop | None = None

    # ── assinaturas ──────────────────────────────────────────────────────────
    def subscribers(self, topic: str) -> int:
        return sum(1 for topics in self._clients.values() if topic in topics)

    def on_topic_change(self, listener: TopicListener) -> None:
        """listener(topico, n_assinantes) quando a contagem muda."""
        self._listeners.append(listener)

    async def _notify(self, topic: str) -> None:
        n = self.subscribers(topic)
        for fn in self._listeners:
            try:
                res = fn(topic, n)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:
                log.warning("[HUB] listener falhou em %s: %s", topic, exc)

    # ── envio ────────────────────────────────────────────────────────────────
    async def publish(self, topic: str, type_: str, data: Any = None) -> int:
        msg = {"topic": topic, "type": type_, "data": data, "ts": time.time()}
        dead, sent = [], 0
        for ws, topics in list(self._clients.items()):
            if topic not in topics:
                continue
            try:
                await ws.send_json(msg)
                sent += 1
            except Exception:
                dead.append(ws)
        for ws in dead:
            await self._drop(ws)
        return sent

    def publish_threadsafe(self, topic: str, type_: str, data: Any = None) -> None:
        """Publica de uma thread qualquer (handlers sincronos, scheduler)."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            loop.create_task(self.publish(topic, type_, data))
        else:
            asyncio.run_coroutine_threadsafe(self.publish(topic, type_, data), loop)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def run_sync(self, coro: Awaitable[Any], timeout: float = 7.0) -> Any:
        """
        Roda uma corrotina a partir de codigo sincrono (comando de voz,
        ferramenta do agente): no loop do servidor, onde vivem os caches;
        sem servidor (testes), num loop proprio.
        """
        loop = self._loop
        if loop is not None and loop.is_running():
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)  # type: ignore[arg-type]
        return asyncio.run(coro)  # type: ignore[arg-type]

    # ── conexao ──────────────────────────────────────────────────────────────
    async def _drop(self, ws: WebSocket) -> None:
        topics = self._clients.pop(ws, set())
        for t in topics:
            await self._notify(t)

    async def serve(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients[ws] = {"ui"}
        await self._notify("ui")
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                op = msg.get("op")
                topics = {str(t) for t in msg.get("topics", []) if isinstance(t, str)}
                if op == "sub":
                    new = topics - self._clients[ws]
                    self._clients[ws] |= topics
                    for t in new:
                        await self._notify(t)
                elif op == "unsub":
                    gone = topics & self._clients[ws]
                    self._clients[ws] -= topics
                    for t in gone:
                        await self._notify(t)
                elif op == "ping":
                    await ws.send_json({"topic": "ui", "type": "pong", "data": None, "ts": time.time()})
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            log.debug("[HUB] conexao encerrada: %s", exc)
        finally:
            await self._drop(ws)


hub = Hub()
