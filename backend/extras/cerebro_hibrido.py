"""Cerebro hibrido: o modelo local cuida do dia a dia; o grande (Claude/ChatGPT) so
entra em pergunta dificil e com o "sim" do Senhor, porque custa e sai do PC.

"pergunta pro Claude X" ja e a permissao. O que sai, o teto e o registro ficam em
_cerebro.py; o envio, em services/llm_service.perguntar_ao_grande.
"""
from __future__ import annotations

import logging
import re
import time

from extras import _cerebro as cerebro

log = logging.getLogger("jarvis.cerebro")

NOME = "cerebro_hibrido"
PASSO = ""                                        # serve() troca: so aparece quando vai mesmo mandar
ESPERA_S = 120

_pendentes: dict[str, tuple[str, float]] = {}     # sessao -> (pergunta oferecida, ate quando)
_decididas: dict[str, tuple[str, bool]] = {}      # sessao -> (pergunta, mandar?) so nesta mensagem


# ── O que o Senhor disse ─────────────────────────────────────────────────────

_CLAUDE = r"claude(?! code)"
_GPT = r"chat ?gpt|gpt(?![-\w])|open ?ai"
_GRANDE = rf"(?P<quem>{_CLAUDE}|{_GPT}|(?:modelo|c[ée]rebro) (?:grande|maior|externo|mais forte))(?![-\w])"
_CHAMA = r"^\s*(?:(?:ei|ok|oi)[ ,]+)?(?:(?:friday|jarvis)[ ,.:!]+)?(?:(?:por favor|pode|poderia)[ ,]+)?"
_EXPLICITO = (
    re.compile(rf"{_CHAMA}(?:pergunt(?:a|e|ar)|consult(?:a|e|ar))(?: (?:isso|isto))?(?: (?:pro|pra|para|ao|à|a|com))?(?: [oa])? {_GRANDE}"
               r"(?P<q>.*)$", re.I | re.S),
    re.compile(rf"{_CHAMA}(?:us(?:a|e|ar)|respond(?:e|a|er) com|quero (?:usar )?) ?o? ?{_GRANDE}"
               r"(?P<q>\s*[,:.]\s*.*|\s*|\s+(?:para|pra|e|nis[st]o|nessa|dessa vez)\b.*)$", re.I | re.S),
    re.compile(rf"{_CHAMA}(?P<q>(?:expli(?:ca|que)|respond[ea]|resolv[ea]|compar[ae]|analis[ae]|o que|qual|como|por ?que)\b.*?)"
               r",? (?:usando|com) o (?P<quem>modelo (?:grande|maior|externo|mais forte))\s*[.?!]*\s*$", re.I | re.S),
)
_LIGACAO = re.compile(r"^[\s,:.;-]*(?:(?:para|pra) (?:me )?(?:responder|dizer)\b|(?:para|pra|sobre|se)\b(?= (?:isso|essa|esta))|e\b)?[\s,:.;-]*", re.I)
_ESSA_MESMA = re.compile(r"^(?:(?:para|pra|n|sobre|de|com)? ?(?:isso|isto|nisso|nisto|(?:n?essa|n?esta|a mesma)(?: (?:pergunta|quest[ãa]o))?)|"
                         r"de novo|dessa vez|por favor|agora|responde|responda)*[\s.!?]*$", re.I)
_VALE_A_PENA = re.compile(r"\b(?:vale a pena|compensa|é bom|e bom|sai caro)\b", re.I)


def explicito(texto: str) -> tuple[str, str] | None:
    """"pergunta pro Claude X" -> (X, "claude"). X vazio = a pergunta anterior."""
    if len(texto) > 6000 or not re.search(r"claude|gpt|open ?ai|modelo|c[ée]rebro", texto[:200] + texto[-60:], re.I):
        return None
    for padrao in _EXPLICITO:
        if m := padrao.match(texto):
            nome = m["quem"].lower()
            quem = "claude" if nome.startswith("claude") else "openai" if re.match(_GPT, nome) else ""
            q = _LIGACAO.sub("", m["q"], count=1).strip()
            if len(q) < 60 and _VALE_A_PENA.match(q):     # "usar o Claude vale a pena?" e pergunta sobre ele
                return None
            return ("" if _ESSA_MESMA.match(q) else q), quem
    return None


_QUANTO = re.compile(r"\b(?:quanto|quantas (?:chamadas|perguntas|vezes)|quantos tokens)\b.{0,40}\b(?:gast\w+|us\w+|fo(?:i|ram)|fiz|fez|mand\w+|cust(?:ou|aram))\b"
                     r".{0,40}\b(?:claude(?! code)|chat ?gpt|openai|(?:modelo|c[ée]rebro) (?:grande|maior|externo))\b", re.I | re.S)
_MANDA = re.compile(r"^(?:sim |pode |claro |ok )*(?:pode )?(?:manda|mandar|pergunta|perguntar|usa|usar)"
                    r"(?: (?:sim|la|ela|so a pergunta|(?:pro|pra|para|ao|o|para o) (?:claude|chat ?gpt|modelo grande)|senhora|friday|por favor))*$")
_FICA = re.compile(r"^(?:nao |n |melhor nao )*(?:(?:pode )?(?:responde|responda|responder|usa|use|fica|vai)(?: (?:voce|vc|mesmo|mesma|com|o|no|local|seu|modelo|aqui))+"
                   r"|nao (?:manda|mande|pode|usa|use|pergunta)(?: nao)?)$")


def _sim_ou_nao(texto: str) -> bool | None:
    from services import agir
    t = re.sub(r"[\s,.!?]+", " ", agir._sem_nome(agir._norm(texto))).strip()
    if agir._NAO.match(t) or _FICA.match(t):
        return False
    return True if agir._SIM.match(t) or _MANDA.match(t) else None


