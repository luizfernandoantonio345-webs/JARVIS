"""
Revisao falada com perguntas (docs/v6/ROADMAP.md, item 8).

"Friday, comecar a revisao" -> tres perguntas do tema estudado hoje (lido dos
lembretes "estudar ...: tema"); as que o Senhor errou antes vem primeiro.
Cada resposta e corrigida por palavras-chave (sem modelo: rapido e previsivel)
e a pergunta entra na repeticao espacada (caixas de Leitner): errou -> volta
amanha; acertou -> o intervalo dobra (1, 2, 4, 8... dias).

Durante a revisao, qualquer fala e resposta; "parar"/"chega" encerra e
"nao sei"/"pula" mostra a resposta certa.
"""
from __future__ import annotations

import json
import random
import re
import time
from datetime import datetime
from pathlib import Path

from services import lembretes

BANCO = Path(__file__).with_name("revisao_banco.json")
POR_RODADA = 3
DURACAO_MAX_S = 1800        # revisao esquecida aberta nao segura a conversa
CERTO, PARCIAL = 0.6, 0.3

_sessoes: dict[str, dict] = {}
_banco_cache: dict = {}

_INICIAR = re.compile(
    r"\b(?:(?:comeca|comecar|comece|inicia|iniciar|inicie|faz|faca|fazer|vamos|bora|quero)(?: a| uma| minha)? revis\w*"
    r"|revis\w* (?:de|do|da|sobre) (?:hoje|o estudo|estudo|sql|indices?|joins?|transac\w*|apis?|rest|jwt|docker|"
    r"kubernetes|containers?|mensageria|filas?|redis|cache|testes?|git|ci|cd)\b|me (?:faz|faca|faca umas|faz umas) perguntas"
    r"|(?:me )?(?:testa|teste|pergunta|sabatina)(?: \w+)? (?:sobre )?(?:o que eu estudei|meu estudo|o estudo))\b")
_PARAR = re.compile(r"(?:para|parar|pare|chega|sair|encerra|encerrar|cancela|cancelar|termina|terminar)"
                    r"(?: a| com a)?(?: revis\w*)?(?: por hoje)?")
_NAO_SEI = re.compile(r"(?:nao sei|sei la|nao lembro|pula|pular|passa|proxima|nao faco ideia|esqueci)\b.*")


def banco() -> dict:
    mtime = BANCO.stat().st_mtime
    if _banco_cache.get("mtime") != mtime:
        _banco_cache.update(json.loads(BANCO.read_text(encoding="utf-8")), mtime=mtime)
    return _banco_cache


def _conn():
    c = lembretes._conn()
    c.execute("""CREATE TABLE IF NOT EXISTS revisao (
        id TEXT PRIMARY KEY,
        caixa INTEGER NOT NULL DEFAULT 0,
        proxima REAL NOT NULL DEFAULT 0,
        acertos INTEGER NOT NULL DEFAULT 0,
        erros INTEGER NOT NULL DEFAULT 0)""")
    return c


def tema_de(texto: str) -> str | None:
    t = lembretes._norm_txt(texto)
    for chave, info in banco()["temas"].items():
        if any(re.search(rf"\b{re.escape(p)}", t) for p in info["palavras"]):
            return chave
    return None


def tema_de_hoje(agora: datetime | None = None) -> str | None:
    """O tema do estudo de hoje, pelos lembretes "estudar ...: tema"."""
    agora = agora or datetime.now()
    try:
        itens = lembretes._do_dia(agora, lembretes._ativos())
    except Exception:
        return None
    for _, texto in itens:
        if "estud" in lembretes._norm_txt(texto):
            tema = tema_de(texto.split(":", 1)[-1])
            if tema:
                return tema
    return None


def nota(pergunta: dict, resposta: str) -> float:
    t = lembretes._norm_txt(resposta)
    chaves = pergunta["chaves"]
    return sum(1 for rx in chaves if re.search(rx, t)) / len(chaves)


