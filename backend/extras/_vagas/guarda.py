"""As vagas que ele ja viu, salvou, descartou ou tentou. SQLite local."""
from __future__ import annotations

import json
import re
import time
import urllib.parse

import extras
from services.ferramentas import _norm

from .encaixe import Encaixe
from .pagina import Vaga

ESTADOS = ("vista", "salva", "descartada", "candidatada", "golpe")
_CRIAR = (
    "CREATE TABLE IF NOT EXISTS vagas (id INTEGER PRIMARY KEY, url TEXT UNIQUE, chave TEXT, titulo TEXT, empresa TEXT, local TEXT, "
    "modalidade TEXT, niveis TEXT, data TEXT, requisitos TEXT, desejaveis TEXT, texto TEXT, nota INTEGER, motivo TEXT, tem TEXT, faltam TEXT, "
    "estado TEXT DEFAULT 'vista', mostrada INTEGER DEFAULT 0, vista_em REAL, mudou_em REAL)",
    "CREATE TABLE IF NOT EXISTS ajustes (chave TEXT PRIMARY KEY, valor TEXT)",
)
_COLUNAS = ("id", "url", "titulo", "empresa", "local", "modalidade", "niveis", "data", "requisitos", "desejaveis", "texto", "nota", "motivo",
            "tem", "faltam", "estado", "mostrada", "vista_em", "mudou_em")
_LISTAS = ("niveis", "requisitos", "desejaveis", "tem", "faltam")


def _db():
    return extras.banco("vagas", *_CRIAR)


def endereco(url: str) -> str:
    """O mesmo anuncio com rastreio diferente e um so."""
    p = urllib.parse.urlsplit(url)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not re.match(r"utm_|fbclid|gclid|ref$|source$|trk", k)]
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower(), p.path.rstrip("/") or "/", urllib.parse.urlencode(q), ""))


def _dict(linha) -> dict:
    d = dict(zip(_COLUNAS, linha))
    for k in _LISTAS:
        d[k] = json.loads(d[k] or "[]")
    return d


def guardar(v: Vaga, e: Encaixe, estado: str = "vista") -> dict:
    """Grava ou atualiza; o estado que o Senhor deu nunca muda sozinho."""
    url = endereco(v.url)
    chave = _norm(f"{v.titulo}|{v.empresa}|{v.local}") if v.empresa else ""      # a mesma vaga em dois sites
    j = lambda x: json.dumps(x, ensure_ascii=False)
    with _db() as c:
        r = c.execute("SELECT id FROM vagas WHERE url=? OR (chave<>'' AND chave=?)", (url, chave)).fetchone()
        dados = (v.titulo, v.empresa, v.local, v.modalidade, j(v.niveis), v.data, j(v.requisitos), j(v.desejaveis), v.texto, e.nota, e.motivo, j(e.tem), j(e.faltam))
        if r:
            ident = r[0]
            c.execute("UPDATE vagas SET titulo=?, empresa=?, local=?, modalidade=?, niveis=?, data=?, requisitos=?, desejaveis=?, texto=?, nota=?, "
                      "motivo=?, tem=?, faltam=? WHERE id=?", (*dados, ident))
        else:
            ident = c.execute("INSERT INTO vagas (titulo, empresa, local, modalidade, niveis, data, requisitos, desejaveis, texto, nota, motivo, tem, "
                              "faltam, url, chave, estado, vista_em, mudou_em) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (*dados, url, chave, estado, time.time(), time.time())).lastrowid
    return pegar([ident])[0]


def _ler(onde: str, args: tuple = ()) -> list[dict]:
    with _db() as c:
        return [_dict(r) for r in c.execute(f"SELECT {', '.join(_COLUNAS)} FROM vagas WHERE {onde}", args)]


def pegar(ids: list[int]) -> list[dict]:
    achadas = {v["id"]: v for v in _ler(f"id IN ({','.join('?' * len(ids))})", tuple(ids))} if ids else {}
    return [achadas[i] for i in ids if i in achadas]


def do_estado(estado: str) -> list[dict]:
    return _ler("estado=? ORDER BY mudou_em DESC LIMIT 30", (estado,))


def novas() -> list[dict]:
    return _ler("estado='vista' AND mostrada=0 ORDER BY nota IS NULL, nota DESC LIMIT 30")


def por_nome(nome: str) -> list[dict]:
    alvo = [w for w in re.findall(r"\w+", _norm(nome)) if len(w) > 1 and w not in ("da", "de", "do", "na", "no", "empresa", "vaga")]
    if not alvo:
        return []
    return [v for v in _ler("estado<>'golpe' ORDER BY mudou_em DESC LIMIT 300") if set(alvo) <= set(re.findall(r"\w+", _norm(f"{v['titulo']} {v['empresa']}")))]


def marcar(ids: list[int], estado: str) -> list[tuple[int, str, float]]:
    """-> como estava, para desfazer."""
    with _db() as c:
        antes = [r for i in ids if (r := c.execute("SELECT id, estado, mudou_em FROM vagas WHERE id=?", (i,)).fetchone())]
        c.executemany("UPDATE vagas SET estado=?, mudou_em=? WHERE id=?", [(estado, time.time(), i) for i in ids])
    return antes


def voltar(antes: list[tuple[int, str, float]]) -> None:
    with _db() as c:
        c.executemany("UPDATE vagas SET estado=?, mudou_em=? WHERE id=?", [(e, m, i) for i, e, m in antes])


def mostradas(ids: list[int]) -> None:
    with _db() as c:
        c.executemany("UPDATE vagas SET mostrada=1 WHERE id=?", [(i,) for i in ids])


def ajuste(chave: str, valor: str | None = None) -> str:
    with _db() as c:
        if valor is not None:
            c.execute("INSERT OR REPLACE INTO ajustes VALUES (?, ?)", (chave, valor))
            return valor
        r = c.execute("SELECT valor FROM ajustes WHERE chave=?", (chave,)).fetchone()
        return r[0] if r else ""
