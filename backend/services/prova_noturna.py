"""
Prova fixa toda noite (fase 1 do plano: nenhum erro corrigido volta).

As 2h, antes do treino das 3h, roda a prova fixa (avaliacao/prova.py) contra o
proprio JARVIS, num processo separado, e compara com a prova anterior. Caso que
passava e passou a falhar vira aviso por notificacao (como o do celular), uma
vez por prova. O painel de saude mostra a ultima nota e quantas noites seguidas
ficou no minimo (no maximo 1 erro). Na segunda, manda tambem o resumo da
semana do caderno (services/semana.py).

So pergunta: a prova nao abre, toca nem cria nada e nao grava memoria.
JARVIS_PROVA_NOTURNA=0 desliga.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from avaliacao import prova

log = logging.getLogger("jarvis.prova")

HORA = 2
PASTA = prova.PASTA
ESTADO = PASTA / "aviso.json"
BACKEND = Path(__file__).resolve().parents[1]


def ligado() -> bool:
    return os.getenv("JARVIS_PROVA_NOTURNA", "1").strip().lower() not in ("0", "false", "off", "nao")


def provas() -> list[dict]:
    """Provas salvas, da mais antiga para a mais nova."""
    lista = []
    for arq in sorted(PASTA.glob("prova-*.json")) if PASTA.exists() else []:
        try:
            lista.append(json.loads(arq.read_text(encoding="utf-8")))
        except Exception:
            continue
    return sorted(lista, key=lambda p: p.get("quando", ""))


def pioras(anterior: dict, atual: dict) -> list[str]:
    antes = {c["id"]: c["ok"] for c in anterior.get("casos", [])}
    return [c["id"] for c in atual.get("casos", []) if antes.get(c["id"]) and not c["ok"]]


def _no_minimo(p: dict) -> bool:
    return p.get("acertos", 0) >= p.get("total", 0) - 1


def noites_no_minimo(lista: list[dict]) -> int:
    n = 0
    for p in reversed(lista):
        if not _no_minimo(p):
            break
        n += 1
    return n


def avaliar(enviar=None) -> str | None:
    """Compara as duas ultimas provas; avisa se piorou. Devolve o texto enviado."""
    lista = provas()
    if len(lista) < 2:
        return None
    anterior, atual = lista[-2], lista[-1]
    piores = pioras(anterior, atual)
    if not piores:
        return None
    try:
        if json.loads(ESTADO.read_text()).get("avisada") == atual["quando"]:
            return None
    except Exception:
        pass
    texto = (f"O JARVIS piorou na prova da noite: {atual['acertos']} de {atual['total']} "
             f"(antes {anterior['acertos']} de {anterior['total']}). Passou a errar: {', '.join(piores)}.")
    if enviar is None:
        from services import notificacoes
        enviar = notificacoes.enviar_em_segundo_plano
    enviar("JARVIS — prova da noite piorou", texto)
    ESTADO.parent.mkdir(parents=True, exist_ok=True)
    ESTADO.write_text(json.dumps({"avisada": atual["quando"]}))
    log.warning("[PROVA] %s", texto)
    return texto


def rodar_agora() -> int:
    """A prova num processo separado (salva em data/provas). Devolve o codigo de saida."""
    r = subprocess.run([sys.executable, "-m", "avaliacao.prova"], cwd=str(BACKEND),
                       capture_output=True, text=True, timeout=1800)
    log.info("[PROVA] %s", (r.stdout.strip().splitlines() or ["sem saida"])[-2:])
    return r.returncode


async def laco() -> None:
    import asyncio
    from training.noturno import segundos_ate
    while True:
        await asyncio.sleep(segundos_ate(HORA))
        try:
            await asyncio.to_thread(rodar_agora)
            await asyncio.to_thread(avaliar)
            from services import semana
            await asyncio.to_thread(semana.enviar_se_segunda)   # resumo da semana, na segunda
        except Exception as e:
            log.warning("[PROVA] prova da noite nao rodou: %s", e)
        await asyncio.sleep(60)


def item_de_saude() -> dict:
    lista = provas()
    if not lista:
        return {"nome": "Prova da noite", "ok": True, "detalhe": "ainda não rodou (roda às 2h)"}
    atual = lista[-1]
    piores = pioras(lista[-2], atual) if len(lista) > 1 else []
    detalhe = f"{atual['acertos']}/{atual['total']} em {atual['quando'][:16]}"
    if piores:
        detalhe += f" · passou a errar: {', '.join(piores)}"
    else:
        detalhe += f" · {noites_no_minimo(lista)} noite(s) seguida(s) no mínimo"
    return {"nome": "Prova da noite", "ok": not piores and _no_minimo(atual), "detalhe": detalhe}
