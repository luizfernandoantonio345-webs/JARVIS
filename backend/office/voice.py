"""Voz do escritorio."""
from __future__ import annotations

import re

from features.commands import Resposta, comando

from .state import office


@comando("escritorio_status", "office3d",
         [r"(?:o )?que (?:os )?agentes (?:estao|tao) fazendo", r"como (?:estao|tao) os agentes",
          r"(?:abr(?:e|a|ir)|mostr(?:a|ar)|v(?:a|ai) (?:para|pra)) (?:o )?escritorio(?: (?:3d|dos agentes))?"],
         ["o que os agentes estão fazendo?", "abrir o escritório"])
def _status(m: re.Match, frase: str) -> Resposta:
    ativos = [a for a in office.roster() if a["status"] != "idle"]
    ui = {"type": "navigate", "page": "office"}
    if not ativos:
        return Resposta(f"Todos os {len(office.roster())} agentes estão livres agora, senhor.", ui)
    partes = [f"{a['nome']} {a['status_pt']}" + (f" com {a['ferramenta']}" if a["ferramenta"] else "")
              for a in ativos[:4]]
    return Resposta("Agora: " + "; ".join(partes) + ".", ui)
