"""Tarefas longas em segundo plano: ela faz enquanto a conversa segue, e avisa no fim.

    "pesquisa a fundo sobre energia solar e me avisa"
    "resume o PDF contrato de aluguel e me avisa quando terminar"
    "o que você está fazendo?"  "quanto falta?"  "cancela a pesquisa"  "me mostra o resultado"

Para outro extra usar:

    from extras import segundo_plano
    def trabalho(t):
        for i, x in enumerate(itens):
            t.relatar(100 * i / len(itens), f"Vendo {x}")     # e aqui que o cancelamento vale
            t.local([...])                                     # modelo local; a conversa passa na frente
        return card, fala
    ident = segundo_plano.rodar("a organização das fotos", trabalho, sessao)

O executor esta em _segundo_plano/servico.py (e por que ele usa a fila de
services/fila_tarefas.py); a pesquisa e o resumo, em _segundo_plano/trabalhos.py.
"""
from __future__ import annotations

import asyncio
import os
import re
import time

from fastapi import APIRouter, HTTPException

from core.identidade import chamado
from extras._segundo_plano import servico, trabalhos
from extras._segundo_plano.servico import Cancelada, Falha, FilaCheia, Tarefa, cancelar, rodar
from services.ferramentas import Resultado, _norm, ferramenta

__all__ = ["rodar", "cancelar", "Tarefa", "Falha", "Cancelada", "FilaCheia"]

_PROVA = "prova-"
RECENTE_S = 3600
REPETIDA_S = 5             # o /ws passa a mesma frase duas vezes pelas etapas rapidas
_ultimas: dict[str, tuple[str, float, tuple[str, str]]] = {}


def ligado() -> bool:
    return os.getenv("JARVIS_SEGUNDO_PLANO", "1").strip().lower() not in ("0", "false", "off", "nao")


# ── Entender o pedido ────────────────────────────────────────────────────────

_CHAMADO = (r"^\s*(?:(?:ei|ok|oi|hey)\s+)?(?:(?:friday|jarvis)\b[\s,.:!-]*)?(?:por favor[\s,]+)?"
            r"(?:(?:(?:voc[eê]|vc)\s+)?(?:pode|consegue)\s+|(?:eu\s+)?(?:quero|preciso)\s+que\s+(?:voc[eê]|vc)\s+)?(?:me\s+)?")
_PRONTO = (r"(?:quando|assim que|na hora que)\s+(?:(?:voc[eê]|vc)\s+)?(?:terminar|acabar|finalizar|concluir|"
           r"(?:j[aá]\s+)?(?:estiver|tiver|ficar)\s+(?:tudo\s+)?pront[oa]|tiver\s+(?:o\s+)?resultado)")
# "me avisa quando baixar o preço" nao e isto: o aviso tem de ser no fim da frase ou "quando terminar"
_AVISO = re.compile(
    rf"[\s,;.]+(?:e\s+|a[ií]\s+|depois\s+)*(?:(?:me\s+avis[ae]r?|avis[ae](?:\s+|-)me)(?:\s+n[oa]\s+(?:celular|iphone|tela))?(?:\s+{_PRONTO})?"
    rf"|(?:me\s+)?(?:avis[ae]r?|fal[ae]|cham[ae]|cont[ae])(?:\s+n[oa]\s+celular)?\s+{_PRONTO})[\s,]*(?:por favor|t[aá]|ok)?[\s.!?]*$", re.I)
_PESQUISA = re.compile(
    _CHAMADO + r"(?:pesquis[ae]r?|investig(?:a|ar|ue)|estud[ae]r?|(?:fa(?:z|[cç]a|zer)|quero|preciso de)\s+(?:uma\s+)?pesquisa)\b(?P<resto>.*)$",
    re.I | re.S)
