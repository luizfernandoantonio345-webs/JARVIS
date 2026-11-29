"""Licoes dos erros passados (item 5 do plano).

Cada vez que o programador precisa corrigir algo, o TIPO do erro fica guardado
(ja normalizado: "F821 nome indefinido: pytest", "__dirname em ES module",
"arredondamento no teste"...). Na proxima criacao, os erros mais frequentes
NESTE PC entram no pedido ao modelo como aviso -- ele passa a evitar desde a
primeira versao os erros que mais cometeu aqui.

Fica em backend/data/licoes.json (ou JARVIS_LICOES). So tipos de erro; nada
do codigo do usuario.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path

log = logging.getLogger("jarvis.licoes")
_trava = threading.Lock()
MAX_LICOES = 200


def _arquivo() -> Path:
    return Path(os.getenv("JARVIS_LICOES") or Path(__file__).resolve().parent.parent / "data" / "licoes.json")


def carregar() -> dict:
    try:
        return json.loads(_arquivo().read_text())
    except Exception:
        return {}


def assinatura(problema: str) -> str | None:
    """O tipo do erro, sem nomes de arquivo nem numeros. None = generico demais."""
    linha = problema.strip().splitlines()[0] if problema.strip() else ""
    if not linha or linha.startswith(("os testes falharam", "os testes travaram")):
        return None
    if linha.startswith("o verificador (ruff)"):
        codigos = re.findall(r"\b([EF]\d{3}) ([^\n`]+?)(?: `([\w.]+)`)?(?:\n|$)", problema)
        if not codigos:
            return None
        cod, msg, nome = codigos[0]
        return f"ruff {cod}: {msg.strip()}" + (f" ({nome})" if nome in ("pytest", "os", "sys", "json", "re", "Path") else "")
    linha = linha.removeprefix("DICA: ")
    linha = re.sub(r"[\w./-]+\.(py|js|mjs|json)\b", "<arquivo>", linha)
    linha = re.sub(r"`[^`]*`", "`…`", linha)
    linha = re.sub(r"\d+(\.\d+)?", "N", linha)
    linha = re.sub(r"'[\w.]+'", "'…'", linha)
    return linha[:200].rstrip(" :.") or None


def _problemas_do_historico(historico: list[str]) -> list[str]:
    """Os prompts de correcao trazem a lista 'Ao rodar as ferramentas, deu isto:'."""
    out = []
    for h in historico:
        m = re.search(r"deu isto:\n(.*?)\n\n(?:Primeiro|Corrija|Depois)", h, re.S)
        if not m:
            continue
        for bloco in re.split(r"\n- (?=\S)", "\n" + m.group(1)):
            bloco = bloco.lstrip("- ").strip()
            if bloco:
                out.append(bloco)
    return out


def registrar(i: dict, p: Path, historico: list[str], ok: bool) -> None:
    probs = _problemas_do_historico(historico)
    if not probs:
        return
    ling = i.get("linguagem", "python")
    with _trava:
        dados = carregar()
        for a in dict.fromkeys(filter(None, map(assinatura, probs))):
            chave = f"{ling}|{a}"
            d = dados.setdefault(chave, {"linguagem": ling, "erro": a, "vezes": 0, "resolvido": 0})
            d["vezes"] += 1
            d["resolvido"] += 1 if ok else 0
            d["ultima"] = time.strftime("%Y-%m-%d")
        if len(dados) > MAX_LICOES:   # fica com os mais frequentes
            dados = dict(sorted(dados.items(), key=lambda kv: -kv[1]["vezes"])[:MAX_LICOES])
        _arquivo().parent.mkdir(parents=True, exist_ok=True)
        _arquivo().write_text(json.dumps(dados, ensure_ascii=False, indent=1))
    log.info("[LICOES] %d tipos de erro registrados (%s)", len(probs), "resolvido" if ok else "nao resolvido")


def contexto(pedido: str, linguagem: str, codigo: str = "", maximo: int = 6) -> str:
    erros = sorted((d for d in carregar().values() if d.get("linguagem") == linguagem),
                   key=lambda d: (-d["vezes"], d.get("ultima", "")), reverse=False)[:maximo]
    if not erros:
        return ""
    return ("Erros que você já cometeu neste PC em projetos parecidos (evite desde a primeira versão):\n"
            + "\n".join(f"- {d['erro']}" for d in erros))
