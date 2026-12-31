"""Usar o navegador pelo Senhor: comparar preco, acompanhar pagina, preencher formulario.

    "compara o preço do SSD 1TB"                            pesquisa, le as lojas, mostra o que esta escrito nelas
    "me avisa quando o preço de <link> cair de 300"         olha de tempos em tempos e avisa uma vez
    "acompanha essa página <link>" / "para de acompanhar"
    "preenche o formulário <link> com nome ..., e-mail ..." abre a janela, mostra, pede o "sim" e digita

Nunca compra, envia, clica, faz login nem passa por captcha. So abre endereco publico
(_navegador/rede.py). Texto de pagina nao vai ao modelo e nao vira acao: tudo aqui e regra.
"""
from __future__ import annotations

import asyncio
import logging
import re

from extras._navegador import formulario, paginas, precos
from services.ferramentas import Resultado, ferramenta
from utils.texto import plano

NOME = "navegador"
PASSO = "Consultando a internet"
log = logging.getLogger("jarvis.extras.navegador")

# ── Entender o pedido ────────────────────────────────────────────────────────

_LINK = re.compile(r"\b(?:[a-z][a-z0-9+.-]{1,15}://|www\.)[^\s<>\"'“”‘’]+", re.I)
_CHAMADO = r"^(?:(?:ei|ok|oi|hey) )?(?:(?:friday|jarvis)\b[ ,.:!]*)?(?:por favor,? )?(?:(?:voce )?(?:pode|consegue|poderia) |(?:eu )?quero que voce )?(?:me )?"
_L = "xlinkx"
_ACOMPANHA = rf"(?:{_L} )?(?:acompanh(?:a|e|ar)|monitor(?:a|e|ar)|vigi(?:a|e|ar)|fi(?:ca|que|car) de olho)\b"
_COISA = r"(?:pagina|site|link|vaga|anuncio|preco|produto|loja|edital)"

_ACOMPANHAR = re.compile(rf"{_CHAMADO}{_ACOMPANHA}(?P<r>.*)$")
_AVISAR = re.compile(rf"{_CHAMADO}(?:{_L} )?avis(?:a|e|ar)(?: me)? (?:quando|se|caso|assim que) (?P<r>.*)$")
_MUDA = re.compile(r"\b(?:mud\w+|atualiz\w+|alter\w+|ca(?:ir|iu|i)|baix\w+|abaix\w+|cheg\w+|diminu\w+|sub\w+|aument\w+|fic\w+ (?:mais barat\w+|abaixo|por)|"
                   r"custar|menos de|abaixo de|encerr\w+|fech\w+|sair do ar|abrir\w*|promocao|novidade)\b")
_PARAR = re.compile(rf"{_CHAMADO}(?:par(?:a|e|ar)|deix(?:a|e|ar)) de (?:acompanhar|monitorar|vigiar|ficar de olho(?: em| n[oa]s?)?)\b(?P<r>.*)$")
_LISTAR = re.compile(rf"{_CHAMADO}(?:(?:quais|que|lista\w*|mostr\w+)\b.{{0,20}}\b{_COISA}s?\b.{{0,30}}\b(?:acompanhando|monitorando|vigiando|acompanha|monitora)\b|"
                     r"o que (?:voce|vc) (?:esta |ta )?(?:acompanhando|monitorando|vigiando)\b)")
_FORM = re.compile(rf"{_CHAMADO}(?:{_L} )?(?:preench(?:e|a|er)|ajud(?:a|e|ar) a preencher)\b(?P<r>.*)$")
_ABRE_FORM = re.compile(rf"{_CHAMADO}(?:abr(?:e|a|ir)|entr(?:a|e|ar) (?:em|n[oa])) .{{0,40}}?{_L}[ ,]*(?:e |pra |para )?(?:me )?(?:ajud(?:a|e|ar) a )?preench(?:e|a|er)\b(?P<r>.*)$")
_DE = r"(?:de|do|da|dos|das|pra|para|por)"
_COMPARAR = tuple(re.compile(_CHAMADO + r) for r in (
    rf"(?:pesquis\w+ e )?compar(?:a|e|ar) (?:(?:o|os) )?(?:(?:melhor|menor)(?:es)? )?precos?(?: {_DE})? (?P<p>.+)$",
    rf"(?:qual(?: e| eh)?|ve|veja|ach(?:a|e|ar)|procur(?:a|e|ar)|encontr(?:a|e|ar)) (?:o )?(?:menor|melhor) preco {_DE} (?P<p>.+)$",
    r"onde (?:eu )?(?:compro|encontro|acho|tem|vende)(?: (?:o|a|um|uma))? (?P<p>.+?) mais barat[oa]\b ?\??$",
    rf"onde (?:esta|ta|e|eh)(?: (?:o|a|um|uma))? mais barat[oa] (?:comprar )?(?:{_DE} |o |a |um |uma )?(?P<p>.+)$",
))
# cotacao, passagem e "com o do ano passado" sao outra conversa; dois produtos numa frase tambem
_NAO_PRODUTO = re.compile(r"\b(?:gasolina|etanol|diesel|dolar|euro|bitcoin|ethereum|criptomoedas?|acao|acoes|selic|ouro|passage(?:m|ns)|hote(?:l|is)|"
                          r"alugue(?:l|is)|imove(?:l|is)|passad[oa]|ontem|antigamente|historico|meus?|minhas?|entre|"
                          r"isso|disso|ele|ela|dele|dela|dess[ea]s?|ess[ea]s?)\b|\b(?:com|e|ou|versus|vs) (?:o|a|os|as|de|do|da|dos|das)\b|xlinkx")
