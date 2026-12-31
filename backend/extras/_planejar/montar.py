"""O modelo local rascunha as etapas; aqui elas sao conferidas com a frase do
Senhor. O que nao veio do pedido sai, e o que faltou aparece no plano."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from services import agir, ferramentas as fx

from . import portao

log = logging.getLogger("jarvis.planejar")

MAX_ETAPAS = 7
JUNTA = ("criar_lembretes", "criar_tarefas")      # varias etapas iguais viram uma, com todos os itens


@dataclass
class Etapa:
    nome: str
    args: dict
    usa: list[int] = field(default_factory=list)  # posicoes (0..) das etapas que tem de dar certo antes
    recebe: list[int] = field(default_factory=list)  # destas, as de leitura: o resultado preenche os dados
    estado: str = "espera"                        # espera, fazendo, feita, falhou, pulada, confirmar
    motivo: str = ""
    textos: list[str] = field(default_factory=list)
    bruto: str = ""                               # resultado completo, para quem depende dela
    de_fora: bool = False                         # leu (ou recebeu) texto de fora

    @property
    def ferramenta(self) -> fx.Ferramenta:
        return fx.CATALOGO[self.nome]


@dataclass
class Plano:
    pedido: str
    sessao: str
    etapas: list[Etapa]
    fora: list[str] = field(default_factory=list)  # pedido e nao entrou: dito ao Senhor
    faltou: list[str] = field(default_factory=list)  # destes, o que o modelo esqueceu
    estado: str = "esperando"                      # esperando, rodando, terminado, parado, cancelado
    parar: bool = False
    desfazer: bool = False
    desfeito: bool = False
    solto: bool = False                            # ninguem mais ouve a resposta: o fim vira aviso
    feitas: list = field(default_factory=list)     # agir.Feita, para o "desfaz"

    def fonte(self) -> str:
        """So o que o Senhor disse. "Organiza minha semana: segunda SQL as 19h"
        nao fala em lembrete, mas e isso que pede."""
        return fx._norm(self.pedido) + (" agenda" if portao.organiza(self.pedido) else "")


# ── Descricao (por regra: o titulo do modelo poderia prometer outra coisa) ───

def _verbo(rotulo: str) -> str:
    """"Marcando lembretes" -> "Marcar lembretes"."""
    return re.sub(r"^(\w+?)(a|e|i)ndo\b", r"\1\2r", rotulo)


def quando_de(item: dict) -> tuple[float, str]:
    return fx.interpretar_quando(str(item.get("quando") or ""), str(item.get("repetir") or ""))


def _item(i: Any) -> str:
    if not isinstance(i, dict):
        return f"“{i}”"
    from services import lembretes as lb
    try:
        ts, dias = quando_de(i)
        return f"“{i.get('texto')}” {lb._falar_quando(ts, dias=dias)}"
    except fx.QuandoInvalido as e:
        return f"“{i.get('texto')}” ({e})"


def descrever(e: Etapa) -> str:
    itens = e.args.get("itens")
    if isinstance(itens, list):
        oque = "; ".join(_item(i) for i in itens)
    else:
        oque = ", ".join(f"“{str(v)[:160]}”" for v in e.args.values() if v not in (None, ""))
    if e.recebe and e.estado == "espera":
        oque = f"com o resultado da etapa {e.recebe[0] + 1}"
    return _verbo(e.ferramenta.rotulo) + (f": {oque}" if oque else "")


def sem_hora(p: Plano) -> list[dict]:
    """Lembretes do plano que ainda nao dao para marcar."""
    faltam = []
    for e in p.etapas:
        if e.nome == "criar_lembretes" and not e.usa:
            for i in e.args.get("itens") or []:
                try:
                    quando_de(i)
                except fx.QuandoInvalido:
                    faltam.append(i)
    return faltam


def quantas(p: Plano) -> int:
    return sum(len(e.args["itens"]) if isinstance(e.args.get("itens"), list) else 1 for e in p.etapas)


# ── Conferencia com a frase ──────────────────────────────────────────────────

def _palavras(x: str) -> set[str]:
    return {w for w in agir._assunto(x) if not w.isdigit()}


def _veio_de(valor: str, fonte: str, folga: bool = False) -> bool:
    """Metade das palavras do dado (ou uma, com folga) esta na fonte, e nenhum
    numero e novo."""
    ps = _palavras(valor)
    iguais = len(ps & _palavras(fonte))
    if ps and (not iguais if folga else iguais * 2 < len(ps)):
        return False
    return {int(n) for n in re.findall(r"\d+", valor)} <= agir._numeros(fonte)


def _com_dia(item: Any, antes: Any, mensagem: str, fonte: str) -> Any:
    """Hora inventada sai, mas o dia que o Senhor disse fica: "segunda SQL, terca
    Docker" so precisa perguntar a hora, e nao marcar os dois para hoje."""
    if not isinstance(item, dict) or not isinstance(antes, dict) or item.get("quando"):
        return item
    quem = agir._assunto(str(item.get("texto") or ""))
    com_dia = [(len(quem & agir._assunto(ped)), m.group(0)) for ped in portao.pedacos(mensagem) if (m := agir._DIA_DITO.search(ped))]
    nota, dia = max(com_dia, key=lambda x: x[0], default=(0, ""))
    if not nota:
        m = agir._DIA_DITO.search(fx._norm(str(antes.get("quando") or "")))
        dia = m.group(0) if m and m.group(0) in fonte else ""
    return {**item, "quando": agir._bonito(dia)}