_FUNDO_ANTES = re.compile(r"^\s*(?:bem\s+)?(?:a fundo|em profundidade|com calma|em segundo plano|aprofundad[ao]|complet[ao]|detalhad[ao])\b[\s,:]*", re.I)
_FUNDO_DEPOIS = re.compile(r"[\s,]+(?:bem\s+)?(?:a fundo|em profundidade|com calma|em segundo plano)[\s.!?]*$", re.I)
_LIGA = re.compile(r"^[\s,:]*(?:(?:na internet|na web)\s+)?(?:sobre|a respeito d[eao]s?|acerca d[eao]s?|por|d[eo])?\b[\s:]*", re.I)
_COISA_DELE = re.compile(r"\b(?:n?[ao]s?|minhas?|meus?|n?ess[ea]s?)\s+(?:minhas?|meus?)?\s*(?:notas?|arquivos?|anota[cç][oõ]es|e-?mails?|documentos?|pastas?|"
                         r"pc|computador|c[oó]digo|projetos?|agenda|reposit[oó]rio)\b", re.I)
_ISSO = re.compile(r"(?:isso|ele|ela|isto|esse assunto|esse tema|este assunto)?[\s.!?]*", re.I)

_DOC = r"pdf|documento|arquivo|apostila|livro|contrato|artigo|manual|edital|trabalho|tcc|relat[oó]rio|docx|word"
_RESUMO = re.compile(
    _CHAMADO + rf"(?:resum[aei]r?|(?:fa(?:z|[cç]a|zer)|quero)\s+(?:um\s+)?resumo\s+d(?:e|o|a|esse|esta?|essa))\s+(?:(?:pra|para)\s+mim\s+)?"
    rf"(?:(?:o|a|esse|essa|este|esta|um|meu|minha)\s+)?(?:(?P<tipo>{_DOC})\b(?P<nome>.*)|(?P<arq>\S.{{0,120}}?\.(?:pdf|docx|txt|md)))\s*$", re.I | re.S)
_CHAMADO_DOC = re.compile(r"^[\s,:]*(?:(?:chamad[oa]|com o nome(?: de)?|de nome)\b|(?:d[oae]s?|sobre|que fala (?:de|sobre))\b)?[\s:]*", re.I)

_NOME = re.compile(r"^(?:(?:ei|ok|oi|hey) )?(?:(?:friday|jarvis)\b[ ,.:!-]*)?|(?:[ ,]+(?:friday|jarvis|por favor|senhora))?[ .!?]*$")
_TRAB = r"(?:pesquisa|resumo|tarefa)"
_STATUS = re.compile(
    r"(?:o que|oq|que|no que) (?:e que )?(?:(?:voce|vc|ce) )?(?:esta|ta) (?:(?:voce|vc|ce) )?(?:fazendo|trabalhando)(?: (?:agora|ai|no momento|em segundo plano))*"
    r"|(?:voce|vc) (?:esta|ta) (?:fazendo|trabalhando em) (?:o que|alguma coisa|algo)(?: agora)?"
    r"|(?:quais|que) (?:sao as )?tarefas (?:que )?(?:estao |voce tem )?(?:rodando|em segundo plano|em andamento)")
_FALTA = re.compile(
    rf"(?:(?:ainda )?(?:falta|vai demorar) muito|quanto(?: tempo)?(?: ainda)? falta)(?: (?:pra|para) (?:voce )?(?:terminar|acabar|(?:isso )?ficar pront[oa]))?"
    rf"(?: (?:(?:pra|para) )?(?:a|o|d[ao]) (?P<a>{_TRAB})(?: (?:terminar|acabar|ficar pront[oa]))?)?"
    rf"|(?:ja )?(?:terminou|acabou)(?: (?:a|o) (?P<b>{_TRAB}))?|como (?:esta|ta|anda|vai) (?:a|o) (?P<c>{_TRAB})")
_CANCELA = re.compile(
    rf"(?:cancel[ae]r?|par[ae]r?|interromp[ea]r?|abort[ae]r?|esquece|deixa pra la)(?: com)? (?:(?:a|o|as|os|ess[ea]s?|aquel[ea]|tod[ao]s (?:as|os)) )?"
    rf"(?P<que>{_TRAB}s?)(?: em (?:segundo plano|andamento))?(?: (?:sobre|d[aeo]s?) (?P<alvo>.+))?")
