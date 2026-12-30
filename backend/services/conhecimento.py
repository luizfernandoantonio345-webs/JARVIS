"""
Conhecimento proprio (camada B da docs/v6/ROADMAP.md, item 9).

Respostas que o Senhor aprovou ("boa resposta") ou corrigiu ("isso esta
errado" -> "o certo e ...") ficam guardadas aqui. Da proxima vez a mesma
pergunta e respondida direto, sem modelo; pergunta so parecida leva a resposta
guardada como dica para o modelo.

Resposta direta exige as duas coisas:
  - sentido parecido (embedding local, nomic-embed-text pelo Ollama);
  - as mesmas palavras-chave: "capital da Australia" x "capital da Austria"
    tem 0,85 de similaridade (mais que uma parafrase de verdade), mas a chave
    {capital, australia} nao e {capital, austria}.

So entra resposta que nao envelhece: o que veio do modelo. Hora, rotina,
clima e pesquisa na internet mudam e nunca viram conhecimento.

Liga com JARVIS_CONHECIMENTO=1; fica no mesmo banco do caderno.
"""
from __future__ import annotations

import logging
import os
import re
import time

from services import caderno

log = logging.getLogger("jarvis.conhecimento")

SIM_DIRETA = 0.75     # com a chave igual (parafrase real mediu 0,84)
SIM_DICA = 0.72       # so dica para o modelo
MAX_RESPOSTA = 1500

_VAZIAS = set("""
a o as os um uma uns umas de da do das dos em na no nas nos para pra pro por pelo pela com sem e ou
que qual quais quem quando onde como porque por que pq quanto quantos quanta quantas e eh foi era sao
me te se lhe voce vc eu meu minha seu sua isso isto esse essa este esta aquilo
jarvis senhor ei oi ok hey favor por favor pode poderia consegue sabe
diz diga dizer fala falar explica explique explicar significa significado serve servir
define defina definicao signifca coisa sobre tipo uns algum alguma mesmo entao ai la
""".split())

_trava_pendente: dict[str, tuple[str, float]] = {}   # sessao -> (pergunta errada, quando)
PENDENTE_S = 180


def ligado() -> bool:
    return os.getenv("JARVIS_CONHECIMENTO", "0").strip().lower() in ("1", "true", "on", "sim")


def chave(pergunta: str) -> str:
    """Palavras-chave da pergunta, sem acento e sem palavras vazias, em ordem."""
    palavras = caderno._norm(pergunta).split()
    uteis = {p[:-1] if len(p) > 4 and p.endswith("s") else p for p in palavras if p not in _VAZIAS}
    return " ".join(sorted(uteis))


def _conn():
    c = caderno._conn()
    c.execute(
        "CREATE TABLE IF NOT EXISTS conhecimento ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " ts REAL NOT NULL,"
        " pergunta TEXT NOT NULL,"
        " chave TEXT NOT NULL,"
        " resposta TEXT NOT NULL,"
        " origem TEXT NOT NULL DEFAULT '',"
        " usos INTEGER NOT NULL DEFAULT 0,"
        " ativo INTEGER NOT NULL DEFAULT 1,"
        " emb BLOB)")
    c.execute("CREATE INDEX IF NOT EXISTS i_con_chave ON conhecimento(chave)")
    return c


def _emb(texto: str):
    from services.memory_service import _embed, _vec_to_blob
    vec = _embed(texto)
    return vec, _vec_to_blob(vec)


def aprender(pergunta: str, resposta: str, origem: str) -> int | None:
    """Guarda (ou troca) a resposta de uma pergunta. Mesma chave = mesma pergunta."""
    if not ligado():
        return None
    pergunta, resposta = (pergunta or "").strip(), (resposta or "").strip()[:MAX_RESPOSTA]
    k = chave(pergunta)
    if not k or not resposta:
        return None
    _, blob = _emb(pergunta)
    c = _conn()
    try:
        c.execute("UPDATE conhecimento SET ativo = 0 WHERE chave = ? AND ativo = 1", (k,))
        cur = c.execute("INSERT INTO conhecimento (ts, pergunta, chave, resposta, origem, emb) VALUES (?, ?, ?, ?, ?, ?)",
                        (time.time(), pergunta, k, resposta, origem, blob))
        c.commit()
        log.info("[CONHECIMENTO] aprendeu (%s): %s", origem, pergunta[:80])
        return cur.lastrowid
    finally:
        c.close()


def buscar(pergunta: str) -> tuple[dict | None, float, bool]:
    """(item mais parecido, similaridade, chave igual)."""
    if not ligado() or not (pergunta or "").strip():
        return None, 0.0, False
    from services.memory_service import _blob_to_vec, _cosine
    c = _conn()
    try:
        linhas = c.execute("SELECT id, pergunta, chave, resposta, origem, emb FROM conhecimento WHERE ativo = 1").fetchall()
    finally:
        c.close()
    if not linhas:
        return None, 0.0, False
    vec, _ = _emb(pergunta)
    k = chave(pergunta)
    melhor, nota = None, 0.0
    for i, p, ch, r, o, blob in linhas:
        s = _cosine(vec, _blob_to_vec(blob)) if blob else 0.0
        if ch == k:
            s += 1.0          # chave igual vence qualquer parecida
        if s > nota:
            melhor, nota = {"id": i, "pergunta": p, "chave": ch, "resposta": r, "origem": o}, s
    igual = bool(melhor and melhor["chave"] == k)
    return melhor, (nota - 1.0 if igual else nota), igual


