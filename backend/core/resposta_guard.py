"""
Guarda de saída do modelo LOCAL — defesa em profundidade contra alucinação.

O modelo local (7B) às vezes produz artefatos inequivocamente inválidos:
endereços IP impossíveis (octeto > 255, fruto de invenção) e repetição em
loop da mesma palavra. Esta guarda corrige SÓ o que é comprovadamente
quebrado — nunca reescreve prosa legítima. Zero falso positivo é requisito:
um IP válido, uma versão, um número normal passam intactos.

A raiz da alucinação é tratada na persona (proibir encenar execução e inventar
dados). Isto aqui é a última linha de defesa, no ponto único por onde toda
resposta do modelo local passa (`_call_ollama`).
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger("jarvis.resposta_guard")

# 4 grupos decimais separados por ponto (candidato a IPv4). Sem lookbehind de
# palavra: o modelo às vezes gruda o IP numa palavra ("Levin192.761.0.1"), e
# queremos pegar isso também. IP válido (octetos <=255) passa intacto de qualquer
# forma — só o impossível é trocado.
_IPV4 = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?!\.?\d)")
# Mesma palavra (3+ letras) repetida 4+ vezes seguidas: loop típico de modelo pequeno.
_REPETICAO = re.compile(r"\b(\w{3,})(\s+\1\b){3,}", re.IGNORECASE)


def _ip_impossivel(m: re.Match) -> str:
    octetos = m.groups()
    if any(int(o) > 255 for o in octetos):
        log.info("guard: IP impossível removido da saída do modelo: %s", m.group(0))
        return "[endereço inválido]"
    return m.group(0)


def _colapsa_repeticao(m: re.Match) -> str:
    log.info("guard: repetição em loop colapsada: %r", m.group(0)[:40])
    return m.group(1)


def sanitizar(texto: str) -> str:
    """Limpa artefatos de alucinação inequívocos. Idempotente e sem efeito em texto são."""
    if not texto or not isinstance(texto, str):
        return texto
    out = _IPV4.sub(_ip_impossivel, texto)
    out = _REPETICAO.sub(_colapsa_repeticao, out)
    return out