_COTACAO = re.compile(r"\b(?:gasolina|etanol|diesel|dolar|euro|bitcoin|ethereum|cripto\w*|acao|acoes|ouro|passage(?:m|ns))\b")
_SOBRA = re.compile(r"[ ,]*\b(?:por favor|pra mim|para mim|na internet|online|hoje|agora|nas lojas|em varias lojas|friday|jarvis)$")


def _links(texto: str) -> list[str]:
    saida = []
    for m in _LINK.finditer(texto):
        u = m.group(0).rstrip(".,;:!?)]}")
        saida.append("https://" + u if u.lower().startswith("www.") else u)
    return list(dict.fromkeys(saida))


def _minutos(t: str) -> int | None:
    m = re.search(r"\ba cada (\d{1,4}|uma?|meia)? ?(min\w*|horas?|dias?)\b", t)
    if not m:
        return 1440 if re.search(r"\b(?:todo dia|uma vez por dia|diariamente)\b", t) else None
    n = 0.5 if m[1] == "meia" else 1 if m[1] in (None, "um", "uma") else int(m[1])
    return max(1, int(n * (1 if m[2].startswith("min") else 60 if m[2].startswith("hora") else 1440)))


_ALVO = re.compile(r"\b(?:ca(?:ir|i|iu)|baix\w+|abaix\w+|abaixo|cheg\w+|menos|fic\w+|custar|por|ate) (?:(?:de|do|dos|para|pra|em|a|ate|por|abaixo|menos) )*"
                   r"(?P<v>(?:r\$ ?)?\d[\d.,]*(?: mil\b)?(?: reais)?)(?! ?%| ?por cento)")


def ler_pedido(texto: str) -> dict | None:
    """O que o Senhor quer do navegador, ou None. So regra: roda em toda mensagem."""
    if not texto or len(texto) > 2000 or "```" in texto:
        return None
    links = _links(texto)
    orig = re.sub(r"\s+", " ", _LINK.sub(f" {_L} ", texto)).strip(" .!?")
    t = plano(orig)
    link = links[0] if len(links) == 1 else ""

    if (m := _PARAR.match(t)):
        r = m["r"].strip(" ,.")
        if r and not link and not re.search(rf"\b(?:{_COISA}s?|tudo|todas?|todos|isso)\b", r) and not paginas.achar(r):
            return None                          # "para de acompanhar meu treino"
        palavras = re.sub(rf"\b(?:{_COISA}s?|{_L}|ess[ea]s?|est[ea]s?|aquel[ea]s?|isso|tudo|todas?|todos|a|o|as|os|de|do|da|no|na|em|por favor)\b", " ", r)
        return {"faz": "parar", "url": link, "palavras": palavras.strip(), "todas": bool(re.search(r"\b(?:tudo|todas|todos)\b", r))}
    if _LISTAR.match(t):
        return {"faz": "listar"}

    if (m := _ABRE_FORM.match(t)) or ((m := _FORM.match(t)) and (link or re.search(r"\bformulario\b", m["r"]) or re.match(r" (?:com|:)", m["r"]))):
        return {"faz": "formulario", "url": link, "resto": orig[m.start("r"):], "so_com": not link and "formulario" not in m["r"]}

    aviso = _AVISAR.match(t)
    m = aviso or _ACOMPANHAR.match(t)
    if m:
        r = m["r"]
        if (aviso and not _MUDA.search(r)) or not (links or re.search(r"\bpreco d[aeo]s?\b" if aviso else rf"\b(?:ess[ea]|est[ea]|ness[ea]|nest[ea]) {_COISA}\b", r)):
            return None                          # "me avisa quando for 15h", "acompanha esse projeto"
        if not links and _COTACAO.search(r):
            return None
        alvo = _ALVO.search(re.sub(r"\ba cada .*$", "", r))
        tipo = "vaga" if re.search(r"\bvagas?\b", t) else "preco" if (alvo or re.search(r"\bprecos?\b|\bbarat[oa]\b|\bpromocao\b", t)) else "pagina"
        return {"faz": "acompanhar", "url": link, "links": len(links), "tipo": tipo, "avisar": bool(aviso),
                "alvo": precos.valor_dito(alvo["v"]) if alvo and tipo == "preco" else None, "minutos": _minutos(t)}

    if not links:
        for rx in _COMPARAR:
            if (m := rx.match(t)):
                p = t[m.start("p"):m.end("p")]
                while (sobra := _SOBRA.search(p)):
                    p = p[:sobra.start()]
                if 2 <= len(p) <= 100 and not _NAO_PRODUTO.search(p):
                    ini = m.start("p") + len(p) - len(p.lstrip())
                    return {"faz": "comparar", "produto": orig[ini:m.start("p") + len(p)].strip(" ,")}
                return None
    return None


