"""O modelo escolhe ferramentas na conversa; aqui elas rodam e viram resposta.

    pedido -> modelo escolhe (services/ferramentas) -> executa de verdade
           -> resultado volta ao modelo -> ... -> resposta

Regras que nao dependem do modelo:
  * o que foi FEITO e descrito pelo resultado da ferramenta, nunca pelo modelo;
  * se ele so conversar, devolve None e a conversa normal responde;
  * resposta normal que afirma ter feito algo ("criei o lembrete") sem
    ferramenta e trocada: tenta fazer de verdade ou admite que nao fez;
  * quem decide se ela faz ou pergunta e services/permissoes.decidir; o "sim"
    vale uma vez, na mesma sessao, por 2 minutos, so para o que foi mostrado.
"""
from __future__ import annotations

import copy
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator

from services import blindagem, ferramentas as fx, permissoes
from core.identidade import chamado
from services.fidelidade import (  # noqa: F401  (outros modulos e testes usam por aqui)
    _DIA_DITO, _HORA_DITA, _HORARIO, _assunto, _bonito, _numeros, _so_o_pedido, trechos_com_hora)

log = logging.getLogger("jarvis.agir")

MAX_RODADAS = 4
MAX_CHAMADAS = 12
BLOCO_CHARS = 1500          # pedido longo (rotina inteira) vai em partes
CONFIRMA_S = 120
_DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")


# ── Quando vale oferecer ferramentas ─────────────────────────────────────────

_norm = fx._norm
_VERBO = (r"(?:me )?(?:lembr[ae]r?|avis[ae]r?|marc[aou]r?|marque|agend[ae]r?|anot[ae]r?|guard[ae]r?|salv[ae]r?|registr[ae]r?|"
          r"cri[ae]r?|adicion[ae]r?|colo(?:ca|que|car)|bot[ae]r?|po[er]|ponha|inclu[ai]r?|inclui|to(?:ca|que|car)|paus[ae]r?|"
          r"abr[ae]|abrir|aument[ae]r?|abaix[ae]r?|diminu[ai]r?|diminui|cancel[ae]r?|apag[ae]r?|apague|remov[ae]r?|exclu[ai]r?|"
          r"procur[ae]r?|busc[ae]r?|busque|ach[ae]r?|encontr[ae]r?|le|ler|leia|list[ae]r?|mostr[ae]r?(?! como)|program[ae]r?|"
          r"mand[ae]r?|envi[ae]r?|lig(?:a|ue|ar) (?:pra|para|pro)|"
          r"nao (?:me )?deix[ae]r? (?:eu )?esquecer|nao esque[cç][ae]r?|memoriz[ae]r?|toma(?:r)? nota|grava(?:r)? (?:isso|isto|ai|que)|lembr[ae]-?se (?:de )?que|lembra(?: de)? que)")
_PEDE = re.compile(rf"(?:^|[,.;:!?\n] *|\b(?:e|entao|depois|tambem|ai|pode|poderia|consegue|quero(?: que (?:voce|vc))?|"
                   rf"preciso(?: que (?:voce|vc))?|por favor|friday|jarvis) ){_VERBO}\b")
_SOBRE_MIM = re.compile(r"\b(?:o que (?:eu )?(?:te )?(?:falei|disse|contei|pedi)|voce (?:se )?lembra|lembra (?:de |do |da |que |quando )|"
                        r"meus? (?:lembretes?|tarefas?|afazeres|compromissos?|arquivos?|documentos?)|minhas? (?:tarefas?|agenda|anotacoes)|"
                        r"onde (?:eu )?(?:deixei|guardei|coloquei|salvei)|o que eu tenho (?:pra|para|hoje|amanha))\b")
_CONCEITO = re.compile(r"^(?:o que (?:e|sao|significa)|como (?:funciona|se|faco|fazer|criar|eu faco|voce)|por ?que|pra que|para que|qual a diferenca|"
                       r"(?:me )?expli(?:ca|que)|quem (?:e|foi)|traduz|resum[ae]|escrev[ae])\b")
