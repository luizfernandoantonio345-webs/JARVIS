"""
Caderno de experiencias (camada A da docs/v6/ROADMAP.md).

Toda conversa da interface (texto e voz chegam pelo /chat/stream) vira uma
linha: pergunta, resposta, caminho (v6, comando, cache, modelo, web, erro),
origem (regra, cache, ollama:<modelo>, claude:<modelo>...) e resultado.

O resultado e a materia-prima do aprendizado. Vem de sinais que nao dependem
do modelo:
  - erro        a rota devolveu erro
  - recusa      o modelo disse que nao consegue (ex.: "nao tenho internet")
  - duvida      ele devolveu uma pergunta ("Quando devo lembrar o senhor...?")
  - nao_entendeu  "nao entendi", "pode repetir"
  - repetida    o usuario repetiu quase a mesma frase logo depois: a resposta
                anterior nao serviu
  - errado / aprovado   o usuario disse "isso esta errado" / "boa resposta"

Liga com JARVIS_CADERNO=1. Fica em backend/data/caderno.db (ou
JARVIS_CADERNO_DB), so no PC. A senha do Modo Dono nunca chega aqui: a rota
so registra depois dela.
"""
from __future__ import annotations

import difflib
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path
from utils.texto import sem_acento
from core.identidade import chamado

log = logging.getLogger("jarvis.caderno")

MAX_REGISTROS = 50_000
JANELA_REPETICAO_S = 120     # repetir a pergunta dentro disso conta como falha
JANELA_FEEDBACK_S = 600      # "isso esta errado" vale para a ultima resposta ate aqui
SIMILARIDADE_REPETIDA = 0.75

FALHAS = ("erro", "recusa", "duvida", "nao_entendeu", "repetida", "errado")

_trava = threading.Lock()
_pronto: set[str] = set()


def ligado() -> bool:
    return os.getenv("JARVIS_CADERNO", "0").strip().lower() in ("1", "true", "on", "sim")


def _caminho_db() -> Path:
    p = os.getenv("JARVIS_CADERNO_DB")
    return Path(p) if p else Path(__file__).resolve().parent.parent / "data" / "caderno.db"


def _conn() -> sqlite3.Connection:
    caminho = _caminho_db()
    if str(caminho) not in _pronto:
        caminho.parent.mkdir(parents=True, exist_ok=True)        # antes de abrir: numa instalacao nova a pasta nao existe
    c = sqlite3.connect(caminho, timeout=5)
    if str(caminho) not in _pronto:
        c.execute(
            "CREATE TABLE IF NOT EXISTS experiencias ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " ts REAL NOT NULL,"
            " sessao TEXT NOT NULL DEFAULT '',"
            " pergunta TEXT NOT NULL,"
            " resposta TEXT NOT NULL DEFAULT '',"
            " caminho TEXT NOT NULL DEFAULT '',"
            " origem TEXT NOT NULL DEFAULT '',"
            " resultado TEXT NOT NULL DEFAULT 'neutro',"
            " ms INTEGER NOT NULL DEFAULT 0)")
        c.execute("CREATE INDEX IF NOT EXISTS i_exp_ts ON experiencias(ts)")
        c.execute("CREATE INDEX IF NOT EXISTS i_exp_res ON experiencias(resultado)")
        c.commit()
        _pronto.add(str(caminho))
    return c


def _norm(texto: str) -> str:
    t = sem_acento(chamado(texto or "").lower())
    t = re.sub(r"\b(ei|ok|oi|hey)?\s*(?:friday|jarvis)\b", " ", t)
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


# "a senha do wifi é abc123": a frase nao fica gravada em lugar nenhum
_SEGREDO = re.compile(
    r"\b(?:senhas?|cvv|pin|tokens?|api[ _-]?key|chave de api)\b[^.?!\n]{0,40}?"
    r"(?:(?:\b(?:é|eh|era)\b|[:=])\s*[\"'“]?\S{3,}|\s[\"'“]?(?=\S*\d)\S{4,})", re.I)


def tem_segredo(texto: str) -> bool:
    return bool(_SEGREDO.search(texto or ""))


_RECUSA = re.compile(
    r"\b(nao (tenho|possuo) (acesso|como acessar|internet|conexao)|nao (consigo|posso) (acessar|navegar|ver|fazer isso)"
    r"|como (um|uma) (modelo|ia|assistente)( de linguagem)?,? (eu )?nao)")
