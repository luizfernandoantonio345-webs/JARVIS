"""
Resumo da semana do caderno (fase 1 do plano: nenhum erro corrigido volta).

Quantas conversas, quantas lentas (mais de 20 s), recusas, duvidas, respostas
que o Senhor marcou como erradas ou boas, quantas vezes o tradutor de idioma
entrou em acao e quantos conhecimentos ha. Aparece no painel de saude e chega
por notificacao na segunda-feira, depois da prova das 2h. As medidas com
comparacao entre semanas estao em extras/qualidade.py.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from services import caderno

ESTADO = Path(__file__).resolve().parents[1] / "data" / "semana.json"
LENTA_MS = 20000


def traducoes(dias: float = 7) -> int:
    try:
        from features import actionlog
        desde = time.time() - dias * 86400
        return sum(1 for r in actionlog.recent("idioma", 500) if r["ts"] >= desde)
    except Exception:
        return 0


def _conhecimentos() -> int | None:
    try:
        from services import conhecimento
        return conhecimento.resumo()["itens"] if conhecimento.ligado() else None
    except Exception:
        return None


def resumo(dias: float = 7) -> dict:
    r = caderno.resumo(dias, limite_falhas=5, lenta_ms=LENTA_MS)
    res = r["por_resultado"]
    return {"conversas": r["total"], "lentas": r["lentas"], "recusas": res.get("recusa", 0),
            "duvidas": res.get("duvida", 0) + res.get("nao_entendeu", 0), "erradas": res.get("errado", 0),
            "aprovadas": res.get("aprovado", 0), "traducoes": traducoes(dias), "conhecimentos": _conhecimentos()}


def texto(r: dict) -> str:
    partes = [f"{r['conversas']} conversas", f"{r['lentas']} lentas (mais de 20 s)", f"{r['recusas']} recusas",
              f"{r['duvidas']} dúvidas", f"{r['erradas']} marcadas como erradas", f"{r['aprovadas']} aprovadas",
              f"{r['traducoes']} traduzidas do chinês"]
    if r.get("conhecimentos") is not None:
        partes.append(f"{r['conhecimentos']} conhecimentos no caderno")
    return "Semana da Sexta-Feira: " + ", ".join(partes) + "."


def _prova_das_50() -> str:
    """A nota nas perguntas reais do Senhor (extras/qualidade), so em numeros: a mensagem vai ao celular."""
    try:
        from extras._qualidade import prova
        return prova.texto()
    except Exception:
        return ""


def enviar_se_segunda(agora: datetime | None = None, enviar=None) -> str | None:
    """Na segunda-feira, uma vez por semana: manda o resumo dos ultimos 7 dias."""
    agora = agora or datetime.now()
    if agora.weekday() != 0 or not caderno.ligado():
        return None
    semana = agora.strftime("%G-%V")
    try:
        if json.loads(ESTADO.read_text(encoding="utf-8")).get("semana") == semana:
            return None
    except Exception:
        pass
    corpo = f"{texto(resumo())} {_prova_das_50()}".strip()
    if enviar is None:
        from services import notificacoes
        enviar = notificacoes.enviar_em_segundo_plano
    enviar("Sexta-Feira — resumo da semana", corpo)
    ESTADO.parent.mkdir(parents=True, exist_ok=True)
    ESTADO.write_text(json.dumps({"semana": semana}), encoding="utf-8")
    return corpo


def item_de_saude() -> dict:
    if not caderno.ligado():
        return {"nome": "Semana do caderno", "ok": True, "detalhe": "caderno desligado (JARVIS_CADERNO=0)"}
    r = resumo()
    detalhe = (f"{r['conversas']} conversas, {r['lentas']} lentas, {r['recusas']} recusas, "
               f"{r['traducoes']} traduções, {r['erradas']} erradas, {r['aprovadas']} aprovadas")
    # mais de 1 em cada 10 respostas acima de 20 s e sinal de modelo fora da GPU
    return {"nome": "Semana do caderno", "ok": r["lentas"] * 10 <= max(r["conversas"], 1), "detalhe": detalhe}
