"""O que o Senhor fala sobre vagas. So regra: roda em toda mensagem."""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import encaixe
from . import perfil as pf

ORDS = ("primeir", "segund", "terceir", "quart", "quint", "sext", "setim", "oitav")
ORD = rf"(?:(?:{'|'.join(ORDS)})a|ultima|(?:numero |vaga )?\d{{1,2}})"
ORD_FALA = ("primeira", "segunda", "terceira", "quarta", "quinta", "sexta", "sétima", "oitava")
ALVO = (r"(?:(?:pra|para) )?(?:(?:a essa|a|essa|esta|ness[ae]|nesta|dess[ae]|desta|na|da|pela) )?"
         rf"(?:(?P<ord>{ORD}(?:(?: e)? (?:a |na )?{ORD})*)(?P<v1> vaga)?|(?P<v2>vaga)(?: (?:da|de|do|na|no|pra|para) (?P<nome>[\w .&/+#-]{{2,60}}))?|"
         rf"(?P<essa>essa|esta|ness[ae]|nesta|dess[ae]|desta|ela|nela|dela))")
MARCA = (("descartada", re.compile(rf"^(?:pode )?(?:descart\w+|ignora) {ALVO}$")),
          ("salva", re.compile(rf"^(?:pode )?(?:salv[ae]r?|guard[ae]r?) {ALVO}$")),
          ("candidatada", re.compile(rf"^(?:eu |ja )*me candidatei (?:hoje |ontem )?{ALVO}(?: hoje| ontem)?$")))
VERBO = {"descartada": "descarta a {} vaga", "salva": "salva a {} vaga", "candidatada": "me candidatei na {} vaga"}
DETALHE = re.compile(rf"^(?:(?:me )?(?:mostr\w+|d[ae])? ?(?:os |mais )?detalhes?|(?:me )?(?:fal[ae]|cont[ae]|diz) mais|como e|mostr\w+) (?:sobre )?{ALVO}$")
ADAPTA = re.compile(rf"^(?:pode )?(?:adapt\w+|ajust\w+|prepar\w+|personaliz\w+|reescrev\w+|refaz|faz|melhora) (?:o |um |meu )*(?:curriculo|cv) (?:pra |para |pr)?{ALVO}$")
MENSAGEM = re.compile(r"^(?:me )?(?:faz|faca|escrev\w+|mont[ae]|cri[ae]|ger[ae]|prepar[ae]|redig\w+) (?:a |uma |minha )*(?:mensagem|carta|texto|recado) "
                       rf"(?:(?:de|da|pra|para) (?:a )?(?:minha )?(?:candidatura|me candidatar)|de apresentacao(?= .*vaga))(?: ?{ALVO})?$")
LISTAR = re.compile(r"^(?:(?:me )?(?:mostr\w+|list\w+|ver?|quero ver|abr[ae]|cade|quais(?: sao)?) )?(?:as |minhas? |suas |todas )*(?:(?P<c>candidaturas)|vagas (?P<s>salvas|guardadas|descartadas)"
                     r"|vagas (?:em que|que|onde) (?:eu )?(?:ja )?me (?P<c2>candidatei))$|^(?:onde|em quais? vagas?) (?:eu )?(?:ja )?me (?P<c3>candidatei)$")
LIGA = re.compile(r"^(?:pode |quero que voce )?(?:me )?avis[ae]r?(?:-me)? (?:de|das|sobre|(?:quando|se|sempre que) (?:tiver|aparecer|surgir|sair|houver|achar))(?: (?:as|uma|alguma|umas))? "
                   r"(?:nova )?(?:vagas?|emprego)(?: (?:novas?|de emprego|de trabalho|pra mim|para mim|todo dia|por dia))*$")
DESLIGA = re.compile(r"^(?:para|pare|parar|chega|desliga|desative|desativa|cancela|nao precisa|nao)\b(?: (?:mais|de|o|os|me|com))* avis\w+ (?:mais )?(?:de|das|sobre) (?:as )?vagas?(?: novas?| de emprego)*(?: mais)?$")
COM_NOVA = r"(?: (?:novas?|boas?|abertas?|de emprego|de trabalho|de estagio|remotas?|hoje|agora|(?:pra|para) mim|na internet|por favor|que combin\w+ comigo|(?:pro|para o) meu perfil))"
BUSCA = re.compile(r"^(?:(?:pode|consegue|poderia|quero que voce) )?(?:me )?(?:procur\w+|busc\w+|pesquis\w+|ach[ae]r?|encontr\w+|cac[ae]r?|mostr[ae]r?|list[ae]r?|ve se tem|ve|veja|quero ver)"
                    rf"(?: (?:por|uma|umas|as|alguma|algumas|novas|mais|outras))* (?P<que>vagas?|emprego)(?P<resto>.*)$")
TEM = re.compile(r"^(?:e |ja )*(?:tem|teve|ha|saiu|surgiu|apareceu|achou|chegou) (?:mais )?(?:algum[a]? )?(?:nova )?(?:vagas?|emprego)(?P<resto>.*)$")
CAUDA = re.compile(rf"^{COM_NOVA}*(?P<de> (?:de|para|pra|como) (?!mim|emprego|trabalho|hoje)(?P<area>[\w .+#/-]+?))?{COM_NOVA}*$")
CRIA_PERFIL = re.compile(r"^(?:me )?(?:cri[ae]|faz|mont[ae]|abr[ae]|ger[ae]) (?:o |um |meu |o modelo d[oe] |modelo d[oe] )*perfil profissional(?: vazio| em branco)?$")
VER_PERFIL = re.compile(r"^(?:(?:me )?(?:mostr\w+|ver?|le|qual e|como esta) )?(?:o )?meu perfil profissional$")
URL = re.compile(r"https?://\S+", re.I)
COM_URL = re.compile(r"\b(?:vaga|curriculo|cv)\b")


def limpar(frase: str) -> str:
    return re.sub(r"(?: por favor| pfv| ai| rapidinho)+$", "", pf.limpar(frase)[0]).strip()


@dataclass
class Busca:
    so_novas: bool
    area: str = ""


def pede_busca(t: str) -> Busca | None:
    """"procura vaga de estacionamento" nao e emprego: o que vem depois precisa ser conhecido."""
    m = BUSCA.match(t)
    tem = None if m else TEM.match(t)
    if not (m or tem):
        return None
    resto = (m or tem).group("resto")
    c = CAUDA.match(resto)
    if not c:
        return None
    area = (c.group("area") or "").strip()
    if area and not (encaixe.tecnologias(area) or pf._AREA.search(area) or pf._niveis(area)):
        return None
    if tem and not resto:                        # "tem vaga?" solto pode ser do estacionamento
        return None
    return Busca(bool(re.search(r"\bnovas?\b", t)), area)
