"""Modo explicito de um pedido (/analisar, /arquitetura, /run, /explique) ou por palavra-chave."""
import re
from typing import Tuple

# Explicit command aliases (highest priority)
COMMAND_ALIASES = {
    "analyze": ["/analyze", "/analisar", "/code", "/review"],
    "arch":    ["/arch", "/arquitetura", "/architecture", "/design"],
    "run":     ["/run", "/executar", "/exec", "/rodar"],
    "explain": ["/explain", "/explique", "/o que é", "/what is"],
}

# Keyword patterns (fallback routing)
ROUTE_PATTERNS: list[Tuple[str, str]] = [
    ("analyze",  r"\b(analise|analisa|analisar|analys[ei]|review|revise|revisar|bug|debug|debugar|c[oó]digo com (erro|problema|bug)|o que h[aá] de errado)\b"),
    ("arch",     r"\b(arquitetura|architecture|estrutura|design de sistema|escal[aá]vel|microservice|monolito|padr[aã]o de projeto|infraestrutura|como estrutur)\b"),
    ("run",      r"\b(execute|execut[ae]|rode|rodar|roda isso|run this|calcul[ae]|resultado de|saída de)\b"),
    ("explain",  r"\b(explique|explicar|o que [eé]|como funciona|me explica|explain|what is|how does|o que significa|entender)\b"),
]


def decide_action(message: str) -> Tuple[str, str]:
    """Returns (action_name, content_to_process)."""
    msg = message.strip()

    # 1. Explicit command prefix
    for action, prefixes in COMMAND_ALIASES.items():
        for prefix in prefixes:
            if msg.lower().startswith(prefix.lower()):
                content = re.sub(r"^\S+\s*", "", msg, count=1).strip()
                return action, content or msg

    # 2. Keyword-based routing
    msg_lower = msg.lower()
    for action, pattern in ROUTE_PATTERNS:
        if re.search(pattern, msg_lower, re.IGNORECASE):
            return action, msg

    return "chat", msg
