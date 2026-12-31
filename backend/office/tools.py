"""Escritorio como ferramenta (so leitura)."""
from __future__ import annotations

import json

from core.tool_registry import tool

from .state import office


@tool(name="agents_status", read_only=True,
      description="Estado atual de cada agente da Sexta-Feira (livre, pensando, trabalhando, aguardando) e a tarefa.",
      parameters={"type": "object", "properties": {}})
def agents_status() -> str:
    return json.dumps([{k: a[k] for k in ("id", "nome", "status_pt", "tarefa", "ferramenta", "concluidas")}
                       for a in office.roster()], ensure_ascii=False)
