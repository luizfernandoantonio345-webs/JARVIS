"""Memória que o Senhor vê, corrige e apaga, por voz e na tela.

    "esquece que meu tênis é 42" · "corrige: meu tênis é 43" · "esquece tudo sobre a Ana"
    "esquece a última conversa" · "não guarda essa conversa" ... "pode guardar" · "abre a memória"

Item único volta com "desfaz" (10 min, só em memória). Assunto e conversa pedem
o "sim" e não têm volta. "O que você sabe sobre mim?" é de services/base_pessoal.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

import extras
from actions import save_memory as sm
from extras._memoria_editavel import bancos, fontes
from extras._memoria_editavel.bancos import Alvo
from services import memory_service as ms
from services.ferramentas import _SIGILO, Resultado, _norm, ferramenta

PLANO_S = 300
AVISO = "Os backups antigos (jarvis-backups) não mudam, e lembretes e tarefas ficam."
_NOMES = {"fatos": ("fato", "fatos"), "notas": ("linha de nota", "linhas de nota"), "ensinado": ("coisa ensinada", "coisas ensinadas"),
          "conversas": ("trecho de conversa", "trechos de conversa"), "preferencias": ("preferência", "preferências"),
          "contatos": ("contato", "contatos"), "arquivos": ("arquivo no índice", "arquivos no índice"),
          "acoes": ("ação no histórico", "ações no histórico")}


# ── Conversa privada ─────────────────────────────────────────────────────────

class _SemPrivado(logging.Filter):
    """Estes registros citam o pedido; o log nao sabe de que sessao veio."""

    def filter(self, record) -> bool:
        return not ms.privadas() or record.levelno >= logging.WARNING


_filtro = _SemPrivado()
for _nome in ("Sexta-Feira", "jarvis.escuta", "jarvis.stt", "jarvis.pipeline", "voice_v2.pipeline", "voice_v2.input", "voice_v2.voice_pipeline_v3", "jarvis.commands", "jarvis.v6.actions", "jarvis.conhecimento", "jarvis.habilidades", "jarvis.ferramentas"):
    logging.getLogger(_nome).addFilter(_filtro)


def _privar(sessao: str) -> tuple[str, str]:
    if ms.privada(sessao):
        return ("Esta conversa já está privada, senhor. Diga “pode guardar” para voltar ao normal.",) * 2
    ms.mudar_privada(sessao, True)
    fala = "Certo, senhor. A partir de agora não guardo esta conversa, até o senhor dizer: pode guardar."
    return (f"{fala}\nO que já foi dito antes continua guardado; para apagar, diga “esquece a última conversa”. "
            "Lembretes, tarefas e arquivos que o senhor pedir continuam sendo criados."), fala


def _voltar_a_guardar(sessao: str) -> tuple[str, str] | None:
    if not ms.privada(sessao):
        return None
    from services import session_store
    _varrer(sessao)
    ms.mudar_privada(sessao, False)
    session_store._so_em_memoria.pop(sessao, None)     # o trecho privado nao segue como contexto
    return ("Voltei a guardar, senhor. O que foi dito no modo privado eu não guardei.",) * 2


def _varrer(sessao: str) -> None:
    """Rede de seguranca: apaga o que algum gravador que nao pergunta por ms.privada() tenha escrito."""
    desde = ms.privadas().get(sessao)
    if desde:
        fontes.apagar_conversa(sessao, desde, time.time(), vacuum=False)


# ── Planos que esperam o "sim" ───────────────────────────────────────────────

_planos: dict[str, tuple[float, str, object]] = {}


def _planejar(tipo: str, dados) -> str:
    agora = time.time()
    for k in [k for k, p in _planos.items() if agora - p[0] > PLANO_S]:
        _planos.pop(k)
    token = secrets.token_hex(8)
    _planos[token] = (agora, tipo, dados)
    return token


def _lista(n: dict[str, int]) -> str:
    ps = [f"{q} {_NOMES[c][q > 1]}" for c, q in n.items() if q]
    return " e ".join([", ".join(ps[:-1]), ps[-1]] if len(ps) > 1 else ps)


# o plano vai so com um codigo: o historico de acoes guarda os argumentos e o resultado
@ferramenta("apagar_memoria_escolhida", "Apaga da memória o que o Senhor confirmou.", {"plano": {"type": "string"}}, acao=True,
            rotulo="Apagando da memória", obrigatorios=("plano",), quando=r"(?!)", confirma=True)
def apagar_memoria_escolhida(plano: str) -> Resultado:
    ts, tipo, dados = _planos.pop(plano, (0, "", None))
    if time.time() - ts > PLANO_S:
        return Resultado(False, "Esse pedido de apagar já venceu, senhor. Peça de novo.")
    if tipo == "assunto":
        n = fontes.apagar_assunto(dados)
        if not n:
            return Resultado(False, "Não havia mais nada sobre isso, senhor.")
        extra = " Os arquivos continuam no PC; se mudarem, eu leio de novo." if n.get("arquivos") else ""
        return Resultado(True, f"Apagado de verdade, senhor: {_lista(n)}.{extra}", "Apagado, senhor.")
    if tipo == "conversa":
        fontes.apagar_conversa(*dados)
        fontes.limpar_ram()
        return Resultado(True, "Conversa apagada, senhor.")
    _, copias = fontes.apagar_fatos(dados)
    return Resultado(True, f"Esquecido, senhor.{fontes._sobre_copias(copias)} Se mudar de ideia, diga “desfaz”.", "Esquecido, senhor.")


def _perguntar(sessao: str, tipo: str, dados, card: str, fala: str) -> tuple[str, str]:
    extras.confirmar(sessao, "apagar_memoria_escolhida", {"plano": _planejar(tipo, dados)}, fala)
    return card, fala


# ── O que ele fala ───────────────────────────────────────────────────────────

_CHAMA = r"(?:(?:ei|hey|ok|oi) )?(?:(?:friday|jarvis)[,:!]? )?(?:por favor,? )?"
_FIM = r"(?:,? (?:senhora|friday|jarvis|por favor))?"
_ESQ = r"(?:esquece|esqueca|esquecer|apaga|apague|apagar|pode esquecer|pode apagar)"
_PORTAO = re.compile(r"esque[cç]|apag|mem[oó]ria|corrig|conversa|privad|pode (?:voltar a )?guardar|(?:guarda|grava|memoriza)\b", re.I)
_ABRE = re.compile(rf"{_CHAMA}(?:abre|abra|abrir|mostra|mostre|mostrar|quero ver|deixa eu ver)(?: me)?(?: (?:a|sua|tua|minha))* memoria"
                   rf"(?: da friday)?(?: na tela)?{_FIM}")
_PRIVA = re.compile(rf"{_CHAMA}(?:nao (?:guarda|guarde|grava|grave|salva|salve|registra|registre) (?:nada d)?(?:essa|esta|a|nossa) conversa|"
                    rf"(?:ativa|liga|entra (?:em|no)|ativar|ligar) (?:o )?(?:modo privado|(?:modo )?conversa privada)|modo privado|conversa privada){_FIM}")
_GUARDE = re.compile(rf"{_CHAMA}(?:(?:ja )?pode (?:voltar a )?guardar(?: (?:de novo|(?:a|essa|esta|nossa) conversa))?|"
                     rf"(?:sai|sair|saia) d[oa] (?:modo privado|conversa privada)|desativa (?:o )?modo privado){_FIM}")
_CONVERSA = re.compile(rf"{_CHAMA}{_ESQ} (?:toda )?(?:a|essa|esta|nossa|a nossa)(?: ultima)? conversa(?: toda| inteira| anterior)?{_FIM}")
_ASSUNTO = re.compile(rf"^\s*(?:(?:ei|ok|oi)\s+)?(?:(?:friday|jarvis)\b[\s,:!]*)?(?:pode\s+)?(?:esque[cç][ae]r?|apag(?:a|ue|ar))\s+tudo"
                      r"(?:\s+(?:o\s+)?que\s+(?:(?:voc[eê]|vc)\s+(?:sabe|tem|guardou|lembra)|(?:eu\s+)?(?:te\s+)?(?:falei|disse|contei)))?"
                      r"\s+(?:sobre|a respeito d[aeo]s?)\s+(?P<x>.{2,80}?)[\s.!]*$", re.I)
_FATO = re.compile(r"^\s*(?:(?:ei|ok|oi)\s+)?(?:(?:friday|jarvis)\b[\s,:!]*)?(?:pode\s+)?(?:esque[cç][ae]r?|apag(?:a|ue) da mem[oó]ria)\s+que\s+"
                   r"(?P<x>.{3,200}?)[\s.!]*$", re.I)
_CORRIGE = re.compile(r"^\s*(?:(?:ei|ok|oi)\s+)?(?:(?:friday|jarvis)\b[\s,:!]*)?corri(?:ge|ja)(?:\s+(?:a[ií]|na mem[oó]ria))?(?:\s*[:,]\s*|\s+que\s+)"
                      r"(?P<x>.{3,200}?)[\s.!]*$", re.I)
_GUARDA_ISSO = re.compile(rf"{_CHAMA}(?:guarda|guarde|memoriza|memorize|grava|grave)(?: ai| na memoria)? que .+")
_MEU = re.compile(r"^(?:(?:o|a|os|as)\s+(?:n[uú]mero|nome|tamanho)\s+d[aeo]s?\s+)?(?:meus?|minhas?)\b", re.I)

_a_apagar: dict[str, str] = {}                   # sessao -> "esquece que ..." que ainda vai para o caderno


def _esquecer_fato(x: str, sessao: str) -> tuple[str, str] | None:
    pedido, todos = sm.palavras(x), sm.fatos()
    achados = [f for f in todos if sm.palavras(f["valor"]) == pedido] or [f for f in todos if pedido and pedido <= sm.palavras(f["valor"])]
    if len(achados) == 1:
        _, n = fontes.apagar_fatos([achados[0]["id"]])
        _registrar("Apaguei um fato da memória")
        r = f"Esquecido, senhor: {achados[0]['valor']}."
        return f"{r}{fontes._sobre_copias(n)} Se mudar de ideia, diga “desfaz”.", r
    if achados:
        lista = "\n".join(f"- {f['valor']}" for f in achados)
        q = f"Achei {len(achados)} fatos assim, senhor. Esqueço todos?"
        return _perguntar(sessao, "fatos", [f["id"] for f in achados], f"{q}\n{lista}", q)
    p = sm.partes(x)
    outro = next((f for f in todos if p and (q := sm.partes(f["valor"])) and sm.palavras(q[0]) == sm.palavras(p[0])), None)
    if outro:
        q = f"O que eu tenho guardado é: {outro['valor']}. Esqueço isso, senhor?"
        return _perguntar(sessao, "fatos", [outro["id"]], q, q)
    # sem fato guardado, "esquece que eu falei" e so conversa
    return ("Não tenho isso guardado como fato, senhor. Para apagar das conversas também, diga: esquece tudo sobre, e o assunto.",) * 2 \
        if _MEU.match(x) else None


def _corrigir(x: str) -> tuple[str, str] | None:
    p = sm.partes(x)
    if not p:
        return None                              # "corrige: nois vai" e pedido de portugues
    alvo = sm.palavras(p[0])
    velhos = [f for f in sm.fatos() if (q := sm.partes(f["valor"])) and sm.palavras(q[0]) == alvo]
    if not velhos and not _MEU.match(x):
        return None
    if _SIGILO.search(x):
        return ("Não guardo senhas nem dados de cartão na memória, senhor. Use um gerenciador de senhas.",) * 2
    if len(velhos) > 1:                          # "minha prima é alta" e "minha prima é a Gabriela": nao da para saber qual
        lista = "\n".join(f"- {f['valor']}" for f in velhos)
        q = "Tenho mais de um fato sobre isso, senhor. Corrija o certo na tela: diga “abre a memória”."
        return f"{q}\n{lista}", q
    g = sm.guardar(x, origem="corrigido pelo senhor", trocar=tuple(f["id"] for f in velhos))
    fontes._guardar_volta(g.voltar)
    _registrar("Corrigi um fato da memória" if velhos else "Guardei um fato na memória")
    if velhos:
        return (f"Troquei, senhor: era “{velhos[0]['valor']}”, agora é “{x}”.",) * 2
    return (f"Não tinha isso guardado, senhor. Guardei agora: {x}.",) * 2


def _registrar(texto: str) -> None:
    from features import actionlog
    actionlog.record("friday", "memoria", {"resultado": texto}, dry_run=False)


def _pedir_assunto(x: str, sessao: str) -> tuple[str, str]:
    if _norm(x) in ("mim", "eu", "tudo", "voce", "a gente", "nos"):
        return ("Isso apagaria tudo, senhor, e por fala eu não faço. Diga “abre a memória” e apague por assunto ou item.",) * 2
    alvo = Alvo(x)
    if not alvo:
        return ("Sobre o quê, senhor? Diga, por exemplo: esquece tudo sobre a Ana.",) * 2
    achado = fontes.prever(alvo)
    if not achado:
        return (f"Não tenho nada guardado sobre {alvo.texto}, senhor.",) * 2
    linhas = [f"- {len(v)} {_NOMES[c][len(v) > 1]}: " + "; ".join(f"“{e[:70]}”" for e in v[:3]) + ("; ..." if len(v) > 3 else "")
              for c, v in achado.items()]
    q = "Apago tudo isso? Não tem volta."
    resumo = _lista({c: len(v) for c, v in achado.items()})
    arq = " Os arquivos continuam no PC, só saem do que eu consulto." if "arquivos" in achado else ""
    return _perguntar(sessao, "assunto", alvo, f"Sobre {alvo.texto} eu tenho:\n" + "\n".join(linhas) + f"\n\n{AVISO}{arq}\n{q}",
                      f"Sobre {alvo.texto} eu tenho {resumo}. {q} Os backups antigos não mudam.")


def _pedir_conversa(sessao: str) -> tuple[str, str]:
    u = fontes.ultima_conversa(sessao)
    if not u:
        return ("Não tenho nenhuma conversa guardada, senhor.",) * 2
    s, ini, fim, n = u
    a, z = datetime.fromtimestamp(ini), datetime.fromtimestamp(fim)
    quando = f"de {a:%d/%m}, das {a:%H:%M} às {z:%H:%M}" + (f", com {n} mensage{'m' if n == 1 else 'ns'} suas" if n else "")
    q = f"Apago a conversa {quando}, senhor? Não tem volta."
    return _perguntar(sessao, "conversa", (s, ini, fim), f"{q}\nOs fatos que o senhor mandou guardar continuam. {AVISO}", q)


def _abrir(sessao: str) -> tuple[str, str]:
    from features.hub import hub
    laco = extras._loop
    if hub.subscribers("ui") and laco and laco.is_running():
        asyncio.run_coroutine_threadsafe(hub.publish("ui", "memoria_editavel.abrir", {}), laco)
        return ("Memória na tela, senhor.",) * 2
    return ("Não há nenhuma tela aberta para mostrar a memória, senhor. Pergunte: o que você sabe sobre mim?",) * 2


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) > 260 or "\n" in pergunta.strip() or not _PORTAO.search(pergunta):
        return None
    t, sessao = _norm(pergunta).strip(" .,!?"), sessao or ""
    prova = sessao.startswith("prova-")
    if ms.privada(sessao) and _GUARDA_ISSO.fullmatch(t):
        return ("Esta conversa está privada, senhor. Diga “pode guardar” e peça de novo.",) * 2
    if _GUARDE.fullmatch(t):
        return _voltar_a_guardar(sessao)
    # (casou?, o que fazer, a frase cita o que sai?)
    casos = ((_ABRE.fullmatch(t), lambda m: _abrir(sessao), False), (_PRIVA.fullmatch(t), lambda m: _privar(sessao), False),
             (_CONVERSA.fullmatch(t), lambda m: _pedir_conversa(sessao), True),
             (_ASSUNTO.match(pergunta), lambda m: _pedir_assunto(m["x"], sessao), True),
             (_FATO.match(pergunta), lambda m: _esquecer_fato(m["x"], sessao), True),
             (None if pergunta.strip().endswith("?") else _CORRIGE.match(pergunta), lambda m: _corrigir(m["x"]), False))
    for m, fazer, cita in casos:
        if m:
            if prova:
                return ("(simulado) mexeria na memória.",) * 2
            r = fazer(m)
            if r and cita:
                _a_apagar[sessao] = pergunta
            return r
    return None


def depois(pergunta: str, resposta: str, sessao: str) -> None:
    if ms.privada(sessao):
        _varrer(sessao)
    elif _a_apagar.get(sessao) == pergunta:
        _a_apagar.pop(sessao, None)
        fontes.apagar_pergunta(sessao, pergunta)


# ── Tela (/x/memoria_editavel), so neste PC ──────────────────────────────────

router = APIRouter(dependencies=[Depends(extras.so_deste_pc)])


class Texto(BaseModel):
    texto: str = Field(min_length=1, max_length=1500)


class Id(BaseModel):
    id: str = Field(min_length=3, max_length=400)


class Edicao(Id, Texto):
    pass


def _tentar(f, *a):
    try:
        return f(*a)
    except fontes.NaoDa as e:
        raise HTTPException(409, str(e)) from None


@router.get("")
def listar(categoria: str = "fatos", busca: str = "") -> dict:
    if categoria not in fontes.CATEGORIAS:
        raise HTTPException(404, "categoria desconhecida")
    itens, total = fontes.listar(categoria, busca[:100])
    return {"categorias": fontes.CATEGORIAS, "categoria": categoria, "itens": itens, "total": total}


@router.get("/exportar")
def exportar() -> Response:
    corpo = json.dumps({"exportado_em": datetime.now().isoformat(timespec="seconds"), **fontes.tudo()}, ensure_ascii=False, indent=1)
    return Response(corpo, media_type="application/json", headers={
        "Content-Disposition": f'attachment; filename="memoria-friday-{datetime.now():%Y-%m-%d}.json"', "Cache-Control": "no-store"})


@router.post("/editar")
def editar(e: Edicao) -> dict:
    return {"texto": _tentar(fontes.editar, e.id, e.texto)}


@router.post("/apagar")
def apagar(i: Id) -> dict:
    texto, token = _tentar(fontes.apagar_item, i.id)
    _registrar("Apaguei um item da memória")
    return {"texto": texto, "desfazer": token}


@router.post("/desfazer/{token}")
def desfazer(token: str) -> dict:
    try:
        ok = fontes.desfazer(token)
    except RuntimeError as e:
        raise HTTPException(409, f"Não deu para desfazer: {e}.") from None
    if not ok:
        raise HTTPException(409, "Já não dá para desfazer, senhor.")
    return {"texto": "Desfeito, senhor."}


@router.post("/assunto")
def assunto(t: Texto) -> dict:
    """Mostra o que sairia; so /assunto/<plano> apaga."""
    alvo = Alvo(t.texto[:80])
    achado = fontes.prever(alvo) if alvo else {}
    return {"plano": _planejar("assunto", alvo) if achado else "", "aviso": AVISO, "total": sum(map(len, achado.values())),
            "grupos": [{"nome": f"{len(v)} {_NOMES[c][len(v) > 1]}", "exemplos": [e[:160] for e in v[:5]]} for c, v in achado.items()]}


@router.post("/assunto/{plano}")
def apagar_assunto(plano: str) -> dict:
    r = apagar_memoria_escolhida(plano)
    if not r.ok:
        raise HTTPException(409, r.texto)
    _registrar("Apaguei um assunto da memória")
    return {"texto": r.texto}
