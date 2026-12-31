"""Freelas: prazos, pagamentos, propostas e cobrancas. Tudo por regra e so neste PC.

    "novo freela: site da Ana, 1500 reais, metade agora, entrega dia 20/01"
        -> repete o que entendeu -> "o valor é 1800" ajusta -> "sim" grava
    "a Ana pagou 750"   "quem está me devendo?"   "quanto recebi esse mês?"
    "muda a entrega da Ana pro dia 25"   "terminei o freela da Ana"
    "faz a proposta pro site da Ana"   "escreve a cobrança da Ana"   "exporta meus freelas"

Nenhum texto daqui passa por modelo: dinheiro e nome de cliente nao saem do PC
e nenhum valor e inventado. JARVIS_FREELAS_AVISOS=0 desliga os avisos de prazo.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import date

import extras
from services.ferramentas import _MES, Resultado, ferramenta

from ._email_agenda.pedido import nfc
from ._freelas import banco as b
from ._freelas import cadastro as cad
from ._freelas import datas as dt
from ._freelas import dinheiro as din
from ._freelas import textos as tx
from ._freelas.banco import Freela
from ._freelas.dinheiro import brl, falado
from utils.texto import plano

log = logging.getLogger("jarvis.freelas")

NOME = "freelas"
PASSO = "Preparando a cobrança"
HISTORICO = "Cuidei da cobrança de um freela; o conteúdo ficou só na tela."
FICHA_S = 600
ESPERA_S = 120
HORAS = (9, 20)                                  # avisa so nesse horario
INTERVALO_S = 600


@dataclass
class Espera:
    """Falta uma resposta: qual freela, ou quanto foi pago."""
    seguir: object                               # funcao(resposta) -> (card, fala)
    opcoes: list[Freela]
    ate: float


_fichas: dict[str, cad.Ficha] = {}
_falta: dict[str, str] = {}
_espera: dict[str, Espera] = {}


def _dizer(t: str, fala: str = "") -> tuple[str, str]:
    return t, fala or t


# ── Ferramentas (so o "sim" e as regras daqui chamam; o modelo nao as ve) ────

_NUNCA = r"(?!)"
_REF = {"freela": {"type": "string"}}


def _do_ref(ref: str) -> Freela:
    m = re.search(r"nº (\d+)\)$", ref)
    f = b.um(int(m.group(1))) if m else None
    if not f or f.estado == "cancelado":
        raise LookupError
    return f


_SUMIU = "Não achei mais esse freela, senhor. Não mudei nada."


def _resto(f: Freela) -> str:
    if not f.saldo:
        return "Está tudo pago."
    _, v, d = f.em_aberto()[0]
    return f"Falta receber {brl(f.saldo)}" + (f"; {'os próximos ' + brl(v) + ' vencem' if v != f.saldo else 'vence'} em {dt.br(d)}." if d else ".")


@ferramenta("freela_novo", "Cadastra o freela que o Senhor acabou de aprovar.", {**_REF, "ficha": {"type": "string"}},
            acao=True, rotulo="Cadastrando o freela", obrigatorios=("ficha",), quando=_NUNCA, confirma=True)
def freela_novo(ficha: str, freela: str = "") -> Resultado:
    sessao = next((s for s, f in _fichas.items() if f.id == ficha and time.time() < f.ate), None)
    if sessao is None:
        return Resultado(False, "Essa ficha não vale mais, senhor. Não cadastrei nada.")
    f = _fichas.pop(sessao)
    pago = cad.pago_de(f)
    i = b.criar(f.cliente, f.projeto, f.valor, f.entrega, f.escopo, cad.parcelas(f), pago)
    g = b.um(i)
    avisos = " Aviso 3 dias antes, 1 dia antes e no dia." if _avisos_ligados() and any(d for *_, d in [(0, g.entrega), *g.em_aberto()]) else ""
    return Resultado(True, f"Freela cadastrado: {g.nome}, {brl(g.valor)}. {_resto(g)}{avisos}", f"Cadastrei o {g.nome}, senhor.{avisos}",
                     lambda: b.descriar(i, 1 if pago else 0))


@ferramenta("freela_recebido", "Registra um pagamento recebido.", {**_REF, "valor": {"type": "string"}, "dia": {"type": "string"}},
            acao=True, rotulo="Registrando o pagamento", obrigatorios=("freela", "valor", "dia"), quando=_NUNCA, nivel="avisa")
def freela_recebido(freela: str, valor: str, dia: str) -> Resultado:
    try:
        f = _do_ref(freela)
    except LookupError:
        return Resultado(False, _SUMIU)
    v = din.centavos(valor)
    if not v:
        return Resultado(False, "Não entendi o valor, senhor. Não registrei nada.")
    pid = b.pagar(f.id, v, dt.de_br(dia))
    g = b.um(f.id)
    return Resultado(True, f"Pagamento registrado: {brl(v)} de {g.cliente}, {g.projeto or 'freela'}, em {dia}. {_resto(g)}",
                     f"Registrei {falado(v)} de {g.cliente}, senhor. " + (f"Falta receber {falado(g.saldo)}." if g.saldo else "Está tudo pago."),
                     lambda: b.despagar(pid))


@ferramenta("freela_entrega", "Muda a data de entrega de um freela.", {**_REF, "entrega": {"type": "string"}},
            acao=True, rotulo="Mudando a entrega", obrigatorios=("freela", "entrega"), quando=_NUNCA, nivel="avisa")
def freela_entrega(freela: str, entrega: str) -> Resultado:
    try:
        f = _do_ref(freela)
    except LookupError:
        return Resultado(False, _SUMIU)
    antes, depois = {"entrega": f.entrega.isoformat() if f.entrega else None}, {"entrega": dt.de_br(entrega).isoformat()}
    b.mudar(f.id, antes, depois)
    g = b.um(f.id)
    b.marcar_perto(g)
    era = f" (era {dt.br(f.entrega)})" if f.entrega else ""
    junto = " O pagamento da entrega acompanha a nova data." if any(p.marco != "data" for p in g.parcelas) and g.saldo else ""
    return Resultado(True, f"A entrega do {g.nome} agora é {entrega}{era}.{junto}", "", lambda: b.mudar(f.id, depois, antes))


@ferramenta("freela_terminado", "Marca um freela como terminado.", _REF, acao=True, rotulo="Terminando o freela",
            obrigatorios=("freela",), quando=_NUNCA, nivel="avisa")
def freela_terminado(freela: str) -> Resultado:
    try:
        f = _do_ref(freela)
    except LookupError:
        return Resultado(False, _SUMIU)
    antes, depois = {"estado": "aberto", "terminado": None}, {"estado": "terminado", "terminado": dt.hoje().isoformat()}
    b.mudar(f.id, antes, depois)
    g = b.um(f.id)
    b.marcar_perto(g)
    return Resultado(True, f"Terminado: {g.nome}. {_resto(g)}", "", lambda: b.mudar(f.id, depois, antes))


@ferramenta("freela_cancelar", "Cancela um freela.", _REF, acao=True, rotulo="Cancelando o freela",
            obrigatorios=("freela",), quando=_NUNCA, confirma=True)
def freela_cancelar(freela: str) -> Resultado:
    try:
        f = _do_ref(freela)
    except LookupError:
        return Resultado(False, _SUMIU)
    antes, depois = {"estado": f.estado}, {"estado": "cancelado"}
    b.mudar(f.id, antes, depois)
    return Resultado(True, f"Cancelei o {f.nome}, senhor. O que já foi pago continua nas contas.", "", lambda: b.mudar(f.id, depois, antes))


@ferramenta("freela_escopo", "Guarda o escopo de um freela.", {**_REF, "escopo": {"type": "string"}}, acao=True,
            rotulo="Guardando o escopo", obrigatorios=("freela", "escopo"), quando=_NUNCA, nivel="avisa")
def freela_escopo(freela: str, escopo: str) -> Resultado:
    try:
        f = _do_ref(freela)
    except LookupError:
        return Resultado(False, _SUMIU)
    antes, depois = {"escopo": f.escopo}, {"escopo": escopo[:1000]}
    b.mudar(f.id, antes, depois)
    return Resultado(True, f"Escopo do {f.nome}: {escopo[:1000]}.", "", lambda: b.mudar(f.id, depois, antes))


def _tirar_arquivo(p, conteudo: str) -> None:
    if not p.exists() or p.read_text(encoding="utf-8") != conteudo:
        raise RuntimeError("o arquivo mudou depois, então não apaguei")
    p.unlink()


@ferramenta("freela_proposta", "Escreve a proposta de um freela em arquivo.", _REF, acao=True, rotulo="Escrevendo a proposta",
            obrigatorios=("freela",), quando=_NUNCA, nivel="avisa")
def freela_proposta(freela: str) -> Resultado:
    from services import base_pessoal
    try:
        f = _do_ref(freela)
    except LookupError:
        return Resultado(False, _SUMIU)
    texto, faltas = tx.proposta(f)
    try:
        p = tx.gravar_novo(base_pessoal.pasta_notas() / "Propostas", f"{f.cliente} - {f.projeto or 'freela'}", texto)
    except OSError as e:
        return Resultado(False, f"Não consegui gravar a proposta, senhor: {e.strerror or e}.")
    n = len(faltas)
    return Resultado(True, f"Proposta gravada em {p}\n\nFaltou o senhor preencher: {', '.join(faltas)}.",
                     f"Escrevi a proposta do {f.nome}, senhor. {n} campos ficaram em branco para o senhor preencher.",
                     lambda: _tirar_arquivo(p, texto))


@ferramenta("freelas_exportar", "Exporta os freelas em CSV.", {}, acao=True, rotulo="Exportando os freelas", quando=_NUNCA, nivel="avisa")
def freelas_exportar() -> Resultado:
    from services import base_pessoal
    fs = b.todos(("aberto", "terminado", "cancelado"))
    try:
        p = tx.gravar_novo(base_pessoal.pasta_notas(), f"Freelas {dt.hoje():%d-%m-%Y}", tx.planilha(fs), "utf-8-sig")
    except OSError as e:
        return Resultado(False, f"Não consegui gravar a planilha, senhor: {e.strerror or e}.")
    return Resultado(True, f"{len(fs)} freela{'s' if len(fs) != 1 else ''} em {p}", "Planilha pronta, senhor. O caminho está na tela.")


def _uma(sessao: str, nome: str, **args) -> tuple[str, str]:
    from services import agir
    return agir.uma(nome, args, sessao)


# ── Cadastro ─────────────────────────────────────────────────────────────────

_PEDE = {"cliente": "De quem é esse freela, senhor?", "valor": "Qual é o valor combinado, senhor?"}


def _mostrar(sessao: str, f: cad.Ficha) -> tuple[str, str]:
    """Repete o que entendeu. Numero novo a cada versao: o "sim" vale para a que esta na tela."""
    f.id, f.ate = secrets.token_hex(4), time.time() + FICHA_S
    _fichas[sessao] = f
    _falta.pop(sessao, None)
    erro, f.erro = f.erro, ""
    ps = []
    if not erro and f.valor:
        try:
            ps = cad.parcelas(f)
            if cad.pago_de(f) > f.valor:
                raise ValueError("o que já foi pago passa do valor total")
        except ValueError as e:
            erro = str(e)
    if erro:
        return _dizer(f"Não fechei a ficha, senhor: {erro}. Me diga de novo só essa parte.")
    falta = "cliente" if not f.cliente else "valor" if not f.valor else ""
    if falta:
        _falta[sessao] = falta
        if not (f.projeto or f.cliente or f.valor):
            return _dizer("Me diga o projeto, o cliente, o valor e a entrega, senhor. Por exemplo: "
                          "novo freela: site da Ana, 1500 reais, metade agora, entrega dia 20/01.")
        return _dizer(_PEDE[falta])
    h = dt.hoje()
    molde = Freela(0, f.cliente, f.projeto, f.valor, f.entrega, f.escopo, "aberto", h, None, ps)
    comb = "não informado (vou contar para a entrega)" if ps[0].marco == "indefinido" else "; ".join(
        x.replace(f"em {dt.br(h)}", f"hoje ({dt.br(h)})") for x in tx.parcelas_ditas(molde))
    linhas = [f"- Cliente: {f.cliente}", f"- Projeto: {f.projeto or 'não informado'}", f"- Valor: {brl(f.valor)}", f"- Pagamento: {comb}",
              f"- Entrega: {dt.br(f.entrega) if f.entrega else 'sem prazo'}"]
    linhas += [f"- Já recebido: {brl(cad.pago_de(f))}"] if f.pago else []
    linhas += [f"- Escopo: {f.escopo}"] if f.escopo else []
    notas = [f"Essa data deste ano já passou; entendi {f.entrega.year}."] if f.virou_ano else []
    if f.vezes:
        notas.append("As datas das parcelas são uma por mês" + ("." if f.vezes[1] else ", a partir de hoje, porque o senhor não disse o dia."))
    card = "Entendi assim, senhor:\n" + "\n".join(linhas + notas) + "\n\nPosso cadastrar?"
    fala = (f"{molde.nome}, {falado(f.valor)}, pagamento {comb.replace('R$ ', '')}, entrega {dt.br(f.entrega) if f.entrega else 'sem prazo'}. "
            f"{' '.join(notas)} Posso cadastrar, senhor?")
    extras.confirmar(sessao, "freela_novo", {"freela": f"{molde.nome}, {brl(f.valor)}", "ficha": f.id}, card)
    return card, " ".join(fala.split())


_DESISTE = re.compile(r"(?:nao|cancela|deixa|esquece|nada|melhor nao)(?: (?:pra la|quero|precisa|isso|mais|obrigado|friday|jarvis))*")


def _na_ficha(pergunta: str, t: str, sessao: str) -> tuple[str, str] | None:
    f = _fichas.get(sessao)
    if not f:
        return None
    if time.time() < f.ate:
        if _DESISTE.fullmatch(t):
            del _fichas[sessao]
            return _dizer("Tudo bem, não cadastrei o freela.")
        from services import agir
        if not cad.INICIO.match(t) and (agir._SIM.match(t) or cad.ajustar(f, pergunta, _falta.get(sessao, ""))):
            return _mostrar(sessao, f)
    _fichas.pop(sessao, None)                    # mudou de assunto: um "sim" de depois nao vale
    _falta.pop(sessao, None)
    return None


# ── Qual freela? ─────────────────────────────────────────────────────────────

def _escolher(sessao: str, fs: list[Freela], seguir) -> tuple[str, str]:
    if len(fs) == 1:
        return seguir(fs[0])
    _espera[sessao] = Espera(seguir, fs[:8], time.time() + ESPERA_S)
    return ("Qual deles, senhor?\n" + "\n".join(f"{i}. {f.nome}, {brl(f.valor)}" for i, f in enumerate(fs[:8], 1)),
            "Qual deles, senhor? " + "; ".join(f"{i}, {f.nome}" for i, f in enumerate(fs[:8], 1)) + ".")


_ORDEM = ("primeir", "segund", "terceir", "quart", "quint", "sext", "setim", "oitav")


def _na_espera(t: str, sessao: str) -> tuple[str, str] | None:
    e = _espera.pop(sessao, None)
    if not e or time.time() > e.ate:
        return None
    if _DESISTE.fullmatch(t):
        return _dizer("Tudo bem, não mudei nada.")
    if not e.opcoes:
        return e.seguir(t)
    m = re.fullmatch(rf"(?:e |o |a |numero )*(?:(\d)|({'|'.join(_ORDEM)})[oa])", t)
    n = (int(m.group(1)) if m.group(1) else _ORDEM.index(m.group(2)) + 1) if m else 0
    certos = [e.opcoes[n - 1]] if 0 < n <= len(e.opcoes) else [] if n else b.achar(re.sub(r"^e ", "", t), e.opcoes)
    if len(certos) == 1:
        return e.seguir(certos[0])
    if certos or n:
        _espera[sessao] = e
        return _dizer("Qual deles, senhor? Diga o número.")
    return None


def _alvo(dito: str, t: str, lista: list[Freela]) -> list[Freela] | tuple[str, str] | None:
    """Os freelas do nome dito; uma resposta se ele falou "freela" e nao existe; None se nao e assunto daqui."""
    dito = re.sub(r"^(?:o|a|os|as|do|da|de|meu) ", "", dito.strip())
    if not (b.tokens(dito) - b.GENERICAS):       # "terminei o freela"
        return lista or _dizer("Nenhum freela em aberto, senhor.")
    if (fs := b.achar(dito, lista)):
        return fs
    if not re.search(r"\bfreela", t):
        return None
    nomes = "; ".join(f.nome for f in lista[:8])
    return _dizer(f"Não achei esse freela, senhor. {'Tenho: ' + nomes + '.' if nomes else 'Não há nenhum em aberto.'}")


def _com(sessao: str, alvo, seguir) -> tuple[str, str] | None:
    return _escolher(sessao, alvo, seguir) if isinstance(alvo, list) else alvo


# ── Pagamentos ───────────────────────────────────────────────────────────────

_ORD = r"(?:primeira|segunda|terceira|quarta|quinta|sexta|ultima)"
_QP = (rf"(?:{din.VALOR}|metade|tudo|(?:o )?(?:resto|restante)|o que (?:faltava|devia)|(?:a |uma )?(?:{_ORD} )?parcela|a entrada|(?:as )?(?:\d|duas|tres|quatro) parcelas)")
_NOME_DITO = r"(?P<nome>\w[\w'-]*(?: \w[\w'-]*){0,4}?)"
_PAGOU = re.compile(rf"(?:(?:que|ja|hoje|ontem) )*(?:[oa] )?{_NOME_DITO} (?:ja |finalmente |acabou de )*(?:me )?"
                    rf"(?P<v>pagou|pagar|transferiu|transferir|depositou|depositar|adiantou|mandou|enviou|fez (?:um |o )?pix(?: de)?|pagou um pix de)"
                    rf"(?: (?:pra|para) mim)?(?: (?:os |as )?(?P<q>{_QP}))?(?P<cauda>(?:[ ,].*)?)")
_RECEBI = re.compile(rf"(?:eu )?(?:ja )?(?:recebi|entrou|caiu)(?: (?:um |o )?pix de)? (?P<q>{_QP}) (?:d[aeo] )(?P<resto>.+)")
_MIUDO = re.compile(rf"[ ,]+(?:(?:pra|para) mim|agora(?: ha pouco)?|(?:no|por|pelo|via|de|em) (?:pix|dinheiro|transferencia)|de entrada|adiantado|"
                    rf"(?:(?:d[ao]|pel[ao]|referente a[o]?|em) )?(?:primeira |segunda |terceira |ultima )?parcela|(?P<d>{dt.DATA})|(?:do que )?(?:me )?devia)(?=$|[ ,])")


def _cauda(resto: str, fs: list[Freela]) -> tuple[date, list[Freela]] | None:
    """O que vem depois do valor. "no almoço", "de uber": nao era pagamento de freela."""
    dia, resto = dt.hoje(), f" {resto.strip()}" if resto.strip() else ""
    while (m := _MIUDO.search(resto)):
        if m["d"]:
            dia = dt.ler(m["d"], dt.hoje(), passado=True)
        resto = resto[:m.start()] + resto[m.end():]
    if not resto.strip(" ,"):
        return dia, fs
    m = re.fullmatch(r"[ ,]*(?:d[aeo]|pel[ao]|n[ao]|referente a[o]?) (.+)", resto)
    if not m:
        return None
    ditas = b.tokens(m.group(1)) - b.GENERICAS
    certos = [f for f in fs if ditas <= b.tokens(f"{f.projeto} {f.cliente}")]
    return (dia, certos) if certos else None


def _quanto(q: str, f: Freela) -> int:
    ab = f.em_aberto()
    if "metade" in q:
        return min(f.valor // 2, f.saldo)
    if (m := re.search(r"(\d|duas|tres|quatro) parcelas", q)):
        n = int(m.group(1)) if m.group(1).isdigit() else din.PALAVRAS[m.group(1)]
        return sum(v for _, v, _ in ab[:n])
    if (m := re.search(_ORD, q)) and "parcela" in q:
        n = len(f.parcelas) if m.group() == "ultima" else ("primeira", "segunda", "terceira", "quarta", "quinta", "sexta").index(m.group()) + 1
        return next((v for k, v, _ in ab if k == n), 0)
    if "parcela" in q or "entrada" in q:
        return ab[0][1] if ab else 0
    if re.search(r"tudo|rest|devia|faltava", q):
        return f.saldo
    return din.centavos(q) or 0


def _pagar(sessao: str, fs: list[Freela], q: str, dia: date) -> tuple[str, str]:
    devem = [f for f in fs if f.saldo] or fs

    def seguir(f: Freela) -> tuple[str, str]:
        v = _quanto(q, f)
        if not v:
            return _dizer(f"Isso já está pago no {f.nome}, senhor. {_resto(f)} Não registrei nada.")
        args = {"freela": f.ref, "valor": brl(v), "dia": dt.br(dia)}
        porque = (f"{f.cliente} só devia {brl(f.saldo)}" if f.saldo else f"o {f.nome} já está todo pago") if v > f.saldo else \
            f"já anotei {brl(v)} do {f.nome} em {dt.br(dia)}" if any(p[1:] == (v, dia) for p in f.pagos) else ""
        if porque:
            return extras.confirmar(sessao, "freela_recebido", args, f"Pelas minhas contas, {porque}. Registro mais {brl(v)} mesmo assim, senhor?")
        return _uma(sessao, "freela_recebido", **args)
    return _escolher(sessao, devem, seguir)


def _pagamento(t: str, pergunta: bool, sessao: str) -> tuple[str, str] | None:
    m = _PAGOU.fullmatch(t)
    if m:
        fs = b.achar(m["nome"], b.todos(), so_cliente=True)
        q, cauda = m["q"], m["cauda"]
        if not fs or re.match(r"mand|envi", m["v"]) and q and din.centavos(q) and not din.forte(q):
            return None                          # "a Ana mandou 3 mensagens"
        if pergunta:
            return _detalhes(fs) if not cauda.strip() else None
        if not q:
            if cauda.strip() or not re.match(r"pag", m["v"]):
                return None                      # "a Ana pagou o almoço"
            devem = [f for f in fs if f.saldo]
            if not devem:
                return _detalhes(fs)
            _espera[sessao] = Espera(lambda r: _pagar(sessao, fs, r, dt.hoje()) if re.fullmatch(rf"(?:foi |foram )?(?:{_QP})", r) else None,
                                     [], time.time() + ESPERA_S)
            return _dizer(f"Quanto, senhor? Falta receber {brl(sum(f.saldo for f in devem))}.")
    elif (m := _RECEBI.fullmatch(t)) and not pergunta:
        q, palavras = m["q"], m["resto"].split()
        for k in range(min(5, len(palavras)), 0, -1):
            fs, cauda = b.achar(" ".join(palavras[:k]), b.todos(), so_cliente=True), " ".join(palavras[k:])
            if fs:
                break
        else:
            return None
    else:
        return None
    try:
        r = _cauda(cauda, fs)
    except dt.DataInvalida as e:
        return _dizer(f"Não registrei, senhor: {e}.")
    return _pagar(sessao, r[1], q, r[0]) if r else None


# ── Perguntas ────────────────────────────────────────────────────────────────

_FREELAS = r"(?: (?:de|com|dos|nos)(?: (?:os|meus))? freelas?)?"
_RECEBER = re.compile(rf"quanto (?:e que )?(?:eu )?(?:ainda )?(?:tenho|falta|vou|tem)(?: ainda)?(?: (?:a|pra|para|que))? receber(?: ainda)?{_FREELAS}(?: d[aeo] (?P<nome>.+))?")
_DEVENDO = re.compile(r"quem (?:e que )?(?:ainda )?(?:(?:esta|ta) me devendo|(?:ainda )?me deve|(?:ainda )?nao me pagou|(?:esta|ta) devendo)(?: ainda| dinheiro)*|"
                      r"(?:quais|tem|tenho)(?: algum| alguma)? (?:pagamentos?|parcelas?)(?: (?:de|dos) freelas?)?(?: estao| esta)? (?:atrasad[oa]s?|vencid[oa]s?)")
_DEVE = re.compile(r"(?:quanto (?:e que )?(?:[oa] )?(?P<a>.+?) (?:ainda )?(?:me )?(?:deve|esta devendo|esta me devendo|ja (?:me )?pagou)|(?:[oa] )?(?P<b>.+?) (?:ainda )?(?:me deve|esta me devendo)(?: quanto| algo)?)")
_PERIODO = rf"(?:hoje|ontem|(?:n?esse|n?este|no) mes|(?:n?o )?mes passado|(?:n?esse|n?este|no) ano|(?:n?o )?ano passado|em (?:{'|'.join(_MES)})(?: de \d{{4}})?|ate (?:agora|hoje)|no total)"
_RECEBIDO = re.compile(rf"quanto (?:e que )?(?:eu )?(?:ja )?(?P<v>recebi|faturei|ganhei|entrou)(?P<f1>{_FREELAS})(?: (?P<p>{_PERIODO}))?(?P<f2>{_FREELAS})(?: d[aeo] (?P<nome>.+))?")
_ATRASADOS = re.compile(r"(?:(?:quais|que|tem|tenho|algum|quantos)(?: algum| os| meus)* )?freelas?(?: que)?(?: estao| esta)? atrasad[oa]s?")
_LISTA = re.compile(r"(?:(?:quais(?: sao)?|lista|liste|mostra|mostrar|ver|resumo d|como (?:estao|andam))(?: ?os| todos)*(?: meus)? )?(?:os )?(?:meus )?freelas(?:(?: (?:estao|tao))? (?:em aberto|abertos|ativos|eu tenho|que eu tenho|em andamento))*")
_UM = re.compile(r"(?:como (?:esta|anda|ta)|mostra|detalhes d|status d|quando (?:e|vence) a entrega d|quando (?:e )?(?:que )?(?:eu )?(?:tenho que|preciso|devo|vou) entregar)(?: ?[oa])? ?(?P<nome>freela .+|.+)")
_NENHUM = ("Nenhum freela cadastrado, senhor. Para cadastrar, diga, por exemplo: novo freela: site da Ana, 1500 reais, metade agora, entrega dia 20/01.",
           "O senhor não tem nenhum freela cadastrado.")


def _linha(f: Freela) -> str:
    h, partes = dt.hoje(), [f"{f.nome}: {brl(f.valor)}, recebido {brl(f.pago)}"]
    if f.estado == "terminado":
        partes.append(f"terminado em {dt.br(f.terminado)}")
    elif f.entrega:
        partes.append(f"entrega {dt.br(f.entrega)}" + (f" (atrasado há {_dias((h - f.entrega).days)})" if f.entrega < h else ""))
    else:
        partes.append("sem prazo")
    return ", ".join(partes)


def _dias(n: int) -> str:
    return f"{n} dia{'s' if n != 1 else ''}"


def _detalhes(fs: list[Freela]) -> tuple[str, str]:
    linhas = []
    for f in fs:
        linhas.append(f"{_linha(f)}. {_resto(f)}")
        linhas += [f"- parcela {n}: faltam {brl(v)}" + (f", vence em {dt.br(d)}" if d else ", sem data") for n, v, d in f.em_aberto()]
    falta = sum(f.saldo for f in fs)
    quem = fs[0].nome if len(fs) == 1 else fs[0].cliente
    return "\n".join(linhas), f"{quem}: recebido {falado(sum(f.pago for f in fs))}" + (f", falta {falado(falta)}, senhor." if falta else ", tudo pago, senhor.")


def _a_receber() -> tuple[str, str]:
    fs = [f for f in b.todos() if f.saldo]
    if not fs:
        return _dizer("Nada a receber, senhor: está tudo pago.")
    total, venc = sum(f.saldo for f in fs), sum(v for f in fs for _, v, _ in f.vencidas())
    card = f"O senhor tem {brl(total)} a receber" + (f", {brl(venc)} já vencidos" if venc else "") + ":\n" + "\n".join(
        f"- {f.nome}: {brl(f.saldo)}" for f in fs)
    return card, f"O senhor tem {falado(total)} a receber" + (f", {falado(venc)} já vencidos." if venc else ".")


def _devendo() -> tuple[str, str]:
    h, venc, vem = dt.hoje(), [], []
    for f in b.todos():
        for _, v, d in f.em_aberto():
            if d and d < h:
                venc.append(f"- {f.cliente}: {brl(v)}, venceu em {dt.br(d)}, há {_dias((h - d).days)} ({f.projeto or 'freela'})")
            else:
                quando = "vence hoje" if d == h else f"vence em {dt.br(d)}" if d else "sem data combinada"
                vem.append(f"- {f.cliente}: {brl(v)}, {quando} ({f.projeto or 'freela'})")
    if not venc and not vem:
        return _dizer("Ninguém está devendo ao senhor.")
    card = "\n\n".join(x for x in ("Atrasados:\n" + "\n".join(venc) if venc else "Ninguém está com pagamento atrasado, senhor.",
                                   "Ainda no prazo:\n" + "\n".join(vem) if vem else "") if x)
    nomes = list(dict.fromkeys(f.cliente for f in b.todos() if f.vencidas()))
    total = sum(v for f in b.todos() for _, v, _ in f.vencidas())
    return card, (f"Atrasado, senhor: {', '.join(nomes)}, {falado(total)}." if nomes else "Ninguém está atrasado, senhor.") + (" Os que ainda vão vencer estão na tela." if vem else "")


def _periodo(p: str) -> tuple[date, date, str]:
    h = dt.hoje()
    mes, ano = h.replace(day=1), h.replace(month=1, day=1)
    if not p or re.match(r"ate|no total", p):
        return date.min, h, "até hoje"
    if p in ("hoje", "ontem"):
        d = dt.ler(p, h, passado=True)
        return d, d, p
    um = dt.timedelta(days=1)
    if "mes passado" in p:
        return dt.mais_meses(mes, -1), mes - um, "no mês passado"
    if "ano passado" in p:
        return ano.replace(year=ano.year - 1), ano - um, "no ano passado"
    if (m := re.match(r"em (\w+)(?: de (\d{4}))?", p)):
        n = _MES[m.group(1)]
        ini = date(int(m.group(2) or h.year - (n > h.month)), n, 1)
        nomes = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
        return ini, dt.mais_meses(ini, 1) - um, f"em {nomes[n - 1]} de {ini.year}"
    return (ano, h, "neste ano") if "ano" in p else (mes, h, "neste mês")


def _recebido(p: str, nome: str) -> tuple[str, str] | None:
    fs = b.todos(("aberto", "terminado", "cancelado"))
    if nome and not (fs := b.achar(nome, fs)):
        return None
    ini, fim, dito = _periodo(p)
    itens = [(d, v, f) for f in fs for _, v, d in f.pagos if ini <= d <= fim]
    if not itens:
        return _dizer(f"Nenhum pagamento de freela registrado {dito}, senhor.")
    total = sum(v for _, v, _ in itens)
    return (f"Recebido de freelas {dito}: {brl(total)}\n" + "\n".join(f"- {dt.br(d)}: {brl(v)}, {f.nome}" for d, v, f in sorted(itens, key=lambda x: x[0])),
            f"O senhor recebeu {falado(total)} de freelas {dito}.")


def _pergunta(t: str) -> tuple[str, str] | None:
    falou = "freela" in t
    if (m := _RECEBIDO.fullmatch(t)):
        if m["v"] == "ganhei" and not falou:
            return None
        return _recebido(m["p"] or "", m["nome"] or "") if b.todos(("aberto", "terminado", "cancelado")) else _NENHUM
    if (m := _RECEBER.fullmatch(t)):
        if m["nome"]:
            fs = b.achar(m["nome"], b.todos())
            return _detalhes(fs) if fs else None
        return _a_receber() if b.todos() else _NENHUM
    if _DEVENDO.fullmatch(t):
        return _devendo() if b.todos() else _NENHUM
    if _ATRASADOS.fullmatch(t):
        fs = [f for f in b.todos(("aberto",)) if f.entrega and f.entrega < dt.hoje()]
        if not fs:
            return _dizer("Nenhum freela com a entrega atrasada, senhor.") if b.todos() else _NENHUM
        return ("Entrega atrasada:\n" + "\n".join(f"- {f.nome}: era {dt.br(f.entrega)}, há {_dias((dt.hoje() - f.entrega).days)}" for f in fs),
                f"{len(fs)} atrasado{'s' if len(fs) > 1 else ''}, senhor: " + "; ".join(f.nome for f in fs[:4]) + ".")
    if _LISTA.fullmatch(t):
        fs = [f for f in b.todos() if f.estado == "aberto" or f.saldo]
        if not fs:
            return _dizer("Nenhum freela em aberto, senhor.") if b.todos() else _NENHUM
        n = len(fs)
        return (f"{n} freela{'s' if n > 1 else ''}:\n" + "\n".join(f"- {_linha(f)}" for f in fs),
                f"O senhor tem {n} freela{'s' if n > 1 else ''}: " + "; ".join(f.nome for f in fs[:4]) + f". A receber: {falado(sum(f.saldo for f in fs))}.")
    if (m := _DEVE.fullmatch(t)):
        fs = b.achar(m["a"] or m["b"], b.todos(), so_cliente=True)
        return _detalhes(fs) if fs else None
    if (m := _UM.fullmatch(t)) and (falou or "entreg" in t):
        alvo = _alvo(m["nome"], t, b.todos())
        return _detalhes(alvo) if isinstance(alvo, list) else alvo
    return None


# ── Mudancas, proposta e cobranca ────────────────────────────────────────────

_ENTREGA = re.compile(rf"(?P<v>muda|mude|mudar|troca|passa|adia|adie|adiar|empurra|atrasa|antecipa|altera|remarca)(?:r)? (?:a (?:data de )?entrega|o prazo)(?: d[aeo] (?P<nome>.+?))? "
                      rf"(?:(?:pra|para|pro|ate|em|por|mais)(?: (?:o|a|mais))? ?)?(?P<d>{dt.DATA}|(?:\d{{1,2}}|{din.SEQ}) (?:dias?|semanas?|mes|meses))")
_ENTREGA2 = re.compile(rf"(?:a entrega|o prazo) d[aeo] (?P<nome>.+?) (?:mudou|passou|ficou|agora e|foi)(?: (?:pra|para|pro))?(?: o)? ?(?P<d>{dt.DATA})")
_TERMINEI = re.compile(r"(?:eu )?(?:ja )?(?:terminei|conclui|acabei|finalizei|entreguei) (?:o|a) (?P<nome>.+)")
_CANCELA = re.compile(r"(?:cancela|cancelar|apaga|apagar|exclui|remove|deleta)r? (?:o )?(?P<nome>freela(?: .+)?)")
_ESCOPO = re.compile(r"(?:anota |guarda |coloca )?o escopo (?:d[aeo]|no) (?P<nome>.+?)(?: e|:| inclui) +(?P<x>.+)")
_PROPOSTA = re.compile(r"(?:faz|faca|fazer|escreve|escreva|monta|monte|gera|gere|prepara|prepare|cria|crie)(?: (?:a|uma))? proposta(?: comercial)? (?:pr[ao]|para(?: [ao])?|d[aeo]) (?P<nome>.+)")
_COBRANCA = re.compile(r"(?:escreve|escreva|faz|faca|monta|gera|prepara|prepare|redige|cria)(?: (?:a|uma))?(?: mensagem de)? cobranca (?:pr[ao]|para(?: [ao])?|d[aeo]) (?P<nome>.+)")
_MANDA = re.compile(r"(?:manda|mande|envia|envie)(?: a)? cobranca (?:pr[ao]|para(?: [ao])?|d[aeo]) (?P<nome>.+?)(?:,? (?:no )?(?:tom )?(?P<tom>firme|gentil))?(?: por(?: e-?mail)?)?")
_EXPORTA = re.compile(r"(?:exporta|exporte|exportar|gera|salva)r? (?:os |meus |uma |a )*(?:freelas|(?:planilha|csv) d[eo]s?(?: meus)? freelas)(?: (?:em|para|pra|num?) (?:csv|planilha|excel))?")


def _nova_data(m: re.Match, f: Freela) -> date:
    d, verbo = m["d"], m.groupdict().get("v") or ""
    relativa = re.match(r"(?:em |daqui a )?(?:\d|[a-z ]+ (?:dia|semana|mes))", d) and (q := dt.quantidade(d))
    if relativa and re.match(r"adi|empurr|atras|antecip", verbo) and f.entrega and "daqui" not in d:
        nova = dt.somar(f.entrega, (-q[0] if verbo.startswith("antecip") else q[0], q[1]))
        if nova < dt.hoje():
            raise dt.DataInvalida("essa data já passou")
        return nova
    return dt.somar(dt.hoje(), q) if relativa else dt.ler(d, dt.hoje(), perto=f.entrega)


def _mudanca(t: str, original: str, sessao: str) -> tuple[str, str] | None:
    if (m := _ENTREGA.fullmatch(t) or _ENTREGA2.fullmatch(t)):
        if not m["nome"] and not b.todos(("aberto",)):
            return None

        def mudar(f: Freela) -> tuple[str, str]:
            try:
                nova = _nova_data(m, f)
            except dt.DataInvalida as e:
                return _dizer(f"Não mudei a entrega, senhor: {e}.")
            if nova == f.entrega:
                return _dizer(f"A entrega do {f.nome} já é {dt.br(nova)}, senhor.")
            return _uma(sessao, "freela_entrega", freela=f.ref, entrega=dt.br(nova))
        return _com(sessao, _alvo(m["nome"] or "freela", t, b.todos(("aberto",))), mudar)
    if (m := _TERMINEI.fullmatch(t)):
        ditas = b.tokens(m["nome"])
        fs = b.todos()
        alvo = _alvo(m["nome"], t, fs)
        if isinstance(alvo, list) and not ditas & b.GENERICAS:       # "terminei o site da Ana"; so "a Ana" nao diz o que acabou
            alvo = [f for f in alvo if ditas & b.tokens(f.projeto)] or None
        if not isinstance(alvo, list):
            return alvo
        abertos = [f for f in alvo if f.estado == "aberto"]
        if not abertos:
            return _dizer(f"O {alvo[-1].nome} já estava terminado, senhor. {_resto(alvo[-1])}")
        return _escolher(sessao, abertos, lambda f: _uma(sessao, "freela_terminado", freela=f.ref))
    if (m := _CANCELA.fullmatch(t)):
        return _com(sessao, _alvo(m["nome"], t, b.todos()), lambda f: extras.confirmar(
            sessao, "freela_cancelar", {"freela": f.ref}, f"Cancelo o {f.nome}, de {brl(f.valor)}, senhor? {_resto(f)}"))
    if (m := _ESCOPO.fullmatch(t)):
        x = original[m.start("x"):m.end("x")] if len(original) >= m.end("x") else m["x"]
        return _com(sessao, _alvo(m["nome"], t, b.todos(("aberto",))), lambda f: _uma(sessao, "freela_escopo", freela=f.ref, escopo=x.strip(" .")))
    if (m := _PROPOSTA.fullmatch(t)):
        alvo = _alvo(m["nome"], t, b.todos(("aberto",)))
        if alvo is None and re.match(r"(?:site|app|aplicativo|sistema|loja|landing)\b.* d[aeo] ", m["nome"]):
            return _dizer("Não tenho esse freela cadastrado, senhor. Cadastre primeiro: novo freela: projeto e cliente, valor e entrega. Depois eu faço a proposta.")
        return _com(sessao, alvo, lambda f: _uma(sessao, "freela_proposta", freela=f.ref))
    if (m := _COBRANCA.fullmatch(t)):
        return _com(sessao, _alvo(m["nome"], t, b.todos()), _cobranca)
    if _EXPORTA.fullmatch(t):
        return _uma(sessao, "freelas_exportar") if b.todos(("aberto", "terminado", "cancelado")) else _NENHUM
    return None


def _correio():
    """O extra de e-mail, se estiver ligado e com conta."""
    m = next((x for x in extras.modulos() if extras.nome(x) == "email_agenda" and extras._ligado(x)), None)
    return m if m and m.correio.conta() else None


def _cobranca(f: Freela) -> tuple[str, str]:
    if not f.saldo:
        return _dizer(f"Não há o que cobrar, senhor: o {f.nome} está todo pago.")
    gentil, firme = tx.cobranca(f)
    fim = (f"Para mandar por e-mail, diga: manda a cobrança de {f.cliente}. Eu mostro antes e só envio com o seu sim." if _correio()
           else "Não enviei nada: é só copiar.")
    return f"Tom gentil:\n{gentil}\n\nTom firme:\n{firme}\n\n{fim}", f"Escrevi a cobrança do {f.nome} em dois tons, senhor. Está na tela, pronta para copiar."


# ── Conversa ─────────────────────────────────────────────────────────────────

_CHAMA = re.compile(r"^(?:(?:ei|ok|oi|friday|jarvis|por favor|me diz|me fala|entao)\b[\s,.!:]+)+")
_ASSUNTO = re.compile(r"freela|pag|receb|dev|pix|transfer|deposit|adiant|mandou|enviou|entrou|caiu|fature|ganhei|entreg|prazo|termin|conclu|acabei|finaliz|"
                      r"proposta|cobranca|escopo|parcela")


def _limpa(pergunta: str) -> tuple[str, str]:
    o = nfc(pergunta).rstrip(" .!?")
    m = _CHAMA.match(plano(o))
    o = o[m.end():] if m else o
    o = re.sub(r",? por favor$", "", o, flags=re.I)
    return plano(o), o


def _prova(sessao: str) -> bool:
    return (sessao or "").startswith("prova-")


def traduzir(pergunta: str, sessao: str) -> str | None:
    """"manda a cobrança da Ana por e-mail": o extra de e-mail leu como destinatario "cobrança da Ana por"."""
    if _prova(sessao) or not (m := _correio() if pergunta == "prepara o e-mail" else None):
        return None
    p = m._fila.get(sessao)
    q = re.sub(r" por$", "", p.quem) if p and not p.msg else ""
    if not plano(q).startswith("cobranca "):
        return None
    m._fila.pop(sessao)
    return f"manda a {q}"


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if _prova(sessao) or len(pergunta) > 1000:
        return None
    t, original = _limpa(pergunta)
    if (r := _na_ficha(pergunta, t, sessao)):
        return r
    if sessao in _espera and (r := _na_espera(t, sessao)):
        return r
    if not _ASSUNTO.search(t):
        return None
    if (f := cad.novo(pergunta)):
        return _mostrar(sessao, f)
    if len(t) > 300:
        return None
    interroga = pergunta.rstrip().endswith("?")
    return _pergunta(t) or _pagamento(t, interroga, sessao) or (None if interroga else _mudanca(t, original, sessao))


def _manda(pergunta: str) -> tuple[Freela, str] | None:
    t, _ = _limpa(pergunta)
    m = _MANDA.fullmatch(t) if "cobranca" in t and len(t) < 200 else None
    fs = b.achar(m["nome"], b.todos()) if m else []
    fs = [f for f in fs if f.saldo] or fs
    return (max(fs, key=lambda f: bool(f.vencidas())), m["tom"] or "gentil") if fs else None


def serve(pergunta: str, sessao: str) -> bool:
    return not _prova(sessao) and _manda(pergunta) is not None


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    """Rascunho pelo fluxo do extra de e-mail: ele mostra tudo e so envia com o "sim"."""
    if not (x := _manda(pergunta)):
        return None
    f, tom = x
    m = _correio()
    if not f.saldo or not m:
        return _cobranca(f)
    corpo = tx.cobranca(f)[tom == "firme"]
    try:
        return m._preparar(m.Pedido(quem=f.cliente, liga="dizendo", pronto=corpo, assunto=f"Pagamento do projeto {f.projeto}".strip()), sessao)
    except m.ErroEmail as e:
        return _dizer(str(e))


# ── Avisos ───────────────────────────────────────────────────────────────────

def _avisos_ligados() -> bool:
    return os.getenv("JARVIS_FREELAS_AVISOS", "1").strip().lower() not in ("0", "false", "off", "nao")


def _falta_dias(d: date) -> str:
    n = (d - dt.hoje()).days
    return "hoje" if n == 0 else "amanhã" if n == 1 else f"em {n} dias, {dt.br(d)}"


def verificar() -> int:
    """Fala o que vence em 3 dias, 1 dia e hoje. So marca como avisado o que alguem ouviu."""
    if not HORAS[0] <= dt.agora().hour < HORAS[1]:
        return 0
    frases, marcas = [], []
    for f in b.todos():
        for tipo, alvo, marco, v in b.proximos(f):
            if b.ja_avisou(f, tipo, alvo, marco):
                continue
            frases.append(f"{_falta_dias(alvo)}, entrega do {f.nome}" if tipo == "entrega" else
                          f"{_falta_dias(alvo)}, {f.cliente} deve pagar {falado(v)} do {f.projeto or 'freela'}")
            marcas.append((f.id, tipo, alvo, marco))
    if not frases or not extras.avisar("Senhor, sobre os freelas: " + "; ".join(frases) + "."):
        return 0
    for m in marcas:
        b.avisado(*m)
    return len(marcas)


async def laco():
    await asyncio.sleep(60)
    while _avisos_ligados():
        try:
            await asyncio.to_thread(verificar)
        except Exception as e:
            log.warning("[FREELAS] avisos: %s", type(e).__name__)
        await asyncio.sleep(INTERVALO_S)