# "cria um poema": quem escreve e a conversa. "manda um e-mail" nao entra: e acao.
_CRIA_TEXTO = re.compile(r"\b(?:cri[ae]r?|fa(?:z|ca|zer)|mont[ae]r?|ger[ae]r?|bol[ae]r?|escrev\w+|cont[ae]r?|mostr[ae]r?|traduz\w*|resum\w+) "
                         r"(?:(?:me|pra mim|para mim|um|uma|o|a|os|as|outr[oa]|mais|curt[oa]|pequen[oa]) )*"
                         r"(?:poema|poesia|historia|conto|cronica|carta|e-?mail|texto|redacao|mensagem|legenda|roteiro|codigo|"
                         r"funcao|exemplos?|frases?|piada|musica|letra|resumo|receita|ideias?|nomes?|titulos?|perguntas?|explicacao)\b")
_FALA_LEMBRETE = re.compile(r"\b(?:lembr\w+|avis[ae]\w*|alarme|agend\w+|marc[ae]\w*)\b")
_INFO = re.compile(r"\b(?:pesquis[ae]\w*|cotacao|dolar|euro|clima|previsao|noticias)\b")
_GRUPOS = (
    _FALA_LEMBRETE,
    re.compile(r"\b(?:tarefas?|afazeres)\b"),
    re.compile(r"\b(?:to(?:ca|que|car)|abr[ae]|abrir)\b"),     # "abre o Spotify e toca X" e um pedido so
    re.compile(r"\b(?:paus[ae]r?|volume)\b"),
    re.compile(r"\b(?:guard[ae]|anot[ae]|memoria)\b"),
    _INFO,
)


# "toca no assunto com calma", "abre o jogo com ela": jeito de falar, nao ordem
_FIGURADO = re.compile(r"\b(?:to(?:ca|que|car) (?:n[oa]s?|n?ess[ea]|[oa]) (?:assunto|tema|ponto|ferida|questao|coracao|alma|vida|barco)|abr(?:e|a|ir) (?:mao|o jogo) )")


def _sem_nome(t: str) -> str:
    return re.sub(r"^(?:(?:ei|ok|oi|hey) )?(?:friday|jarvis)\b[ ,.:!]*", "", chamado(t))


def quer_acao(mensagem: str) -> bool:
    """O pedido parece trabalho ou pergunta sobre as coisas do Senhor? Errar
    para mais custa uma chamada curta; o modelo ainda pode so conversar."""
    if "```" in mensagem or len(mensagem) > 12_000:
        return False
    t = _sem_nome(_norm(mensagem))
    if len(t) < 6 or re.match(r"pausa (?:dramatica|pro|pra|para)\b", t) or _CONCEITO.match(t) or (_CRIA_TEXTO.search(t) and not _FALA_LEMBRETE.search(t)):
        return False
    if _FIGURADO.search(t):
        return False
    return bool(_PEDE.search(t) or _SOBRE_MIM.search(t) or fx.especiais(mensagem))


def _planejador(mensagem: str = ""):
    """O extra que divide pedido grande em etapas, se este pedido for dele."""
    import extras
    m = next((x for x in extras.modulos() if extras.nome(x) == "planejar" and extras._ligado(x)), None)
    return m if m and extras._chamar(m, m.cabe, mensagem) else None


def composto(mensagem: str) -> bool:
    """Varios pedidos numa frase. As regras fixas entendem um so: "me lembra do
    remedio as 8 e da reuniao as 10" virava um lembrete com o resto no texto."""
    if _planejador(mensagem):
        return True
    t = _sem_nome(_norm(mensagem))
    if "```" in mensagem or _CONCEITO.match(t):
        return False
    if _FALA_LEMBRETE.search(t) and len(_HORARIO.findall(re.sub(r"\bdas? \d\S* (?:as|a|ate(?: as)?) \S+", " ", t))) > 1:
        return True
    grupos = sum(bool(g.search(t)) for g in _GRUPOS)
    return grupos > 1 and (bool(_INFO.search(t)) or len(re.findall(rf"\b{_VERBO}\b", t)) > 1)


