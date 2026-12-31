"""Modelos na conversa: qual esta em uso, quais ha, trocar para o de codigo e voltar.

A escolha e a trava da GPU ficam em ai/modelos.py. Aqui so entra o que o Senhor
diz, e a troca automatica: pergunta com codigo longo colado vai ao modelo de
codigo e a GPU volta; duvida de uma linha nao paga os ~20 s de ida e volta.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re

from ai import modelos

log = logging.getLogger("jarvis.modelos")

NOME = "modelos"
PASSO = ""                       # serve() poe: so aparece quando vai mesmo demorar


# ── O que o Senhor disse ─────────────────────────────────────────────────────

_VC = r"(?:voce|vc|a friday)"
_AGORA = r"(?: (?:agora|hoje|ai|aqui|neste momento|nesse momento|no momento|atualmente|nesta conversa|nessa conversa|por favor|friday|senhora))*"
_USANDO = r"(?:(?:esta|ta) (?:usando|rodando|utilizando)|usa|roda|utiliza|e|tem carregado)"
_QUAL = re.compile(
    rf"^(?:e )?(?:me (?:diz|diga|fala) )?(?:em |com |de )?(?:qual|que)(?: e)?(?: o)?"
    rf"(?: modelo(?: de (?:ia|linguagem|conversa|inteligencia artificial|llm))?(?: local)?(?: que)? "
    rf"(?:{_VC} {_USANDO}|(?:(?:esta|ta) )?(?:carregado |rodando )?na (?:gpu|placa de video))"
    rf"| (?:o )?seu modelo(?: de (?:ia|linguagem|conversa|inteligencia artificial))?(?: atual)?){_AGORA}$")
_TIPO = r"(?: de (?:ia|linguagem|inteligencia artificial)| locais)?"
_QUAIS = re.compile(
    rf"^(?:me )?(?:quais|que|quantos|lista|liste|mostra|mostre)(?: sao)?(?: os)?(?:"
    rf" modelos{_TIPO}(?: que)? (?:{_VC} (?:tem|usa|possui)|(?:(?:estao|voce tem|tem|temos|tenho) )?(?:instalados|no ollama|disponiveis no ollama))"
    rf"| seus modelos{_TIPO}(?: instalados)?){_AGORA}$")
_CODIGO = r"(?:de |para |pra )?(?:codigo|codigos|programacao|programar)"
_NORMAL = r"(?:normal|padrao|original|anterior|de antes|(?:de |para )?conversa)"
_FIM = r"(?: (?:agora|de novo|por favor|friday|aqui|nesta conversa|nessa conversa|nesta sessao|daqui para frente|a partir de agora))*$"
_USA = re.compile(
    r"^(?:(?:pode|por favor|agora|quero que voce|quero) )*"
    r"(?:us[ae]r?|troc(?:a|ar|que)|mud(?:a|ar|e)|pass(?:a|ar|e)|lig(?:a|ue)|ativ(?:a|e|ar)|coloc(?:a|ar|que)|volt(?:a|ar|e)|responda|responde)"
    rf"(?: a usar| para| pra| pro| ao| com| o)* modelo (?:(?P<codigo>{_CODIGO})|(?P<normal>{_NORMAL})|(?P<rapido>(?:mais )?rapido)|"
    rf"(?P<visao>(?:de |que (?:ve|enxerga) )?(?:visao|imagem|imagens))){_FIM}")
_PARA = re.compile(rf"^(?:(?:pode|por favor) )*(?:(?:para|pare|parar|deixa|deixe|pode parar) de usar|deslig(?:a|ue)|sai(?:a)? d?) ?o? modelo {_CODIGO}{_FIM}")


def _limpo(pergunta: str) -> str:
    from services import agir
    return re.sub(r"[\s,.!?;:]+", " ", agir._sem_nome(agir._norm(pergunta))).strip()


def pedido(pergunta: str) -> str:
    """qual | quais | usar:codigo | usar:conversa | usar:rapido | usar:visao | "" (nao e sobre isso)."""
    if len(pergunta) > 120 or "modelo" not in pergunta.lower():
        return ""
    t = _limpo(pergunta)
    if _QUAL.match(t):
        return "qual"
    if _QUAIS.match(t):
        return "quais"
    if _PARA.match(t):
        return "usar:conversa"
    if (m := _USA.match(t)):
        return "usar:" + {"normal": "conversa"}.get(m.lastgroup, m.lastgroup)
    return ""


def traduzir(pergunta: str, sessao: str) -> None:
    modelos.sessao_da_vez(sessao)


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if not (p := pedido(pergunta)):
        return None
    if p == "qual":
        return _qual(sessao)
    if p == "quais":
        return _quais(sessao)
    try:
        return _usar(p.split(":")[1], sessao)
    except modelos.ModeloIndisponivel as e:
        return str(e), str(e)


# ── Respostas ────────────────────────────────────────────────────────────────

def _falado(nome: str) -> str:
    """"qwen2.5-coder:7b" -> "qwen 2.5 coder": o resto a voz soletra."""
    base = nome.split("/")[-1].split(":")[0].replace("-", " ").replace("_", " ")
    return re.sub(r"(?<=[a-z])(?=\d)", " ", base, count=1)


def _duas(frase: str, *nomes: str) -> tuple[str, str]:
    """A mesma frase para a tela (nome exato) e para a voz."""
    return frase.format(*nomes), frase.format(*map(_falado, nomes))


def _qual(sessao: str) -> tuple[str, str]:
    from ai.client import modelo_conversa
    nome = modelo_conversa()
    if modelos.escolhida(sessao):
        card, fala = _duas("Nesta conversa estou usando o {}, que o senhor pediu. Para voltar: \"volta para o modelo normal\".", nome)
    else:
        card, fala = _duas("Estou usando o {}, senhor, aqui no seu PC.", nome)
    pesado = modelos.na_gpu_agora()
    if pesado and pesado != nome:
        card += f" Neste momento a placa de vídeo está com o {pesado}: estou {modelos.em_andamento()}."
    return card, fala


def _quais(sessao: str) -> tuple[str, str]:
    from ai.client import modelo_conversa
    lista = modelos.instalados()
    if lista is None:
        return ("O Ollama não respondeu, senhor: não consigo ver os modelos instalados agora.",) * 2
    linhas, faltam, usados = [], [], set()
    for tarefa in ("conversa", "codigo", "visao"):
        try:
            nome = modelos.modelo_para(tarefa)
        except modelos.SemModelo:
            nome = ""
        falta = modelos.como_instalar(tarefa)
        dito = modelos.TAREFAS[tarefa].capitalize()
        if falta:
            faltam.append(modelos.TAREFAS[tarefa])
        usados.add(nome)
        gb = next((m["gb"] for m in lista if m["nome"] == nome), 0)
        linhas.append(f"- **{dito}:** {nome or 'nenhum instalado'}" + (f" ({gb:.1f} GB)".replace(".", ",", 1) if gb else "")
                      + (" · em uso" if nome == modelo_conversa() and tarefa == "conversa" else "")
                      + (f" · para ter o ideal, rode `{falta.split(' (')[0]}`" if falta else ""))
    outros = [m["nome"] for m in lista if m["nome"] not in usados]
    if outros:
        linhas.append(f"- **Também instalados:** {', '.join(outros)}")
    n = len(lista)
    card = f"Modelos no seu PC, senhor ({n}):\n" + "\n".join(linhas)
    fala = f"São {n} modelos, senhor. " if n != 1 else "Só um modelo, senhor. "
    fala += f"Converso com o {_falado(modelo_conversa())}."
    if faltam:
        fala += f" Falta o de {' e o de '.join(faltam)}; o comando está na tela."
    return card, fala


def _usar(tarefa: str, sessao: str) -> tuple[str, str]:
    from ai.client import modelo_conversa
    if tarefa == "visao":
        nome = modelos.modelo_para("visao")          # SemModelo ja diz o que instalar
        return _duas("O {} entra sozinho quando há uma imagem para ver, senhor. Na conversa sigo com o {}.", nome, modelo_conversa())
    antes = modelo_conversa()
    if tarefa == "conversa":
        if not modelos.escolhida(sessao):
            return _duas("Já estou no modelo normal, senhor: {}.", antes)
        return _duas("Voltando para o {}, senhor. Uns 10 segundos.", modelos.escolher(sessao, "conversa"))
    if modelos.modelo_para(tarefa) == antes:
        falta = modelos.como_instalar(tarefa)
        if falta:
            frase = f"Não tenho um modelo só para {modelos.TAREFAS[tarefa]}, senhor. Sigo com o {{}}."
            card, fala = _duas(frase, antes)
            return f"{card} Para instalar: `{falta}`", f"{fala} O comando para instalar está na tela."
        return _duas(f"O {{}} já é o meu modelo de {modelos.TAREFAS[tarefa]} e está em uso, senhor.", antes)
    return _duas("Certo, senhor: nesta conversa uso o {}. A troca leva uns 10 segundos; para voltar, diga "
                 "\"volta para o modelo normal\".", modelos.escolher(sessao, tarefa))


# ── Troca automatica: so quando compensa ─────────────────────────────────────

_CERCA = re.compile(r"```[^\n]*\n(.*?)(?:```|\Z)", re.S)
_LINHA_CODIGO = re.compile(r"^\s*(?:def|class|import|from|return|const|let|var|function|public|private|elif|SELECT|INSERT|#include|</?\w+)\b"
                           r"|[;{}]\s*$|^\s*(?:if|for|while|with|try|else)\b.*:\s*$|^\s*[\w.\[\]]+ [-+*]?= \S", re.M)
_ESCREVER = re.compile(r"\b(?:escrev[ae]r?|implement[ae]r?|refator[ae]r?|reescrev[ae]r?|ger[ae]r?|desenvolv[ae]r?|mostr[ae])\b.{0,60}"
                       r"\b(?:fun[cç](?:ão|ao|ões|oes)|classes?|script|algoritmo|quer(?:y|ies)|endpoints?|componente|m[oó]dulo|testes unit[aá]rios|"
                       r"c[oó]digo)\b", re.I | re.S)
LINHAS_MIN = 12
PEDIDO_MIN = 160


def compensa(pergunta: str) -> bool:
    """Vale os ~20 s de ida e volta? Codigo longo colado, ou pedido detalhado de codigo novo."""
    blocos = "\n".join(_CERCA.findall(pergunta))
    if blocos.count("\n") >= LINHAS_MIN:
        return True
    if len(_LINHA_CODIGO.findall(pergunta)) >= LINHAS_MIN:
        return True
    return len(pergunta) >= PEDIDO_MIN and bool(_ESCREVER.search(pergunta))


def _troca_util(pergunta: str) -> bool:
    if os.getenv("JARVIS_TROCA_AUTO", "1").strip() == "0" or not modelos.conhecidos() or not compensa(pergunta):
        return False
    from ai.client import modelo_conversa
    return modelos.modelo_para("codigo") != modelo_conversa()


def _so_conversa(pergunta: str) -> bool:
    """Ferramenta, memoria e internet tem caminho proprio; aqui so o que iria direto ao modelo."""
    from services import agir, base_pessoal, internet
    return not (pergunta.startswith("/") or agir.composto(pergunta) or agir.quer_acao(pergunta)
                or base_pessoal.pessoal(pergunta) or internet.precisa_internet(pergunta))


def serve(pergunta: str, sessao: str) -> bool:
    global PASSO
    PASSO = ""
    if (sessao or "").startswith("prova-"):          # a prova mede o modelo de conversa
        return False
    espera = modelos.conversa_espera()
    util = _troca_util(pergunta)
    if not (espera or util) or not _so_conversa(pergunta):
        return False
    PASSO = (f"Na fila da placa de vídeo: estou {modelos.em_andamento()}" if espera else modelos.frase_troca("codigo"))
    return True


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if _troca_util(pergunta):
        try:
            with modelos.pesado("codigo", "respondendo uma pergunta de código", espera=5) as nome:
                texto = _perguntar(pergunta, sessao, nome)
            if texto:
                return _pronto(pergunta, texto)
        except Exception as e:                       # ocupada ou falhou: o de conversa responde
            log.info("[MODELOS] sem o modelo de codigo: %s", e)
    texto = _perguntar(pergunta, sessao, None)
    return _pronto(pergunta, texto) if texto else None


def _perguntar(pergunta: str, sessao: str, modelo: str | None) -> str:
    from ai.client import get_ai_client, modelo_conversa
    from services import chat_service as cs, llm_service
    msgs = cs._build_direct_chat_messages(pergunta, sessao)
    extra = {"model": modelo, "num_predict": 1200} if modelo else {}
    texto = get_ai_client().responder(msgs, timeout=180, **extra)
    llm_service._origem(f"ollama:{modelo or modelo_conversa()}")
    return texto


def _pronto(pergunta: str, texto: str) -> tuple[str, str]:
    from core.resposta_guard import sanitizar
    from services import chat_service as cs
    texto = cs._sem_mentira(pergunta, cs._em_portugues(pergunta, sanitizar(texto)))
    if "```" not in texto and len(texto) <= 350:
        return texto, texto
    return texto, "A resposta está na tela, senhor."


async def laco() -> None:
    """Sem isto a troca automatica so saberia o que ha instalado depois da primeira pergunta."""
    while True:
        await asyncio.to_thread(modelos.instalados)
        await asyncio.to_thread(modelos.expirar)
        await asyncio.sleep(60)
