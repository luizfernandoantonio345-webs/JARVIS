"""Inscricao de aparelhos para notificacoes (Web Push) e aviso de teste."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request

from services import notificacoes

router = APIRouter(tags=["push"])


@router.get("/chave")
async def chave():
    """Chave publica VAPID: o navegador assina a inscricao com ela."""
    return {"chave": await asyncio.to_thread(notificacoes.chave_publica)}


@router.post("/inscrever")
async def inscrever(request: Request):
    corpo = await request.json()
    ua = request.headers.get("user-agent", "")
    nome = "iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else "Android" if "Android" in ua else "navegador"
    if not await asyncio.to_thread(notificacoes.inscrever, corpo.get("subscription") or {}, nome):
        raise HTTPException(400, "Inscrição inválida")
    # confirma na hora: o dono ve que funcionou
    await asyncio.to_thread(notificacoes.enviar, "Sexta-Feira", "Avisos ativados neste aparelho, senhor.", "/", "jarvis-ok")
    return {"ok": True, "aparelhos": len(notificacoes.aparelhos())}


@router.post("/remover")
async def remover(request: Request):
    corpo = await request.json()
    await asyncio.to_thread(notificacoes.remover, str(corpo.get("endpoint") or ""))
    return {"ok": True}


@router.post("/teste")
async def teste():
    n = await asyncio.to_thread(notificacoes.enviar, "Sexta-Feira", "Teste de aviso: está funcionando, senhor.", "/", "jarvis-teste")
    return {"entregues": n, "aparelhos": len(notificacoes.aparelhos())}
