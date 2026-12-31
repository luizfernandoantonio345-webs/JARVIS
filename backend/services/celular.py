"""
Celular fora do Tailscale (docs/v6/ROADMAP.md, item 6).

O iPhone so alcanca o PC pela rede do Tailscale. Desligado, o app nao funciona
e ninguem percebe: ficou 10 dias assim. A cada 6 h a Sexta-Feira olha o
`tailscale status`; celular fora ha mais de 2 dias recebe um aviso por
notificacao (o Web Push vai pela Apple, nao depende do Tailscale), no maximo
um por dia. Tambem aparece no painel de saude.

So le o status (nada e mudado no Tailscale). Linux e Windows (tailscale.exe).
JARVIS_AVISO_CELULAR=0 desliga.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("jarvis.celular")

LIMITE_DIAS = 2.0
INTERVALO_AVISO_S = 86400
CHECAGEM_S = 6 * 3600
_SISTEMAS = ("ios", "android")
ESTADO = Path(__file__).resolve().parents[1] / "data" / "celular.json"


def ligado() -> bool:
    return os.getenv("JARVIS_AVISO_CELULAR", "1").strip().lower() not in ("0", "false", "off", "nao")


def _status() -> dict | None:
    exe = shutil.which("tailscale") or shutil.which("tailscale.exe")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=10)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
    except Exception as e:
        log.debug("[CELULAR] tailscale status falhou: %s", e)
        return None


def _quando(iso: str | None) -> float | None:
    if not iso or iso.startswith("0001"):
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except ValueError:
        return None


def aparelhos(status: dict | None = None, agora: float | None = None) -> list[dict] | None:
    """Celulares da rede: nome, online e dias fora. None = sem Tailscale aqui."""
    status = status if status is not None else _status()
    if status is None:
        return None
    agora = agora or time.time()
    lista = []
    for p in (status.get("Peer") or {}).values():
        if str(p.get("OS", "")).lower() not in _SISTEMAS:
            continue
        visto = _quando(p.get("LastSeen"))
        online = bool(p.get("Online"))
        dias = 0.0 if online or visto is None else (agora - visto) / 86400
        lista.append({"nome": p.get("HostName") or p.get("OS"), "sistema": p.get("OS"), "online": online,
                      "dias_fora": round(dias, 1)})
    return lista


def _ler_estado() -> dict:
    try:
        return json.loads(ESTADO.read_text())
    except Exception:
        return {}


def verificar(agora: float | None = None, status: dict | None = None, enviar=None) -> str | None:
    """Manda o aviso se algum celular esta fora ha mais de LIMITE_DIAS. Devolve o texto enviado."""
    if not ligado():
        return None
    agora = agora or time.time()
    lista = aparelhos(status, agora) or []
    fora = [a for a in lista if not a["online"] and a["dias_fora"] >= LIMITE_DIAS]
    if not fora:
        return None
    estado = _ler_estado()
    if agora - float(estado.get("ultimo_aviso", 0)) < INTERVALO_AVISO_S:
        return None
    a = max(fora, key=lambda x: x["dias_fora"])
    texto = (f"O {a['sistema']} está fora do Tailscale há {int(a['dias_fora'])} dias: a Sexta-Feira não funciona "
             "no celular assim. Abra o app Tailscale e ligue a conexão.")
    if enviar is None:
        from services import notificacoes
        enviar = notificacoes.enviar_em_segundo_plano
    enviar("Sexta-Feira — celular desconectado", texto)
    ESTADO.parent.mkdir(parents=True, exist_ok=True)
    ESTADO.write_text(json.dumps({"ultimo_aviso": agora}))
    log.info("[CELULAR] aviso enviado: %s", texto)
    return texto


async def laco() -> None:
    import asyncio
    await asyncio.sleep(120)
    while True:
        try:
            await asyncio.to_thread(verificar)
        except Exception as e:
            log.warning("[CELULAR] verificacao falhou: %s", e)
        await asyncio.sleep(CHECAGEM_S)


def item_de_saude() -> dict:
    lista = aparelhos()
    if lista is None:
        return {"nome": "Celular (Tailscale)", "ok": True, "detalhe": "Tailscale não instalado neste PC"}
    if not lista:
        return {"nome": "Celular (Tailscale)", "ok": True, "detalhe": "nenhum celular na rede"}
    fora = [a for a in lista if not a["online"]]
    if not fora:
        return {"nome": "Celular (Tailscale)", "ok": True, "detalhe": "conectado"}
    a = max(fora, key=lambda x: x["dias_fora"])
    return {"nome": "Celular (Tailscale)", "ok": a["dias_fora"] < LIMITE_DIAS,
            "detalhe": f"{a['sistema']} fora há {a['dias_fora']:.0f} dia(s): abra o app Tailscale no celular"}
