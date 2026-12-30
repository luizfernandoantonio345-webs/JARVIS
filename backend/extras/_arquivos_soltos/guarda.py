"""Onde os arquivos soltos ficam: uma pasta por conversa, apagada em 24 h.

<pasta_dados>/arquivos_soltos/<conversa>/<id>.json   ficha (nome, tipo, estado)
                                        /<id>.lido   o que foi lido
                                        /<id>.pdf    o arquivo (a extensao e o tipo conferido)
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

import extras
from extras._arquivos_soltos import ArquivoRuim, leitura

log = logging.getLogger("jarvis.extras")

VALE_S = 24 * 3600
MAX_BYTES = 25 * 1024 * 1024
MAX_POR_CONVERSA = 5

_trava = threading.RLock()
_uma_leitura = threading.Semaphore(1)            # OCR e Whisper um de cada vez
_lendo: dict[str, threading.Thread] = {}
palavras: dict[str, set[str]] = {}               # id -> palavras do arquivo, para saber se a pergunta e dele


def raiz() -> Path:
    return extras.pasta_dados() / "arquivos_soltos"


def pasta(sessao: str) -> Path:
    """O nome da conversa vem da tela: vira um codigo, nunca um caminho."""
    return raiz() / hashlib.sha256((sessao or "default").encode("utf-8", "replace")).hexdigest()[:24]


def nome_limpo(nome: str) -> str:
    nome = re.split(r"[\\/]", nome or "")[-1]
    nome = re.sub(r"[\x00-\x1f\x7f<>:\"|?*\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", nome).strip().rstrip(" .")
    base, ponto, ext = nome.rpartition(".")
    return (f"{base[:80]}.{ext[:10]}" if ponto and base else nome[:80]) or "arquivo"


def _gravar(p: Path, dados) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def lista(sessao: str) -> list[dict]:
    """Fichas da conversa, a mais nova por ultimo. As vencidas saem aqui mesmo."""
    d = pasta(sessao)
    if not d.is_dir():
        return []
    saida = []
    with _trava:
        for f in d.glob("*.json"):
            try:
                m = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if time.time() - m["quando"] > VALE_S:
                _apagar_arquivos(d, m["id"])
            else:
                saida.append(m)
    return sorted(saida, key=lambda m: m["quando"])


def _apagar_arquivos(d: Path, id_: str) -> None:
    palavras.pop(id_, None)
    for f in d.glob(f"{id_}.*"):
        try:
            f.unlink(missing_ok=True)
        except OSError as e:                     # Windows: ainda aberto pela leitura; a limpeza volta
            log.debug("[ARQUIVO] nao apaguei %s: %s", f.name, e)
    try:
        d.rmdir()
    except OSError:
        pass


def apagar(sessao: str, id_: str) -> bool:
    with _trava:
        if not any(m["id"] == id_ for m in lista(sessao)):
            return False
        d = pasta(sessao)
        _apagar_arquivos(d, id_)
        return not any(d.glob(f"{id_}.*"))


def limpar() -> int:
    """Apaga o que passou de 24 h, inclusive resto de envio interrompido."""
    n = 0
    if not raiz().is_dir():
        return 0
    with _trava:
        for d in raiz().iterdir():
            velhos = [f for f in d.glob("*") if time.time() - f.stat().st_mtime > VALE_S]
            for id_ in {f.name.split(".")[0] for f in velhos if f.suffix != ".json"}:
                _apagar_arquivos(d, id_)
                n += 1
            if d.is_dir() and not any(d.iterdir()):
                shutil.rmtree(d, ignore_errors=True)
    return n


def marcar(sessao: str, m: dict, **novo) -> None:
    with _trava:
        f = pasta(sessao) / f"{m['id']}.json"
        m.update(novo)
        if f.exists():                           # apagado no meio da leitura: nao volta
            _gravar(f, m)


# ── Entrar ───────────────────────────────────────────────────────────────────

def receber(sessao: str, nome: str, fluxo) -> dict:
    """Guarda, confere o tipo e comeca a ler. -> ficha. ArquivoRuim = recusado, nada fica."""
    nome = nome_limpo(nome)
    if len(lista(sessao)) >= MAX_POR_CONVERSA:
        raise ArquivoRuim(f"Já há {MAX_POR_CONVERSA} arquivos nesta conversa. Tire um antes, senhor.")
    d, id_ = pasta(sessao), uuid.uuid4().hex[:12]
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(raiz(), 0o700)
    destino, tam = d / f"{id_}.bin", 0
    try:
        with open(destino, "wb") as f:
            while (parte := fluxo.read(1 << 20)):
                tam += len(parte)
                if tam > MAX_BYTES:
                    raise ArquivoRuim(f"Esse arquivo passa de {MAX_BYTES >> 20} MB, senhor.")
                f.write(parte)
        tipo = leitura.tipo_de(destino, nome)
        os.replace(destino, d / f"{id_}.{tipo}")
    except BaseException:
        with _trava:
            _apagar_arquivos(d, id_)
        raise
    m = {"id": id_, "nome": nome, "tipo": tipo, "bytes": tam, "quando": time.time(), "usado": time.time(),
         "estado": "lendo", "erro": "", "nota": "", "resumo": ""}
    with _trava:
        _gravar(d / f"{id_}.json", m)
    _comecar(sessao, m)
    return m


def _comecar(sessao: str, m: dict) -> threading.Thread:
    with _trava:
        t = _lendo.get(m["id"])
        if t is None:
            t = _lendo[m["id"]] = threading.Thread(target=_ler, args=(sessao, dict(m)), name="arquivo-solto", daemon=True)
            t.start()
        return t


def _ler(sessao: str, m: dict) -> None:
    d = pasta(sessao)
    try:
        with _uma_leitura:
            c = leitura.ler(caminho(sessao, m), m["tipo"])
        with _trava:
            if (d / f"{m['id']}.json").exists():
                _gravar(d / f"{m['id']}.lido", c)
                guardar_palavras(m["id"], c)
        marcar(sessao, m, estado="pronto", nota=c.get("nota", ""), resumo=_medida(m["tipo"], c))
    except ArquivoRuim as e:
        marcar(sessao, m, estado="erro", erro=str(e))
    except Exception as e:
        log.warning("[ARQUIVO] leitura de %s falhou: %s", m["tipo"], type(e).__name__)
        marcar(sessao, m, estado="erro", erro="Não consegui ler esse arquivo, senhor.")
    finally:
        with _trava:
            _lendo.pop(m["id"], None)


def _medida(tipo: str, c: dict) -> str:
    if c["tabelas"]:
        n, abas = sum(len(t["linhas"]) for t in c["tabelas"]), len(c["tabelas"])
        return (f"{abas} abas, " if abas > 1 else "") + f"{n} linha{'s' if n != 1 else ''}"
    if tipo == "pdf":
        return f"{c['total']} página{'s' if c['total'] != 1 else ''}"
    n = len(" ".join(c["paginas"]).split())
    return f"{n} palavra{'s' if n != 1 else ''}" if n else "sem texto"


def esperar(sessao: str, m: dict, ate_s: float) -> dict:
    """A ficha depois de lida. Leitura cortada por um reinicio recomeca aqui."""
    if m["estado"] != "lendo":
        return m
    _comecar(sessao, m).join(ate_s)
    return next((x for x in lista(sessao) if x["id"] == m["id"]), m)


def caminho(sessao: str, m: dict) -> Path:
    return pasta(sessao) / f"{m['id']}.{m['tipo']}"


def conteudo(sessao: str, m: dict) -> dict:
    return json.loads((pasta(sessao) / f"{m['id']}.lido").read_text(encoding="utf-8"))


def guardar_palavras(id_: str, c: dict) -> None:
    from services.base_pessoal import _raiz, palavras as separar
    texto = " ".join(c["paginas"]) + " ".join(
        " ".join([*t["cab"], *(str(x) for li in t["linhas"][:2000] for x in li if isinstance(x, str))]) for t in c["tabelas"])
    palavras[id_] = {_raiz(w) for w in separar(texto[:300_000])}