# ── Conversa com o modelo ────────────────────────────────────────────────────

def _sistema() -> str:
    a = datetime.now()
    return (f"Você é a Sexta-Feira, assistente do Senhor, e controla o computador dele por ferramentas. "
            f"Agora: {_DIAS[a.weekday()]}, {a:%d/%m/%Y %H:%M}.\n"
            "Se o pedido precisa de uma ação ou de dados do Senhor, CHAME a ferramenta. "
            "Pedido com várias partes: chame todas as ferramentas necessárias, sem esquecer nenhuma parte. "
            "Vários lembretes: uma única chamada de criar_lembretes com um item para cada. "
            "Copie horários e nomes como o Senhor disse; não invente horário, nome ou dado que ele não deu. "
            "Se faltar algo essencial, pergunte em uma frase, sem chamar ferramenta. "
            "Nunca diga que fez algo sem ter chamado a ferramenta. Quando não houver mais nada a fazer, "
            "responda em português, curto, usando só os resultados.")


def _turno(msgs: list[dict], ferramentas: list[dict], num_predict: int) -> dict:
    """Uma rodada no modelo local. Levanta excecao se o Ollama falhar."""
    import requests
    from ai.client import _disjuntor_aberto, ollama_url, payload
    from ai.modelos import conversa
    if _disjuntor_aberto():
        raise ConnectionError("Ollama fora do ar")
    corpo = payload(msgs, num_predict=num_predict, temperature=0.0)
    if ferramentas:
        corpo["tools"] = ferramentas
    with conversa(corpo["model"]):
        r = requests.post(f"{ollama_url()}/api/chat", json=corpo, timeout=(3, 120))
    r.raise_for_status()
    return r.json().get("message") or {}


_CHAMADA_NO_TEXTO = re.compile(r"\{\s*\"name\"\s*:\s*\"(\w+)\"\s*,\s*\"arguments\"\s*:\s*", re.S)


def chamadas_de(msg: dict) -> list[tuple[str, Any]]:
    """As chamadas da resposta. O qwen2.5 as vezes escreve a chamada como texto
    (com ou sem <tool_call>) em vez de usar o campo proprio."""
    saida = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError:
                args = None
        saida.append((str(fn.get("name") or ""), args if args is not None else {}))
    if saida:
        return saida
    texto = msg.get("content") or ""
    for m in _CHAMADA_NO_TEXTO.finditer(texto):
        if m.group(1) not in fx.CATALOGO:
            continue
        try:
            args, _ = json.JSONDecoder().raw_decode(texto[m.end():])
        except json.JSONDecodeError:
            continue
        saida.append((m.group(1), args))
    return saida


def _blocos(pedido: str) -> list[str]:
    """Pedido longo em partes, cortando so em quebra de linha ou fim de frase:
    inteiro, ele estoura o contexto e os ultimos itens sumiam calados."""
    if len(pedido) <= BLOCO_CHARS:
        return [pedido]
    blocos, atual = [], ""
    for parte in re.split(r"(?<=\n)|(?<=[.;!?]) ", pedido):
        while len(parte) > BLOCO_CHARS:
            blocos += [atual] if atual.strip() else []
            atual, parte = "", parte
            blocos.append(parte[:BLOCO_CHARS])
            parte = parte[BLOCO_CHARS:]
        if len(atual) + len(parte) > BLOCO_CHARS:
            blocos.append(atual)
            atual = ""
        atual += parte
    return blocos + ([atual] if atual.strip() else [])


# ── Confirmacao ──────────────────────────────────────────────────────────────

