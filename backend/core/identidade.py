"""O nome da assistente: Friday (ate dez/2026 era JARVIS).

As variaveis JARVIS_*, a pasta, o servico e os modulos continuam com o nome
antigo de proposito: mudar quebraria o .env, as chaves e a inicializacao.
"JARVIS" ainda chama e vale nos comandos, ao lado de "Friday".
"""
from __future__ import annotations

NOME = "Friday"

# Como o Whisper escreve "Friday" ouvindo portugues. "sexta-feira" fica fora:
# e palavra comum e qualquer conversa viraria comando.
FRIDAY = (r"friday|fridai|fridei|fridey|fraidei|fraidey|fraiday|fraidai|fraide|fraidi|freidei|freiday|"
          r"freide|frai dei|frei dei|fry day|fried day|free day")
# O nome antigo. "javas" apareceu com a voz real em 30/12.
JARVIS = (r"jarvis|jarves|jarvas|javas|jervis|javis|djarvis|jarvi|jarbis|charvis|garvis|harvis|javascript|jax")


def perfil_de_voz(configurado: str) -> str:
    """O .env antigo traz JARVIS_TTS_PROFILE=jarvis (voz masculina)."""
    return "friday" if configurado.strip().lower() in ("", "jarvis") else configurado