# ── Ganchos ──────────────────────────────────────────────────────────────────

def traduzir(pergunta: str, sessao: str) -> str | None:
    """O "sim"/"nao" vira a pergunta que esperava: ela segue o caminho normal ("nao" = modelo
    local) e e ela, nao o "sim", que fica no historico."""
    _decididas.pop(sessao, None)
    q, ate = _pendentes.pop(sessao, ("", 0.0))
    if not q or time.time() > ate or len(pergunta) > 80:
        return None
    mandar = _sim_ou_nao(pergunta)
    if mandar is None:
        return None                               # mudou de assunto: o "sim" de depois nao vale
    _decididas[sessao] = (q, mandar)
    return q


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) < 200 and _QUANTO.search(pergunta):
        return cerebro.resumo()
    pedido = explicito(pergunta)
    if not pedido:
        return None
    from services import llm_service as llm
    q, quem = pedido
    frase = llm.por_que_nao_grande(quem) or ("" if q or _anterior(sessao) else "Qual é a pergunta, senhor?")
    return (frase, frase) if frase else None


def serve(pergunta: str, sessao: str) -> bool:
    global PASSO
    PASSO = ""
    if (sessao or "").startswith("prova-"):       # a prova mede o modelo local e nunca gasta
        return False
    pedido = explicito(pergunta)
    decidida = _decididas.get(sessao)
    if pedido or decidida:
        from services import llm_service as llm
        PASSO = f"Perguntando ao {llm.NOMES.get(llm.grande(pedido[1] if pedido else ''), 'modelo grande')}"
        return bool(pedido or decidida[1])
    return _vale_oferecer(pergunta, sessao)


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    from services import llm_service as llm
    decidida = _decididas.pop(sessao, None)
    if decidida:
        return _mandar(decidida[0], "", sessao)
    if (pedido := explicito(pergunta)):
        q = pedido[0] or _anterior(sessao)
        return _mandar(q, pedido[1], sessao) if q else ("Qual é a pergunta, senhor?",) * 2
    _pendentes[sessao] = (pergunta, time.time() + ESPERA_S)
    return (f"Essa é difícil para o modelo local. Posso mandar só a pergunta para o {llm.NOMES[llm.grande()]}, senhor?",) * 2


# ── Por dentro ───────────────────────────────────────────────────────────────

def _vale_oferecer(q: str, sessao: str) -> bool:
    """So quando a pergunta iria para a conversa do modelo local: o que as notas, as
    ferramentas, a internet ou outro extra respondem nao precisa de ninguem de fora."""
    from services import llm_service as llm
    if cerebro.modo() != "perguntar" or q.startswith("/") or not cerebro.vai_sozinha(q) or not llm.dificil(q):
        return False
    if llm.por_que_nao_grande():
        return False
    from services import agir, base_pessoal, internet
    if agir.composto(q) or agir.quer_acao(q) or base_pessoal.pessoal(q) or internet.precisa_internet(q):
        return False
    import extras
    return not any(f(q, sessao) for m, _ in extras.respondedores()
                   if extras.nome(m) != NOME and (f := getattr(m, "serve", None)))


def _anterior(sessao: str) -> str:
    from services.session_store import get_history
    for m in reversed(get_history(sessao)):
        if m.get("role") == "user":
            texto = str(m.get("content") or "").strip()
            pedido = explicito(texto)
            if not pedido or pedido[0]:
                return pedido[0] if pedido else texto
    return ""


def _mandar(q: str, quem: str, sessao: str) -> tuple[str, str]:
    from services import llm_service as llm
    try:
        texto = llm.perguntar_ao_grande(q, quem)
    except cerebro.SemGrande as e:
        return _com_o_local(q, sessao, str(e))
    origem, nome = llm.ultima_origem(), llm.NOMES[llm.grande(quem)]
    try:
        from services import conhecimento
        conhecimento.professor(q, texto, origem)  # da proxima vez responde sozinha, sem gastar
    except Exception as e:
        log.warning("[CEREBRO] professor: %s", e)
    return f"{texto}\n\nFonte: {nome} ({cerebro.usadas_hoje()} de {cerebro.limite()} chamadas de hoje)", _fala(texto, nome)


def _com_o_local(q: str, sessao: str, motivo: str) -> tuple[str, str]:
    from core.resposta_guard import sanitizar
    from services import chat_service as cs, llm_service as llm
    try:
        texto = sanitizar("".join(llm.call_llm_stream(cs._build_direct_chat_messages(q, sessao), force_local=True))).strip()
    except Exception as e:
        log.warning("[CEREBRO] local: %s", e)
        texto = ""
    if not texto:
        return (f"{motivo} E o modelo local também não respondeu.",) * 2
    return f"{motivo} Resposta do modelo local:\n\n{texto}", f"{motivo} {_fala(texto, 'modelo local')}"


def _fala(texto: str, nome: str) -> str:
    """As primeiras frases; o resto se le na tela."""
    limpo = re.sub(r"\s+", " ", re.sub(r"[*_`]", "", re.sub(r"```[\s\S]*?(?:```|\Z)|^\s*[#>|].*$", " ", texto, flags=re.M))).strip()
    curta = ""
    for frase in re.split(r"(?<=[.!?])\s+", limpo):
        if curta and len(curta) + len(frase) > 260:
            break
        curta = f"{curta} {frase}".strip()
    if not curta or len(curta) > 400:
        return f"A resposta do {nome} está na tela, senhor."
    return curta if curta == limpo else f"{curta} O resto está na tela, senhor."
