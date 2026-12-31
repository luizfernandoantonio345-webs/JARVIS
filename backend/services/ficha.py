"""
Ficha real da Sexta-Feira (docs/v6/ROADMAP.md, item 2).

A persona antiga prometia "lembra TUDO", "voz britanica", "modo maos-livres
via headset"... e o modelo, perguntado sobre si, inventava. A ficha e montada
na hora a partir do que existe: o modelo configurado, as flags ligadas e a rota
de melhorias (itens com ✅ no ROADMAP sao os feitos).
"""
from __future__ import annotations

import re
from pathlib import Path

ROADMAP = Path(__file__).resolve().parents[2] / "docs" / "v6" / "ROADMAP.md"
_ITEM = re.compile(r"^\s*\d+\.\s+(✅\s+)?\*\*(.+?)\*\*", re.M)
_cache: dict = {"mtime": None, "itens": ([], [])}

_V6 = {
    "productivity": "tarefas, hábitos, timers e gravação de tela",
    "pc_health": "saúde do PC (CPU, memória, disco, limpeza de temporários com confirmação)",
    "globe": "globo com dados públicos (terremotos, satélites, clima)",
    "connectors": "conectores (WhatsApp, e-mail, GitHub, Notion)",
}


def rota() -> tuple[list[str], list[str]]:
    """(feitos, a_fazer) da rota de melhorias."""
    try:
        mtime = ROADMAP.stat().st_mtime
    except OSError:
        return [], []
    if _cache["mtime"] != mtime:
        feitos, fazer = [], []
        for m in _ITEM.finditer(ROADMAP.read_text(encoding="utf-8")):
            titulo = m.group(2).strip().rstrip(":").strip()
            (feitos if m.group(1) else fazer).append(titulo)
        _cache.update(mtime=mtime, itens=(feitos, fazer))
    return _cache["itens"]


def texto() -> str:
    from config import get_config
    cfg = get_config()
    from ai.client import modelo_conversa
    modelo = modelo_conversa()
    linhas = [f"• Modelo de conversa: {modelo}, rodando no PC do Senhor pelo Ollama (local; a internet vem pela pesquisa do sistema)."]
    if cfg.anthropic_api_key:
        linhas.append(f"• Apoio externo ligado: Claude ({cfg.claude_model}) para perguntas difíceis, só com a permissão do Senhor.")
    faz = ["lembretes e rotina com aviso no iPhone", "hora, data e contas", "abrir aplicativos e sites",
           "tocar música no Spotify e no YouTube", "volume", "pesquisa na internet com fontes",
           "criar projetos de código"]
    try:
        from features import enabled
        faz += [desc for flag, desc in _V6.items() if enabled(flag)]
    except Exception:
        pass
    linhas.append("• Faz de verdade: " + "; ".join(faz) + ".")
    linhas.append("• Memória: guarda o que o Senhor ensina e parte das conversas; não lembra de tudo.")
    linhas.append("• Aprende com o uso: cada conversa vai para o caderno de experiências; o Senhor marca "
                  "\"boa resposta\" ou \"isso está errado\".")
    feitos, fazer = rota()
    if feitos:
        linhas.append("• Melhorias já feitas: " + "; ".join(feitos[-4:]) + ".")
    if fazer:
        linhas.append("• Próximas melhorias planejadas com o Senhor: " + "; ".join(fazer[:5]) + ".")
    else:
        linhas.append("• O que ainda melhora: o modelo local (qwen2.5) erra fatos às vezes; cada correção do "
                      "Senhor vira conhecimento no caderno, e o modelo próprio só passa a responder quando "
                      "for melhor que o atual na prova fixa.")
    return "\n".join(linhas)