def conferir_dados(nome: str, args: Any, fonte: str, mensagem: str = "") -> tuple[dict, str]:
    """(argumentos que vieram da fonte, motivo para nao usar)."""
    f = fx.CATALOGO[nome]
    args, erro = fx.argumentos_validos(f, args)
    if erro:
        return args, erro
    if nome in JUNTA:                             # o modelo as vezes manda um item solto, ou texto no lugar do lembrete
        certo = dict if nome == "criar_lembretes" else str
        itens = args["itens"] if isinstance(args["itens"], list) else [args["itens"]]
        args = {**args, "itens": [i for i in itens if isinstance(i, certo)]}
    antes = args.get("itens")
    args, recusa = agir._so_o_pedido(nome, args, fonte, "", mensagem)
    if recusa:
        return args, recusa
    if nome == "criar_lembretes" and isinstance(antes, list):
        args = {**args, "itens": [_com_dia(i, a, mensagem, fonte) for i, a in zip(args["itens"], antes)]}
    folga = f.confirma                            # texto que ela redige (e-mail): o Senhor le inteiro antes do "sim"
    limpos: dict = {}
    for k, v in args.items():
        if isinstance(v, list):
            v = [i for i in v if str(i.get("texto") if isinstance(i, dict) else i or "").strip()
                 and _veio_de(str(i.get("texto")) if isinstance(i, dict) else str(i), fonte)]
        elif isinstance(v, str) and not f.parametros[k].get("enum") and not _veio_de(v, fonte, folga):
            v = None
        if v not in (None, "", []):
            limpos[k] = v
    if any(k not in limpos for k in f.obrigatorios):
        return limpos, "o senhor não deu esse dado"
    return limpos, ""


def _indices(usa: Any, novos: dict[int, int]) -> list[int]:
    usa = usa if isinstance(usa, list) else [usa]
    ns = [int(x) for x in usa if str(x).isdigit()]
    return sorted({novos[n] for n in ns if n in novos})


def _sem_repetir(p: Plano) -> None:
    """O modelo poe "segunda SQL as 19h" como tarefa E como lembrete. O que ja
    vai ser lembrado nao vira tarefa, a nao ser que o Senhor tenha pedido tarefa."""
    if re.search(r"\btarefas?\b", fx._norm(p.pedido)):
        return
    lembrados = [ps for e in p.etapas if e.nome == "criar_lembretes" and not e.usa
                 for i in e.args["itens"] if (ps := _palavras(str(i.get("texto") or "")))]
    for n, e in enumerate(p.etapas):
        if e.nome != "criar_tarefas" or e.usa:
            continue
        ficam = [t for t in e.args["itens"] if not any(ps <= _palavras(t) or _palavras(t) <= ps for ps in lembrados)]
        if ficam:
            e.args = {**e.args, "itens": ficam}
        elif not any(n in o.usa for o in p.etapas):
            p.etapas.pop(n)
            for o in p.etapas:                    # as posicoes depois dela andam uma casa
                o.usa, o.recebe = ([d - (d > n) for d in ds] for ds in (o.usa, o.recebe))
        return                                    # JUNTA: so existe uma etapa de tarefas sem dependencia


def validar(bruto: Any, mensagem: str, sessao: str = "", catalogo: set[str] | None = None) -> Plano:
    """O rascunho do modelo -> um plano que da para executar."""
    p = Plano(mensagem, sessao, [])
    if isinstance(bruto, dict):
        bruto = bruto.get("etapas") or bruto.get("plano") or bruto.get("steps") or []
    fonte = p.fonte()
    catalogo = catalogo if catalogo is not None else {s["function"]["name"] for s in fx.schemas(mensagem)}
    novos: dict[int, int] = {}                    # numero dado pelo modelo -> posicao aqui
    vistas: set[str] = set()
    for n, x in enumerate(bruto if isinstance(bruto, list) else [], 1):
        if not isinstance(x, dict):
            continue
        nome = str(x.get("ferramenta") or "")
        dados = x.get("dados") if isinstance(x.get("dados"), dict) else {}
        if nome == "nao_consigo":
            if _veio_de(str(dados.get("pedido") or ""), fonte) and dados.get("pedido"):
                p.fora.append(f"{str(dados['pedido']).strip()[:120]} (ainda não sei fazer)")
            continue
        if nome not in catalogo or nome not in fx.CATALOGO:
            continue
        usa = _indices(x.get("usa") or [], novos)
        le = [d for d in usa if not p.etapas[d].ferramenta.acao]
        args, erro = conferir_dados(nome, dados, fonte, portao.sem_cabecalho(mensagem))
        if le:                                    # os dados que valem chegam na hora, com o resultado
            args = args if not erro else {}
        elif erro:
            log.info("[PLANO] etapa %s fora: %s", nome, erro)
            continue
        chave = nome + json.dumps([args, le], sort_keys=True, ensure_ascii=False, default=str).lower()
        if chave in vistas:
            continue
        vistas.add(chave)
        igual = next((i for i, e in enumerate(p.etapas) if e.nome == nome and not e.usa), None) if nome in JUNTA and not usa else None
        if igual is not None:
            itens = p.etapas[igual].args["itens"]
            itens += [i for i in args["itens"] if i not in itens]
            novos[n] = igual
            continue
        if len(p.etapas) >= MAX_ETAPAS:
            p.fora.append(f"{descrever(Etapa(nome, args))} (faço até {MAX_ETAPAS} etapas por vez)")
            continue
        novos[n] = len(p.etapas)
        p.etapas.append(Etapa(nome, args, usa, le))
    _sem_repetir(p)
    p.faltou = esquecidos(p, mensagem)
    p.fora += [f"“{x}”" for x in p.faltou]
    return p


