"""O nome da assistente: Sexta-Feira (antes JARVIS e, em dez/2026, Friday).

"Sexta-feira" tambem e dia da semana. Para nao espalhar essa duvida por dezenas de
regras, ela se resolve aqui: `chamado()` troca o nome, SO quando e ela que esta sendo
chamada, pelo rotulo interno "Friday", que todas as regras conhecem ao lado de
"JARVIS". "Me lembra na sexta-feira" continua sendo o dia. `mostrar()` faz a volta,
no que vai para a tela, o historico ou o modelo.

    chamado("Sexta-feira, que horas sao?")   "Friday, que horas sao?"
    chamado("me lembra sexta-feira as 9h")   igual: e o dia

As variaveis JARVIS_*, a pasta, o servico e os modulos continuam com o nome antigo de
proposito: mudar quebraria o .env, as chaves e a inicializacao. Os nomes "Friday" e
"JARVIS" ainda chamam. A mesma regra, na tela: `_nomeDela` em frontend/app.js; os dois
lados passam pelos casos de backend/tests/nome_casos.json.
"""
from __future__ import annotations

import re

NOME = "Sexta-Feira"

# Como o Whisper escreve "Friday" ouvindo portugues.
FRIDAY = (r"friday|fridai|fridei|fridey|fraidei|fraidey|fraiday|fraidai|fraide|fraidi|freidei|freiday|"
          r"freide|frai dei|frei dei|fry day|fried day|free day")
# O nome antigo. "javas" apareceu com a voz real em 30/12.
JARVIS = (r"jarvis|jarves|jarvas|javas|jervis|javis|djarvis|jarvi|jarbis|charvis|garvis|harvis|javascript|jax")

_SEXTA = r"(?:sexta|sesta|cesta|6[ªa])[ -]?feira"
_SAUDA = r"(?:ei|hey|oi|ol[aá]|ok|al[oô]|opa|e a[ií]|bom dia|boa tarde|boa noite|obrigad[oa]|valeu|tchau|at[eé] (?:logo|amanh[aã]))"
# Depois do nome, o que so faz sentido com o DIA ("sexta-feira as 9h", "sexta-feira que vem").
_DATA = (r"(?:às\b|as (?:\d|uma|duas|tr[eê]s|quatro|cinco|seis|sete|oito|nove|dez|onze)|à (?:tarde|noite)|de (?:manh[aã]|tarde|noite|\w+eiro\b|mar[cç]o|abril|maio|jun|jul|agosto|setembro|outubro|\w+embro)|"
         r"dia \d|\d|que vem|passad[ao]|retrasada|meio[- ]dia)")
# Sem virgula ("sexta-feira eu vou ao mercado"), tambem estes sao o dia.
_SUJEITO = (r"(?:pr[oó]xim[ao]|santa|pela|no fi(?:m|nal)|eu|a gente|n[oó]s|ele|ela|eles|elas|voc[eê]s|a|o|os|as|um|uma|meu|minha|tem|tenho|temos|vai|vou|vamos|foi|era|"
            r"[eé]|n[aã]o|j[aá]|com|sem|para|pra|por|e|ou|mas|porque|quando|se|cheg\w+|combinad\w)\b")
_INICIO = re.compile(rf"^(\W*(?:{_SAUDA}\W+)?){_SEXTA}\b(?=(\W*)(.*)$)", re.I | re.S)
_FIM = re.compile(rf"(^|[,;.!?]\s*|\b{_SAUDA}\s+|^\W*(?:j[aá] )?(?:feito|fiz|pronto|terminei|sim|n[aã]o|pausa|continua)\s+){_SEXTA}(?=\W*$)", re.I)
# Sem virgula no fim, so depois do que se diz a alguem: "que horas sao sexta-feira".
_FIM_SECO = re.compile(rf"(\b(?:horas s[aã]o|por favor|tudo (?:bem|certo)|(?:est[aá]|t[aá]) (?:bem|a[ií])|me ouv\w+|falar|obrigad[oa]))"
                       rf"\s+{_SEXTA}(?=\W*$)", re.I)
