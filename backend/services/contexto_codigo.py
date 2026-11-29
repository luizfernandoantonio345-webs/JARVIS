"""Conhecer o codigo do projeto sem estourar o contexto (item 3 do plano).

O modelo de codigo tem 8k tokens de contexto. Projeto pequeno vai inteiro. Projeto
maior: vao inteiros so os arquivos que importam para o pedido -- os citados no
erro, os parecidos com o pedido (busca semantica com o nomic-embed-text, na CPU,
sem tirar o modelo de codigo da GPU) e os testes deles. Dos outros vai so a
"interface" (assinaturas de funcoes e classes), para o modelo nao inventar nomes.
"""
from __future__ import annotations

import ast
import logging
import math
import re

log = logging.getLogger("jarvis.contexto_codigo")

LIMITE = 14_000   # ~4,5k tokens: sobra lugar para o pedido, o erro e a resposta


def interface(caminho: str, codigo: str) -> str:
    """Assinaturas (Python por ast; JS por regex)."""
    if caminho.endswith(".py"):
        try:
            arvore = ast.parse(codigo)
        except SyntaxError:
            return "(não compila)"
        linhas = []
        for no in arvore.body:
            if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
                linhas.append(f"def {no.name}({ast.unparse(no.args)})")
            elif isinstance(no, ast.ClassDef):
                metodos = [m.name for m in no.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
                linhas.append(f"class {no.name}: {', '.join(metodos)}")
            elif isinstance(no, ast.Assign) and all(isinstance(t, ast.Name) and t.id.isupper() for t in no.targets):
                linhas.append(f"{', '.join(t.id for t in no.targets)} = ...")
        return "\n".join(linhas)
    if caminho.endswith((".js", ".mjs")):
        return "\n".join(m.strip() for m in re.findall(r"^export\s+(?:async\s+)?(?:function\s*\*?\s*\w+\s*\([^)]*\)|"
                                                       r"(?:const|let|class)\s+\w+)", codigo, re.M))
    return ""


def _embed(textos: list[str]) -> list[list[float]] | None:
    try:
        import httpx
        from services import construtor
        r = httpx.post(f"{construtor._ollama()}/api/embed", timeout=60, json={
            "model": "nomic-embed-text", "input": textos, "options": {"num_gpu": 0}, "keep_alive": 30})
        r.raise_for_status()
        return r.json()["embeddings"]
    except Exception as e:
        log.info("[CONTEXTO] sem embeddings (%s): so palavras", e)
        return None


def _cos(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def _palavras(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{4,}", s.lower()))


def selecionar(arquivos: dict[str, str], pedido: str, erros: str = "", limite: int = LIMITE,
               embed=_embed) -> tuple[dict[str, str], dict[str, str]]:
    """(inteiros, so_interface). Projeto que cabe vai inteiro."""
    if sum(len(v) for v in arquivos.values()) <= limite:
        return dict(arquivos), {}
    nota: dict[str, float] = {k: 0.0 for k in arquivos}
    # 1. citado no erro (traceback, falha do teste) vale mais que tudo
    for k in arquivos:
        if k in erros or k.rsplit("/", 1)[-1] in erros:
            nota[k] += 10
    # 2. parecido com o pedido: semantico (nomic) + palavras em comum
    consulta = pedido + "\n" + erros[:800]
    vetores = embed([consulta] + [f"{k}\n{v[:1500]}" for k, v in arquivos.items()])
    if vetores and len(vetores) == len(arquivos) + 1:
        for (k, _), v in zip(arquivos.items(), vetores[1:]):
            nota[k] += 4 * _cos(vetores[0], v)
    pal = _palavras(consulta)
    for k, v in arquivos.items():
        nota[k] += 0.5 * len(pal & _palavras(k + " " + v[:3000])) / (len(pal) or 1)
    # 3. o teste de um arquivo escolhido acompanha (e vice-versa)
    ordem = sorted(arquivos, key=lambda k: -nota[k])
    inteiros: dict[str, str] = {}
    usado = 0
    for k in ordem:
        par = [x for x in arquivos if x != k and _base(x) == _base(k)]
        for x in [k] + par:
            if x not in inteiros and usado + len(arquivos[x]) <= limite:
                inteiros[x] = arquivos[x]
                usado += len(arquivos[x])
    resto = {k: interface(k, v) for k, v in arquivos.items() if k not in inteiros}
    log.info("[CONTEXTO] %d arquivos inteiros, %d só com a interface", len(inteiros), len(resto))
    return inteiros, {k: v for k, v in resto.items() if v}


def _base(caminho: str) -> str:
    """'tests/test_rotas.py', 'rotas.py', 'rotas.test.js' -> 'rotas'."""
    nome = caminho.rsplit("/", 1)[-1]
    nome = re.sub(r"^test_|_test(?=\.)|\.test(?=\.)|\.spec(?=\.)", "", nome)
    return nome.rsplit(".", 1)[0]