def escolher(tema: str | None, n: int = POR_RODADA, agora: float | None = None) -> list[dict]:
    """Vencidas primeiro (as erradas voltam), depois as nunca vistas do tema, depois as mais fracas."""
    agora = agora or time.time()
    perguntas = banco()["perguntas"]
    with _conn() as c:
        estado = {i: (cx, px) for i, cx, px in c.execute("SELECT id, caixa, proxima FROM revisao")}
    do_tema = [p for p in perguntas if not tema or p["tema"] == tema]
    vencidas = sorted((p for p in perguntas if p["id"] in estado and estado[p["id"]][1] <= agora),
                      key=lambda p: (p["tema"] != tema, estado[p["id"]][0]))
    novas = [p for p in do_tema if p["id"] not in estado]
    random.shuffle(novas)
    fracas = sorted((p for p in do_tema if p["id"] in estado), key=lambda p: estado[p["id"]])
    escolhidas: list[dict] = []
    for p in vencidas + novas + fracas:
        if p not in escolhidas:
            escolhidas.append(p)
        if len(escolhidas) >= n:
            break
    return escolhidas


def _guardar(pid: str, acertou: float, agora: float) -> None:
    with _conn() as c:
        row = c.execute("SELECT caixa FROM revisao WHERE id = ?", (pid,)).fetchone()
        caixa = row[0] if row else 0
        if acertou >= CERTO:
            caixa, dias = caixa + 1, 2 ** caixa
        elif acertou >= PARCIAL:
            dias = 1
        else:
            caixa, dias = 0, 1
        c.execute("INSERT INTO revisao (id, caixa, proxima, acertos, erros) VALUES (?, ?, ?, ?, ?) "
                  "ON CONFLICT(id) DO UPDATE SET caixa = excluded.caixa, proxima = excluded.proxima, "
                  "acertos = acertos + excluded.acertos, erros = erros + excluded.erros",
                  (pid, caixa, agora + dias * 86400 - 3600, int(acertou >= CERTO), int(acertou < CERTO)))


def ativa(sessao: str) -> bool:
    s = _sessoes.get(sessao or "")
    if s and time.time() - s["ts"] > DURACAO_MAX_S:
        _sessoes.pop(sessao, None)
        return False
    return bool(s)


def entender(t: str, sessao: str) -> dict | None:
    t = re.sub(r"^(?:(?:ei|ok|oi)\s+)?(?:friday|jarvis)\b\W*", "", (t or "").strip()).strip(" .!?,")
    if ativa(sessao):
        if _PARAR.fullmatch(t):
            return {"intent": "revisao_parar", "sessao": sessao}
        return {"intent": "revisao_resposta", "sessao": sessao, "texto": t}
    if _INICIAR.search(t):
        return {"intent": "revisao_iniciar", "sessao": sessao, "tema": tema_de(t)}
    return None


def _fala_pergunta(s: dict) -> str:
    return s["fila"][s["i"]]["p"]


def executar(i: dict, agora: float | None = None) -> str:
    agora = agora or time.time()
    sessao = i.get("sessao") or ""
    it = i["intent"]
    if it == "revisao_iniciar":
        tema = i.get("tema") or tema_de_hoje()
        fila = escolher(tema, agora=agora)
        if not fila:
            return "Não tenho perguntas para revisar agora, senhor."
        _sessoes[sessao] = {"fila": fila, "i": 0, "acertos": 0, "ts": agora}
        nome = banco()["temas"][tema]["nome"] if tema else "os temas da semana"
        return (f"Revisão de {nome}, {len(fila)} perguntas. Diga \"não sei\" para ver a resposta "
                f"ou \"parar\" para encerrar. Primeira: {_fala_pergunta(_sessoes[sessao])}")
    s = _sessoes.get(sessao)
    if not s:
        return "Não há revisão em andamento, senhor."
    if it == "revisao_parar":
        _sessoes.pop(sessao, None)
        return f"Revisão encerrada, senhor: {s['acertos']} de {s['i']} certas até aqui."
    p = s["fila"][s["i"]]
    texto = i.get("texto") or ""
    valor = 0.0 if _NAO_SEI.fullmatch(texto) else nota(p, texto)
    _guardar(p["id"], valor, agora)
    s["ts"] = agora
    if valor >= CERTO:
        s["acertos"] += 1
        retorno = "Certo."
    elif valor >= PARCIAL:
        retorno = f"Quase. A resposta completa: {p['r']}"
    else:
        retorno = f"A resposta é: {p['r']}"
    s["i"] += 1
    if s["i"] < len(s["fila"]):
        return f"{retorno} Próxima: {_fala_pergunta(s)}"
    _sessoes.pop(sessao, None)
    erros = len(s["fila"]) - s["acertos"]
    fim = " As que errou voltam amanhã." if erros else " Bom trabalho."
    return f"{retorno} Fim da revisão: {s['acertos']} de {len(s['fila'])} certas.{fim}"