class _Pendentes(dict):
    """Toda pergunta guardada leva a hora (`desde`): ver ultima_pergunta."""

    def __setitem__(self, sessao: str, p: dict) -> None:
        p.setdefault("desde", time.time())
        super().__setitem__(sessao, p)


_pendentes: dict[str, dict] = _Pendentes()


def ultima_pergunta(sessao: str) -> str:
    """De quem e a pergunta mais nova ainda aberta: acao, rotina, iniciativa,
    cerebro ou "". O "sim" responde so a ultima que ele ouviu: com duas abertas,
    executava a mais velha (revisao de 30/12)."""
    agora, abertas = time.time(), []
    if (p := _pendentes.get(sessao)) and p["ate"] > agora:
        abertas.append((p.get("desde", p["ate"] - CONFIRMA_S), "acao"))
    try:
        from extras import cerebro_hibrido as ch, iniciativa as ini, rotinas as rt
        if rt._esperando and rt._esperando["ate"] > agora:
            abertas.append((rt._esperando["desde"], "rotina"))
        if ini._oferta.get("oferta") and ini._esperando(ini._agora()):
            abertas.append((ini._oferta["ts"], "iniciativa"))
        if (c := ch._pendentes.get(sessao)) and c[1] > agora:
            abertas.append((c[1] - ch.ESPERA_S, "cerebro"))
    except Exception as e:
        log.debug("[AGIR] perguntas abertas: %s", e)
    return max(abertas)[1] if abertas else ""


def _fechar_outras() -> None:
    """Respondida a ultima, o "sim" seguinte nao pode cair numa mais antiga."""
    try:
        from extras import iniciativa as ini, rotinas as rt
        rt._esperando.clear()
        if ini._oferta:
            ini._oferta["aberta"] = False
    except Exception as e:
        log.debug("[AGIR] perguntas abertas: %s", e)
_SIM = re.compile(r"^(?:sim|pode|pode sim|confirmo|confirma|isso|isso mesmo|claro|ok|autorizo|faz|faca|manda|bora|com certeza)(?: (?:senhora?|friday|jarvis|por favor|pode))*$")
_NAO = re.compile(r"^(?:nao|n|cancela|deixa|deixa pra la|esquece|melhor nao|nao precisa|negativo)(?: (?:obrigado|friday|jarvis|precisa|quero))*$")


def _precisa_confirmar(nome: str, args: Any, leu_de_fora: bool, sessao: str = "") -> str:
    """O que perguntar ao Senhor, ou "" se pode fazer."""
    f = fx.CATALOGO.get(nome)
    if not f or permissoes.decidir(f, args, permissoes.contexto(sessao, leu_de_fora)) != permissoes.PERGUNTA:
        return ""
    return _descrever(nome, args)


def _sairia_do_pc(nome: str, leu_de_fora: bool) -> bool:
    """Depois de ler um arquivo, a consulta na internet levaria o conteudo dele
    para fora (um documento malicioso poderia pedir isso)."""
    return leu_de_fora and nome == "pesquisar_internet"


MAX_MOSTRAR = 600            # o "sim" so vale para o que ele viu: texto maior aparece cortado, com aviso


def _curto(v: Any) -> str:
    x = "; ".join(map(str, v)) if isinstance(v, list) else str(v)
    return x if len(x) <= MAX_MOSTRAR else f"{x[:MAX_MOSTRAR]}… (e mais {len(x) - MAX_MOSTRAR} letras)"