_NAO_ENTENDEU = re.compile(
    r"\b(nao (entendi|compreendi|consegui entender)|pode repetir|poderia repetir|nao ficou claro)\b")
_DUVIDA = re.compile(r"(\bdevo lembrar\b.*\?$|^(qual|quando|que|onde|como)\b[^.!]{0,80}\?$)")


def classificar(resposta: str, caminho: str) -> str:
    """Resultado a partir da resposta, sem modelo. 'neutro' quando nada indica falha."""
    if caminho == "erro":
        return "erro"
    r = _norm(resposta)
    bruto = (resposta or "").strip().lower()
    if _NAO_ENTENDEU.search(r):
        return "nao_entendeu"
    if _RECUSA.search(r):
        return "recusa"
    if len(bruto) <= 160 and _DUVIDA.search(unicodedata.normalize("NFKD", bruto)
                                            .encode("ascii", "ignore").decode()):
        return "duvida"
    return "neutro"


def _parecidas(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return False
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= SIMILARIDADE_REPETIDA


def registrar(sessao: str, pergunta: str, resposta: str, caminho: str,
              origem: str = "", ms: int = 0) -> int | None:
    """Guarda uma experiencia. Devolve o id, ou None (desligado ou falha)."""
    if not ligado() or not (pergunta or "").strip() or (sessao or "").startswith("prova-"):
        return None
    agora = time.time()
    resultado = classificar(resposta, caminho)
    if tem_segredo(pergunta) or tem_segredo(resposta):
        pergunta, resposta = "(oculto: a frase tinha uma senha)", ""
    try:
        with _trava:
            c = _conn()
            try:
                ant = c.execute(
                    "SELECT id, pergunta, resultado, ts FROM experiencias WHERE sessao = ? "
                    "ORDER BY id DESC LIMIT 1", (sessao or "",)).fetchone()
                if (ant and agora - ant[3] <= JANELA_REPETICAO_S and ant[2] == "neutro"
                        and _parecidas(ant[1], pergunta)):
                    c.execute("UPDATE experiencias SET resultado = 'repetida' WHERE id = ?", (ant[0],))
                cur = c.execute(
                    "INSERT INTO experiencias (ts, sessao, pergunta, resposta, caminho, origem, resultado, ms) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (agora, sessao or "", pergunta.strip(), (resposta or "").strip(),
                     caminho, origem, resultado, int(ms or 0)))
                novo = cur.lastrowid
                if novo % 500 == 0:
                    c.execute("DELETE FROM experiencias WHERE id <= ?", (novo - MAX_REGISTROS,))
                c.commit()
                return novo
            finally:
                c.close()
    except Exception as e:  # o caderno nunca derruba a conversa
        log.warning("[CADERNO] nao registrou: %s", e)
        return None


def ultima(sessao: str, janela_s: float = JANELA_FEEDBACK_S) -> dict | None:
    """A ultima pergunta da sessao, se for recente."""
    if not ligado():
        return None
    try:
        with _trava:
            c = _conn()
            try:
                r = c.execute("SELECT id, ts, pergunta, caminho, resultado FROM experiencias WHERE sessao = ? "
                              "ORDER BY id DESC LIMIT 1", (sessao or "",)).fetchone()
            finally:
                c.close()
    except sqlite3.Error as e:
        log.warning("[CADERNO] nao leu: %s", e)
        return None
    if not r or time.time() - r[1] > janela_s:
        return None
    return dict(zip(("id", "ts", "pergunta", "caminho", "resultado"), r))


def marcar(ident: int, resultado: str) -> None:
    with _trava:
        c = _conn()
        try:
            c.execute("UPDATE experiencias SET resultado = ? WHERE id = ?", (resultado, ident))
            c.commit()
        finally:
            c.close()


# ── retorno do usuario por voz ───────────────────────────────────────────────
_ERRADO = re.compile(
    r"(isso (esta|ta|tava|estava) errado|(resposta|isso) (esta |ta )?(errad[ao]|incorret[ao])|voce errou|errou"
    r"|nao era (isso|nada disso)|nao foi isso que eu (pedi|perguntei)|resposta errada)( de novo)?")
_APROVADO = re.compile(
    r"(boa resposta|otima resposta|resposta (certa|perfeita|boa)|isso mesmo|acertou|perfeito|exatamente isso"
    r"|(muito )?bem respondido)")


