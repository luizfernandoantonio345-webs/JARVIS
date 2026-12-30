"""Fatos que o Senhor contou (jarvis_memory.json): guardar, trocar e ler.

{categoria: {chave: {"value", "saved_at", "origem"}}}. Toda mudanca passa por
alterar(): le, muda e grava com a trava na mao e troca o arquivo de uma vez.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import logging
import os
import re
import tempfile
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, NamedTuple

log = logging.getLogger("jarvis.memoria")

# Ancorado no arquivo: "backend/data/..." relativo so achava a memoria quando o
# Friday era iniciado da raiz do repo (de outra pasta, o nome do dono sumia).
MEMORY_PATH = Path(os.getenv("JARVIS_USER_MEMORY") or Path(__file__).resolve().parent.parent / "data" / "jarvis_memory.json")
_trava = threading.RLock()
_ordem = itertools.count()


# ── Arquivo ──────────────────────────────────────────────────────────────────

def _ler() -> dict:
    """Levanta OSError se o arquivo existe e nao abre: gravar por cima perderia tudo."""
    if not MEMORY_PATH.exists():
        return {}
    try:
        dados = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
    except ValueError:
        copia = MEMORY_PATH.with_name(f"{MEMORY_PATH.name}.corrompido")
        if not copia.exists():
            copia.write_bytes(MEMORY_PATH.read_bytes())
            log.warning("[MEMORIA] arquivo ilegivel; copia em %s", copia)
        return {}
    return dados if isinstance(dados, dict) else {}


def _load_memory() -> dict:
    with _trava:
        try:
            return _ler()
        except OSError as e:
            log.warning("[MEMORIA] nao li: %s", e)
            return {}


def _save_memory_file(data: dict) -> None:
    with _trava:
        MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=MEMORY_PATH.parent, prefix=".memoria-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, MEMORY_PATH)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def alterar(mudar: Callable[[dict], Any]) -> Any:
    """Le, aplica `mudar(memoria)` e grava, sem outra thread no meio."""
    with _trava:
        memoria = _ler()
        r = mudar(memoria)
        _save_memory_file(memoria)
        return r


# ── Mesmo assunto? ───────────────────────────────────────────────────────────

_VAZIAS = set("a o as os um uma de da do das dos em na no nas nos e eh sao que eu meu minha meus minhas seu sua ele ela senhor "
              "senhora friday sobre com para pra por me te se ja".split())
_GENERICAS = {"numero", "tamanho", "valor"}
_PARTES = re.compile(r"^(.+?)\s*(?:\b(?:é|são|eh|fica em|fica|agora é)\s|\be\s(?=\d)|[=:])\s*(.+)$", re.I | re.S)
# so nestes o segundo valor derruba o primeiro: "minha prima é alta" nao apaga "minha prima é a Gabriela"
_UM_SO = re.compile(r"\b(?:favorit\w+|preferid\w+|nome|apelido|aniversario|nascimento|idade|endereco|cep|cidade|bairro|telefone|"
                    r"celular|e-?mail|time|cor|altura|peso|tamanho|numero|cargo|salario)\b")


def normal(x: str) -> str:
    x = "".join(c for c in unicodedata.normalize("NFKD", (x or "").lower()) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", x).strip()


def palavras(texto: str) -> frozenset[str]:
    """As palavras que contam, sem acento e sem o s do plural."""
    ps = {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"\w+", normal(texto)) if w not in _VAZIAS}
    return frozenset(ps - _GENERICAS or ps)


def partes(fato: str) -> tuple[str, str] | None:
    """"meu tênis é 42" -> ("meu tênis", "42")."""
    m = _PARTES.match(fato.strip())
    return (m.group(1), m.group(2)) if m and palavras(m.group(1)) else None


def contradiz(novo: str, velho: str) -> bool:
    """Repetido, ou o mesmo assunto com outro valor."""
    if palavras(novo) == palavras(velho):
        return bool(palavras(novo)) and _nega(novo) == _nega(velho)
    a, b = partes(novo), partes(velho)
    if not a or not b or palavras(a[0]) != palavras(b[0]):
        return False
    return bool(re.search(r"\d", a[1]) and re.search(r"\d", b[1])) or bool(_UM_SO.search(normal(a[0])))


def _nega(t: str) -> bool:
    return bool(re.search(r"\bn[aã]o\b", t, re.I))


# ── Fatos ────────────────────────────────────────────────────────────────────

class Guardado(NamedTuple):
    id: str
    trocou: list[str]                            # o que este fato substituiu
    voltar: Callable[[], None]


def id_do_fato(categoria: str, chave: str) -> str:
    return hashlib.sha1(f"{categoria}/{chave}".encode()).hexdigest()[:12]


def fatos() -> list[dict]:
    lista = []
    for cat, itens in _load_memory().items():
        for chave, d in (itens.items() if isinstance(itens, dict) else ()):
            cru = d if isinstance(d, dict) else {"value": d}
            lista.append({"id": id_do_fato(cat, chave), "categoria": cat, "chave": chave, "valor": str(cru.get("value", "")),
                          "data": cru.get("saved_at") or "", "origem": cru.get("origem") or "conversa"})
    return lista


def guardar(valor: str, categoria: str = "notes", chave: str = "", origem: str = "conversa", trocar: tuple[str, ...] = ()) -> Guardado:
    """Guarda um fato; o repetido e o que ele contradiz saem. `trocar`: ids que saem de qualquer jeito."""
    chave = chave or f"fato_{time.time_ns()}{next(_ordem)}"    # no Windows o relogio repete
    sairam: list[tuple[str, str, Any]] = []

    def mudar(m: dict) -> None:
        for cat, itens in m.items():
            for k, d in list(itens.items()) if isinstance(itens, dict) else ():
                v = str(d.get("value", "") if isinstance(d, dict) else d)
                igual = cat == categoria and k == chave
                if igual or id_do_fato(cat, k) in trocar or (cat == categoria == "notes" and contradiz(valor, v)):
                    sairam.append((cat, k, itens.pop(k)))
        m.setdefault(categoria, {})[chave] = {"value": valor, "saved_at": datetime.now().isoformat(), "origem": origem}
    alterar(mudar)

    def voltar() -> None:
        def desfazer(m: dict) -> None:
            m.get(categoria, {}).pop(chave, None)
            for cat, k, d in sairam:
                m.setdefault(cat, {})[k] = d
        alterar(desfazer)
    trocou = [str(d.get("value", "") if isinstance(d, dict) else d) for _, _, d in sairam]
    return Guardado(id_do_fato(categoria, chave), trocou, voltar)


def save_memory(parameters: dict, player=None) -> str:
    category = parameters.get("category", "notes")
    key = parameters.get("key", "")
    value = parameters.get("value", "")
    if not key or not value:
        return "Chave e valor sao obrigatorios."
    try:
        guardar(value, category, key, parameters.get("origem") or "conversa")
        if player:
            player.write_log(f"Memory: {category}/{key} = {value}")
        return "ok"
    except Exception as e:
        return f"Erro save_memory: {e}"


def load_user_memory() -> str:
    memory = _load_memory()
    if not any(memory.values()):
        return ""
    lines = ["[MEMORIA DO USUARIO]"]
    for category, items in memory.items():
        for key, data in items.items():
            value = data.get("value", data) if isinstance(data, dict) else data
            lines.append(f"- {category}/{key}: {value}")
    return "\n".join(lines)


def get_memory_summary() -> dict:
    memory = _load_memory()
    return {"categories": list(memory.keys()), "total_facts": sum(len(items) for items in memory.values()), "memory": memory}