# "me lembra as 9h de pagar a conta, sexta-feira": na duvida, e o dia.
_MARCA_DIA = re.compile(r"\b(?:lembr|marc|remarc|agend|adia|tenho|tem|prazo|entreg|prova)\w*", re.I)
_DIAS = re.compile(r"\b(?:segunda|ter[cç]a|quarta|quinta|s[aá]bado|domingo)(?:-feira)?\W*$", re.I)
# "atualiza a Sexta-Feira", "quem e a Sexta-Feira?": falam DELA, sem chamar.
_SOBRE = re.compile(
    rf"(\b(?:atualiz\w+|reinici\w+|configur\w+|us(?:ar|o)|(?:quem|o que) (?:[eé]|eh)|nome|permiss(?:[aã]o|[oõ]es)|mem[oó]ria|voz|rosto|janela|"
    rf"vers[aã]o|c[oó]digo|instal\w+|falar com|conversar com|funciona|cri(?:ou|a))\s+(?:(?:d|n)?a\s+)?){_SEXTA}(?=\W*$|\W+por favor)", re.I)


def so_o_nome(texto: str) -> bool:
    """So "Sexta-feira": na escuta, chama; na conversa, pode ser o dia."""
    return bool(re.fullmatch(rf"\W*{_SEXTA}\W*", texto or "", re.I))


def chamado(texto: str) -> str:
    """O texto com "Sexta-feira" trocado por "Friday" quando e o nome dela."""
    if not texto or "feira" not in texto.lower() or so_o_nome(texto):
        return texto                              # so "sexta-feira": pode ser a resposta de "que dia?"

    def inicio(m: re.Match) -> str:
        pausa, resto = m.group(2), m.group(3)
        sem_virgula = not re.search(r"[,.;:!?]", pausa) and not re.search(r"\w", m.group(1))
        if re.fullmatch(r"(?:para|pare|chega)\W*", resto, re.I):          # "Sexta-feira para!": cala a voz
            return f"{m.group(1)}Friday"
        if resto and (re.match(_DATA, resto, re.I) or (sem_virgula and re.match(_SUJEITO, resto, re.I))):
            return m.group(0)
        return f"{m.group(1)}Friday"
    novo = _INICIO.sub(inicio, texto, count=1)
    m = _FIM.search(novo)
    if m and not (m.group(1).startswith(",") and (_DIAS.search(novo[:m.start()]) or _MARCA_DIA.search(novo))):
        novo = novo[:m.start()] + m.group(1) + "Friday" + novo[m.end():]
    novo = _FIM_SECO.sub(r"\1 Friday", novo)
    return _SOBRE.sub(r"\1Friday", novo)


def sem_repetir(texto: str) -> str:
    """"Friday, que horas sao? Que horas sao? Friday, que horas sao?" -> a frase uma vez."""
    if not texto or len(texto) > 300 or "\n" in texto:
        return texto
    frases = [f for f in re.split(r"(?<=[.!?])\s+", texto.strip()) if re.search(r"\w", f)]
    nome = re.compile(rf"^\W*(?:(?:ei|hey|oi|ok)\W+)?(?:{FRIDAY}|{JARVIS}|{_SEXTA})\b", re.I)
    so = {" ".join(re.findall(r"\w+", nome.sub("", f).lower())) for f in frases}
    so.discard("")                                # "Friday. Que horas sao? Que horas sao?"
    if len(frases) < 2 or len(so) != 1 or not re.search(r"\w+ \w+", next(iter(so))):
        return texto
    return max(frases, key=len)


def mostrar(texto: str) -> str:
    """A volta de `chamado`: o nome como o Senhor diz."""
    return re.sub(r"(?<!Black )\bFriday\b", NOME, texto or "")


def perfil_de_voz(configurado: str) -> str:
    """O .env antigo traz JARVIS_TTS_PROFILE=jarvis (voz masculina)."""
    return "friday" if configurado.strip().lower() in ("", "jarvis") else configurado
