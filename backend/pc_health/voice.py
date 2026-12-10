"""Comandos de voz do Meu PC. Nada destrutivo roda por voz: a limpeza so simula e abre a tela."""
from __future__ import annotations

import re

from features.commands import Resposta, comando

from . import cleanup, metrics, score


def _fmt_gb(n: int) -> str:
    gb = n / 1024 ** 3
    return f"{gb:.1f} gigabytes".replace(".", ",") if gb >= 1 else f"{n / 1024 ** 2:.0f} megabytes"


@comando("pc_status", "pc_health",
         [r"como (?:esta|ta|anda|vai) (?:o )?(?:meu |o )?(?:pc|computador)",
          r"(?:status|saude|estado) do (?:meu )?(?:pc|computador)",
          r"(?:o )?(?:meu )?(?:pc|computador) (?:esta|ta) (?:lento|travando|pesado|bem)"],
         ["como está meu PC?", "saúde do computador", "o pc está lento"])
def _status(m: re.Match, frase: str) -> Resposta:
    snap = metrics.snapshot(top=3)
    h = score.health(snap)
    return Resposta(score.speech(h, snap), {"type": "navigate", "page": "pc"})


_ALVO = r"(?: (?:o )?(?:meu )?(?:pc|computador|cpu|memoria))?"


@comando("pc_top", "pc_health",
         [r"(?:o )?que (?:esta|ta) (?:pesando|consumindo|usando|travando)(?: mais)?" + _ALVO,
          r"quais (?:programas|processos) (?:estao )?(?:pesando|consumindo|usando)(?: mais)?" + _ALVO],
         ["o que está pesando o PC?", "quais programas estão consumindo mais"])
def _top(m: re.Match, frase: str) -> Resposta:
    sort = "mem" if "memoria" in frase else "cpu"
    top = [p for p in metrics.top_processes(5, sort=sort) if p["name"].lower() not in ("system idle process", "idle")]
    if not top:
        return Resposta("Não consegui ler os processos agora, senhor.")
    if sort == "mem":
        itens = ", ".join(f"{p['name']} com {p['mem_percent']:.0f} por cento" for p in top[:3])
        return Resposta(f"Os que mais usam memória: {itens}.", {"type": "navigate", "page": "pc"})
    itens = ", ".join(f"{p['name']} com {p['cpu']:.0f} por cento" for p in top[:3])
    return Resposta(f"Os que mais usam CPU agora: {itens}.", {"type": "navigate", "page": "pc"})


@comando("pc_limpar", "pc_health",
         [r"(?:limpa|limpar|faz|fazer|faca)(?: a)?(?: limpeza(?: d[eo]s?)?)? (?:os )?(?:arquivos )?"
          r"(?:temporarios|lixo do (?:pc|computador))",
          r"(?:limpa|limpar) (?:o )?(?:meu )?(?:pc|computador)"],
         ["limpar arquivos temporários", "limpa o PC"])
def _limpar(m: re.Match, frase: str) -> Resposta:
    plan = cleanup.plan()
    if not plan["count"]:
        return Resposta("Não há temporários antigos para limpar, senhor.")
    return Resposta(
        f"Encontrei {plan['count']} arquivos temporários, {_fmt_gb(plan['bytes'])}. "
        "Nada foi apagado: confira a lista na tela e confirme.",
        {"type": "navigate", "page": "pc", "cleanup_plan": plan["plan_id"]})