_MOSTRA = re.compile(
    r"(?:(?:pode )?(?:me )?(?:mostrar?|mostre|abr[ae]|da|manda|le|leia)|(?:eu )?(?:quero|deixa eu|posso) ver|cade|qual (?:foi|e))(?: me)?(?: de novo)? "
    r"(?:(?:o|a) )?(?P<que>resultado|relatorio|resumo|pesquisa)(?: d[aeo] (?:pesquisa|resumo|pdf|tarefa|documento))?(?: (?:sobre|d[aeo]s?) (?P<alvo>.+))?")


def ler(pergunta: str) -> tuple[str, str] | None:
    """("pesquisa", tema), ("resumo", nome) ou None. So com sinal claro de tarefa
    longa ("a fundo", "em segundo plano", "me avisa"): "pesquisa X" segue na conversa."""
    if not pergunta or len(pergunta) > 500 or "```" in pergunta:
        return None
    pergunta = chamado(pergunta)
    corpo, longa = _AVISO.subn("", pergunta)
    if (m := _PESQUISA.match(corpo)):
        tema = m["resto"]
        for rx in (_FUNDO_ANTES, _FUNDO_DEPOIS):
            tema, n = rx.subn(" ", tema)
            longa += n
        if not longa or _COISA_DELE.search(tema):
            return None
        return "pesquisa", _LIGA.sub("", tema, count=1).strip(" \t\n.,;:!?\"“”")
    corpo, n = _FUNDO_DEPOIS.subn("", corpo)
    if (longa or n) and (m := _RESUMO.match(corpo.rstrip(" .!?"))):
        if m["arq"]:
            return "resumo", m["arq"]
        nome = _CHAMADO_DOC.sub("", m["nome"], count=1).strip(" .,;:!?\"“”")
        pdf = m["tipo"].lower() == "pdf"
        return "resumo", ("pdf:" if pdf else "") + (nome if pdf or m["tipo"].lower() in ("documento", "arquivo", "word", "docx") or not nome
                                                       else f"{m['tipo']} {nome}")
    return None


# ── Conversa ─────────────────────────────────────────────────────────────────

def traduzir(pergunta: str, sessao: str) -> None:
    """Nao muda nada: e o sinal de que ele falou, e a tarefa larga a GPU."""
    if not (sessao or "").startswith(_PROVA):
        servico.conversa_comecou(sessao)


def depois(pergunta: str, resposta: str, sessao: str) -> None:
    servico.conversa_acabou(sessao)


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    antes = _ultimas.get(sessao)
    if antes and antes[0] == pergunta and time.monotonic() - antes[1] < REPETIDA_S:
        r = antes[2]
    else:
        r = _responder(pergunta, sessao)
        if r:
            _ultimas[sessao] = (pergunta, time.monotonic(), r)
    if r:
        servico.conversa_acabou(sessao)            # respondeu sem modelo: a GPU esta livre
    return r


def _responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if (pedido := ler(pergunta)):
        return _iniciar(*pedido, sessao)
    n = _NOME.sub("", _norm(pergunta))
    if len(n) > 160:
        return None
    if _STATUS.fullmatch(n):
        return _andamento()
    if (m := _FALTA.fullmatch(n)):
        return _quanto_falta(m["a"] or m["b"] or m["c"] or "")
    if (m := _CANCELA.fullmatch(n)):
        return _parar(m["que"], m["alvo"] or "", sessao, todas=bool(re.search(r"\btod[ao]s\b|s$", n.split(" em ")[0])))
    if (m := _MOSTRA.fullmatch(n)):
        return _mostrar(m["que"], m["alvo"] or "")
    return None


