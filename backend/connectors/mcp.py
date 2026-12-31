"""
Cliente MCP minimo por HTTP (transporte "streamable HTTP", JSON-RPC 2.0).

So o necessario para o conector personalizado: initialize, tools/list e
tools/call. A resposta pode vir como JSON ou como SSE (text/event-stream).
Sem stdio de proposito: a Sexta-Feira nao executa comando arbitrario para isso.
"""
from __future__ import annotations

import itertools
import json
from typing import Any

import httpx

from features.http import USER_AGENT

PROTOCOL = "2025-06-18"
TIMEOUT_S = 5.0
CALL_TIMEOUT_S = 20.0
_ids = itertools.count(1)


class MCPError(Exception):
    pass


def _parse(resp: httpx.Response, rid: int) -> Any:
    ctype = resp.headers.get("content-type", "")
    msgs: list[Any] = []
    if "text/event-stream" in ctype:
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                try:
                    msgs.append(json.loads(line[5:].strip()))
                except ValueError:
                    continue
    else:
        try:
            body = resp.json()
        except ValueError as exc:
            raise MCPError("resposta do servidor MCP não é JSON") from exc
        msgs = body if isinstance(body, list) else [body]
    for m in msgs:
        if isinstance(m, dict) and m.get("id") == rid:
            if m.get("error"):
                raise MCPError(f"erro do servidor MCP: {str(m['error'].get('message', m['error']))[:200]}")
            return m.get("result")
    raise MCPError("o servidor MCP não respondeu à chamada")


class _Session:
    def __init__(self, url: str, token: str | None, timeout: float) -> None:
        self.url = url
        self.headers = {"User-Agent": USER_AGENT, "Accept": "application/json, text/event-stream",
                        "Content-Type": "application/json", "MCP-Protocol-Version": PROTOCOL}
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        self.client = httpx.AsyncClient(timeout=timeout, follow_redirects=False)

    async def rpc(self, method: str, params: dict | None = None, notify: bool = False) -> Any:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        rid = next(_ids)
        if not notify:
            payload["id"] = rid
        try:
            resp = await self.client.post(self.url, headers=self.headers, json=payload)
        except httpx.HTTPError as exc:
            raise MCPError(f"servidor MCP inacessível ({httpx.URL(self.url).host})") from exc
        if resp.status_code in (401, 403):
            raise MCPError("credencial recusada pelo servidor MCP")
        if resp.status_code >= 400:
            raise MCPError(f"servidor MCP respondeu HTTP {resp.status_code}")
        if sid := resp.headers.get("mcp-session-id"):
            self.headers["Mcp-Session-Id"] = sid
        return None if notify else _parse(resp, rid)

    async def __aenter__(self) -> "_Session":
        try:
            await self.rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                          "clientInfo": {"name": "jarvis", "version": "6"}})
            await self.rpc("notifications/initialized", notify=True)
        except BaseException:
            await self.client.aclose()
            raise
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if "Mcp-Session-Id" in self.headers:
            try:
                await self.client.delete(self.url, headers=self.headers)
            except httpx.HTTPError:
                pass
        await self.client.aclose()


async def list_tools(url: str, token: str | None) -> list[dict]:
    async with _Session(url, token, TIMEOUT_S) as s:
        res = await s.rpc("tools/list", {}) or {}
    return [{"nome": t.get("name"), "descricao": (t.get("description") or "")[:300],
             "parametros": list(((t.get("inputSchema") or {}).get("properties") or {}).keys())}
            for t in res.get("tools", [])]


async def call_tool(url: str, token: str | None, name: str, args: dict) -> dict:
    async with _Session(url, token, CALL_TIMEOUT_S) as s:
        res = await s.rpc("tools/call", {"name": name, "arguments": args}) or {}
    texto = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    return {"erro": bool(res.get("isError")), "texto": texto[:12000]}
