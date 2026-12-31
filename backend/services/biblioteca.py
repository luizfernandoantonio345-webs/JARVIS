"""
Biblioteca: o que a Sexta-Feira ja sabe de fabrica sobre a area do Senhor.

backend/biblioteca/<tema>.json traz perguntas de tecnologia com a resposta
conferida. Pergunta igual (ou dita de outro jeito) e respondida na hora, sem
modelo; pergunta so parecida leva o material como apoio para o modelo, que
sozinho (7B) responde essas de forma vaga.

O que o Senhor ensina (services/conhecimento) vem antes e vale mais. "Isso está
errado" cala a resposta para sempre (calar()).

A comparacao e por palavras, com peso maior para as raras: "indice no postgres"
nao e "indice no mongo". Nao usa o Ollama, entao funciona sem ele e e igual no
CI. Este material foi escrito com o Claude: e consulta, NUNCA treino do modelo
proprio (training/exportar.py deixa de fora). JARVIS_BIBLIOTECA=0 desliga.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from services import caderno, conhecimento

log = logging.getLogger("jarvis.biblioteca")

PASTA = Path(__file__).resolve().parents[1] / "biblioteca"
DIRETA = 0.80          # mesma pergunta, dita de outro jeito
FOLGA = 0.05           # empate entre dois itens: quem decide e o modelo
SOZINHA = 0.66         # nota menor tambem responde, se nenhum outro item chega perto (LONGE)
LONGE = 0.22
DO_CASO = 0.80         # "meu/minha": so quando a pergunta e mesmo a geral
APOIO = 0.36           # parecida: vai como material para o modelo
MAX_PALAVRAS = 30

# O que o microfone (ou a pressa) escreve de outro jeito. Sem acento, minusculo.
_COMO_SE_ESCREVE = [(re.compile(rf"\b(?:{a})\b"), b) for a, b in (
    (r"fast ?a ?p ?i|fest api", "fastapi"), (r"post ?gres(?:s?ql| sql)?|postgre|postgre sql", "postgresql"),
    (r"type ?script|ts", "typescript"), (r"java ?script|js", "javascript"), (r"next ?js|next", "nextjs"),
    (r"node ?js", "node"), (r"nest ?js|nest", "nestjs"), (r"react ?js", "react"),
    (r"sql ?alchemy|sql ?alquemy|alchemy", "sqlalchemy"), (r"jota dablio te|j w t|jwts|json web tokens?", "jwt"),
    (r"r ?bac", "rbac"), (r"multi ?(?:tenant|tenancy|inquilin\w+)", "multitenant"),
    (r"n (?:pra|para|por|to|a) n|muitos (?:pra|para|por) muitos", "npran"),
    (r"n ?(?:\+|mais)? ?(?:1|um)\b(?= |$)", "n1"),
    (r"back ?end", "backend"), (r"front ?end", "frontend"), (r"docker ?compose", "compose"),
    (r"docker ?file", "dockerfile"), (r"web ?sockets?", "websocket"), (r"web ?hooks?", "webhook"),
    (r"git ?hub", "github"), (r"c ?i ?c ?d", "cicd"), (r"async ?io", "asyncio"), (r"py ?test", "pytest"),
    (r"rabbit ?mq", "rabbitmq"), (r"dead ?lock", "deadlock"), (r"use ?(effect|state|memo|callback|ref|context|reducer)", r"use\1"),
    (r"background ?tasks?", "backgroundtasks"), (r"middle ?wares?", "middleware"), (r"apis", "api"),
    (r"diferen\w+|difere\w*|distin\w+|versus|vs|comparad\w+|comparar?", "diferenca"),
    (r"boas praticas|melhores praticas|(?:jeito|forma|maneira) (?:cert[oa]|corret[oa])|melhor (?:forma|jeito|maneira)", "certo"),
    # o mesmo assunto com outro nome (portugues/ingles, sigla/por extenso)
    (r"(?:variave(?:l|is) de )?ambiente|\benv", "env"), (r"(?:tres|dois) iguais|igual igual(?: igual)?", "igualdade"),
    (r"(?:mais|menos) rapid[oa]s?|lent[oa]s?|lentidao|performance|gargalos?|profiling|otimiz\w+", "desempenho"),
    (r"ao mesmo tempo|simultane\w+|concorren\w+", "paralelo"), (r"https|ssl", "tls"),
    (r"log ?in|autentic\w+|authentication|logar", "autenticacao"), (r"senhas?|chaves? de api|secrets?|credencia\w+", "segredo"),
    (r"exclusao logica|exclu\w+ logic\w+|deletar logic\w+", "softdelete"), (r"soft delete", "softdelete"),
    (r"connections?|conex\w+|conect\w+", "conexao"), (r"exce(?:cao|coes|ption|ptions)|errors?|erros|falhas?|falha\w*", "erro"),
    (r"etapas?|passos", "fase"), (r"monolitic\w+", "monolito"), (r"branch(?:es)?", "ramo"), (r"default", "padrao"),
    (r"patterns?", "padrao"), (r"parametros?", "argumento"), (r"personalizad\w+|customizad\w+|custom|propri[oa]s?", "personalizado"),
    (r"requests?|requisic\w+", "requisicao"), (r"components?", "componente"), (r"arrays?|listas?|listagem", "lista"),
    (r"bloque\w+|trav(?:a|ar|am|ou|ando|ado|ada|adas|ados)|locks?", "lock"), (r"implanta\w+|deploys?|deployments?", "deploy"),
    (r"reexecut\w+|tentar de novo|tentar novamente|retentativas?|retry|retries", "retry"),
    (r"agend\w+|periodic\w+", "agenda"), (r"urgentes?|priori\w+|passar na frente", "prioridade"),
    (r"pentests?|testes? de (?:invasao|intrusao|penetracao)", "pentest"), (r"libs?|bibliotecas?|pacotes?", "dependencia"),
    (r"filas? de mensage(?:m|ns)|mensageria", "fila"), (r"tarefas?|tasks?", "tarefa"),
    (r"alter\w+|mud(?:a|ar|ou|ando|anca|ancas)|modific\w+|atualiz\w+", "mudar"),
    (r"exclu\w+|apag\w+|delet\w+|remov\w+", "apagar"), (r"guard(?:a|ar|o|ando|ado|ados)|armazen\w+|salv\w+", "salvar"),
    (r"usuari[oa]s?|users?", "usuario"), (r"container(?:es|s)?|conteiner(?:es)?", "container"),
    (r"normaliz\w+|formas? norma(?:l|is)", "normalizar"), (r"desnormaliz\w+", "desnormalizar"), (r"mem\w*oria", "memoria"), (r"rodar?|rodando|executa\w*|execute\w*|roda", "executar"),
)]
_VAZIAS = conhecimento._VAZIAS | set("""
funciona funcionam funcionar quer fazer faz faco fazem feito feita usar uso usa usam usado usada use usando devo deve deveria preciso precisa
tem ter ser seja estar esta estao fica ficam ficar sao mim gente pessoal rapidinho rapido resumo resumidamente basicamente exatamente afinal
entender saber dizer lembra explicacao conceito ideia forma jeito maneira hora vez vezes dentro entre friday
tal verdade panos baixo trata bem muito muita mais menos melhor pior so apenas ja ate acontece acontecer acontecem causa motivo resolver resolve resolvo
colocar coloco coloca ponho por boto da dao deu vou vai posso podem quero queria tenho temos teria cada algo alguem
criar crio cria crie implementar implemento implementa montar monto escrever escrevo configurar configuro lidar
descobrir descubro ver vejo encontrar achar
vale pena sentido situacao caso casos momento lugar vantagem problema necessario importa importante
the of and to in for is a
""".split()) - {"tipo"}

# "cria uma api..." e trabalho para fazer, nao pergunta sobre como se faz
_PEDIDO = re.compile(r"^(?:cria|crie|criar|faz|faca|fazer|escreve|escreva|gera|gere|monta|monte|implementa|implemente|"
                     r"abre|abra|roda|rode|instala|instale|corrige|corrija|refatora|refatore|revisa|revise|"
                     r"pesquisa|pesquise|procura|procure|busca|busque|baixa|baixe|estuda|adiciona|anota|me lembra|me lembre|lembra|"
                     r"mostra|mostre|mostrar|exibe|exiba|lista [oa]s?|liste|listar|ver|olha|verifica|verifique|confere|checa|testa|"
                     r"reverte|reverta|desfaz|desfaca|reinicia|reinicie|mata|mate|fecha|feche|sobe|suba|derruba|derrube|"
                     r"limpa|limpe|apaga|apague|remove|remova|deleta|delete|atualiza|atualize|liga|ligue|desliga|desligue|"
                     r"inicia|inicie|para [oa]s?(?! que)|pare|executa|execute|compila|compile|publica|publique|manda|mande|envia|envie|"
                     r"toca|toque|coloca|coloque|poe|marca|marque|salva|salve|da um|git (?:cherry )?\w+$)\b")
# depende do que o Senhor tem ou do que foi dito antes: a resposta geral nao serve
_DO_CASO = re.compile(r"\b(?:iss[oa]|iste|isto|ess[ea]s?|dess[ea]s?|ness[ea]s?|aquel[ea]s?|"
                      r"el[ea]s?|del[ea]s?|hoje|ontem|amanha|aqui|agora|atual|ultima versao|versao mais)\b")
# "por que meu useEffect entra em loop" e pergunta geral; "por que meu container caiu" (passado,
# estado, quantidade, cliente) so ele e o computador dele sabem
_POSSESSIVO = re.compile(r"\b(?:meus?|minhas?|nossos?|nossas?)\b")
_SO_DELE = re.compile(r"\b(?:status|quantos|quantas|como (?:esta|estao|anda|vai|ficou)|o que (?:tem|ha) de|cliente|projeto|empresa|trabalho|"
                      r"\w{2,}(?:ou|eu|iu)|foi|foram|veio|fez|nao (?:sobe|funciona|roda|abre|vai|liga|esta|conecta))\b")


@dataclass(frozen=True)
class Item:
    id: str
    tema: str
    pergunta: str
    resposta: str
    codigo: str = ""
    lingua: str = ""

    @property
    def card(self) -> str:
        return f"{self.resposta}\n\n```{self.lingua}\n{self.codigo}\n```" if self.codigo else self.resposta


def ligada() -> bool:
    return os.getenv("JARVIS_BIBLIOTECA", "1").strip().lower() not in ("0", "false", "off", "nao")


_FINAIS = re.compile(r"(?:iza(?:r|cao|coes|ndo|do|da|dor)?|a(?:cao|coes)|i(?:cao|coes)|amento|imento|mente|ador|edor|idor|avel|ivel|"
                     r"ando|endo|indo|ad[oa]|id[oa]|ar|er|ir|am|em|ao|oes|ou|io|ia|[aeo])$")


def _raiz(p: str) -> str:
    """evitar, evita e evitando (paginar e paginacao) contam como a mesma palavra."""
    if len(p) <= 4 or p in _INTEIRAS:
        return p
    for plural, um in (("oes", "ao"), ("aes", "ao"), ("ais", "al"), ("eis", "el"), ("ns", "m"), ("s", "")):
        if p.endswith(plural) and not p.endswith("ss"):
            p = p[:-len(plural)] + um
            break
    if p in _INTEIRAS:
        return p
    m = _FINAIS.search(p)
    while m and m.start() < 4:                               # sobra pouco: tenta um final menor
        m = _FINAIS.search(p, m.start() + 1)
    return p[:m.start()] if m else p


# "pagina" nao e "paginar"; os nomes de ferramenta ficam inteiros
_INTEIRAS = frozenset("depends normalizar desnormalizar solidao pagina versao node nodejs react redis docker cache middleware compose service server cliente "
                      "componente servidor estado escopo processo schema decorator iterador iteravel gerador diferenca".split())


# Palavras da biblioteca que tambem sao do dia a dia (ja na raiz). Sozinhas nao fazem uma
# pergunta de tecnologia: "volta a anterior", "qual o sentido da vida", "abre o volume".
_DO_DIA_A_DIA = frozenset("""
abrir abstrat acab aceit aceler access acess acompanh acontec action acumul acus afet agend agenda aparec apag apos aproveit
argument arquiv arrob atend ativ atrapalh atras atribut azul bad baix bate bear beat begin blue bom break brut busc cade caiu camp
captur carreg causa central cert certo certific cham chav check cheg cima cobr code colec coleg colun comand combin comec compar
compartilh complex complexidad compost comum conect conexao conferir confer confi confirm conflit conflict congel conjunt consult consum
contr contra contrat control convert corp cresc cuid cust dado dar decid defend defin deix demai demand demor depend dependenc depoi
derrub desativ desatual descart desempenh desenvolv desfaz desenh deslig desnecessar desvantagen dev devolv dia dicionar diferenca digit
digital diminu dinamic direit direta disc discrimin disponibilidad distribu divid dois dono dormir duas dund duplic durant efeit email
encade encerr ench enderec engan engol enorm entreg envi envolv enxerg errad errar erro escal escolh escopo escut esgotar espac esper estado
estil estoqu estreit etag event eventual evit excess execut executar exist expand explicit expor extra falh fals fase fator fech form
frent func funcional ganh garant gast gigant grand green guard identidad identific ignor igual imag imped implicit inch includ
informaco inici inteir interativ intern inutil invalid investig item junt lanc latest left ler lend letr leva levar liga ligad ligar limit
limp linguag list lista long lote madrug malicios mand mant maquin matar medir meio melhor mensag mensagen minut mistur modal model modo
morr mort most mostr mudar muit multipl mund nao negoc nenhum ningu nivei nivel nome normal nova novo numer ocup oferec olhar
operad ordem organ origen original outr ouvind page pagament pagina pai papei papel paralel paralelo parar parcial parcial pass past
pede pedem pedid pedir pega pegar pendent percorr perd perfil perig permiss permit personal personalizado pesad pessoai pick
plan planej point pont pouc pratic praz prefer prepar preven primar primeir princip principai prioridad prioridade problem procur
produc program projet pront propriedad protec proteg prov public pull puro push quebr rasa read receb recurs reduc reduz regr
registr reinic reinici relac relacion renov repass repet reserv resolv respond responsabilidad respost restaur result retorn
revis revog risc rot rota rotin said sald salv salvar segredo segred segu segund segur seguranc sempr separ sequenc sequencial serv
servic servidor sess setting simul sistem site sleep sob sobe soma somem sozinh startup statu stop string sub subir substitu sucess
sumir supr suspens tamanh tant taref tarefa taxa tecl tela temp temper tentativ terceir terminal then this time timer tip tipo tira tirar
titul toa toda todo trabalh trafeg transform trat troc troqu tudo ultim usad usuar usuario valor vantagen vari vazi ve veja velh venenos
verd verific vermelh versao version vertical vida visibilidad vist visual void volt volum window with zero
anterior ante anti autentic banc caminh cancel cont continu grup lock memor padr padrao perman pilh piramid port process reconcili rede saud
""".split())


_NEUTRAS = frozenset("certo evit proteg defend preven princip principal operad padr diferenca erro autentic".split())


@lru_cache(maxsize=1)
def _compostas() -> frozenset[str]:
    """QueuePool, response_model, joinedload: no microfone viram palavras soltas."""
    achadas = set()
    for arq in PASTA.glob("*.json"):
        for x in json.loads(arq.read_text(encoding="utf-8"))["itens"]:
            perguntas = " ".join((x["p"], *x.get("v", [])))
            for w in re.findall(r"\w+", f"{perguntas} {x['r']}"):
                if re.search(r"[a-z][A-Z]|[a-z]_[a-z]", w) or (len(w) >= 8 and w in perguntas):
                    achadas.add(caderno.sem_acento(w).lower().replace("_", ""))
    return frozenset(achadas)


def _junta(ps: list[str]) -> list[str]:
    juntas, i = [], 0
    while i < len(ps):
        for n in (4, 3, 2):
            if len(ps) >= i + n and min(map(len, ps[i:i + n])) > 1 and "".join(ps[i:i + n]) in _compostas():
                juntas.append("".join(ps[i:i + n]))
                i += n
                break
        else:
            juntas.append(ps[i])
            i += 1
    return juntas


@lru_cache(maxsize=8192)
def palavras(texto: str) -> frozenset[str]:
    t = caderno._norm(texto.replace("+", " mais ").replace("===", " tres iguais ").replace("==", " dois iguais ")).replace("_", "")
    t = " ".join(_junta(t.split()))
    for rx, certo in _COMO_SE_ESCREVE:
        t = rx.sub(certo, t)
    ps = t.split()
    return frozenset(_raiz(p) for p in ps if p not in _VAZIAS)       # vazio: a frase nao diz de que assunto e


class _Indice:
    def __init__(self, pasta: Path):
        self.itens: list[Item] = []
        self.jeitos: list[tuple[frozenset[str], int]] = []       # (palavras de um jeito de perguntar, item)
        self.nomes: frozenset[str] = frozenset()                 # "python", "docker", "postgresql"...
        self.assunto: list[frozenset[str]] = []                  # por item: todas as palavras das perguntas
        self.tecnicas: list[frozenset[str]] = []                 # por item: as do assunto que sao mesmo de tecnologia
        self.resposta: list[frozenset[str]] = []                 # por item: as que so estao na resposta
        self.do_tema: list[frozenset[str]] = []                  # por item: a palavra do arquivo todo ("python")
        for arq in sorted(pasta.glob("*.json")):
            dados = json.loads(arq.read_text(encoding="utf-8"))
            inicio = len(self.itens)
            for x in dados["itens"]:
                n = len(self.itens)
                self.itens.append(Item(x["id"], dados["tema"], x["p"], x["r"], x.get("c", ""), x.get("l", "")))
                jeitos = {ps for q in (x["p"], *x.get("v", [])) if (ps := palavras(q))}
                self.jeitos += [(ps, n) for ps in jeitos]
                self.assunto.append(frozenset().union(*jeitos))
                self.tecnicas.append(self.assunto[n] - _DO_DIA_A_DIA)
                self.resposta.append(palavras(x["r"]) - self.assunto[n])
            tema = palavras(dados["tema"])
            self.nomes |= tema
            meus = self.assunto[inicio:]
            comuns = frozenset(p for p in tema if sum(p in a for a in meus) >= 0.6 * len(meus))
            self.do_tema += [comuns] * len(meus)
        self.por_palavra: dict[str, set[int]] = {}
        onde: dict[str, int] = {}
        for n, ps in enumerate(self.assunto):
            for p in ps | self.resposta[n]:
                self.por_palavra.setdefault(p, set()).add(n)
            for p in ps:
                onde[p] = onde.get(p, 0) + 1
        self.dos_itens: list[list[frozenset[str]]] = [[] for _ in self.itens]
        for ps, n in self.jeitos:
            self.dos_itens[n].append(ps)
        self.em_quantos = onde
        total = len(self.itens) or 1
        self.peso = {p: math.log(1 + total / k) for p, k in onde.items()}
        self.raro = math.log(1 + total)                          # palavra que ela nunca viu: conta contra

    def _soma(self, ps) -> float:
        return sum(self.peso.get(p, self.raro) for p in ps)

    def _nota(self, q: frozenset[str], n: int) -> float:
        """Metade: o quanto a frase bate com UM jeito de perguntar. Metade: quanto dela o
        item cobre, juntando todos os jeitos (e, valendo menos, a resposta)."""
        tema = self.do_tema[n]
        igual = 0.0
        for ps in self.dos_itens[n]:
            a, b = q - (tema - ps), ps - (tema - q)              # citar ou nao "Python" num item de Python da no mesmo
            if a and b:
                total = self._soma(a) + self._soma(b) + 0.4 * self._soma(ps & tema - q)
                igual = max(igual, 2 * self._soma(a & b) / total - (0.01 if q != ps else 0))
        a = q - tema or q
        cobre = (self._soma(a & (self.assunto[n] | tema)) + 0.6 * self._soma(a & self.resposta[n])) / self._soma(a)
        return max(igual, 0.5 * igual + 0.5 * cobre)

    def e_a_mesma(self, pergunta: str, item: Item) -> bool:
        """Com uma palavra de conteudo so ("criar uma view no PostgreSQL"), cobrir a palavra
        nao basta: um dos jeitos de perguntar tem de ser so ela, ou ela e o termo do item."""
        n = self.itens.index(item)
        q = palavras(pergunta)
        so = q - self.nomes - _NEUTRAS
        if len(so) > 1:
            return True
        fora = self.do_tema[n] | _NEUTRAS
        if any(q - fora == ps - fora for ps in self.dos_itens[n]):
            return True
        return bool(so) and so <= palavras(item.pergunta) & self.tecnicas[n] and all(self.em_quantos.get(p, 9) <= 2 for p in so)

    def parecidos(self, pergunta: str, fora: frozenset[str] = frozenset()) -> list[tuple[float, Item]]:
        """Os itens mais parecidos, do melhor para o pior (nota de 0 a 1)."""
        q = palavras(pergunta)
        achados = sorted(((self._nota(q, n), self.itens[n]) for n in {n for p in q for n in self.por_palavra.get(p, ())}
                          if q & self.tecnicas[n] and self.itens[n].id not in fora), key=lambda x: -x[0])
        return achados[:3]


@lru_cache(maxsize=1)
def _indice() -> _Indice:
    t0 = time.monotonic()
    i = _Indice(PASTA)
    log.info("[BIBLIOTECA] %d respostas em %d ms", len(i.itens), (time.monotonic() - t0) * 1000)
    return i


def _conn():
    c = caderno._conn()
    c.execute("CREATE TABLE IF NOT EXISTS biblioteca_calada (id TEXT PRIMARY KEY, ts REAL NOT NULL)")
    return c


def _calados() -> frozenset[str]:
    c = _conn()
    try:
        return frozenset(i for (i,) in c.execute("SELECT id FROM biblioteca_calada"))
    finally:
        c.close()


def calar(pergunta: str) -> bool:
    """O Senhor disse que a resposta estava errada: ela nao volta."""
    item = achar(pergunta)
    if not item:
        return False
    c = _conn()
    try:
        c.execute("INSERT OR REPLACE INTO biblioteca_calada VALUES (?, ?)", (item.id, time.time()))
        c.commit()
    finally:
        c.close()
    return True


def _parecidos(pergunta: str) -> list[tuple[float, Item]]:
    if not ligada() or not (pergunta or "").strip() or "```" in pergunta or len(pergunta.split()) > MAX_PALAVRAS:
        return []
    try:
        return _indice().parecidos(pergunta, _calados())
    except Exception as e:
        log.warning("[BIBLIOTECA] busca falhou: %s", e)
        return []


def achar(pergunta: str) -> Item | None:
    """O item que responde exatamente esta pergunta; None na duvida."""
    t = caderno._norm(pergunta or "")
    dele = bool(_POSSESSIVO.search(t))
    if _PEDIDO.match(t) or _DO_CASO.search(t) or (dele and _SO_DELE.search(t)):
        return None
    achados = _parecidos(pergunta)
    if not achados:
        return None
    nota, item = achados[0]
    longe = nota - (achados[1][0] if len(achados) > 1 else 0)
    if dele:
        certeza = nota >= DO_CASO and longe >= FOLGA
    else:
        certeza = nota >= 0.999 or (nota >= DIRETA and longe >= FOLGA) or (nota >= SOZINHA and longe >= LONGE)
    return item if certeza and _indice().e_a_mesma(pergunta, item) else None


def apoio(pergunta: str) -> str:
    """Material parecido para o modelo responder com base certa."""
    achados = [i for s, i in _parecidos(pergunta) if s >= APOIO][:2]
    if not achados:
        return ""
    return ("MATERIAL CONFERIDO sobre o assunto (use o que servir para a pergunta; ignore o que não servir):\n"
            + "\n".join(f"P: {i.pergunta}\nR: {i.resposta}" for i in achados))


def resumo() -> dict:
    temas: dict[str, int] = {}
    for i in _indice().itens:
        temas[i.tema] = temas.get(i.tema, 0) + 1
    return {"ligada": ligada(), "itens": sum(temas.values()), "temas": temas, "caladas": len(_calados())}
