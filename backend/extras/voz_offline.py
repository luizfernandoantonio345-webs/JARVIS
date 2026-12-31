"""Voz sem internet: sempre a mesma Sexta-Feira, nunca a voz masculina do Piper.

Quem fala e routes/jarvis_tts: Francisca pela internet; sem ela, a frase pronta em
disco (_voz_offline/frases.py) e, por fim, a voz de reserva (_voz_offline/reserva.py).
Aqui ficam o teste por voz, o estado e o preparo das frases.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import time
import wave

from fastapi import APIRouter

from extras._voz_offline import frases, reserva
from services.ferramentas import _norm

NOME = "voz_offline"
PASSO = "Testando a voz de reserva"
router = APIRouter()
log = logging.getLogger("jarvis.voz_offline")

# uma frase so: a tela pede o audio frase a frase, e esta tem de sair pela reserva
FRASE = "Esta é a voz que eu uso quando a internet cai, senhor."

_PEDIDO = re.compile(
    r"(?:(?:ei |ok |oi )?(?:friday|jarvis)[ ,.:!]+)?(?:por favor,? )?(?:(?:eu )?(?:quero|queria)(?: que voce)? |(?:voce )?(?:pode|consegue) |da pra )?"
    r"(?:me )?(?:test\w{1,3}|mostr\w{1,3}|ouvir|escutar|fal\w{1,3} com|us\w{1,3}|faz\w{0,2} (?:um )?teste d[ae]) "
    r"(?:pra mim )?(?:a |essa )?(?:sua |tua )?voz "
    r"(?:de |da )?(?:off ?-?line|reserva|sem (?:a )?(?:internet|rede)|local)"
    r"(?:,? (?:por favor|pra mim|para mim|agora|friday|senhor[a]?))*[ .!?]*")


def serve(pergunta: str, sessao: str) -> bool:
    return len(pergunta) < 120 and bool(_PEDIDO.fullmatch(_norm(pergunta)))


def _n(v: float) -> str:
    return f"{v:.1f}".replace(".", ",").removesuffix(",0")


def responder(pergunta: str, sessao: str) -> tuple[str, str]:
    """Sintetiza de verdade antes de dizer que a reserva funciona."""
    motivo = reserva.falta()
    if not motivo or motivo == reserva._erro:                  # falha anterior: tenta de novo
        inicio = time.monotonic()
        wav = reserva.sintetizar(FRASE)
        gasto = time.monotonic() - inicio
        if wav:
            with wave.open(io.BytesIO(wav), "rb") as w:
                dura = w.getnframes() / w.getframerate()
            e = reserva.estado()
            tom = f"tom {_n(e['semitons'])} semitons mais alto" if e["semitons"] else "tom original"
            reserva.pedir(FRASE)
            return (f"{FRASE}\nModelo {e['modelo']}, {tom}; {_n(dura)} s de fala gerados em {_n(gasto)} s neste PC.", FRASE)
        motivo = reserva.falta() or "o Piper não gerou o áudio"
    r = f"Não tenho voz para quando a internet cair, senhor: {motivo}."
    return r, r


@router.get("/estado")
def estado() -> dict:
    from routes import jarvis_tts as tts
    caiu = tts.sem_internet()
    r = reserva.estado()
    voz = frases._perfil(None).voice
    return {"em_uso": voz if not caiu else r["modelo"] if r["disponivel"] else "nenhuma",
            "internet_falhou": caiu,
            "falhou_ha_s": round(time.time() - tts._edge_falhou_em) if caiu and tts._edge_falhou_em else None,
            "reserva": r, "frases_prontas": frases.prontas(), "frases_total": len(frases._CHAVES)}


async def laco() -> None:
    """Baixa as frases fixas com a voz da internet, sem pressa e uma vez por voz."""
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return
    from routes import jarvis_tts as tts
    await asyncio.sleep(90)                                    # a subida ja e pesada
    while True:
        espera = 24 * 3600
        try:
            if (n := await frases.preparar(tts.mp3_da_internet)):
                log.info("[VOZ] %d frases prontas para falar sem internet", n)
        except Exception as e:
            log.info("[VOZ] frases offline ficam para depois: %s", type(e).__name__)
            espera = 1800
        await asyncio.sleep(espera)
