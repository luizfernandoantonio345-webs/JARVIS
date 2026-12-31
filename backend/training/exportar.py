"""
Conjunto de treino do modelo proprio (docs/v6/ROADMAP.md, item 13).

So entra o que o Senhor confirmou:
  - conhecimento ativo (ensinado por "o certo e ..." ou aprovado com "boa resposta");
  - experiencias do caderno marcadas "aprovado" que vieram do modelo.

Fica fora:
  - tudo cuja origem tenha "claude" (os termos da Anthropic proibem treinar
    modelos com as respostas do Claude; elas so servem de conhecimento consultado);
  - respostas dadas com o material da biblioteca, escrito com o Claude (mesmo motivo);
  - perguntas da prova fixa (o modelo nao pode decorar a prova que o avalia);
  - respostas vazias e repetidas (mesma chave: vale a mais nova).

Uso: cd backend && ../.venv/bin/python -m training.exportar
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from services import biblioteca, caderno, conhecimento

PASTA = Path(__file__).resolve().parents[1] / "data" / "treino"
PROVA = Path(__file__).resolve().parents[1] / "avaliacao" / "prova.json"
_PROIBIDAS = ("claude", "anthropic")


def permitido(origem: str) -> bool:
    o = (origem or "").lower()
    return not any(p in o for p in _PROIBIDAS)


def chaves_da_prova(arquivo: Path = PROVA) -> set[str]:
    try:
        casos = json.loads(arquivo.read_text(encoding="utf-8"))["casos"]
    except Exception:
        return set()
    return {conhecimento.chave(c["pergunta"]) for c in casos}


def exemplos() -> list[dict]:
    """Pares pergunta/resposta confirmados, sem Claude e sem a prova. Mais novos vencem."""
    c = caderno._conn()
    try:
        tem_con = c.execute("SELECT 1 FROM sqlite_master WHERE name = 'conhecimento'").fetchone()
        linhas = []
        if tem_con:
            linhas += [(ts, p, r, o, "conhecimento") for ts, p, r, o in c.execute(
                "SELECT ts, pergunta, resposta, origem FROM conhecimento WHERE ativo = 1")]
        linhas += [(ts, p, r, o, "caderno") for ts, p, r, o in c.execute(
            "SELECT ts, pergunta, resposta, origem FROM experiencias "
            "WHERE resultado = 'aprovado' AND caminho = 'modelo'")]
    finally:
        c.close()
    proibidas = chaves_da_prova()
    por_chave: dict[str, dict] = {}
    for ts, p, r, o, fonte in sorted(linhas, key=lambda x: x[0]):
        k = conhecimento.chave(p)
        if not k or k in proibidas or not permitido(o) or (o != "usuario" and biblioteca.apoio(p)) or len((r or "").strip()) < 2:
            continue
        por_chave[k] = {"pergunta": p.strip(), "resposta": r.strip(), "origem": o, "fonte": fonte, "ts": ts}
    return sorted(por_chave.values(), key=lambda e: e["ts"])


def salvar(lista: list[dict], arquivo: Path | None = None) -> Path:
    arquivo = arquivo or PASTA / "conjunto.jsonl"
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    with arquivo.open("w", encoding="utf-8") as f:
        for e in lista:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return arquivo


def ler(arquivo: Path | None = None) -> list[dict]:
    arquivo = arquivo or PASTA / "conjunto.jsonl"
    if not arquivo.exists():
        return []
    return [json.loads(l) for l in arquivo.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    lista = exemplos()
    caminho = salvar(lista)
    por_fonte: dict[str, int] = {}
    for e in lista:
        por_fonte[e["fonte"]] = por_fonte.get(e["fonte"], 0) + 1
    print(f"{len(lista)} exemplo(s) em {caminho} {por_fonte}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