def _descrever(nome: str, args: Any) -> str:
    """O que, em quem/onde e, quando nao da, que nao da para desfazer."""
    a = args if isinstance(args, dict) else {}
    itens = a.get("itens")
    if nome == "criar_lembretes" and isinstance(itens, list):
        return "marcar " + "; ".join(f"“{i.get('texto')}” {i.get('quando')}" for i in itens if isinstance(i, dict))
    if nome == "criar_tarefas" and isinstance(itens, list):
        return "adicionar " + "; ".join(f"“{i}”" for i in itens)
    if nome == "cancelar_lembrete" and len(alvo := fx.lembretes_de(str(a.get("assunto") or ""))) != 1 or (
            nome == "cancelar_lembrete" and fx.sao_todos(a.get("assunto"))):
        quais = ", ".join(f"“{t}”" for _, t in alvo[:15]) + (f" e mais {len(alvo) - 15}" if len(alvo) > 15 else "")
        if fx.sao_todos(a.get("assunto")):
            return "cancelar TODOS os lembretes" + (f" ({len(alvo)}: {quais})" if alvo else "")
        if alvo:
            return f"cancelar {len(alvo)} lembretes: {quais}"
    dados = [(k, _curto(v)) for k, v in a.items() if v not in (None, "", [])]
    verbo = {"tocar_musica": "tocar", "abrir": "abrir", "guardar_fato": "guardar", "cancelar_lembrete": "cancelar o lembrete de",
             "controlar_som": "mudar o som:"}.get(nome)
    if verbo:
        return verbo + " " + " ".join(f"“{v}”" for _, v in dados)
    f = fx.CATALOGO.get(nome)
    fim = " (não dá para desfazer)" if f and f.nivel == permissoes.PERGUNTA and not f.volta else ""
    return nome.replace("_", " ") + (" (" + "; ".join(f"{k}: “{v}”" for k, v in dados) + ")" if dados else "") + fim


def _alcance(chamadas: list[tuple[str, Any]]) -> set[int]:
    """Os lembretes que estas chamadas cancelariam agora."""
    return {i for n, a in chamadas if n == "cancelar_lembrete" and isinstance(a, dict)
            for i, _ in fx.lembretes_de(str(a.get("assunto") or ""))}


def perguntar(sessao: str, chamadas: list[tuple[str, Any]]) -> str:
    """Guarda as acoes e devolve a pergunta; so rodam com o "sim"."""
    chamadas = copy.deepcopy(chamadas)
    _pendentes[sessao] = {"chamadas": chamadas, "ate": time.time() + CONFIRMA_S, "alcance": _alcance(chamadas)}
    volta = all((f := fx.CATALOGO.get(n)) and f.volta for n, _ in chamadas)
    return ("Dá para desfazer depois. " if volta else "") + "Posso " + ", e ".join(_descrever(n, a) for n, a in chamadas) + ", senhor?"


def responder_confirmacao(mensagem: str, sessao: str) -> tuple[str, str] | None:
    """"sim"/"nao" a uma acao que ficou esperando. -> (card, fala) ou None."""
    p = _pendentes.get(sessao)
    if not p:
        return None
    if time.time() > p["ate"]:
        _pendentes.pop(sessao, None)
        return None
    if ultima_pergunta(sessao) != "acao":        # ela perguntou outra coisa depois desta
        _pendentes.pop(sessao, None)
        return None
    _fechar_outras()
    if p.get("plano"):
        from extras import planejar
        return planejar.confirmar(mensagem, sessao, p["plano"])
    t = _sem_nome(_norm(mensagem)).strip(" .,!?")
    if _NAO.match(t):
        _pendentes.pop(sessao, None)
        return ("Tudo bem, não fiz nada.",) * 2
    if not _SIM.match(t):
        _pendentes.pop(sessao, None)            # mudou de assunto: o "sim" de depois nao vale
        return None
    if _pendentes.pop(sessao, None) is not p:    # outra aba respondeu primeiro
        return None
    if "alcance" in p and not _alcance(p["chamadas"]) <= p["alcance"]:
        return (f"A lista mudou desde a pergunta. {perguntar(sessao, p['chamadas'])}",) * 2
    feitas = [Feita(n, a, fx.executar(n, a, sessao, confirmado=True)) for n, a in p["chamadas"]]
    _guardar_desfazer(p.get("antes", []) + feitas)   # o que o plano ja tinha feito volta junto
    return _relato(feitas)