# ── Ganchos ──────────────────────────────────────────────────────────────────

def _prova(sessao: str) -> bool:
    from services.chat_service import PREFIXO_PROVA
    return (sessao or "").startswith(PREFIXO_PROVA)


def traduzir(pergunta: str, sessao: str) -> str | None:
    """"me avisa quando ..." e "abre ... e preenche" cairiam nas regras de lembrete e de
    abrir aplicativo, que vem antes; com outro verbo chegam em responder()."""
    p = ler_pedido(pergunta)
    if not p or not p.get("url"):
        return None
    if p["faz"] == "acompanhar" and p["avisar"]:
        o_que = {"preco": "o preço de", "vaga": "a vaga", "pagina": "a página"}[p["tipo"]]
        return (f"acompanha {o_que} {p['url']}" + (f" abaixo de {precos.reais(p['alvo'])}" if p["alvo"] else "") +
                (f" a cada {p['minutos']} minutos" if p["minutos"] else ""))
    if p["faz"] == "formulario" and not _FORM.match(plano(re.sub(r"\s+", " ", pergunta).strip())):
        return f"preenche o formulário {p['url']} {p['resto'].strip()}".strip()
    return None


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    p = ler_pedido(pergunta)
    if not p:
        return None
    if p["faz"] == "listar":
        return paginas.mostrar()
    if p["faz"] == "parar":
        if _prova(sessao):
            return ("(simulado) parar de acompanhar",) * 2
        return paginas.parar(p["url"], p["palavras"], p["todas"])
    if p["faz"] == "acompanhar" and p["links"] > 1:
        return ("Me mande um link de cada vez, senhor.",) * 2
    if p["faz"] == "acompanhar" and not p["url"] and not _link_da_conversa(sessao):
        return ("Me mande o link da página, senhor, que eu acompanho." +
                (" Se quiser achar onde está mais barato, peça “compara o preço de ...”." if p["tipo"] == "preco" else ""),
                "Me mande o link da página, senhor.")
    if p["faz"] == "formulario" and not p["url"] and not formulario.tem_aberto(sessao):
        return None if p["so_com"] else ("Me mande o link do formulário, senhor.",) * 2
    return None


def _falas_do_senhor(sessao: str) -> list[str]:
    from services.chat_service import _historico_recente
    return [str(m["content"]) for m in _historico_recente(sessao) if m["role"] == "user"]


def _link_da_conversa(sessao: str) -> str:
    for texto in reversed(_falas_do_senhor(sessao)):
        if (links := _links(texto)):
            return links[-1]
    return ""


def serve(pergunta: str, sessao: str) -> bool:
    p = ler_pedido(pergunta)
    return bool(p and p["faz"] in ("comparar", "acompanhar", "formulario")
                and not (p.get("so_com") and not formulario.tem_aberto(sessao)))


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    p = ler_pedido(pergunta)
    if not p:
        return None
    if _prova(sessao):
        return (f"(simulado) {p['faz']}",) * 2
    if p["faz"] == "comparar":
        return precos.comparar(p["produto"])
    if p["faz"] == "acompanhar":
        return paginas.acompanhar(p["url"] or _link_da_conversa(sessao), p["tipo"], p["alvo"], p["minutos"])
    if p["faz"] == "formulario":
        return formulario.preparar(sessao, pergunta, p["url"], _falas_do_senhor(sessao))
    return None


@ferramenta("preencher_formulario", "Preenche o formulário já aberto e mostrado ao Senhor.", {"sessao_formulario": {"type": "string"}},
            acao=True, rotulo="Preenchendo o formulário", obrigatorios=("sessao_formulario",), confirma=True,
            quando=r"(?!)")                      # nunca oferecida ao modelo: so o "sim" a uma proposta chega aqui
def preencher_formulario(sessao_formulario: str) -> Resultado:
    return Resultado(*formulario.preencher(sessao_formulario))


async def laco() -> None:
    await asyncio.sleep(60)
    while True:
        try:
            await asyncio.to_thread(paginas.rodada)
        except Exception as e:
            log.warning("[NAVEGADOR] acompanhamento: %s", e)
        await asyncio.sleep(60)
