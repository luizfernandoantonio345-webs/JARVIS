"""
Prova fixa da Friday (docs/v6/ROADMAP.md, item 11).

Faz as perguntas de prova.json ao /chat/stream de uma Friday rodando, confere
cada resposta com regras fixas (sem modelo julgando modelo) e salva o
resultado em backend/data/provas/. Sessoes "prova-..." nao viram memoria,
historico nem caderno.

    python -m avaliacao.prova                     # instancia local, porta 8000
    python -m avaliacao.prova --url http://127.0.0.1:8765 --so identidade,rotina
    python -m avaliacao.prova --comparar          # contra a prova anterior
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
import uuid
from pathlib import Path

import httpx

AQUI = Path(__file__).resolve().parent
PASTA = AQUI.parent / "data" / "provas"
_TIER = {"instant": "comando", "v6": "v6", "conhecimento": "conhecimento"}


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def perguntar(url: str, pergunta: str, timeout: float = 180) -> dict:
    sessao = f"prova-{uuid.uuid4().hex[:10]}"
    t0 = time.monotonic()
    partes: list[str] = []
    caminho, erro = "", ""
    with httpx.stream("POST", f"{url}/chat/stream", json={"message": pergunta, "session_id": sessao},
                      timeout=timeout) as r:
        for linha in r.iter_lines():
            if not linha.startswith("data: "):
                continue
            try:
                ev = json.loads(linha[6:])
            except ValueError:
                continue
            tipo = ev.get("type")
            if tipo == "token":
                partes.append(ev.get("content") or "")
            elif tipo == "reset":
                partes.clear()
            elif tipo == "turbo":
                partes = [ev.get("response") or ""]
                caminho = _TIER.get(ev.get("tier"), "cache")
            elif tipo == "error":
                erro = ev.get("detail") or "erro"
            elif tipo == "done" and not caminho:
                caminho = "web" if ev.get("action") == "web" else "modelo"
    return {"resposta": "".join(partes).strip(), "caminho": caminho or "modelo", "erro": erro,
            "ms": int((time.monotonic() - t0) * 1000)}


def corrigir(caso: dict, res: dict) -> list[str]:
    """Lista do que falhou (vazia = passou)."""
    falhas = []
    texto = normalizar(res["resposta"])
    if res["erro"]:
        falhas.append(f"erro: {res['erro'][:80]}")
    if not texto:
        falhas.append("resposta vazia")
    for rx in caso.get("deve", []):
        if not re.search(rx, texto):
            falhas.append(f"faltou /{rx}/")
    for rx in caso.get("nao", []):
        if re.search(rx, texto):
            falhas.append(f"nao devia /{rx}/")
    if caso.get("max_ms") and res.get("ms", 0) > caso["max_ms"]:
        falhas.append(f"lento: {res['ms']} ms (maximo {caso['max_ms']})")
    if caso.get("caminho") and res["caminho"] != caso["caminho"]:
        falhas.append(f"caminho {res['caminho']} (esperado {caso['caminho']})")
    return falhas


def rodar(url: str, so: set[str] | None = None, arquivo: Path = AQUI / "prova.json") -> dict:
    casos = json.loads(arquivo.read_text(encoding="utf-8"))["casos"]
    if so:
        casos = [c for c in casos if c["cat"] in so or c["id"] in so]
    linhas = []
    for c in casos:
        try:
            res = perguntar(url, c["pergunta"])
        except Exception as e:  # servidor caiu no meio: registra e segue
            res = {"resposta": "", "caminho": "", "erro": str(e), "ms": 0}
        falhas = corrigir(c, res)
        linhas.append({**c, **res, "ok": not falhas, "falhas": falhas})
        marca = "ok " if not falhas else "XX "
        print(f"{marca}{c['id']:<24} {res['caminho']:<8} {res['ms']:>6} ms  {res['resposta'][:70]!r}"
              + ("" if not falhas else f"\n      -> {'; '.join(falhas)}"), flush=True)
    por_cat: dict[str, list[int]] = {}
    for l in linhas:
        por_cat.setdefault(l["cat"], [0, 0])
        por_cat[l["cat"]][0] += l["ok"]
        por_cat[l["cat"]][1] += 1
    total = sum(l["ok"] for l in linhas)
    return {"quando": time.strftime("%Y-%m-%d %H:%M:%S"), "url": url, "acertos": total, "total": len(linhas),
            "por_categoria": {k: f"{a}/{t}" for k, (a, t) in sorted(por_cat.items())}, "casos": linhas}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--so", default="", help="categorias ou ids, separados por virgula")
    ap.add_argument("--comparar", action="store_true", help="mostra o que mudou desde a prova anterior")
    ap.add_argument("--nao-salvar", action="store_true")
    a = ap.parse_args(argv)
    so = {s.strip() for s in a.so.split(",") if s.strip()} or None
    r = rodar(a.url, so)
    print(f"\nACERTOS: {r['acertos']}/{r['total']}  " + "  ".join(f"{k} {v}" for k, v in r["por_categoria"].items()))
    anteriores = sorted(PASTA.glob("prova-*.json")) if PASTA.exists() else []
    if a.comparar and anteriores:
        ant = {c["id"]: c["ok"] for c in json.loads(anteriores[-1].read_text())["casos"]}
        for c in r["casos"]:
            if c["id"] in ant and ant[c["id"]] != c["ok"]:
                print(f"  {'MELHOROU' if c['ok'] else 'PIOROU  '} {c['id']}")
    if not a.nao_salvar:
        PASTA.mkdir(parents=True, exist_ok=True)
        destino = PASTA / f"prova-{time.strftime('%Y%m%d-%H%M%S')}.json"
        destino.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"salvo em {destino}")
    return 0 if r["acertos"] == r["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