def esquecidos(p: Plano, mensagem: str) -> list[str]:
    """Partes do pedido que nenhuma etapa cobre."""
    dito = " ".join([*p.fora, *(json.dumps(e.args, ensure_ascii=False) for e in p.etapas)])
    cobre = _palavras(dito)
    dependentes = any(e.usa for e in p.etapas)    # "e anota o resumo": o dado so existe depois
    return [ped for _, ped in portao.acoes(mensagem)
            if (ps := _palavras(re.sub(r"^\w+ ", "", ped))) and not ps & cobre
            and not (dependentes and portao.tipo(ped) in ("nota", "consulta", "envio"))]


# ── Conversa com o modelo ────────────────────────────────────────────────────

def assinatura(f: fx.Ferramenta) -> str:
    """Uma linha por ferramenta: o esquema inteiro nao cabe com o pedido."""
    def tipo(p: dict) -> str:
        if p.get("enum"):
            return "|".join(map(str, p["enum"]))
        if p.get("type") == "array":
            dentro = (p.get("items") or {}).get("properties")
            return "[{" + ", ".join(dentro) + "}]" if dentro else "[texto]"
        return "número" if p.get("type") in ("integer", "number") else "texto"
    ps = ", ".join(f"{k}: {tipo(v)}{'' if k in f.obrigatorios else ' (opcional)'}" for k, v in f.parametros.items())
    return f"- {f.nome}({ps}) {f.descricao}"


def _agora() -> str:
    a = datetime.now()
    return f"Agora: {agir._DIAS[a.weekday()]}, {a:%d/%m/%Y %H:%M}."


def ler_json(texto: str) -> Any:
    m = re.search(r"[{\[]", texto or "")
    if not m:
        return None
    try:
        return json.JSONDecoder().raw_decode(texto[m.start():])[0]
    except json.JSONDecodeError:
        return None


def montar(mensagem: str, sessao: str) -> Plano | None:
    """Pede o rascunho e confere; se algo do pedido ficou de fora, pede mais uma
    vez. None = nao deu um plano (o caminho normal responde)."""
    import extras
    ofertas = [fx.CATALOGO[s["function"]["name"]] for s in fx.schemas(mensagem)]
    sistema = (
        f"Você divide o pedido do Senhor em etapas que o computador executa. {_agora()}\n"
        'Responda só com JSON: {"etapas":[{"ferramenta":"nome","dados":{...},"usa":[]}]}\n'
        f"Regras: de 2 a {MAX_ETAPAS} etapas, na ordem de fazer, sem repetir e sem esquecer nenhuma parte. "
        "Vários lembretes: UMA etapa criar_lembretes com um item para cada. "
        "Copie nomes e horários como o Senhor disse; não invente. Sem horário no pedido: \"quando\" só com o dia, ou vazio. "
        '"usa": números das etapas cujo RESULTADO é preciso para preencher os dados (ler o arquivo que a etapa 1 achou); '
        "senão []. O que nenhuma ferramenta faz: nao_consigo.\n"
        "Ferramentas:\n" + "\n".join(assinatura(f) for f in ofertas))
    msgs = [{"role": "system", "content": sistema}, {"role": "user", "content": mensagem}]
    melhor: Plano | None = None
    for _ in range(2):
        try:
            resposta = extras.local(msgs, json_mode=True, num_predict=900, temperatura=0.0)
        except Exception as e:
            log.warning("[PLANO] modelo falhou: %s", e)
            break
        p = validar(ler_json(resposta), mensagem, sessao, {f.nome for f in ofertas})
        if melhor is None or (len(p.faltou), -len(p.etapas)) < (len(melhor.faltou), -len(melhor.etapas)):
            melhor = p
        if p.etapas and not p.faltou:
            break
        msgs += [{"role": "assistant", "content": resposta[:1500]},
                 {"role": "user", "content": "Faltou no plano: " + ("; ".join(p.faltou) or "etapas válidas") + ". Refaça o JSON inteiro."}]
    if not melhor or not melhor.etapas or (len(melhor.etapas) == 1 and quantas(melhor) < 3):
        return None
    return melhor
