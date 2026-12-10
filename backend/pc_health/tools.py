"""Meu PC como ferramentas dos agentes. So leitura e simulacao: apagar, encerrar e desativar exigem a tela."""
from __future__ import annotations

import json

from core.tool_registry import tool

from . import cleanup, metrics, score, startup


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


@tool(name="pc_health", read_only=True,
      description="Saude do PC agora: nota 0-100, CPU, memoria, disco, temperatura e o que esta pesando.",
      parameters={"type": "object", "properties": {}})
def pc_health() -> str:
    snap = metrics.snapshot(top=5)
    h = score.health(snap)
    return _j({"score": h["score"], "grade": h["grade"], "issues": h["issues"],
               "cpu": snap["cpu"]["percent"], "ram": snap["ram"]["percent"],
               "disks": [{k: d[k] for k in ("mount", "percent", "free")} for d in snap["disks"]],
               "temp_c": snap["cpu"]["temp_c"], "top": snap["processes"]["top"]})


@tool(name="pc_top_processes", read_only=True,
      description="Processos que mais usam CPU (sort='cpu') ou memoria (sort='mem').",
      parameters={"type": "object", "properties": {
          "sort": {"type": "string", "enum": ["cpu", "mem"]}, "limit": {"type": "integer"}}})
def pc_top_processes(sort: str = "cpu", limit: int = 10) -> str:
    return _j(metrics.top_processes(max(1, min(50, int(limit))), sort=sort))


@tool(name="pc_cleanup_preview", read_only=True,
      description=("Simula a limpeza de arquivos temporarios e diz quanto espaco liberaria. "
                   "NAO apaga nada: a execucao so acontece na tela Meu PC com confirmacao do usuario."),
      parameters={"type": "object", "properties": {"min_age_hours": {"type": "number"}}})
def pc_cleanup_preview(min_age_hours: float = cleanup.DEFAULT_MIN_AGE_H) -> str:
    p = cleanup.plan(min_age_hours)
    return _j({k: p[k] for k in ("count", "bytes", "roots", "min_age_hours")} |
              {"note": "simulacao; para apagar o usuario confirma na tela Meu PC"})


@tool(name="pc_startup_apps", read_only=True,
      description="Lista os programas que abrem com o sistema e se estao ativos.",
      parameters={"type": "object", "properties": {}})
def pc_startup_apps() -> str:
    return _j([{k: e[k] for k in ("name", "enabled", "source", "protected")} for e in startup.list_entries()])
