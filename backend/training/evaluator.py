"""
Portao do modelo novo (docs/v6/ROADMAP.md, item 14).

O adaptador treinado so vira o "modelo proprio" se, contra o mesmo modelo base
sem ajuste:
  1. a perda nas perguntas separadas para validacao (nunca vistas no treino) cair;
  2. a nota nas perguntas de modelo da prova fixa nao cair (sem decorar: a prova
     nunca entra no conjunto de treino).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from avaliacao import prova

# so o que depende do modelo; comando, rotina e memoria passam pelo servidor
CATEGORIAS = ("conhecimento", "conversa", "identidade", "nao_inventar", "codigo", "estudo")


def casos(arquivo: Path | None = None) -> list[dict]:
    arquivo = arquivo or prova.AQUI / "prova.json"
    todos = json.loads(arquivo.read_text(encoding="utf-8"))["casos"]
    # sem caminho (o modelo proprio nao passa pelo roteador) e sem max_ms (roda na CPU)
    return [{k: v for k, v in c.items() if k not in ("caminho", "max_ms")} for c in todos if c["cat"] in CATEGORIAS]


def nota_na_prova(gerar, lista: list[dict]) -> dict:
    """gerar(pergunta) -> texto. Corrige com as mesmas regras da prova fixa."""
    acertos, detalhes = 0, []
    for c in lista:
        try:
            res = {"resposta": gerar(c["pergunta"]), "caminho": "modelo", "erro": ""}
        except Exception as e:
            res = {"resposta": "", "caminho": "modelo", "erro": str(e)}
        falhas = prova.corrigir(c, res)
        acertos += not falhas
        detalhes.append({"id": c["id"], "ok": not falhas, "resposta": res["resposta"][:200], "falhas": falhas})
    return {"acertos": acertos, "total": len(lista), "casos": detalhes}


def aprovar(base: dict, novo: dict) -> tuple[bool, str]:
    """base/novo: {"perda": float, "prova": {"acertos": int}}."""
    pb, pn = base.get("perda", math.nan), novo.get("perda", math.nan)
    if math.isnan(pn) or math.isnan(pb):
        return False, "sem perguntas de validacao para comparar"
    if pn >= pb:
        return False, f"perda na validacao nao caiu ({pb:.3f} -> {pn:.3f})"
    ab, an = base["prova"]["acertos"], novo["prova"]["acertos"]
    if an < ab:
        return False, f"piorou na prova fixa ({ab} -> {an})"
    return True, f"perda {pb:.3f} -> {pn:.3f}; prova {ab} -> {an}"
