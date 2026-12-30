"""O que fica guardado: entrevista aberta (sobrevive a reinicio), notas e repeticao espacada."""
from __future__ import annotations

import json
import random
import time

import extras
from extras._entrevistadora.correcao import banco

EXPIRA_S = 1800
BOA = 7
DIA = 86400
_TABELAS = (
    "CREATE TABLE IF NOT EXISTS abertas (sessao TEXT PRIMARY KEY, dados TEXT NOT NULL, ts REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS respostas (id INTEGER PRIMARY KEY, quando REAL NOT NULL, entrevista TEXT NOT NULL,"
    " pergunta TEXT NOT NULL, tema TEXT NOT NULL, nota INTEGER)",           # nota NULL = pulada
    "CREATE TABLE IF NOT EXISTS caixas (pergunta TEXT PRIMARY KEY, caixa INTEGER NOT NULL, proxima REAL NOT NULL, nota INTEGER)",
)
# tema da revisao falada (services/revisao) -> temas daqui
_DA_REVISAO = {"sql": ["sql"], "api": ["api", "auth"], "docker": ["docker", "kubernetes"],
               "mensageria": ["mensageria", "cache"], "testes": ["testes", "git"]}

_cache: dict[str, dict] = {}
_lido_de = ""


def _db():
    return extras.banco("entrevistadora", *_TABELAS)


def abertas() -> dict[str, dict]:
    """Lido do disco uma vez; depois, na memoria (roda em toda mensagem)."""
    global _lido_de
    pasta = str(extras.pasta_dados())
    if _lido_de != pasta:
        with _db() as c:
            lidas = {s: json.loads(d) for s, d in c.execute("SELECT sessao, dados FROM abertas")}
        _cache.clear()
        _cache.update(lidas)
        _lido_de = pasta
    return _cache


def esquecer_cache() -> None:
    global _lido_de
    _lido_de = ""
    _cache.clear()


def aberta(sessao: str) -> dict | None:
    s = abertas().get(sessao)
    if s and time.time() - s["ts"] > EXPIRA_S:
        fechar(sessao)
        return None
    return s


def salvar(sessao: str, s: dict) -> None:
    s["ts"] = time.time()
    abertas()[sessao] = s
    with _db() as c:
        c.execute("INSERT OR REPLACE INTO abertas VALUES (?, ?, ?)", (sessao, json.dumps(s, ensure_ascii=False), s["ts"]))


def fechar(sessao: str) -> None:
    abertas().pop(sessao, None)
    with _db() as c:
        c.execute("DELETE FROM abertas WHERE sessao = ?", (sessao,))


def anotar(entrevista: str, p: dict, nota: int | None) -> None:
    """Nota boa afasta a pergunta (1, 2, 4, 8... dias); fraca ou pulada volta na proxima entrevista."""
    agora = time.time()
    with _db() as c:
        c.execute("INSERT INTO respostas (quando, entrevista, pergunta, tema, nota) VALUES (?, ?, ?, ?, ?)",
                  (agora, entrevista, p["id"], p["tema"], nota))
        linha = c.execute("SELECT caixa FROM caixas WHERE pergunta = ?", (p["id"],)).fetchone()
        caixa = linha[0] if linha else 0
        boa = nota is not None and nota >= BOA
        c.execute("INSERT OR REPLACE INTO caixas VALUES (?, ?, ?, ?)",
                  (p["id"], caixa + 1 if boa else 0, agora + 2 ** caixa * DIA if boa else agora, nota))


def medias() -> dict[str, float]:
    """Media por tema, das ultimas 8 notas de cada um."""
    por: dict[str, list[int]] = {}
    with _db() as c:
        for tema, nota in c.execute("SELECT tema, nota FROM respostas WHERE nota IS NOT NULL ORDER BY id DESC"):
            if len(por.setdefault(tema, [])) < 8:
                por[tema].append(nota)
    return {t: sum(v) / len(v) for t, v in por.items()}


def entrevistas() -> list[tuple[float, float, int]]:
    """(quando, media, respondidas) de cada entrevista, da mais antiga para a mais nova."""
    with _db() as c:
        return c.execute("SELECT MIN(quando), AVG(nota), COUNT(nota) FROM respostas WHERE nota IS NOT NULL "
                         "GROUP BY entrevista ORDER BY MIN(quando)").fetchall()


def _fracos_na_revisao() -> set[str]:
    """Temas em que o Senhor errou na revisao falada: sao os primeiros das perguntas novas."""
    from services import revisao
    try:
        with revisao._conn() as c:
            errou = {i for (i,) in c.execute("SELECT id FROM revisao WHERE caixa = 0 AND erros > 0")}
        return {t for p in revisao.banco()["perguntas"] if p["id"] in errou for t in _DA_REVISAO.get(p["tema"], [])}
    except Exception:
        return set()


def escolher(n: int, temas: list[str]) -> list[str]:
    """Fracas primeiro (a pior antes), depois as vencidas, as novas (tema mais fraco antes,
    um tema de cada vez, junior antes de pleno) e, se faltar, as que vencem antes."""
    agora = time.time()
    with _db() as c:
        caixas = {i: (prox, nota) for i, prox, nota in c.execute("SELECT pergunta, proxima, nota FROM caixas")}
    perguntas = [p for p in banco()["perguntas"] if not temas or p["tema"] in temas]
    vistas = [p for p in perguntas if p["id"] in caixas]
    fraca = lambda p: (caixas[p["id"]][1] or 0) < BOA
    fracas = sorted(filter(fraca, vistas), key=lambda p: caixas[p["id"]][1] or 0)
    boas = sorted((p for p in vistas if not fraca(p)), key=lambda p: caixas[p["id"]][0])
    vencidas = [p for p in boas if caixas[p["id"]][0] <= agora]

    novas = [p for p in perguntas if p["id"] not in caixas]
    random.shuffle(novas)
    novas.sort(key=lambda p: p["nivel"] != "junior")
    nota_do = medias()
    for t in _fracos_na_revisao():
        nota_do.setdefault(t, 0)
    ordem = random.sample(list(banco()["temas"]), len(banco()["temas"]))
    ordem.sort(key=lambda t: nota_do.get(t, 7.5))
    vez: dict[str, int] = {}
    rodada = []
    for p in novas:
        rodada.append((vez.setdefault(p["tema"], 0), ordem.index(p["tema"]), p))
        vez[p["tema"]] += 1
    novas = [p for *_, p in sorted(rodada, key=lambda x: x[:2])]
    ids = [p["id"] for p in fracas + vencidas + novas + boas]
    return list(dict.fromkeys(ids))[:n]
