"""
"Abre as tarefas", "abra os lembretes": abre a aba da v6 pela voz ou chat.

Sem isso "abra lembretes" caia no command_agent, que procurava um aplicativo
com esse nome e pesquisava no navegador. Cada aba so responde com o recurso
dela ligado. Globo, escritorio e conexoes tem o proprio comando
(globo_abrir, escritorio_status, conexoes_abrir), que tambem aceita "abra".
"Meu PC" so com "aba"/"tela": "abre o meu pc" continua abrindo os arquivos.
"""
from __future__ import annotations

import re

from features.commands import Resposta, comando

_VERBO = r"(?:abr(?:e|a|ir)|v(?:a|ai) (?:para|pra)|ir (?:para|pra))"
_ARTIGO = r"(?: (?:a|o|as|os))?"
_ABA = r"(?: (?:aba|tela|pagina))?(?: (?:de|do|da|dos|das))?"

# pagina da v6: (flag do recurso, nome dito na resposta, nomes aceitos sem acento)
ABAS: dict[str, tuple[str, str, str]] = {
    "todos": ("productivity", "Tarefas", r"tarefas|lista de tarefas|afazeres"),
    "reminders": ("productivity", "Lembretes", r"lembretes"),
    "habits": ("productivity", "Hábitos", r"habitos"),
    "timers": ("productivity", "Timers", r"timers|temporizadores|cronometros"),
    "clipboard": ("productivity", "Copiados", r"copiados|area de transferencia"),
    "routines": ("productivity", "Rotinas", r"rotinas"),
    "recorder": ("productivity", "Gravar tela", r"gravador(?: de tela)?|gravacao de tela|gravar tela"),
}


def _abrir(pagina: str, nome: str):
    def handler(m: re.Match, frase: str) -> Resposta:
        return Resposta(f"Abrindo {nome}, senhor.", {"type": "navigate", "page": pagina})
    return handler


def registrar() -> None:
    for pagina, (flag, nome, nomes) in ABAS.items():
        comando(f"aba_{pagina}", flag, [_VERBO + _ARTIGO + _ABA + _ARTIGO + f" (?:{nomes})"],
                [f"abre {nome.lower()}"])(_abrir(pagina, nome))
    comando("aba_pc", "pc_health",
            [_VERBO + _ARTIGO + r" (?:aba|tela|pagina)(?: (?:do|de))? meu (?:pc|computador)"],
            ["abre a aba meu pc"])(_abrir("pc", "Meu PC"))


registrar()
