"""
Recursos da v6, cada um atras de uma feature flag.

Regra da casa: com todas as flags desligadas o app se comporta exatamente
como na v5. Nenhum router, tarefa de fundo, ferramenta de agente ou comando
de voz da v6 existe enquanto a flag correspondente estiver em false.

As flags vivem em config.JarvisConfig (feature_*) e aceitam no .env tanto
FEATURE_ORB quanto JARVIS_FEATURE_ORB.
"""
from __future__ import annotations

from config import get_config

# nome curto da flag -> atributo em JarvisConfig
FLAGS: dict[str, str] = {
    "orb": "feature_orb",
    "productivity": "feature_productivity",
    "pc_health": "feature_pc_health",
    "globe": "feature_globe",
    "office3d": "feature_office3d",
    "connectors": "feature_connectors",
    "actions": "feature_actions",
}


def enabled(flag: str) -> bool:
    """True se a feature estiver ligada. Flag desconhecida conta como desligada."""
    attr = FLAGS.get(flag)
    return bool(attr and getattr(get_config(), attr, False))


def snapshot() -> dict[str, bool]:
    """Estado de todas as flags, para o frontend decidir o que mostrar."""
    return {flag: enabled(flag) for flag in FLAGS}


def any_enabled() -> bool:
    return any(snapshot().values())