def retorno(texto: str, sessao: str = "") -> str | None:
    """'isso esta errado' / 'boa resposta': marca a ultima resposta e devolve a fala.

    So frase inteira (sem mais nada alem de 'jarvis'): "isso mesmo, e amanha?"
    continua sendo conversa.
    """
    if not ligado():
        return None
    t = _norm(texto)
    if _ERRADO.fullmatch(t):
        marca = "errado"
    elif _APROVADO.fullmatch(t):
        marca = "aprovado"
    else:
        return None
    try:
        with _trava:
            c = _conn()
            try:
                ant = c.execute(
                    "SELECT id, ts, pergunta, resposta, caminho, origem FROM experiencias WHERE sessao = ? "
                    "ORDER BY id DESC LIMIT 1", (sessao or "",)).fetchone()
                if not ant or time.time() - ant[1] > JANELA_FEEDBACK_S:
                    return None
                c.execute("UPDATE experiencias SET resultado = ? WHERE id = ?", (marca, ant[0]))
                c.commit()
            finally:
                c.close()
    except Exception as e:
        log.warning("[CADERNO] retorno nao gravado: %s", e)
        return None
    from config import get_config
    from services import conhecimento
    titulo = get_config().user_title
    _, _, pergunta, resposta, caminho, origem = ant
    if marca == "errado":
        if caminho == "conhecimento":
            from services import biblioteca
            biblioteca.calar(pergunta)
        if conhecimento.ligado():
            if caminho == "conhecimento":
                conhecimento.desativar(pergunta)
            conhecimento.esperar_correcao(sessao, pergunta, caminho)
            if caminho in conhecimento.DE_COMANDO:
                return (f"Anotado, {titulo}. Diga \"era para\" e o pedido certo, "
                        "que eu faço agora e não erro mais.")
            return (f"Anotado, {titulo}. Se quiser me ensinar, diga \"o certo é\" "
                    "e a resposta, que eu guardo.")
        return f"Anotado, {titulo}. Essa resposta fica marcada como errada para eu corrigir."
    # so resposta que nao envelhece vira conhecimento (nada de hora, rotina, internet)
    if caminho == "modelo" and conhecimento.ligado():
        try:
            conhecimento.aprender(pergunta, resposta, "aprovado:" + (origem or "?"))
        except Exception as e:
            log.warning("[CADERNO] conhecimento nao gravado: %s", e)
    return f"Obrigada, {titulo}. Vou guardar essa como uma boa resposta."


# ── leitura ──────────────────────────────────────────────────────────────────
def resumo(dias: float = 7, limite_falhas: int = 30, lenta_ms: int = 20000) -> dict:
    """Contagens por caminho, origem e resultado, as lentas e as falhas mais recentes."""
    desde = time.time() - dias * 86400
    c = _conn()
    try:
        def contar(col: str) -> dict:
            return {k or "?": n for k, n in c.execute(
                f"SELECT {col}, COUNT(*) FROM experiencias WHERE ts >= ? GROUP BY {col} ORDER BY 2 DESC",
                (desde,))}
        total = c.execute("SELECT COUNT(*) FROM experiencias WHERE ts >= ?", (desde,)).fetchone()[0]
        lentas = c.execute("SELECT COUNT(*) FROM experiencias WHERE ts >= ? AND ms > ?", (desde, lenta_ms)).fetchone()[0]
        marcas = ",".join("?" * len(FALHAS))
        falhas, vistas = [], set()
        for pid, ts, perg, resp, res, cam in c.execute(
                f"SELECT id, ts, pergunta, resposta, resultado, caminho FROM experiencias "
                f"WHERE ts >= ? AND resultado IN ({marcas}) ORDER BY id DESC", (desde, *FALHAS)):
            chave = _norm(perg)
            if chave in vistas:
                continue
            vistas.add(chave)
            falhas.append({"id": pid, "quando": time.strftime("%d/%m %H:%M", time.localtime(ts)),
                           "pergunta": perg, "resposta": resp[:200], "resultado": res, "caminho": cam})
            if len(falhas) >= limite_falhas:
                break
        return {"dias": dias, "total": total, "lentas": lentas, "por_caminho": contar("caminho"),
                "por_origem": contar("origem"), "por_resultado": contar("resultado"),
                "falhas": falhas}
    finally:
        c.close()
