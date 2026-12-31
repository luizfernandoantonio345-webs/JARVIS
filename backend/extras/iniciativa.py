"""Iniciativa: a Sexta-Feira avisa antes de o Senhor pedir, com uma oferta pronta.

    "Senhor, entrevista na Acme em 1 hora. Quer revisar JWT?"
    "sim" / "agora não" / "não" / "não me avisa mais disso"
    "tem algo que eu deveria saber?"    "desliga as sugestões"

As fontes estao em _iniciativa/regras.py; aqui fica a educacao: poucas por dia,
nunca de noite nem no meio de uma conversa, sem repetir, e aprendendo com a recusa.
JARVIS_INICIATIVA=0 desliga tudo.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from datetime import datetime

import extras
from extras._iniciativa import regras
from extras._iniciativa.regras import TIPOS, Oferta, Sugestao
from services import lembretes as lb
from services.ferramentas import _norm

log = logging.getLogger("jarvis.iniciativa")

NOME = "iniciativa"
VALE_S = 300                 # o "sim" vale por 5 minutos
DISSO_S = 3600               # "não me avisa mais disso" vale por 1 hora
CONVERSA_S = 180             # sem falar com ela ha 3 minutos: a conversa acabou
ADIA_S = 7200
ENTRE_S = 3600               # entre uma sugestao e outra (compromisso nao espera)
LENTAS_S = 1800              # de quanto em quanto tempo le notas, estudo e disco
RECUSAS = 3
_PROVA = "prova-"

_agora = time.time           # os testes trocam
_estado: dict = {"conversa": 0.0, "lentas": 0.0}
_oferta: dict = {}           # a sugestao que espera resposta
_assunto: dict[str, tuple[float, int]] = {}      # sessao -> (quando, palavras) da ultima mensagem


def ligado() -> bool:
    return os.getenv("JARVIS_INICIATIVA", "1").strip().lower() not in ("0", "false", "off", "nao", "não")


def _maximo() -> int:
    try:
        return max(0, int(os.getenv("JARVIS_INICIATIVA_MAX", "3")))
    except ValueError:
        return 3


def _silencio(agora: float) -> bool:
    m = re.fullmatch(r"\s*(\d{1,2})\s*h?\s*-\s*(\d{1,2})\s*h?\s*", os.getenv("JARVIS_INICIATIVA_SILENCIO", ""))
    ini, fim = (int(m[1]), int(m[2])) if m else (22, 8)
    h = regras.hora_do_dia(agora)
    return ini <= h < fim if ini <= fim else h >= ini or h < fim


# ── O que fica guardado ──────────────────────────────────────────────────────

def _banco():
    return extras.banco(
        "iniciativa",
        "CREATE TABLE IF NOT EXISTS envios (id INTEGER PRIMARY KEY, tipo TEXT, chave TEXT, ts REAL, volta REAL, pedida INTEGER)",
        "CREATE TABLE IF NOT EXISTS tipos (tipo TEXT PRIMARY KEY, recusas INTEGER NOT NULL DEFAULT 0, calado INTEGER NOT NULL DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS ajustes (nome TEXT PRIMARY KEY, valor REAL)")


def _ajuste(c, nome: str, padrao: float) -> float:
    r = c.execute("SELECT valor FROM ajustes WHERE nome=?", (nome,)).fetchone()
    return r[0] if r else padrao


def _ajustar(nome: str, valor: float) -> None:
    with _banco() as c:
        c.execute("INSERT OR REPLACE INTO ajustes VALUES (?,?)", (nome, valor))


def _calados() -> set[str]:
    with _banco() as c:
        return {t for (t,) in c.execute("SELECT tipo FROM tipos WHERE calado=1")}


def _marcar_tipo(tipo: str, recusas: int, calado: bool) -> None:
    with _banco() as c:
        c.execute("INSERT OR REPLACE INTO tipos VALUES (?,?,?)", (tipo, recusas, int(calado)))


def _anotar_envio(s: Sugestao, agora: float, pedida: bool) -> int:
    with _banco() as c:
        c.execute("DELETE FROM envios WHERE volta < ? AND ts < ?", (agora, agora - 40 * regras.DIA_S))
        return c.execute("INSERT INTO envios (tipo, chave, ts, volta, pedida) VALUES (?,?,?,?,?)",
                         (s.tipo, s.chave, agora, agora + s.espera, int(pedida))).lastrowid


# ── Falar sozinha, com educacao ──────────────────────────────────────────────

def _ocupado(agora: float) -> bool:
    """Conversa em andamento, revisao aberta ou lembrete que acabou de tocar."""
    from services import revisao
    if agora - max(_estado["conversa"], lb._disparado.get("ts", 0.0)) < CONVERSA_S or _esperando(agora):
        return True
    from extras import rotinas
    from services import agir
    if any(p["ate"] > time.time() for p in [*list(agir._pendentes.values()), rotinas._esperando] if p):
        return True                              # ja ha uma pergunta esperando o "sim" dele
    return any(agora - s["ts"] < revisao.DURACAO_MAX_S for s in revisao._sessoes.values())


def _cabe(c, s: Sugestao, agora: float) -> bool:
    if c.execute("SELECT 1 FROM tipos WHERE tipo=? AND calado=1", (s.tipo,)).fetchone():
        return False
    # o ultimo envio manda: "agora não" encurta a espera dele para 2 h
    r = c.execute("SELECT volta FROM envios WHERE chave=? ORDER BY id DESC LIMIT 1", (s.chave,)).fetchone()
    if r and r[0] > agora:
        return False
    meia_noite = datetime.fromtimestamp(agora).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    n, ultimo = c.execute("SELECT count(*), max(ts) FROM envios WHERE pedida=0 AND ts>=?", (meia_noite,)).fetchone()
    if s.tipo == "compromisso":
        return n < _maximo()
    # a ultima do dia fica para compromisso: disco cheio nao pode calar uma entrevista
    return (n < min(_maximo(), max(1, _maximo() - 1)) and agora - (ultimo or 0) >= ENTRE_S
            and agora >= _ajuste(c, "pausa", 0))


def passo(agora: float | None = None) -> str | None:
    """Uma volta do laco: fala no maximo uma sugestao e devolve o que falou."""
    agora = agora or _agora()
    if _silencio(agora) or _ocupado(agora):
        return None
    with _banco() as c:
        if not _ajuste(c, "ligadas", 1):
            return None
    lentas = agora - _estado["lentas"] >= LENTAS_S
    if lentas:
        _estado["lentas"] = agora
    lista = regras.coletar(agora, lentas=lentas)
    with _banco() as c:
        s = next((s for s in lista if _cabe(c, s, agora)), None)
    if not s:
        return None
    oferta = _preparar(s)
    texto = f"Senhor, {s.texto}" + (f" {oferta.pergunta}" if oferta else "")
    if _ocupado(agora) or not extras.avisar(texto):              # ele pode ter falado enquanto ela lia as notas
        return None
    _guardar_oferta(s, oferta, agora, _anotar_envio(s, agora, False), pedida=False)
    log.info("[INICIATIVA] sugestao de %s", s.tipo)
    return texto


def _preparar(s: Sugestao) -> Oferta | None:
    try:
        return s.preparar()
    except Exception as e:
        log.warning("[INICIATIVA] oferta de %s: %s", s.tipo, e)
        return None


def _guardar_oferta(s: Sugestao, oferta: Oferta | None, agora: float, envio: int, pedida: bool) -> None:
    _oferta.clear()
    _oferta.update(tipo=s.tipo, oferta=oferta, ts=agora, envio=envio, pedida=pedida, aberta=True)


def _esperando(agora: float) -> bool:
    return bool(_oferta.get("aberta")) and agora - _oferta["ts"] <= VALE_S


async def laco():
    await asyncio.sleep(90)                      # depois do modelo, da voz e do indice das notas
    while True:
        try:
            await asyncio.to_thread(passo)
        except Exception as e:
            log.warning("[INICIATIVA] %s", e)
        await asyncio.sleep(60)


# ── Entender a resposta e os pedidos ─────────────────────────────────────────

_CHAMADO = re.compile(r"^(?:(?:ei|ok|oi|hey) )?(?:friday|jarvis)\b[ ,.:!]*")
_FIM = r"(?: (?:por favor|obrigado|valeu|senhora|friday|jarvis))*"
_SIM = re.compile(r"(?:sim|quero|pode|claro|ok|bora|vamos|aceito|com certeza|manda|beleza|por favor)"
                  r"(?: (?:sim|quero|pode|ser|claro|bora|vamos|mostrar|revisar|ver))*" + _FIM)
_NAO = re.compile(r"(?:nao|hoje nao|dispenso|deixa(?: pra la)?|nem precisa|esquece)(?: (?:quero|precisa|obrigado))*" + _FIM)
_AGORA_NAO = re.compile(r"(?:nao )?(?:agora nao|nao agora|depois|mais tarde|daqui a pouco|outra hora)(?: (?:eu vejo|a gente ve))?" + _FIM)
_CALA = re.compile(r"(?:nao (?:precisa )?(?:me )?(?:avis\w+|suger\w+|sugir\w+|fal\w+|lembr\w+)(?: mais)? (?:mais )?(?:disso|isso|sobre isso)(?: mais)?|"
                   r"(?:para|pare|chega) de (?:me )?(?:avisar|sugerir|falar|lembrar) (?:disso|isso|sobre isso)|"
                   r"nao quero mais (?:saber disso|esse aviso|essa sugestao|esse tipo de (?:aviso|sugestao)))" + _FIM)
_CHAVE = re.compile(r"(?P<acao>desliga|desligar|desative|desativa|desativar|para com|pare com|liga|ligar|ative|ativa|ativar|religa|volta com)"
                    r" (?:as |suas |as suas |com as )?sugestoes(?: (?:de|do|da|sobre) (?P<tipo>compromisso|prazo|bateria|estudo|projeto|disco)s?(?: parados?)?)?" + _FIM)
_PERGUNTA = re.compile(
    r"(?:(?:tem|ha|existe) (?:algo|alguma coisa|mais algo|mais alguma coisa)(?: importante)? que eu (?:deva|devia|deveria|preciso|precise|precisava) saber"
    r"|o que (?:e que )?eu (?:deveria|devia|preciso) saber (?:hoje|agora)"
    r"|(?:quais (?:sao )?|me (?:da|de|mostra) |mostra |ver )(?:as |suas |as suas |tuas )?sugestoes(?: (?:de|para|pra) (?:hoje|agora))"
    r"|o que (?:voce|vc|tu) (?:me )?(?:sugere|recomenda) (?:(?:pra|para) (?:mim|hoje|agora)|hoje|agora))(?: (?:hoje|agora))?" + _FIM)
# sem "hoje" nem "pra mim", depois de um assunto, e sobre o assunto
_PERGUNTA_SOLTA = re.compile(r"(?:o que (?:voce|vc|tu) (?:me )?(?:sugere|recomenda)|(?:voce )?tem (?:alguma|uma) sugestao)" + _FIM)


def _limpa(pergunta: str) -> str:
    if len(pergunta) > 120:
        return ""
    t = re.sub(r"\s+", " ", re.sub(r"[.,!?;:]+", " ", _norm(pergunta))).strip()
    return _CHAMADO.sub("", t).strip()


def _resposta(t: str, agora: float) -> str:
    """sim | nao | adia | "" a sugestao aberta. Lembrete que tocou depois dela fica com a resposta."""
    if not t or not _esperando(agora) or lb._disparado.get("ts", 0.0) > _oferta["ts"]:
        return ""
    if _AGORA_NAO.fullmatch(t):
        return "adia"
    if _NAO.fullmatch(t):
        return "nao"
    return "sim" if _oferta["oferta"] and _SIM.fullmatch(t) else ""


def _e_minha(sessao: str) -> bool:
    from services import agir
    return agir.ultima_pergunta(sessao) in ("iniciativa", "")


def traduzir(pergunta: str, sessao: str) -> str | None:
    """O "sim" vira o pedido oferecido, que segue o caminho normal da conversa."""
    if (sessao or "").startswith(_PROVA):
        return None
    agora = _agora()
    _estado["conversa"] = agora
    t = _limpa(pergunta)
    r = _resposta(t, agora) if _e_minha(sessao) else ""
    if r == "sim" and _oferta["oferta"].pedido:
        _aceitar()
        return _oferta["oferta"].pedido
    if not r and not any(rx.fullmatch(t) for rx in (_PERGUNTA_SOLTA, _PERGUNTA, _CHAVE, _CALA)):
        if _oferta:
            _oferta["aberta"] = False            # mudou de assunto: o "sim" de depois nao vale
        _assunto[sessao] = (agora, len(t.split()) if t else 99)
    return None


def depois(pergunta: str, resposta: str, sessao: str) -> None:
    _estado["conversa"] = _agora()               # resposta longa: a conversa acabou agora, nao na pergunta


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if (sessao or "").startswith(_PROVA):
        return None
    t, agora = _limpa(pergunta), _agora()
    if not t:
        return None
    if (m := _CHAVE.fullmatch(t)):
        return (_ligar_desligar(m["acao"], m["tipo"]),) * 2
    if _CALA.fullmatch(t) and _oferta and agora - _oferta["ts"] <= DISSO_S and lb._disparado.get("ts", 0.0) <= _oferta["ts"]:
        _oferta["aberta"] = False
        return (_calar(_oferta["tipo"]),) * 2
    r = _resposta(t, agora) if _e_minha(sessao) else ""
    if r:
        return _responder_oferta(r, agora, sessao)
    if _PERGUNTA.fullmatch(t) or (_PERGUNTA_SOLTA.fullmatch(t) and not _falando_de_algo(sessao, agora)):
        return _mostrar(agora)
    return None


def _falando_de_algo(sessao: str, agora: float) -> bool:
    ts, n = _assunto.get(sessao, (0.0, 0))
    return agora - ts < CONVERSA_S and n > 3     # "bom dia" nao e assunto


# ── Responder ────────────────────────────────────────────────────────────────

def _aceitar() -> None:
    _oferta["aberta"] = False
    _marcar_tipo(_oferta["tipo"], 0, _oferta["tipo"] in _calados())


def _calar(tipo: str) -> str:
    _marcar_tipo(tipo, 0, True)
    return (f"Certo, senhor. Não dou mais sugestões de {TIPOS[tipo]}. "
            f"Para voltar, diga: liga as sugestões de {tipo}.")


def _responder_oferta(r: str, agora: float, sessao: str) -> tuple[str, str]:
    tipo = _oferta["tipo"]
    if r == "sim":
        from services import agir
        _aceitar()
        nome, args = _oferta["oferta"].ferramenta
        return agir.uma(nome, args, sessao)
    _oferta["aberta"] = False
    if _oferta["pedida"]:                        # foi ele quem perguntou: recusar a oferta nao e reclamar do aviso
        return ("Tudo bem, senhor.",) * 2
    if r == "adia":
        with _banco() as c:
            c.execute("UPDATE envios SET volta=? WHERE id=?", (agora + ADIA_S, _oferta["envio"]))
        _ajustar("pausa", agora + ADIA_S)
        if tipo == "compromisso":
            return ("Tudo bem, senhor. O lembrete toca na hora.",) * 2
        return ("Tudo bem, senhor. Volto a falar disso em 2 horas, se ainda fizer sentido.",) * 2
    with _banco() as c:
        n = (c.execute("SELECT recusas FROM tipos WHERE tipo=?", (tipo,)).fetchone() or (0,))[0] + 1
    if n >= RECUSAS:
        return (_calar(tipo),) * 2
    _marcar_tipo(tipo, n, False)
    return ("Tudo bem, senhor.",) * 2


def _ligar_desligar(acao: str, tipo: str | None) -> str:
    ligar = not acao.startswith(("des", "par"))
    if tipo:
        if not ligar:
            return _calar(tipo)
        _marcar_tipo(tipo, 0, False)
        with _banco() as c:
            geral = _ajuste(c, "ligadas", 1)
        return f"Sugestões de {TIPOS[tipo]} ligadas, senhor." + ("" if geral else " As sugestões em geral seguem desligadas: diga “liga as sugestões”.")
    _ajustar("ligadas", int(ligar))
    if not ligar:
        _oferta.clear()
        return "Sugestões desligadas, senhor. Os lembretes continuam tocando. Para voltar, diga: liga as sugestões."
    _ajustar("pausa", 0)
    fora = ", ".join(TIPOS[t] for t in sorted(_calados()) if t in TIPOS)
    return "Sugestões ligadas, senhor." + (f" Continuam caladas as de {fora}, como o senhor pediu." if fora else "")


def _mostrar(agora: float) -> tuple[str, str]:
    calados = _calados()
    lista = [s for s in regras.coletar(agora, pedida=True) if s.tipo not in calados][:5]
    if not lista:
        return ("Nada que precise da sua atenção agora, senhor.",) * 2
    ofertas = [_preparar(s) for s in lista]
    i = next((i for i, o in enumerate(ofertas) if o), 0)
    for n, s in enumerate(lista):
        # ver agora o compromisso da tarde nao dispensa o aviso de 1 hora antes
        envio = _anotar_envio(s, agora, True) if s.tipo != "compromisso" else 0
        if n == i:
            _guardar_oferta(s, ofertas[i], agora, envio, pedida=True)
    pergunta = f" {ofertas[i].pergunta}" if ofertas[i] else ""
    if len(lista) == 1:
        return (_frase(lista[0].texto) + pergunta,) * 2
    if pergunta and i != 0:
        pergunta = f" Sobre {TIPOS[lista[i].tipo]}: {ofertas[i].pergunta}"
    elif pergunta:
        pergunta = f" Sobre o primeiro: {ofertas[i].pergunta}"
    card = "\n".join(f"- {_frase(s.texto)}" for s in lista) + (f"\n\n{pergunta.strip()}" if pergunta else "")
    return card, f"{len(lista)} coisas, senhor. " + " ".join(_frase(s.texto) for s in lista[:3]) + pergunta


def _frase(texto: str) -> str:
    return texto[:1].upper() + texto[1:]
