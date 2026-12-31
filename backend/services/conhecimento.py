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
from functools import lru_cache
from typing import Callable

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

_trava_pendente: dict[str, tuple[str, float, str]] = {}   # sessao -> (pergunta errada, quando, caminho)
PENDENTE_S = 180
DE_COMANDO = ("comando", "v6")   # caminhos que respondem antes do conhecimento

# Como voltar a ultima coisa aprendida em cada sessao. Vale ate a proxima
# mensagem (extras/correcoes.py limpa): "desfaz" e sempre da ultima acao.
voltas: dict[str, Callable[[], str]] = {}


def ligado() -> bool:
    return os.getenv("JARVIS_CONHECIMENTO", "0").strip().lower() in ("1", "true", "on", "sim")


def chave(pergunta: str) -> str:
    """Palavras-chave da pergunta, sem acento e sem palavras vazias, em ordem."""
    palavras = caderno._norm(pergunta).split()
    uteis = {p[:-1] if len(p) > 4 and p.endswith("s") else p for p in palavras if p not in _VAZIAS}
    return " ".join(sorted(uteis))


_CORTESIA = set("ai ja agora ne senhor senhora favor por entao o a os as um uma mim".split())


@lru_cache(maxsize=4096)
def forma(texto: str) -> str:
    """A frase sem o que nao muda o pedido: "Sexta-Feira, botar o som ai, por favor"
    = "bota som". A ordem e as outras palavras (inclusive "nao") contam: frase
    so parecida tem outra forma."""
    t = re.sub(r"\bpor favor\b|\b(?:pra|para) mim\b", " ", caderno._norm(texto))
    ps = ["para" if p in ("pra", "pro") else p for p in t.split()]
    uteis = [p for p in ps if p not in _CORTESIA] or ps
    if not uteis:
        return ""
    v = re.sub(r"(?<=\w{3})[aei]$", "", re.sub(r"(?<=\w{3})r$", "", uteis[0]))   # bota, bote, botar
    uteis[0] = re.sub(r"gu$", "g", re.sub(r"qu$", "c", v))                      # toque = toca; ligue = liga
    return " ".join(uteis)


def rota(texto: str) -> str:
    """Quem atenderia este pedido, SEM executar nada: "comando:abrir:vs code",
    "v6:aba_pc", "ferramenta" ou "conversa". Serve para saber se uma correcao e
    um pedido de verdade e, na prova da noite, se ele ainda e entendido igual."""
    from features import commands as v6, enabled
    from services import agir, command_agent as ca
    frase = v6.normalizar(texto)
    for c in v6.registrados():
        if c.nome not in v6.CEDIDOS and enabled(c.flag) and any(p.fullmatch(frase) for p in c.padroes):
            return f"v6:{c.nome}"
    sessao = "prova-rota"                        # entender() guarda pergunta pendente por sessao
    try:
        i = ca.entender(texto, sessao, usar_llm=False)
    finally:
        ca._PENDENTE.pop(sessao, None)
    if i:
        fixos = [str(i[k]).lower() for k in ("alvo", "busca", "plataforma", "acao", "nivel", "delta", "tipo") if i.get(k) is not None]
        return ":".join(["comando", i["intent"], *fixos])
    return "ferramenta" if agir.quer_acao(texto) or agir.composto(texto) else "conversa"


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
    exata = _mesma_frase(pergunta)               # nao depende do embedding: vale com o Ollama fora
    if exata:
        _contar_uso(exata["id"])
        return exata["resposta"]
    try:
        item, sim, igual = buscar(pergunta)
    except Exception as e:  # sem Ollama para o embedding: segue sem conhecimento
        log.warning("[CONHECIMENTO] busca falhou: %s", e)
        return None
    if not item or not igual or sim < SIM_DIRETA:
        return None
    _contar_uso(item["id"])
    return item["resposta"]


def _mesma_frase(pergunta: str) -> dict | None:
    if not ligado() or not (pergunta or "").strip():
        return None
    c = _conn()
    try:
        linhas = c.execute("SELECT id, pergunta, resposta, origem FROM conhecimento WHERE ativo = 1 AND chave = ? "
                           "ORDER BY id DESC", (chave(pergunta),)).fetchall()
    finally:
        c.close()
    f = forma(pergunta)
    return next((dict(zip(("id", "pergunta", "resposta", "origem"), r)) for r in linhas if f and forma(r[1]) == f), None)