def uma(nome: str, args: dict, sessao: str, simular: bool = False) -> tuple[str, str]:
    """Uma ferramenta pedida com todas as letras, sem passar pelo modelo."""
    f = fx.CATALOGO.get(nome)
    if not simular and f and f.disponivel() and permissoes.decidir(f, args, permissoes.contexto(sessao)) == permissoes.PERGUNTA:
        return (perguntar(sessao, [(nome, args)]),) * 2
    feitas = [Feita(nome, args, fx.executar(nome, args, sessao, simular))]
    if not simular:
        _guardar_desfazer(feitas)
    return _relato(feitas)


# ── O laco ───────────────────────────────────────────────────────────────────

@dataclass
class Feita:
    nome: str
    args: Any
    r: fx.Resultado

    @property
    def acao(self) -> bool:
        f = fx.CATALOGO.get(self.nome)
        return bool(f and f.acao)


@dataclass
class Saida:
    card: str
    fala: str
    feitas: list[Feita] = field(default_factory=list)


def _relato(feitas: list[Feita]) -> tuple[str, str]:
    """Texto das acoes, so com o que as ferramentas devolveram."""
    card = "\n\n".join(f.r.texto for f in feitas if f.r.texto)
    if any(f.r.ok and f.r.desfazer for f in feitas):
        card += "\n\nDá para desfazer: diga “desfaz”."
    fala = " ".join((f.r.fala or f.r.texto).split("\n")[0] for f in feitas)
    return card, fala


def _guardar_desfazer(feitas: list[Feita]) -> None:
    volta = [f.r.desfazer for f in feitas if f.r.ok and f.r.desfazer]
    if volta:
        from services import command_agent as ca
        ca._DESFAZER = {"tipo": "ferramentas", "dados": volta}


_AFIRMA = re.compile(
    r"(?:^|[.!?\n,:] *|\b(?:eu|ja|pronto|certo|ok|senhor)[, ]+)(?:ja )?(?:(?:criei|marquei|agendei|anotei|salvei|guardei|registrei|adicionei|"
    r"cancelei|apaguei|removi|exclui|enviei|mandei|abri|toquei|pausei|aumentei|abaixei|diminui|configurei|programei|executei|"
    r"lembrarei|avisarei|anotado|agendado|marcado|guardado|tocando|abrindo|pausando|enviando)\b|vou (?:te |lhe )?(?:lembrar|avisar|marcar|criar|adicionar|anotar|abrir|tocar)\b|"
    r"(?:o |a |os |as |seus? |suas? )?(?:lembretes?|tarefas?|alarmes?|compromissos?|anotac\w+|playlist)(?: \S+){0,6}? "
    r"(?:foi|foram|esta|estao)?(?: \S+)? ?(?:criad|marcad|agendad|adicionad|cancelad|apagad|salv|removid|anotad|programad|configurad)[ao]s?\b)")


def afirma_ter_feito(resposta: str) -> bool:
    """A resposta diz que FEZ (ou vai fazer) algo no computador?"""
    return bool(_AFIRMA.search(_norm(resposta[:600])))


NAO_FIZ = "Não executei nada no computador, senhor. Se quiser, me diga exatamente o que fazer."


def pede_texto(mensagem: str) -> bool:
    """Pediu um texto ("escreve um conto"): "abri a porta" ali nao e promessa."""
    t = _sem_nome(_norm(mensagem))
    return bool(_CONCEITO.match(t) or _CRIA_TEXTO.search(t))


def _sem_promessas(texto: str) -> str:
    """Tira da resposta do modelo as frases que afirmam acoes: quem conta o que
    foi feito e o relato das ferramentas."""
    frases = re.split(r"(?<=[.!?])\s+|\n", texto or "")
    return " ".join(f for f in frases if f.strip() and not afirma_ter_feito(f)).strip()