def responder(pergunta: str) -> str | None:
    """Resposta guardada, quando a pergunta e a mesma (sentido e chave)."""
    try:
        item, sim, igual = buscar(pergunta)
    except Exception as e:  # sem Ollama para o embedding: segue sem conhecimento
        log.warning("[CONHECIMENTO] busca falhou: %s", e)
        return None
    if not item or not igual or sim < SIM_DIRETA:
        return None
    c = _conn()
    try:
        c.execute("UPDATE conhecimento SET usos = usos + 1 WHERE id = ?", (item["id"],))
        c.commit()
    finally:
        c.close()
    return item["resposta"]


def dica(pergunta: str) -> str:
    """Bloco para o prompt quando ha conhecimento parecido (mas nao a mesma pergunta)."""
    try:
        item, sim, igual = buscar(pergunta)
    except Exception:
        return ""
    if not item or sim < SIM_DICA:
        return ""
    return ("CONHECIMENTO CONFIRMADO PELO SENHOR (use se servir para a pergunta):\n"
            f"P: {item['pergunta']}\nR: {item['resposta']}")


def desativar(pergunta: str) -> bool:
    """A resposta guardada estava errada: sai do conhecimento."""
    k = chave(pergunta)
    c = _conn()
    try:
        n = c.execute("UPDATE conhecimento SET ativo = 0 WHERE chave = ? AND ativo = 1", (k,)).rowcount
        c.commit()
        return n > 0
    finally:
        c.close()


# ── modo professor ───────────────────────────────────────────────────────────
# Com o Claude conectado, cada resposta dele a uma pergunta que se sustenta
# sozinha vira conhecimento local: na proxima vez, sem internet e sem custo.
# Fica marcada com a origem "claude:..." e NAO entra no treino do modelo
# proprio (os termos da Anthropic proibem treinar modelos com as respostas).
_DEPENDE_DO_CONTEXTO = re.compile(
    r"\b(isso|isto|esse|essa|esses|essas|aquilo|ele|ela|eles|elas|dele|dela|anterior|acima|antes|"
    r"hoje|amanha|ontem|agora|agorinha|meu|minha|meus|minhas|aqui|ai|la|continua|continue|mais|outra|outro)\b")


def professor_ligado() -> bool:
    return ligado() and os.getenv("JARVIS_PROFESSOR", "1").strip().lower() not in ("0", "false", "off", "nao")


def pergunta_autossuficiente(pergunta: str) -> bool:
    t = caderno._norm(pergunta)
    return len(chave(pergunta).split()) >= 1 and len(t.split()) >= 3 and not _DEPENDE_DO_CONTEXTO.search(t)


def professor(pergunta: str, resposta: str, origem: str) -> int | None:
    """Guarda a resposta do modelo externo como conhecimento (se fizer sentido sozinha)."""
    if not professor_ligado() or not origem.startswith("claude:") or len((resposta or "").strip()) < 2:
        return None
    if not pergunta_autossuficiente(pergunta):
        return None
    item, sim, igual = buscar(pergunta)
    if item and igual and item["origem"] == "usuario":
        return None          # o que o Senhor ensinou vale mais
    return aprender(pergunta, resposta, origem)


# ── correcao pelo Senhor ─────────────────────────────────────────────────────
_CORRECAO = re.compile(r"^\s*(?:(?:ei |ok )?(?:friday|jarvis)[\s,]*)?(?:o certo (?:e|é)|a (?:resposta )?certa (?:e|é)|"
                       r"o correto (?:e|é)|na verdade(?:,)?|a resposta (?:e|é)|corrigindo(?:,)?)[\s:,-]*(.+)$",
                       re.I | re.S)


def esperar_correcao(sessao: str, pergunta: str) -> None:
    _trava_pendente[sessao or ""] = (pergunta, time.time())


def correcao(texto: str, sessao: str) -> str | None:
    """'o certo é X' logo depois de 'isso está errado': aprende X. Devolve a fala."""
    pend = _trava_pendente.get(sessao or "")
    if not pend or time.time() - pend[1] > PENDENTE_S:
        return None
    m = _CORRECAO.match(texto or "")
    if not m or len(m.group(1).strip()) < 2:
        return None
    _trava_pendente.pop(sessao or "", None)
    resposta = m.group(1).strip()
    resposta = resposta[0].upper() + resposta[1:]
    if not aprender(pend[0], resposta, "usuario"):
        return None
    from config import get_config
    return f"Aprendido, {get_config().user_title}. Da próxima vez respondo assim."


def resumo() -> dict:
    c = _conn()
    try:
        ativos = c.execute("SELECT COUNT(*), COALESCE(SUM(usos), 0) FROM conhecimento WHERE ativo = 1").fetchone()
        por_origem = dict(c.execute("SELECT origem, COUNT(*) FROM conhecimento WHERE ativo = 1 GROUP BY origem"))
        ultimos = [{"pergunta": p, "resposta": r[:160], "origem": o, "usos": u} for p, r, o, u in c.execute(
            "SELECT pergunta, resposta, origem, usos FROM conhecimento WHERE ativo = 1 ORDER BY id DESC LIMIT 20")]
    finally:
        c.close()
    return {"itens": ativos[0], "usos": ativos[1], "por_origem": por_origem, "ultimos": ultimos}
