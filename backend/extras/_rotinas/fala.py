"""Da frase para a rotina: quando ("todo dia util as 8h", "quando eu ligar o PC")
e o que fazer ("abre o VS Code", "me diz a agenda"). So regra, sem modelo.

A diferenca para um lembrete esta no verbo de cada pedido: "todo dia as 8h abre o
VS Code" manda FAZER; "me lembra de abrir o VS Code todo dia as 8h" pede aviso e
fica com services/lembretes.py.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

MAX_PEDIDOS = 8
MAX_FRASE = 500


@dataclass
class Lida:
    pedidos: list[str] = field(default_factory=list)
    gatilho: str = "hora"          # hora | ligar
    hora: str = ""                 # "08:00"
    dias: str = ""                 # "01234"
    nome: str = ""
    erro: str = ""                 # entendi que e rotina, mas nao da para criar


class HoraInvalida(ValueError):
    pass


def plano(o: str) -> str:
    """Minusculo e sem acento, com as MESMAS posicoes do original."""
    return "".join((unicodedata.normalize("NFKD", c)[:1] or c).lower()[:1] or c for c in o)


_CHAMADO = re.compile(r"^(?:(?:ei|ok|oi|hey|entao)\s+)?(?:friday|jarvis)\b[\s,.:!-]*")
_EDUCADO = re.compile(r"^(?:por favor[\s,]*)?(?:(?:(?:voce|vc)\s+)?(?:pode|poderia|consegue|conseguiria)|"
                      r"(?:eu\s+)?(?:quero|queria|preciso|gostaria)(?:\s+de)?\s+que(?:\s+(?:voce|vc))?)[\s,]+")
_FIM = re.compile(r"(?:[\s,.!;]+(?:por favor|pfv|friday|jarvis|senhora|(?:pra|para) mim|ta bom|ok))*[\s,.!;]*$")


def limpar(texto: str) -> tuple[str, str, bool]:
    """(original, plano, pedido educado?) sem o nome dela, o "por favor" e o ponto final."""
    o = re.sub(r"\s+", " ", unicodedata.normalize("NFC", texto or "")).strip()
    pergunta = o.endswith("?")
    o = o.rstrip("?")
    educado = False
    for r in (_CHAMADO, _EDUCADO):
        if (m := r.match(plano(o))):
            o = o[m.end():]
            educado = educado or r is _EDUCADO
    o = o[:_FIM.search(plano(o)).start()]
    if pergunta and not educado:
        return o, "", False                       # "todo dia as 8h abre a loja?" e pergunta, nao ordem
    return o, plano(o), educado


# ── Quando ───────────────────────────────────────────────────────────────────

_D = r"(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)s?(?:[- ]feiras?)?"
_UTEIS = re.compile(r"\b(?:tod[oa]s? (?:os )?|nos |em )?dias? (?:uteis|util|de semana)\b")
_PERIODO_REPETE = re.compile(r"\btod[ao]s?(?: as| os)? (manha|tarde|noite)s?\b")
_EXCETO = re.compile(rf"^,? (?:menos|exceto|fora|tirando|salvo) (?:(?:as?|os?|n[ao]s?|aos?|de|em) )*"
                     rf"(fi(?:m|ns) de semana|finais de semana|final de semana|{_D}(?:(?:, | e |, e )(?:(?:as?|os?|n[ao]s?|aos?) )?{_D})*)")
_PERIODO_DEPOIS = re.compile(r"^,? (?:de|da|pela|na|a) (manha|tarde|noite|madrugada)\b")


def dias_de(t: str) -> tuple[str, str, int, int] | None:
    """(dias, periodo, ini, fim). "todo dia util" antes: lembretes._repeticao para em "todo dia"."""
    from services import lembretes as lb
    periodo = ""
    if (m := _UTEIS.search(t)):
        dias, ini, fim = "01234", m.start(), m.end()
    elif (m := _PERIODO_REPETE.search(t)):
        dias, ini, fim, periodo = "0123456", m.start(), m.end(), m.group(1)
    elif (r := lb._repeticao(t)):
        dias, ini, fim = r
    else:
        return None
    if (m := _EXCETO.match(t[fim:])):
        fora = "56" if "semana" in m.group(1) else "".join(
            str(lb._DIA[d]) for d in re.findall(r"segunda|terca|quarta|quinta|sexta|sabado|domingo", m.group(1)))
        dias = "".join(d for d in dias if d not in fora)
        fim += m.end()
    if (m := _PERIODO_DEPOIS.match(t[fim:])):
        periodo = m.group(1)
        fim += m.end()
    return dias, periodo, ini, fim


_N = r"(?:\d{1,2}|uma|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|vinte)"
_MINUTOS = {"quinze": "15", "vinte": "20", "trinta": "30", "quarenta e cinco": "45", "quarenta": "40", "cinquenta": "50", "dez": "10"}
_RESTO_HORA = (rf"(?: e (?:meia\b(?!-| noite)|\d{{1,2}}\b|{'|'.join(_MINUTOS)})(?: minutos)?)?(?: em ponto)?"
               r"(?:,? (?:da|de) (?:manha|tarde|noite|madrugada)\b)?")
HORA = (rf"(?:(?:sempre |la )?(?:pelas|as|a|ao|por volta das) (?:meio[- ]dia|meia[- ]noite|{_N}(?:[h:]\d{{2}}(?!\d)|\s?h(?:oras?|rs?)?)?(?![\w:]))"
        rf"|\b\d{{1,2}}(?:h\d{{2}}|h|:\d{{2}}| horas?)(?![\w:])){_RESTO_HORA}(?: em ponto)?")
_HORA_LOGO = re.compile(rf"^[\s,]*({HORA})")
_HORA_ANTES = re.compile(rf"\b({HORA})[\s,]*$")


def hora_de(dita: str, periodo: str = "") -> str:
    """"as 8 e meia da noite" -> "20:30". Levanta HoraInvalida."""
    from datetime import datetime
    from services import ferramentas as fx
    t = re.sub(r"^(?:sempre |la )?(?:pelas|as|ao|a|por volta das) ", "", dita.strip()).replace(",", "")
    t = re.sub(r" em ponto\b| minutos\b", "", t)
    for nome, n in _MINUTOS.items():
        t = re.sub(rf" e {nome}\b", f" e {n}", t)
    t = re.sub(r"(?<=\d)\s?h(?:oras?|rs?)\b", "h", re.sub(r"(?<=[a-z]) horas?\b", "", t))
    if periodo and not re.search(r"\b(?:manha|tarde|noite|madrugada)\b|meio|meia[- ]noite", t):
        t += f" da {periodo}"
    t = re.sub(r"^(?:12h?|doze)(?= d[ae] (?:noite|madrugada))", "meia-noite", t)
    if t.startswith("meia") or t.startswith("meio"):
        t = re.sub(r" d[ae] \w+$", "", t)
    # interpretar_quando corta "25h" para um horario valido; a hora dita tem de existir
    if (m := re.match(r"(\d+)(?:[h:](\d+))?", t)) and (int(m.group(1)) > 23 or int(m.group(2) or 0) > 59):
        raise HoraInvalida(dita)
    try:
        ts, _ = fx.interpretar_quando("as " + t, "todo dia")
    except fx.QuandoInvalido as e:
        raise HoraInvalida(dita) from e
    return datetime.fromtimestamp(ts).strftime("%H:%M")


_PC = r"(?:(?:o|a|no|na|meu|minha) )*(?:pc|computador|notebook|micro|maquina)"
_LIGAR = re.compile(rf"\b(?:(?:quando|sempre que|toda vez que|assim que|logo que) (?:eu )?(?:ligar|iniciar|inicializar|entrar|logar) {_PC}"
                    rf"|(?:quando|sempre que|toda vez que|assim que|logo que) {_PC} (?:ligar|iniciar|inicializar))\b")
_NAO_SEI = re.compile(r"\b(?:todo (?:santo )?mes|mensalmente|todo dia \d{1,2}(?![\dh:]| horas?)|a cada \w+ (?:minutos?|horas?|dias?|semanas?|mes(?:es)?)|"
                      r"dia sim[ ,]+(?:e )?dia nao|semana sim[ ,]+(?:e )?semana nao)\b")


def _quando(t: str) -> tuple[dict, int, int] | None:
    """({"gatilho", "hora", "dias"}, ini, fim). Dia e hora tem de estar juntos na frase:
    "todo dia as 8h", "as 8h, todo dia"."""
    if (m := _LIGAR.search(t)):
        return {"gatilho": "ligar", "hora": "", "dias": ""}, m.start(), m.end()
    r = dias_de(t)
    if not r:
        return None
    dias, periodo, ini, fim = r
    if (m := _HORA_LOGO.match(t[fim:])):
        fim += m.end()
    elif (m := _HORA_ANTES.search(t[:ini])):
        ini = m.start()
    else:
        return {"gatilho": "hora", "hora": "", "dias": dias}, ini, fim
    return {"gatilho": "hora", "hora": hora_de(m.group(1), periodo), "dias": dias}, ini, fim


# ── O que fazer ──────────────────────────────────────────────────────────────

_IMPERATIVO = {   # como ela executa -> outras formas do mesmo verbo
    "abre": "abra abrir", "inicia": "inicie iniciar", "executa": "execute executar", "roda": "rode rodar", "toca": "toque tocar",
    "bota": "bote botar", "coloca": "coloque colocar", "poe": "ponha", "solta": "solte soltar", "pausa": "pause pausar",
    "continua": "continue continuar", "aumenta": "aumente aumentar", "abaixa": "abaixe abaixar", "diminui": "diminua diminuir",
    "fecha": "feche fechar", "liga": "ligue ligar", "desliga": "desligue desligar", "reinicia": "reinicie reiniciar",
    "bloqueia": "bloqueie bloquear", "tranca": "tranque trancar", "limpa": "limpe limpar", "apaga": "apague apagar",
    "cancela": "cancele cancelar", "diz": "diga dizer", "fala": "fale falar", "mostra": "mostre mostrar", "le": "leia ler",
    "informa": "informe informar", "resume": "resuma resumir", "pesquisa": "pesquise pesquisar", "procura": "procure procurar",
    "busca": "busque buscar", "ve": "veja ver", "verifica": "verifique verificar", "confere": "confira conferir",
    "checa": "cheque checar", "faz": "faca fazer", "cria": "crie criar", "gera": "gere gerar", "escreve": "escreva escrever",
    "manda": "mande mandar", "envia": "envie enviar", "anota": "anote anotar", "adiciona": "adicione adicionar",
    "atualiza": "atualize atualizar", "organiza": "organize organizar", "publica": "publique publicar", "posta": "poste postar",
    "compra": "compre comprar", "paga": "pague pagar", "responde": "responda responder", "testa": "teste testar",
}
_SO_COM_ME = {"passa": "passe passar", "da": "dar", "conta": "conte contar", "traz": "traga trazer", "explica": "explique explicar",
              "avisa": "avise avisar"}    # "todo dia as 8h passa o onibus" nao e ordem
_CANONICO = {f: v for tab in (_IMPERATIVO, _SO_COM_ME) for v, fs in tab.items() for f in (v, *fs.split())}
_INFINITIVOS = {f for tab in (_IMPERATIVO, _SO_COM_ME) for fs in tab.values() for f in fs.split() if f.endswith("r")}


def _alternativas(tab: dict, infinitivo: bool) -> str:
    fs = {f for v, x in tab.items() for f in (v, *x.split())}
    return "|".join(sorted(fs if infinitivo else fs - _INFINITIVOS, key=len, reverse=True))


def _verbo(inf: bool) -> str:
    return rf"(?:(?:me |nos )?(?:{_alternativas(_IMPERATIVO, inf)})|(?:me |nos )(?:{_alternativas(_SO_COM_ME, inf)}))\b"


_LEMBRA = (r"(?:(?:me )?(?:lembr[ae]r?|acord[ae]r?)\b|nao (?:me )?deix[ae]\b|(?:me )?avis[ae]r? (?:que|de|do|da|pra|para|quando)\b|"
           r"(?:cri[ae]|coloc\w+|bot[ae]|p[oô]e|marc\w+|faz|faca|liga|ligue) (?:um |o |uns )?(?:lembretes?|alarmes?|timers?|despertador))")
_PERGUNTA = r"(?:qual|quais|quantos?|quantas?|como (?:esta|ta|vai estar)|que horas|o que (?:eu )?tenho)\b"
_VERBO, _VERBO_INF = _verbo(False), _verbo(True)
_ANTES_DO_VERBO = r"(?:(?:eu )?quero que )?(?:(?:voce|vc|ja|ai|entao|tambem|depois|primeiro|que) )*"
_SEPARA = r"(?:\s*[,;:]\s*(?:e )?|\s+e\s+|\s+(?=depois ))(?:(?:ai|entao|depois|tambem|em seguida) )*"
# coisas do mundo que "abrem", "tocam" e "fecham" sem ninguem mandar
_DO_MUNDO = re.compile(r"(?:abre|fecha|toca|liga|desliga|roda) (?:(?:o|a|os|as|um|uma) )?(?:padaria|mercado|supermercado|loja|farmacia|escola|feira|igreja|"
                       r"portao|posto|shopping|academia|restaurante|bar|correio|banco|metro|estacao|comercio|sino|sirene|telefone|campainha|"
                       r"interfone|despertador|celular|vizinh\w+)\b(?! (?:toca|playlist|online))")
_LISTA = re.compile(r"^(?:(?:abre|inicia)|(?:me )?(?:diz|fala|mostra|le|conta|da|passa|informa|avisa)) (?=\S)")
_ITEM = re.compile(r"\s*,\s*(?:e )?(?=(?:o|a|os|as|meu|minha|meus|minhas) )|\s+e (?=(?:o|a|os|as|meu|minha|meus|minhas) )")


def _um(o: str, inf: bool) -> str | None:
    """Um pedido limpo, com o verbo na forma que ela executa; None se nao e ordem."""
    t = plano(o)
    m = re.match(_ANTES_DO_VERBO, t)
    o = o[m.end():].strip(" ,.;:")
    o = o[:_FIM.search(plano(o)).start()]
    t = plano(o)
    if re.match(_LEMBRA, t):
        return o if len(t.split()) > 2 else None
    if re.match(r"(?:(?:me |nos )?(?:da|de|dar|fala|fale|diz|diga) )?(?:bom dia|boa tarde|boa noite)$", t):
        return o[re.search(r"bom dia|boa tarde|boa noite", t).start():].lower()
    if re.match(_PERGUNTA, t):
        return o
    m = re.match(_VERBO_INF if inf else _VERBO, t)
    if not m or _DO_MUNDO.match(t) or len(t) <= m.end():
        return None
    palavras = m.group(0).split()
    pre = "me " if len(palavras) > 1 else ""
    return pre + {"poe": "põe", "le": "lê", "ve": "vê", "da": "dá"}.get(v := _CANONICO[palavras[-1]], v) + o[m.end():]


def _abrir_lista(p: str) -> list[str]:
    """"abre o VS Code e o Spotify" sao dois pedidos; a conversa abre um por vez."""
    t = plano(p)
    m = _LISTA.match(t)
    if not m or re.search(r"\be (?:toca|me)\b", t):
        return [p]
    cortes = [(x.start(), x.end()) for x in _ITEM.finditer(t, m.end())]
    partes, ini = [], 0
    for a, b in cortes:
        partes.append(p[ini:a])
        ini = b
    partes.append(p[ini:])
    return [partes[0], *(p[:m.end()] + x for x in partes[1:])]


def pedidos_de(o: str, inf: bool = False) -> list[str] | None:
    """Os pedidos da frase, ou None se alguma parte nao e uma ordem para ela."""
    o = re.sub(r"^[\s,;:.\-]+", "", o)
    t = plano(o)
    verbo = _VERBO_INF if inf else _VERBO
    corte = re.compile(rf"{_SEPARA}(?=(?:{verbo}|{_LEMBRA}|{_PERGUNTA}|bom dia\b|boa (?:tarde|noite)\b))")
    partes, ini = [], 0
    for m in corte.finditer(t):
        antes = t[ini:m.start()]
        if re.match(r"(?:abr\w+|entra) (?:o |a |no )?(?:spotify|youtube)$", antes.strip()) and re.match(r"to(?:ca|que|car)\b", t[m.end():]):
            continue                              # "abre o Spotify e toca X" ja e um comando so
        if m.start() == 0:
            continue
        partes.append(o[ini:m.start()])
        ini = m.end()
    partes.append(o[ini:])
    saida: list[str] = []
    for p in partes:
        um = _um(p, inf)
        if not um:
            return None
        saida += _abrir_lista(um)
    return saida


def eh_lembrete(pedido: str) -> bool:
    return bool(re.match(_LEMBRA, plano(pedido)))


# ── A frase inteira ──────────────────────────────────────────────────────────

_CRIA_ROTINA = re.compile(r"^(?:(?:me )?(?:cri[ae]r?|fa(?:z|ca|zer)|mont[ae]r?|adicion[ae]r?|salv[ae]r?|configur[ae]r?|program[ae]r?|quero|nova) )"
                          r"(?:(?:uma|a|nova|minha) )*rotina\b")
_NOME = re.compile(rf"^ (?:chamada |de nome |com (?:o )?nome (?:de )?|d[aeo] )(?!{_D}\b|semana\b)([a-z0-9][\w ]{{1,30}}?)"
                   r"(?=\s*[:,]| (?:que|para|pra|pras|as \w+|ao meio|todo|toda|todos|todas|de segunda|dias? ut|quando|nos|em dias)\b|$)")
_FRASE = re.compile(r"\b(?:quando|sempre que|toda vez que|assim que) eu (?:disser|falar|pedir|mandar) ")
_FALTA_HORA = "A que horas, senhor? Diga tudo junto, por exemplo: todo dia útil às 8h, abre o VS Code e me diz a agenda."
_FALTA_DIA = "Em quais dias, senhor? Diga tudo junto, por exemplo: todo dia útil às 8h, abre o VS Code e me diz a agenda."
_SO_SEMANA = ("Rotina eu só sei repetir por dia da semana e horário, senhor. Por exemplo: toda segunda às 8h, abre o VS Code. "
              "Não salvei nada.")
VALE_OLHAR = re.compile(r"\b(?:rotinas?|tod[oa]s?|diariamente|dias?|segundas?|tercas?|quartas?|quintas?|sextas?|sabados?|domingos?|semana|a cada|"
                        r"ligar|iniciar|inicializar|mensalmente|disser|falar|pedir|mandar)\b")


def _junta(o: str, ini: int, fim: int, inf: bool) -> list[str] | None:
    """O que sobrou da frase sem o "quando": antes, depois ou dos dois lados."""
    pre = re.sub(r"[\s,:]+$", "", o[:ini])
    pre = re.sub(r"^(?:que|para|pra)\s+", "", pre.strip(" ,:"), flags=re.I)
    pre = "" if plano(pre) in ("que", "para", "pra", "e", "entao") else pre
    pos = re.sub(r"^[\s,:;.\-]+", "", o[fim:])
    pos = re.sub(r"^(?:que|para|pra)\s+(?:voc[eê]\s+)?", "", pos, flags=re.I)
    if not pre or not pos:
        return pedidos_de(pre or pos, inf) if pre or pos else None
    if not re.match(r"[\s]*(?:[,;]|e\b)", plano(o[fim:])):
        return None
    return pedidos_de(f"{pre} e {re.sub(r'^e ', '', pos)}", inf)


def atalho(texto: str) -> str | None:
    """"abre o VS Code quando eu falar bom dia" -> a frase que habilidades.comando entende."""
    if len(texto) > MAX_FRASE:
        return None
    o, t, educado = limpar(texto)
    if (m := _CRIA_ROTINA.match(t)):
        o = o[m.end():].strip(" ,:")
        t = plano(o)
    m = _FRASE.search(t)
    if not m or "rotina" in t:
        return None
    pre, resto = o[:m.start()].strip(" ,:"), o[m.end():]
    if pre and plano(pre) not in ("que", "para", "pra"):
        return f"quando eu disser {resto}, {pre}" if pedidos_de(pre, educado) else None
    for c in re.finditer(r",\s*|\s+(?:(?:voce|vc) )?", plano(resto)):     # sem virgula: o pedido comeca no primeiro verbo
        if c.start() and pedidos_de(resto[c.end():], educado):
            return f"quando eu disser {resto[:c.start()]}, {resto[c.end():]}"
    return None


def ler(texto: str) -> Lida | None:
    """A rotina que a frase pede; None quando nao e rotina (conversa, lembrete, atalho)."""
    if not 12 <= len(texto) <= MAX_FRASE or "```" in texto:
        return None
    o, t, inf = limpar(texto)
    pergunta = not t                              # so serve se o pedido for a pergunta: "todo dia as 8h, quais as minhas tarefas?"
    t = t or plano(o)
    if not VALE_OLHAR.search(t) or re.match(r"(?:nao|se|por ?que|como|o que|quem|onde)\b", t):
        return None
    nome, explicita = "", False
    if (m := _CRIA_ROTINA.match(t)):
        explicita = inf = True
        o, t = o[m.end():], t[m.end():]
        if (n := _NOME.match(t)):
            nome = o[n.start(1):n.end(1)].strip()
            o, t = o[n.end():], t[n.end():]
        o = o.strip(" ,:")
        t = plano(o)
    if (m := _NAO_SEI.search(t)):
        sem = o[:m.start()] + " " + o[m.end():]
        h = re.search(HORA, plano(sem))
        ps = _junta(sem, *(h.span() if h else (0, 0)), inf)
        return Lida(erro=_SO_SEMANA) if ps and not all(map(eh_lembrete, ps)) else None
    try:
        q = _quando(t)
    except HoraInvalida as e:
        return Lida(erro=f"Esse horário não existe, senhor: {e}. Não salvei nada.")
    if not q:
        if not explicita:
            return None
        h = _HORA_LOGO.match(t)
        ps = pedidos_de(o[h.end():] if h else o, inf)
        return Lida(erro=_FALTA_DIA) if ps else None
    onde, ini, fim = q
    pedidos = _junta(o, ini, fim, inf)
    if not pedidos or pergunta and (ini or not re.match(_PERGUNTA, plano(pedidos[-1]))):
        return None
    if onde["gatilho"] == "hora" and all(map(eh_lembrete, pedidos)):
        return None                               # so avisar: lembretes.py ja faz
    if onde["gatilho"] == "hora" and not onde["hora"]:
        return Lida(erro=_FALTA_HORA) if explicita else None
    if onde["gatilho"] == "hora" and not onde["dias"]:
        return Lida(erro=_FALTA_DIA)
    if len(pedidos) > MAX_PEDIDOS:
        return Lida(erro=f"São pedidos demais para uma rotina, senhor: aceito até {MAX_PEDIDOS}. Não salvei nada.")
    return Lida(pedidos=pedidos, nome=nome, **onde)