def _contar_uso(ident: int) -> None:
    c = _conn()
    try:
        c.execute("UPDATE conhecimento SET usos = usos + 1 WHERE id = ?", (ident,))
        c.commit()
    finally:
        c.close()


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


_SIGILO = re.compile(r"\b(?:senhas?|cvv|pin|tokens?|api[ _-]?key|chave de api|cart[aã]o de cr[eé]dito)\b", re.I)


def _e_segredo(pergunta: str, resposta: str) -> bool:
    """"qual a senha do wifi" -> "abc123". "o que é um token" -> explicacao: pode."""
    return bool(_SIGILO.search(f"{pergunta} {resposta}")) and (
        len(resposta.split()) <= 2 or bool(re.search(r"(?=\S*\d)\S{4,}", resposta)))


def esperar_correcao(sessao: str, pergunta: str, caminho: str = "modelo") -> None:
    _trava_pendente[sessao or ""] = (pergunta, time.time(), caminho)


def mudar_ativos(tabela: str, ligar: list[int], desligar: list[int]) -> None:
    """Liga e desliga itens de "conhecimento" ou "habilidades" (nada e apagado)."""
    assert tabela in ("conhecimento", "habilidades")
    c = _conn()
    try:
        c.executemany(f"UPDATE {tabela} SET ativo = 1 WHERE id = ?", [(i,) for i in ligar])
        c.executemany(f"UPDATE {tabela} SET ativo = 0 WHERE id = ?", [(i,) for i in desligar])
        c.commit()
    finally:
        c.close()


def correcao(texto: str, sessao: str) -> str | None:
    """'o certo é X' logo depois de 'isso está errado': aprende X. Devolve a fala."""
    pend = _trava_pendente.get(sessao or "")
    if not pend or time.time() - pend[1] > PENDENTE_S:
        return None
    m = _CORRECAO.match(texto or "")
    if not m or len(m.group(1).strip()) < 2:
        return None
    resposta = m.group(1).strip()
    from config import get_config
    titulo = get_config().user_title
    if len(pend) > 2 and pend[2] in DE_COMANDO:
        if rota(resposta) != "conversa" or re.match(r"(?:era\s+)?(?:pra|para)\b", resposta, re.I):
            return None                          # "o certo é abrir o VS Code": pedido (extras/correcoes.py)
        _trava_pendente.pop(sessao or "", None)
        # prometer "da proxima vez respondo assim" seria mentira: o comando vem antes
        return (f"Isso eu consulto na hora, {titulo}, então não guardo uma resposta fixa. "
                "Se eu entendi errado o pedido, diga \"era para\" e o que fazer.")
    _trava_pendente.pop(sessao or "", None)
    if _e_segredo(pend[0], resposta):
        return f"Não guardo senhas nem dados de cartão, {titulo}. Use um gerenciador de senhas."
    resposta = resposta[0].upper() + resposta[1:]
    c = _conn()
    try:
        antigos = [i for (i,) in c.execute("SELECT id FROM conhecimento WHERE ativo = 1 AND chave = ?", (chave(pend[0]),))]
    finally:
        c.close()
    novo = aprender(pend[0], resposta, "usuario")
    if not novo:
        return None

    def _voltar() -> str:
        mudar_ativos("conhecimento", antigos, [novo])
        return f"Desfeito, {titulo}: não uso mais essa resposta."
    voltas[sessao or ""] = _voltar
    return f"Aprendido, {titulo}. Da próxima vez respondo assim."


def conferir() -> list[dict]:
    """As respostas que o Senhor ensinou, como casos da prova da noite."""
    c = _conn()
    try:
        linhas = c.execute("SELECT pergunta, resposta FROM conhecimento WHERE ativo = 1 AND origem = 'usuario' ORDER BY id").fetchall()
    finally:
        c.close()
    casos = []
    for pergunta, resposta in linhas:
        falhas = []
        achada = _mesma_frase(pergunta)
        if not achada or achada["resposta"] != resposta:
            falhas.append("a resposta ensinada não é mais encontrada")
        r = rota(pergunta)
        if r.startswith(("comando", "v6")):
            falhas.append(f"um comando responde antes ({r})")
        casos.append({"id": f"resposta ensinada “{pergunta[:60]}”", "cat": "correcao", "pergunta": pergunta,
                      "resposta": (achada or {}).get("resposta", ""), "ok": not falhas, "falhas": falhas})
    return casos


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