def _perguntar_horario(feitas: list[Feita], sessao: str) -> str | None:
    """So um lembrete, e faltou a hora: pergunta e a resposta seguinte completa."""
    if len(feitas) != 1 or feitas[0].nome != "criar_lembretes" or feitas[0].r.ok:
        return None
    itens = (feitas[0].args or {}).get("itens") or []
    if len(itens) != 1 or not isinstance(itens[0], dict) or not itens[0].get("texto"):
        return None
    if re.search(r"\d", str(itens[0].get("quando") or "")):
        return None                                  # tinha hora, mas invalida: o motivo ja foi dito
    from services import command_agent as ca
    texto = str(itens[0]["texto"]).strip()
    pergunta = f"Quando devo lembrar o senhor de {texto[0].lower() + texto[1:]}?"
    amanha = "amanha" in _norm(str(itens[0].get("quando") or ""))
    ca._perguntar(sessao, {"intent": "lembrete_criar", "texto": texto, "timer": False, "amanha": amanha, "dias": ""}, pergunta)
    return pergunta


def agir(mensagem: str, sessao: str, historico: list[dict] | None = None,
         simular: bool = False) -> Iterator[dict]:
    """Gerador: emite os passos para a tela e devolve Saida, ou None se o modelo
    nao usou ferramenta (ou o Ollama falhou antes de fazer algo)."""
    if (plano := _planejador(mensagem)):
        saida = yield from plano.conduzir(mensagem, sessao, simular)
        if saida is not None:
            return saida
    catalogo = fx.schemas(mensagem)
    feitas: list[Feita] = []
    esperando: list[tuple[str, Any]] = []
    texto = ""
    blocos = _blocos(mensagem)
    leu_de_fora = False
    vistas: set[str] = set()
    ultimas = (historico or [])[-4:]
    fonte = _norm(" ".join([mensagem, *(str(m["content"]) for m in ultimas if m["role"] == "user")]))
    conversa = _norm(" ".join(str(m["content"]) for m in ultimas))
    if len(mensagem) > 120 or composto(mensagem):    # demora mais: mostra que entendeu
        yield {"type": "step", "id": "agir", "estado": "ativo", "texto": "Separando o que foi pedido"}
    interrompido = ""
    for n, bloco in enumerate(blocos, 1):
        pedido = bloco if len(blocos) == 1 else f"(parte {n} de {len(blocos)} do pedido)\n{bloco}"
        msgs: list[dict] = [{"role": "system", "content": _sistema()}]
        if len(blocos) == 1:
            msgs += [{"role": m["role"], "content": str(m["content"])[:400]} for m in (historico or [])[-4:]]
        msgs.append({"role": "user", "content": pedido})
        oferecer = catalogo
        for _ in range(MAX_RODADAS):
            try:
                resp = _turno(msgs, oferecer, 1400 if len(bloco) > 300 else 700)
            except Exception as e:
                log.warning("[AGIR] modelo falhou: %s", e)
                interrompido = "O modelo parou de responder no meio do pedido; o que está acima foi feito, o resto não."
                break
            from ai.client import strip_think
            chamadas = chamadas_de(resp)
            if not chamadas:
                texto = strip_think(resp.get("content") or "").strip()
                break
            msgs.append({"role": "assistant", "content": "",
                         "tool_calls": [{"function": {"name": c, "arguments": a}} for c, a in chamadas]})
            novas = 0
            for nome, args in chamadas:
                chave = nome + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
                if chave in vistas:
                    msgs.append({"role": "tool", "content": "Já feito nesta conversa. Não repita."})
                    continue
                vistas.add(chave)
                if len(feitas) >= MAX_CHAMADAS:
                    interrompido = f"Parei em {MAX_CHAMADAS} ações por pedido; me peça o restante em seguida."
                    break
                novas += 1
                args, recusa = _so_o_pedido(nome, args, fonte, conversa, mensagem)
                if recusa:
                    log.info("[AGIR] %s recusada: %s", nome, recusa)
                    msgs.append({"role": "tool", "content": f"NÃO executado: {recusa}. Se não há ferramenta para o pedido, chame nao_consigo."})
                    continue
                if _sairia_do_pc(nome, leu_de_fora):
                    msgs.append({"role": "tool", "content": "NÃO executado: não pesquiso na internet depois de ler arquivos do Senhor."})
                    continue
                f = fx.CATALOGO.get(nome)
                if not simular and f and permissoes.decidir(f, args, permissoes.contexto(sessao, leu_de_fora)) == permissoes.PERGUNTA:
                    esperando.append((nome, args))
                    msgs.append({"role": "tool", "content": "Aguardando a confirmação do Senhor. Ainda NÃO foi feito."})
                    continue
                pid = f"acao{len(feitas)}"
                yield {"type": "step", "id": pid, "estado": "ativo", "texto": f.rotulo if f else nome}
                r = fx.executar(nome, args, sessao, simular, leu_de_fora=leu_de_fora)
                yield {"type": "step", "id": pid, "estado": "ok" if r.ok else "erro",
                       "texto": (f.rotulo if f else nome) + ("" if r.ok else ": não deu")}
                feitas.append(Feita(nome, args, r))
                leu_de_fora = leu_de_fora or bool(f and f.externo and r.ok)
                conteudo = r.texto if not (f and f.externo) else (
                    blindagem.envolver(r.texto, limite=2700))
                msgs.append({"role": "tool", "content": ("" if r.ok else "FALHOU: ") + conteudo[:3000]})
            if interrompido or not novas:
                break
            # leu o que precisava: agora e so responder (com as ferramentas na
            # mao, ele lia a planilha e ia consultar o clima)
            if leu_de_fora and not composto(mensagem):
                oferecer = []
            # so acoes, todas certas e um pedido simples: o relato ja e a resposta
            if len(blocos) == 1 and not esperando and feitas and all(f.acao for f in feitas) and (
                    not composto(mensagem) or feitas[-1].nome == "nao_consigo"):
                break
        if interrompido:
            break
    if len(mensagem) > 120 or composto(mensagem):
        yield {"type": "step", "id": "agir", "estado": "ok", "texto": "Pedido separado"}
    if not feitas and not esperando:
        return None
    falta_hora = _perguntar_horario(feitas, sessao) if not simular else None
    if falta_hora:
        return Saida(falta_hora, falta_hora, feitas)
    acoes = [f for f in feitas if f.acao]
    if not simular:
        _guardar_desfazer(acoes)
    card, fala = _relato(acoes)
    leituras = [f for f in feitas if not f.acao]
    if leituras:
        extra = _sem_promessas(texto) if texto else ""
        lido = "\n".join(f.r.texto for f in leituras if fx.CATALOGO[f.nome].externo)
        if extra and lido:
            extra, cuidado = blindagem.conferir(extra, "\n".join(f.r.texto for f in feitas), mensagem)
            extra = " ".join(x for x in (extra, cuidado, blindagem.aviso(lido)) if x)
        if not extra:                            # o modelo nao resumiu: mostra o dado cru
            extra = "\n\n".join(f.r.texto for f in leituras if not (f.r.ok and fx.CATALOGO[f.nome].externo)) or (
                "Li o conteúdo, mas não consegui resumir. Pode perguntar de outro jeito, senhor?")
        card, fala = "\n\n".join(x for x in (card, extra) if x), " ".join(x for x in (fala, extra) if x)
    if interrompido:
        card, fala = f"{card}\n\n{interrompido}".strip(), f"{fala} {interrompido}".strip()
    if esperando:
        q = perguntar(sessao, esperando)
        card, fala = f"{card}\n\n{q}".strip(), f"{fala} {q}".strip()
    return Saida(card, fala, feitas)