def _iniciar(tipo: str, alvo: str, sessao: str) -> tuple[str, str]:
    simular = (sessao or "").startswith(_PROVA)
    if tipo == "pesquisa":
        if _ISSO.fullmatch(alvo):
            return ("Pesquiso sobre o quê, senhor?",) * 2
        from services import caderno, internet
        if caderno.tem_segredo(alvo) or internet.tem_codigo(alvo):
            return ("Isso parece ter uma senha ou um código, e a busca sai deste PC. Não pesquisei, senhor.",) * 2
        alvo = alvo[:200]
        titulo, faz = f"a pesquisa sobre {alvo}", lambda t: trabalhos.pesquisar(t, alvo)
        fala = f"Certo, senhor. Vou pesquisar a fundo sobre {alvo} e aviso quando terminar."
    else:
        so_pdf, nome = alvo.startswith("pdf:"), alvo.removeprefix("pdf:")
        if _ISSO.fullmatch(nome):
            return ("Qual documento, senhor? Diga o nome do arquivo.",) * 2
        achados = trabalhos.achar_documento(nome, so_pdf)
        if not achados:
            return ((f"Não achei nenhum {'PDF' if so_pdf else 'documento'} parecido com “{nome}” nos seus Documentos, na Área de Trabalho "
                     "nem em Downloads, senhor."),) * 2
        if len(achados) > 1:
            return ("Achei mais de um, senhor. Qual deles?\n" + "\n".join(f"- {p.name}" for p in achados[:6]),
                    f"Achei {len(achados)} parecidos, senhor. Qual deles? A lista está na tela.")
        p = achados[0]
        titulo, faz = f"o resumo de {p.name}", lambda t: trabalhos.resumir(t, p)
        fala = f"Certo, senhor. Vou resumir o {p.stem} e aviso quando terminar."
    if simular:
        return ("Eu faria isso em segundo plano e avisaria no fim, senhor.",) * 2
    antes = servico.ativas()
    igual = next((r for r in antes if r["payload"]["titulo"].lower() == titulo.lower()), None)
    if igual:
        return (f"Já estou nisso, senhor. {_linha(igual)}",) * 2
    try:
        rodar(titulo, faz, sessao)
    except FilaCheia as e:
        return (f"Não comecei, senhor: {e}. Cancele alguma ou espere.",) * 2
    na_frente = next((r for r in antes if r["payload"].get("pesada")), None)
    if na_frente:
        fala += f" Começo assim que acabar {na_frente['payload']['titulo']}."
    return fala, fala


def _tempo(s: int | None) -> str:
    if s is None:
        return ""
    return "falta menos de um minuto" if s < 50 else f"falta mais ou menos {max(1, round(s / 60))} min"


def _linha(reg: dict) -> str:
    titulo = reg["payload"]["titulo"]
    titulo = titulo[:1].upper() + titulo[1:]
    if reg["status"] == "pending":
        return f"{titulo}: na fila."
    passo = [f"{reg.get('progress') or 0}%", (reg.get("progress_msg") or "").lower(), _tempo(servico.falta_s(reg))]
    return f"{titulo}: {', '.join(x for x in passo if x)}."


def _andamento() -> tuple[str, str]:
    linhas = [_linha(r) for r in servico.ativas()]
    if (obra := _obra()):
        linhas.append(f"O projeto {obra}: em construção.")
    if not linhas:
        return ("Nada em segundo plano agora, senhor. Só conversando com o senhor.",) * 2
    fala = linhas[0] if len(linhas) == 1 else f"{len(linhas)} coisas, senhor. {linhas[0]} O resto está na tela."
    return "Em segundo plano:\n" + "\n".join(f"- {x}" for x in linhas), fala


def _obra() -> str:
    from services import construtor
    return (construtor.ocupado() or "").replace("-", " ")


def _quanto_falta(qual: str) -> tuple[str, str] | None:
    ativas = [r for r in servico.ativas() if not qual or qual == "tarefa" or f" {qual} " in f" {r['payload']['titulo']} "]
    if ativas:
        return ("\n".join(_linha(r) for r in ativas), _linha(ativas[0]))
    prontas = _prontas(qual) if qual else []
    if prontas:
        return (servico.aviso(prontas[0]),) * 2
    return None                                    # "quanto falta?" sem tarefa: pode ser do timer


def _casa(regs: list[dict], alvo: str) -> list[dict]:
    if not alvo:
        return regs
    quer = trabalhos._fichas(alvo)
    return [r for r in regs if quer and quer <= trabalhos._fichas(r["payload"]["titulo"])]


