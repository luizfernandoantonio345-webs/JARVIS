"""Entende os pedidos de e-mail por regra, sem modelo.

As regex rodam sobre `plano()`: minusculas, sem acento e com o MESMO tamanho da
frase, para recortar nome e texto da frase original, com acento.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .correio import ENDERECO


def nfc(t: str) -> str:
    return re.sub(r"[ \t]+", " ", unicodedata.normalize("NFC", t or "")).strip()


def plano(t: str) -> str:
    return "".join((unicodedata.normalize("NFKD", c)[0].lower() or c)[0] for c in t)


@dataclass
class Pedido:
    quem: str = ""
    liga: str = ""                               # dizendo, pedindo, perguntando, sobre...
    msg: str = ""
    assunto: str = ""
    destino: tuple[str, str] | None = None       # (nome, endereco) ja decidido
    pronto: str = ""                             # texto que nao passa mais pelo modelo
    sobra: str = ""                              # segundo pedido na mesma frase


_INI = (r"^(?:(?:ei|ok|oi|friday|jarvis|por favor|agora|entao|nao)[\s,.!]+)*"
        r"(?:(?:(?:voce|vc) )?(?:pode|consegue|poderia|quero que (?:voce|vc)|preciso que (?:voce|vc)|quero|preciso) )?(?:me )?")
_ENVIA = r"(?:mand[ae]r?|envi[ae]r?|respond(?:e|a|er))"
_ESCREVE = r"(?:escrev(?:e|a|er)|redig(?:e|ir)|redija|faz|faca|fazer|prepar[ae]r?|rascunh[ae]r?)"
_MAIL = r"(?:(?:um|o|esse|novo|outro|rascunho de) )*e-?mail(?: novo)?"
_PREP = r"(?:pr[oa]s?|para|aos?|as?|d[oae]s?)(?: (?:os?|as?|meu|minha))*"
_LIGA = re.compile(r"\s*,?\s*(?:\b(dizendo|falando|avisando|contando|informando|explicando|pedindo|perguntando|confirmando|"
                   r"com (?:o texto|a mensagem)|que|sobre)\b|(:))\s*:?\s*")
_ASSUNTO = re.compile(r"\s*,?\s*\bcom (?:o )?assunto\b\s*:?\s*")
_FORTE = re.compile(r"\s*,?\s*(?:\be )?\b(dizendo|falando|avisando|pedindo|perguntando|(?:com )?o texto|(?:com )?a mensagem)\b\s*:?\s*")
_FORMA1 = re.compile(rf"{_INI}(?P<verbo>{_ENVIA}|{_ESCREVE}) {_MAIL}(?P<resto>(?:\s+{_PREP} .+|\s*{_LIGA.pattern}.+|\s*,? com (?:o )?assunto .+|[\s.!?]*))$", re.S)
_FORMA2 = re.compile(rf"{_INI}(?P<verbo>{_ENVIA}|{_ESCREVE}) (?P<quem>{_PREP} [^,.:;\n]{{2,60}}?) {_MAIL}(?P<resto>(?:\s*{_LIGA.pattern}.+|\s*,? com (?:o )?assunto .+|[\s.!?]*))$", re.S)
_SOBRA = re.compile(r"(?:[,;.]| e)+ (?:(?:depois|tambem|ai) )?(me lembr[ae] |cri[ae] um lembrete|marc[ae] na (?:minha )?agenda|toca (?:uma?|a|o) |abr[ae] o )")


def _recortar(texto: str, liso: str) -> Pedido:
    """O que vem depois do destinatario: assunto, ligacao e mensagem."""
    p = Pedido()
    a = _ASSUNTO.search(liso)
    m = _LIGA.search(liso)
    if a and (not m or a.start() <= m.start()):
        p.quem = texto[:a.start()]
        texto, liso = texto[a.end():], liso[a.end():]
        m = _FORTE.search(liso)
        p.assunto = (texto[:m.start()] if m else texto).strip(" .,\"“”")
    else:
        p.quem = texto[:m.start()] if m else texto
    if m:
        p.liga = (m.group(1) or "dizendo").split()[-1]
        p.msg = texto[m.end():].strip()
        s = _SOBRA.search(liso[m.end():])
        if s:
            corpo = texto[m.end():]
            p.msg, p.sobra = corpo[:s.start()].strip(), corpo[s.start(1):].strip(" .")
    return p


def sem_prep(quem: str) -> str:
    """"pro João" / "para o meu chefe" -> "João" / "chefe"."""
    q = nfc(quem).strip(" .,;:!?\"“”")
    m = re.match(rf"(?:{_PREP}|os?) ", plano(q))
    return q[m.end():].strip() if m else q


def envio(frase: str) -> tuple[Pedido, bool] | None:
    """(pedido, so_escrever) para "manda um e-mail pro João dizendo que ...".
    so_escrever: "escreve um e-mail ..." tambem pode ser so um texto."""
    t = nfc(frase)
    liso = plano(t)
    if "mail" not in liso:
        return None
    m = _FORMA1.match(liso) or _FORMA2.match(liso)
    if not m:
        return None
    ini = m.start("resto")
    p = _recortar(t[ini:], liso[ini:])
    if "quem" in m.groupdict():
        p.quem = t[m.start("quem"):m.end("quem")]
    p.quem = sem_prep(p.quem)
    return p, bool(re.fullmatch(_ESCREVE, m.group("verbo")))


def varios(quem: str) -> bool:
    return bool(re.search(r"\be\b|[,;&]|\btod[oa]s\b|\bcopia\b|\bcco?\b|\bcontatos\b|\bturma\b|\bequipe\b|\blista\b", plano(quem))
                or len(ENDERECO.findall(quem)) > 1)


# ── Enderecos ditos ──────────────────────────────────────────────────────────

def endereco_dito(texto: str) -> str:
    """"joao arroba gmail ponto com" -> joao@gmail.com ("" se nao for um)."""
    t = plano(nfc(texto)).strip(" .,;!?<>\"")
    if " arroba " in t:
        for falado, sinal in ((" arroba ", "@"), (" ponto ", "."), (" underline ", "_"), (" traco ", "-"), (" hifen ", "-")):
            t = t.replace(falado, sinal)
        t = t.replace(" ", "")
    return t if ENDERECO.fullmatch(t) else ""


_CONTATO = re.compile(rf"{_INI}(?:(?:anota|guarda|salva|grava)r?(?: ai)?(?: que)?\s*:?\s*)?(?:o )?e-?mail d[oae]s? (?:(?:meu|minha) )?"
                      r"(?P<nome>[^,;:@\n]{2,60}?)\s*(?: agora)?(?: e| eh| mudou para| mudou pra|:)\s*:?\s+(?P<end>\S+@\S+|.{1,80} arroba .{1,80})$")
_QUAL = re.compile(rf"{_INI}(?:qual (?:e )?|sabe |diz )o e-?mail d[oae]s? (?:(?:meu|minha) )?(?P<nome>[^,;:@\n]{{2,60}}?)[\s?.!]*$")
_SO_ENDERECO = re.compile(r"^(?:(?:o e-?mail (?:del[ea] )?)?(?:e|eh) )?(?P<end>\S+@\S+|\S+(?: \S+){0,6} arroba .{1,80})$")


def contato(frase: str) -> tuple[str, str] | None:
    t = nfc(frase)
    m = _CONTATO.match(plano(t))
    end = endereco_dito(t[m.start("end"):m.end("end")]) if m else ""
    return (t[m.start("nome"):m.end("nome")].strip(), end) if end else None


def qual_email(frase: str) -> str:
    t = nfc(frase)
    m = _QUAL.match(plano(t))
    return t[m.start("nome"):m.end("nome")].strip() if m else ""


def so_endereco(frase: str) -> str:
    t = nfc(frase)
    m = _SO_ENDERECO.match(plano(t))
    return endereco_dito(t[m.start("end"):m.end("end")]) if m else ""


# ── Ajustes do rascunho ──────────────────────────────────────────────────────

_MUDA = r"^(?:nao[\s,.]+)?(?:entao )?(?:muda|mude|mudar|troca|troque|trocar|altera|altere)"
_AJUSTE_ASSUNTO = re.compile(rf"{_MUDA} o assunto (?:para|pra|por)\s*:?\s+(?P<x>.+)$", re.S)
_AJUSTE_QUEM = re.compile(rf"(?:{_MUDA} o (?:destinatario|destino) (?:para|pra|por)|^(?:nao[\s,.]+)(?:e )?(?:manda |envia )?(?:para|pra|pro))\s*:?\s+(?P<x>.{{2,60}})$")
_AJUSTE_TEXTO = re.compile(rf"{_MUDA}(?: (?:o texto|a mensagem|isso))? (?:para|pra|por)\s*:?\s+(?:dizer (?:que )?|que )?(?P<x>.+)$", re.S)
_ACRESCENTA = re.compile(r"^(?:acrescent[ae]|adicion[ae]|inclu[ia]i?|bota|coloca|poe)(?: (?:no (?:e-?mail|texto|final)|tambem|ai))*(?: que)?\s*:?\s+(?P<x>.+)$", re.S)


def ajuste(frase: str) -> tuple[str, str] | None:
    """("assunto"|"quem"|"texto"|"mais", novo valor), so quando ha rascunho aberto."""
    t = nfc(frase)
    liso = plano(t)
    for tipo, rx in (("assunto", _AJUSTE_ASSUNTO), ("quem", _AJUSTE_QUEM), ("texto", _AJUSTE_TEXTO), ("mais", _ACRESCENTA)):
        if (m := rx.match(liso)):
            return tipo, t[m.start("x"):].strip()
    return None


MANDA_ESSE = re.compile(r"^(?:pode |entao )*(?:mand[ae]r?|envi[ae]r?|mostra|ve|le)(?: de novo)?(?: (?:o|esse|ele|meu)(?: (?:e-?mail|rascunho|texto))?)?(?: de novo| agora)?[\s.!]*$")


# ── Leitura ──────────────────────────────────────────────────────────────────

@dataclass
class Leitura:
    tipo: str                                    # novos, hoje, recentes, ultimo, de, inteiro_de
    de: str = ""


_LE = r"(?:le|ler|leia|lista|listar|mostra|mostrar|ve|ver|resum[aei]r?|resumir|quais(?: sao| foram)?|(?:faz )?(?:um )?resumo d[eo]s?)"
_NOVOS = re.compile(r"(?:(?:ve|ver|veja|confere|olha) se )?(?:eu )?(?:tenho|tem|chegou|chegaram|recebi|ha) (?:(?:algum|alguns|mais) )?(?:novos? )?"
                    r"e-?mails?(?: (?:novos?|nao lidos?|hoje|agora|pra mim|para mim|pendentes?))*|"
                    rf"(?:{_LE} )?(?:(?:os|meus) )*e-?mails? (?:novos?|nao lidos?)|quantos e-?mails? (?:eu )?(?:tenho|recebi)(?: (?:hoje|novos?|nao lidos?))*")
_HOJE = re.compile(rf"{_LE} (?:(?:os|meus|dos|todos) )*e-?mails?(?: (?:que )?(?:eu )?(?:recebi|chegaram))?(?: (?:de )?hoje| do dia)")
_RECENTES = re.compile(rf"{_LE} (?:(?:os|meus|dos|ultimos) )*e-?mails?(?: recentes)?")
_ULTIMO = re.compile(r"(?:le|ler|leia|mostra|resum[ae]|qual(?: e| foi)?)(?: pra mim| para mim)? (?:o )?(?:meu )?(?:ultimo|mais recente)"
                     r"(?P<mail> e-?mail)?(?: que (?:eu )?(?:chegou|recebi))?")
_ALGUEM = r"(?P<de>(?!voce|vc|eu\b|ele\b|ela\b|eles\b|elas\b|isso|quem|senhor\b|gente|que\b|meu amor)[\w.@-]+(?: [\w.@-]+){0,3}?)"
_DE = re.compile(rf"(?:o que|(?:que|qual|quais) (?P<mail>e-?mails?))(?: e)?(?: que)? (?:o |a )?(?:meu |minha )?{_ALGUEM} (?:me )?(?:mandou|enviou|escreveu)"
                 r"(?: (?:por|no|pelo) (?P<mail2>e-?mail)| pra mim| para mim| hoje| ontem)*")
_DE2 = re.compile(rf"(?:{_LE}|tem|tenho|chegou)(?: (?:algum|o|os|meus))?(?: ultimos?)? (?P<mail>e-?mails?)(?: novos?)? d[oae]s? (?:meu |minha )?{_ALGUEM}")
_INTEIRO = re.compile(rf"(?:le|ler|leia)(?: pra mim)? o (?P<mail>e-?mail )?d[oa] (?:meu |minha )?{_ALGUEM}")


def leitura(frase: str) -> tuple[Leitura, bool] | None:
    """(o que ler, disse "e-mail"). Sem a palavra, so vale com a conta
    configurada ou logo depois de falar de e-mail."""
    t = nfc(frase).rstrip(" ?.!")
    if len(t) > 120:
        return None
    m0 = re.match(_INI, plano(t))
    t = t[m0.end():]
    liso = plano(t)
    if re.search(r"\b(?:whats\w*|zap|telegram|instagram|sms|grupo)\b", liso):
        return None
    for tipo, rx in (("novos", _NOVOS), ("hoje", _HOJE), ("recentes", _RECENTES)):
        if rx.fullmatch(liso):
            return Leitura(tipo), True
    if (m := _ULTIMO.fullmatch(liso)):
        return Leitura("ultimo"), bool(m.group("mail"))
    for tipo, rx in (("inteiro_de", _INTEIRO), ("de", _DE), ("de", _DE2)):
        if (m := rx.fullmatch(liso)):
            return Leitura(tipo, t[m.start("de"):m.end("de")]), "mail" in liso
    return None
