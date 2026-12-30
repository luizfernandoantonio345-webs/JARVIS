"""Pedido grande em etapas: monta o plano, mostra, espera o "sim" e executa.

    "prepara minha entrevista de sexta: marca revisão amanhã às 19h, separa meu
     currículo e anota levar o portfólio"

Entra por services/agir.py (cabe -> conduzir), no lugar das rodadas de sempre.
A execucao corre numa thread: a tela fecha a conexao quando chega outra frase
("em que etapa está?"), e o plano nao pode morrer por isso; ai o fim vira aviso.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from typing import Iterator

from services import agir, ferramentas as fx

from ._planejar import executar, montar, portao
from ._planejar.montar import Plano, descrever

NOME = "planejar"
log = logging.getLogger("jarvis.planejar")

SEGUIR = "Pode seguir com o plano."
LEMBRA_S = 1800                     # por quanto tempo "como ficou o plano?" ainda fala do ultimo
_MAX_PLANOS = 50
_planos: dict[str, Plano] = {}
_fim: dict[str, float] = {}
_aprovados: dict[str, tuple[Plano, float]] = {}
_trava = threading.RLock()

_PLANO = r"(?:o |esse |este |meu )?plano"
_SEGUE = re.compile(rf"(?:sim |ok |isso )?(?:pode |vamos )?(?:segu(?:e|ir)|segue em frente|continua|continuar|prossegu(?:e|ir)|execut(?:a|ar)|vai em frente|manda ver)"
                    rf"(?: (?:com )?{_PLANO})?(?: (?:senhora?|friday|por favor))*|(?:sim )?(?:pode|quero) (?:fazer|sim)(?: {_PLANO})?")
_PARA = re.compile(rf"(?:para|pare|parar|pode parar|cancela|cancele|interrompe|interrompa|suspende|aborta|esquece|larga)(?: com)? {_PLANO}(?: agora| ai| por favor)?")
_DESFAZ = re.compile(rf"(?:desfaz|desfaca|desfazer|volta|reverte)(?: tudo| {_PLANO}(?: inteiro| todo)?)?(?: por favor)?")
_STATUS = re.compile(rf"(?:em|n[ae]) (?:que|qual) (?:etapa|passo|parte) (?:(?:do|desse) plano )?(?:(?:voce |vc |{_PLANO} |a gente )?(?:esta|ta|estamos|parou|anda))?(?: agora)?|"
                     rf"(?:em )?que etapa (?:e essa|esta agora)|(?:como|a quantas) (?:esta|anda|vai|ficou) {_PLANO}|(?:status|andamento) do plano|"
                     r"(?:quanto|o que) falta (?:pro|para o|do|no) plano|(?:ja )?terminou o plano")


def _limpo(mensagem: str) -> str:
    return fx._norm(agir._sem_nome(fx._norm(mensagem)).replace(",", " ")).strip(" .!?")


def _plano(sessao: str) -> Plano | None:
    """O desta conversa; ou o que esta rodando em outra (pediu na tela, falou no microfone)."""
    p = _planos.get(sessao)
    if p and p.estado not in ("rodando", "esperando") and time.time() - _fim.get(sessao, 0) > LEMBRA_S:
        p = None
    if p and p.estado == "rodando":
        return p
    return next((x for x in list(_planos.values()) if x.estado == "rodando"), p)


# ── Ganchos da conversa ──────────────────────────────────────────────────────

def cabe(mensagem: str) -> bool:
    """Este pedido vai pelo plano? (services/agir.composto e agir.agir)"""
    return mensagem == SEGUIR or portao.grande(mensagem)


def traduzir(pergunta: str, sessao: str) -> str | None:
    """O "sim" ja aceito vira um pedido, para as etapas aparecerem na tela."""
    dado = _aprovados.get(sessao)
    if not dado:
        return None
    if time.time() - dado[1] > 5 or not _e_sim(_limpo(pergunta)):
        _aprovados.pop(sessao, None)
        return None
    return SEGUIR


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    p = _plano(sessao)
    if p and p.estado == "rodando" and p.sessao == sessao:
        p.solto = True                            # outra frase na mesma conversa: a tela largou a resposta do plano
    t = _limpo(pergunta)
    if len(t) > 80:
        return None
    if _STATUS.fullmatch(t):
        return _andamento(p) if p else None
    if _PARA.fullmatch(t):
        return _parar(p)
    if _DESFAZ.fullmatch(t):
        return _desfazer(p, "plano" in t)
    if "plano" in t and _SEGUE.fullmatch(t) and sessao not in _aprovados:
        return ("Não tenho plano esperando, senhor. Me diga o que fazer que eu monto um.",) * 2
    return None


def _e_sim(t: str) -> bool:
    return bool(agir._SIM.match(t) or _SEGUE.fullmatch(t))


def _andamento(p: Plano) -> tuple[str, str]:
    total = len(p.etapas)
    feitas = sum(e.estado == "feita" for e in p.etapas)
    if p.estado == "rodando":
        n = next((i for i, e in enumerate(p.etapas, 1) if e.estado in ("fazendo", "espera")), total)
        r = f"Estou na etapa {n} de {total}, senhor: {montar._verbo(p.etapas[n - 1].ferramenta.rotulo).lower()}."
    elif p.estado == "esperando" and _espera_o_sim(p):
        r = f"O plano de {total} etapas ainda não começou, senhor. Posso seguir?"
    elif p.estado in ("cancelado", "esperando"):
        r = "Esse plano não foi feito, senhor."
    else:
        r = f"O plano {'parou' if p.estado == 'parado' else 'terminou'}: {feitas} de {total} etapas feitas, senhor."
    linhas = [f"{n}. {descrever(e)}: {executar._ROTULO.get(e.estado, 'fazendo agora')}" for n, e in enumerate(p.etapas, 1)]
    return r + "\n\n" + "\n".join(linhas), r


def _parar(p: Plano | None) -> tuple[str, str]:
    if p and p.estado == "rodando":
        p.parar = True
        return ("Certo, senhor. Termino a etapa em andamento e paro.",) * 2
    return ("Não há plano em andamento, senhor.",) * 2


def _desfazer(p: Plano | None, falou_plano: bool) -> tuple[str, str] | None:
    if p and p.estado == "rodando":
        p.parar = p.desfazer = True
        return ("Paro o plano na etapa em andamento e volto o que já foi feito, senhor.",) * 2
    if not falou_plano:
        return None                               # "desfaz" comum: a ultima acao, que ja e o plano inteiro
    from services import command_agent as ca
    voltas = [f.r.desfazer for f in p.feitas if f.acao and f.r.desfazer] if p else []
    if not voltas or p.desfeito:
        return ("Não há plano para desfazer, senhor.",) * 2
    ultimo = (ca._DESFAZER or {}).get("dados")
    if isinstance(ultimo, list) and all(v in ultimo for v in voltas):
        return (ca._x_desfazer(),) * 2
    return (ca._desfazer({"tipo": "ferramentas", "dados": voltas}),) * 2


# ── A pergunta e o "sim" ─────────────────────────────────────────────────────

def _pergunta(p: Plano) -> tuple[str, str]:
    linhas = [f"{n}. {descrever(e)}" for n, e in enumerate(p.etapas, 1)]
    falta = montar.sem_hora(p)
    card = f"Dividi em {len(p.etapas)} etapa{'s' if len(p.etapas) > 1 else ''}, senhor:\n" + "\n".join(linhas)
    fala = f"O plano tem {len(p.etapas)} etapa{'s' if len(p.etapas) > 1 else ''}: " + "; ".join(
        montar._verbo(e.ferramenta.rotulo).lower() for e in p.etapas) + "."
    if p.fora:
        aviso = "Ficou de fora: " + "; ".join(p.fora) + "."
        card, fala = f"{card}\n\n{aviso}", f"{fala} {aviso}"
    q = "Posso seguir, senhor?"
    if falta:
        nomes = ", ".join(f"“{i.get('texto')}”" for i in falta[:4])
        so_isso = montar.quantas(p) == len(falta)
        q = f"Qual o horário de {nomes}{'?' if so_isso else ', ou posso seguir com o resto, senhor?'}"
    return f"{card}\n\n{q}", f"{fala} {q}"


def _guardar(p: Plano) -> None:
    with _trava:
        for s in [s for s, x in _planos.items() if x.estado not in ("rodando", "esperando")][:max(0, len(_planos) - _MAX_PLANOS)]:
            _planos.pop(s, None)
        _planos[p.sessao] = p


def _esperar(p: Plano) -> None:
    agir._pendentes[p.sessao] = {"plano": p, "chamadas": [], "ate": time.time() + agir.CONFIRMA_S}


def _espera_o_sim(p: Plano) -> bool:
    x = agir._pendentes.get(p.sessao) or {}
    return x.get("plano") is p and time.time() <= x["ate"]


def _so_horario(mensagem: str) -> tuple[str, str] | None:
    """"amanha as 19h" -> (dia, hora). Qualquer outra coisa na frase: None."""
    t = _limpo(mensagem)
    h = agir._HORA_DITA.search(t)
    if not h:
        return None
    dia = agir._DIA_DITO.search(t)
    resto = agir._DIA_DITO.sub(" ", agir._HORA_DITA.sub(" ", t))
    if re.sub(r"\b(?:pode ser|marca|coloca|e|para|pra|todos?|todas?|tudo|sempre|as|na|no)\b|[ ,.]", "", resto):
        return None
    return (dia.group(0) if dia else ""), re.sub(r"^(?=\d)", "as ", h.group(0))


def _completar(p: Plano, mensagem: str) -> bool:
    dito = _so_horario(mensagem)
    faltam = montar.sem_hora(p)
    if not dito or not faltam:
        return False
    for i in faltam:
        tinha = agir._DIA_DITO.search(fx._norm(str(i.get("quando") or "")))
        i["quando"] = agir._bonito(f"{dito[0] or (tinha.group(0) if tinha else '')} {dito[1]}")
    return True


def confirmar(mensagem: str, sessao: str, p: Plano) -> tuple[str, str] | None:
    """Resposta a "Posso seguir?" (services/agir.responder_confirmacao)."""
    t = _limpo(mensagem)
    if _STATUS.fullmatch(t):
        return None                               # so perguntou: o plano continua esperando
    if agir._NAO.match(t) or _PARA.fullmatch(t):
        _largar(p)
        return ("Tudo bem, não fiz nada.",) * 2
    if _completar(p, mensagem):
        _esperar(p)
        return _pergunta(p)
    if not _e_sim(t):
        _largar(p)                                # mudou de assunto
        return None
    if montar.quantas(p) == len(montar.sem_hora(p)):
        _esperar(p)
        return ("Preciso do horário para marcar, senhor. Que horas?",) * 2
    agir._pendentes.pop(sessao, None)
    for i in montar.sem_hora(p):                  # "segue com o resto"
        p.fora.append(f"“{i.get('texto')}” (sem horário)")
        for e in p.etapas:
            if e.nome == "criar_lembretes" and i in (e.args.get("itens") or []):
                e.args["itens"].remove(i)
    if t == "isso mesmo":                         # o caderno le essa frase como elogio e ela nao chegaria ao plano
        return _ate_o_fim(p)
    _aprovados[sessao] = (p, time.time())
    return None


def _largar(p: Plano) -> None:
    agir._pendentes.pop(p.sessao, None)
    p.estado = "cancelado"
    _fim[p.sessao] = time.time()


# ── Montar e executar ────────────────────────────────────────────────────────

def conduzir(mensagem: str, sessao: str, simular: bool = False) -> Iterator[dict]:
    """Gerador com os passos; devolve agir.Saida, ou None para o caminho normal."""
    if mensagem == SEGUIR:
        p, _ = _aprovados.pop(sessao, (None, 0))
        return (yield from _executar(p)) if p else None
    atual = _planos.get(sessao)
    if atual and atual.estado == "rodando" and not simular:
        r, _ = _andamento(atual)
        aviso = "Ainda estou no plano anterior. Diga “para o plano” ou espere eu terminar."
        return agir.Saida(f"{aviso}\n\n{r}", aviso)
    yield {"type": "step", "id": "plano", "estado": "ativo", "texto": "Montando o plano"}
    p = montar.montar(mensagem, sessao)
    n = len(p.etapas) if p else 0
    yield {"type": "step", "id": "plano", "estado": "ok", "texto": f"Plano com {n} etapa{'s' if n > 1 else ''}" if p else "Pedido lido"}
    if p is None:
        return None
    if simular:
        return agir.Saida(*executar.rodar(p, lambda ev: None, simular=True), p.feitas)
    _guardar(p)
    if montar.quantas(p) >= 3 or montar.sem_hora(p):
        _esperar(p)
        return agir.Saida(*_pergunta(p))
    return (yield from _executar(p))


def _terminar(p: Plano, emitir) -> tuple[str, str]:
    try:
        r = executar.rodar(p, emitir)
    except Exception as e:
        log.exception("[PLANO] quebrou")
        p.estado = "parado"
        feitas = sum(x.estado == "feita" for x in p.etapas)
        r = (f"O plano parou com um erro ({type(e).__name__}); fiz {feitas} de {len(p.etapas)} etapas, senhor.",) * 2
    _fim[p.sessao] = time.time()
    return r


def _ate_o_fim(p: Plano) -> tuple[str, str]:
    return _terminar(p, lambda ev: None)


def _executar(p: Plano) -> Iterator[dict]:
    fila: queue.Queue = queue.Queue()
    p.estado = "rodando"

    def trabalho():
        r = _terminar(p, fila.put)
        fila.put(r)
        if p.solto:
            _contar_depois(p, r)
    threading.Thread(target=trabalho, name="plano", daemon=True).start()
    try:
        while isinstance(ev := fila.get(), dict):
            yield ev
    except GeneratorExit:
        p.solto = True
        raise
    return agir.Saida(*ev, p.feitas)


def _contar_depois(p: Plano, r: tuple[str, str]) -> None:
    """A tela foi atender outra frase: o resultado chega como aviso e fica no historico."""
    import extras
    extras.avisar(r[1])
    try:
        from services import chat_service as cs
        cs._persist_response(p.sessao, p.pedido, r[0], action="acao")
    except Exception as e:
        log.warning("[PLANO] historico: %s", e)