def _parar(que: str, alvo: str, sessao: str, todas: bool) -> tuple[str, str] | None:
    que = que.rstrip("s")
    ativas = servico.ativas()
    regs = _casa([r for r in ativas if que == "tarefa" or f" {que} " in f" {r['payload']['titulo']} "], alvo)
    if not regs:                                   # "cancela a tarefa de comprar pão" e da lista de afazeres
        return ("Não tenho nenhuma pesquisa em andamento, senhor.",) * 2 if que == "pesquisa" and not alvo else None
    if len(regs) > 1 and not todas:
        return ("Qual delas, senhor?\n" + "\n".join(f"- {_linha(r)}" for r in regs), f"São {len(regs)}, senhor. Qual delas eu cancelo?")
    if (sessao or "").startswith(_PROVA):
        return ("Eu cancelaria a tarefa, senhor.",) * 2
    paradas = [r["payload"]["titulo"] for r in regs if cancelar(r["id"])]
    if not paradas:
        return ("Acabou de terminar, senhor. Diga “me mostra o resultado” para ver.",) * 2
    return (f"Cancelei {' e '.join(paradas)}, senhor.",) * 2


def _prontas(que: str = "") -> list[dict]:
    regs = [r for r in servico.todas() if r["status"] in ("completed", "failed")]
    return [r for r in regs if que in ("", "tarefa", "resultado", "relatorio") or f" {que} " in f" {r['payload']['titulo']} "]


def _mostrar(que: str, alvo: str) -> tuple[str, str] | None:
    prontas = _casa(_prontas(que), alvo)
    if not prontas:
        ativas = _casa(servico.ativas(), alvo)
        return (f"Ainda não terminei, senhor. {_linha(ativas[0])}",) * 2 if ativas else None
    reg = prontas[0]
    if reg["status"] == "failed":
        return (servico.aviso(reg),) * 2
    r = reg.get("result") or {}
    return r.get("card") or "Terminou sem nada para mostrar, senhor.", r.get("fala") or "Está na tela, senhor."


@ferramenta("pesquisar_a_fundo", "Pesquisa longa na internet, em segundo plano, com relatório e aviso no fim.",
            {"tema": {"type": "string", "description": "assunto, nas palavras do Senhor"}},
            acao=True, rotulo="Começando a pesquisa", obrigatorios=("tema",), disponivel=ligado,
            quando=r"\b(?:a fundo|em segundo plano|(?:pesquisa|levantamento) (?:bem )?(?:complet|detalhad|aprofundad)[ao])\b")
def pesquisar_a_fundo(tema: str) -> Resultado:
    card, fala = _iniciar("pesquisa", str(tema or "").strip(), "")
    return Resultado(fala.startswith(("Certo", "Já estou")), card, fala)


async def laco() -> None:
    await asyncio.sleep(30)                        # a janela abre e a voz carrega
    await asyncio.to_thread(servico.contar_pendentes)


# ── Tela ─────────────────────────────────────────────────────────────────────

router = APIRouter()
_ESTADO = {"pending": "fila", "running": "rodando", "completed": "pronta", "failed": "falhou", "cancelled": "cancelada"}


def _para_tela(r: dict) -> dict:
    res = r.get("result") or {}
    return {"id": r["id"], "titulo": r["payload"]["titulo"], "estado": _ESTADO.get(r["status"], r["status"]),
            "pct": r.get("progress") or 0, "texto": r.get("progress_msg") or "", "falta": _tempo(servico.falta_s(r)),
            "erro": r.get("error") or "", "card": res.get("card", ""), "fim": r.get("completed_at")}


@router.get("/estado")
def estado() -> dict:
    """As que estao rodando e as que acabaram na ultima hora (o celular tambem mostra)."""
    limite = time.time() - RECENTE_S
    fim = [r for r in servico.todas() if r["status"] in ("completed", "failed") and (r.get("completed_at") or 0) > limite]
    return {"tarefas": [_para_tela(r) for r in [*servico.ativas(), *fim[:5]]]}


@router.post("/cancelar/{ident}")
def cancelar_pela_tela(ident: str) -> dict:
    if not cancelar(ident):
        raise HTTPException(404, "essa tarefa já terminou")
    return {"ok": True}
