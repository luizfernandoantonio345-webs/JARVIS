"""Frases fixas prontas em disco com a voz da internet, para quando ela cair.

So entra o que esta em FRASES: fala com dado do Senhor nunca vai para o disco.
Cada voz (com ritmo e tom) tem a sua pasta; mudou a voz, a pasta velha sai.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
from pathlib import Path

import extras
from .reserva import normal

log = logging.getLogger("jarvis.voz_offline")

VERSAO = 1
MAX_ARQUIVOS = 200
MAX_BYTES = 12 * 1024 * 1024
MINIMO = 1000              # menos que isso nao e uma fala
PAUSA_S = 2.0              # entre downloads: a fala do Senhor vem primeiro

FRASES = (
    "Não entendi, senhor.", "Não entendi o que verificar, senhor.", "Não entendi para quanto mudar o volume.",
    "Pois não, senhor.", "Sim, senhor.", "Certo.", "Certo, senhor.", "Tudo bem, senhor.", "Feito, senhor.",
    "Pronto, senhor.", "Cancelado, senhor.", "Um momento, senhor.", "Bom descanso.",
    "Bom dia, senhor.", "Boa tarde, senhor.", "Boa noite, senhor.",
    "Pausado.", "Continuando.", "Próxima.", "Volume aumentado.", "Volume reduzido.", "Som desligado.", "Som ligado.",
    *(f"Volume em {n}%." for n in range(0, 101, 10)),
    "Desfeito.", "Não há nada para desfazer, senhor.", "Guardado, senhor.",
    "Não há nenhum player de mídia aberto, senhor.", "Qual música, senhor?",
    "O senhor não tem lembretes marcados.", "O senhor não tem tarefas pendentes.", "Nenhum lembrete para hoje.",
    "Não há lembretes para cancelar, senhor.", "Qual lembrete devo cancelar, senhor?",
    "Senhor, o tempo do timer acabou.",
    "Não consegui acessar essa informação agora, senhor. Verifique a internet.",
    "Não consegui acessar essa informação agora, senhor.", "Verifique a internet.",
    "Não consegui as notícias agora, senhor.",
    "A resposta demorou demais, senhor.", "Tente de novo.",
    "Os detalhes estão na tela.", "O resto está nos detalhes, senhor.", "O código está no painel.",
    "Painéis abertos, senhor.", "Ainda não há detalhes, senhor.",
    "Fazendo a alteração, senhor.", "Aviso quando terminar.",
)
_CHAVES = {normal(f): f for f in FRASES}


def _raiz() -> Path:
    return extras.pasta_dados() / "voz_offline"


def _pasta(vp: dict) -> Path:
    marca = hashlib.sha1(f"{VERSAO}|{vp['voice']}|{vp['rate']}|{vp['pitch']}".encode()).hexdigest()[:8]
    return _raiz() / f"{re.sub(r'[^A-Za-z0-9-]', '_', vp['voice'])}-{marca}"


def _arquivo(vp: dict, texto: str) -> Path:
    return _pasta(vp) / (hashlib.sha1(normal(texto).encode()).hexdigest()[:16] + ".mp3")


def _perfil(nome: str | None):
    from config import get_config
    from core.identidade import perfil_de_voz
    from voice_v2.voice_profiles import perfil
    return perfil(nome or perfil_de_voz(get_config().tts_profile))


def buscar(texto: str, nome_perfil: str | None = None) -> bytes | None:
    """O MP3 pronto desta frase na voz do perfil. Nao usa a rede."""
    if normal(texto) not in _CHAVES:
        return None
    try:
        p = _perfil(nome_perfil)
        for voz in (p.voice, *p.alternativas):
            a = _arquivo({"voice": voz, "rate": p.rate, "pitch": p.pitch}, texto)
            if a.is_file():
                return a.read_bytes()
    except Exception as e:
        log.warning("[VOZ] frase pronta: %s", e)
    return None


def guardar(texto: str, vp: dict, mp3: bytes) -> bool:
    if normal(texto) not in _CHAVES or len(mp3) < MINIMO:
        return False
    a = _arquivo(vp, texto)
    a.parent.mkdir(parents=True, exist_ok=True)
    tmp = a.with_suffix(".parte")                 # desligar no meio nao deixa fala cortada
    tmp.write_bytes(mp3)
    os.replace(tmp, a)
    return True


def _limpar(vp: dict) -> None:
    """Tira as vozes antigas e respeita o limite (sai a mais velha)."""
    atual = _pasta(vp)
    for d in _raiz().iterdir():
        if d.is_dir() and d != atual:
            shutil.rmtree(d, ignore_errors=True)
    arqs = sorted(atual.glob("*.mp3"), key=lambda a: a.stat().st_mtime)
    total = sum(a.stat().st_size for a in arqs)
    while arqs and (len(arqs) > MAX_ARQUIVOS or total > MAX_BYTES):
        velho = arqs.pop(0)
        total -= velho.stat().st_size
        velho.unlink(missing_ok=True)


def prontas() -> int:
    try:
        return sum(1 for _ in _raiz().glob("*/*.mp3"))
    except OSError:
        return 0


async def preparar(gerar, pausa: float = PAUSA_S) -> int:
    """Baixa as frases que faltam com `gerar(texto, vp)`. A primeira falha para
    tudo (sem internet) e sobe para quem chamou. Devolve quantas baixou."""
    from voice_v2.voice_profiles import parametros_de_fala
    # sem extras.voz: o ritmo de agora (modo noturno, por exemplo) ficaria gravado
    vp = await parametros_de_fala(_perfil(None).nome)
    novas = 0
    for frase in FRASES:
        if _arquivo(vp, frase).is_file():
            continue
        if novas:
            await asyncio.sleep(pausa)
        novas += guardar(frase, vp, await gerar(extras.ao_falar(frase) or frase, vp))
    if novas:
        _limpar(vp)
    return novas
