"""Memoria curta da conversa: o que "esse", "o segundo" e "de novo" querem dizer.

So em RAM, por sessao, com validade e limite: nada daqui vai para o disco."""
from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from services.ferramentas import _norm

VALIDADE_S = 600
MAX_SESSOES = 40
MAX_ITENS = 20
MAX_RESPOSTA = 4000

trava = threading.RLock()
_sessoes: OrderedDict[str, "Memoria"] = OrderedDict()


@dataclass(frozen=True)
class Item:
    tipo: str                # arquivo | lembrete | tarefa | projeto | noticia | item
    rotulo: str              # como aparece para o Senhor
    valor: Any               # caminho, id ou o proprio texto


@dataclass
class Memoria:
    pedido: Any = None                                       # ultimo pedido que da para repetir
    pedido_ts: float = 0
    n: int = 0                                               # quantos pedidos ja houve: diz se algo e da ULTIMA resposta
    resposta: str = ""
    resposta_ts: float = 0
    resposta_n: int = -1
    lista: list[Item] = field(default_factory=list)
    lista_ts: float = 0
    vistos: dict[str, tuple[float, int, list[Item]]] = field(default_factory=dict)
    pessoas: dict[str, float] = field(default_factory=dict)
    verbo: str = ""                                          # "abre o primeiro" ... "e o segundo?"
    espera: tuple[float, list] | None = None                 # "Qual deles, senhor?"
    pronto: Any = None                                       # o que `direto` vai fazer nesta mensagem
    ultima: tuple[str, str | None, float] = ("", None, 0)

    def ver(self, tipo: str, itens: list[Item]) -> None:
        if itens:
            self.vistos[tipo] = (time.time(), self.n, itens[:MAX_ITENS])

    def candidatos(self, tipo: str, so_da_ultima: bool = False) -> list[Item]:
        ts, n, itens = self.vistos.get(tipo, (0, -1, []))
        return itens if vale(ts) and (n == self.n or not so_da_ultima) else []

    def lista_atual(self) -> list[Item]:
        return self.lista if vale(self.lista_ts) else []

    def pedido_atual(self) -> Any:
        return self.pedido if vale(self.pedido_ts) else None

    def pessoas_atuais(self) -> list[str]:
        return [p for p, ts in sorted(self.pessoas.items(), key=lambda x: -x[1]) if vale(ts)]


def vale(ts: float) -> bool:
    return time.time() - ts <= VALIDADE_S


def da(sessao: str) -> Memoria:
    with trava:
        m = _sessoes.setdefault(sessao or "default", Memoria())
        _sessoes.move_to_end(sessao or "default")
        while len(_sessoes) > MAX_SESSOES:
            _sessoes.popitem(last=False)
        return m


# ── O que apareceu na resposta ───────────────────────────────────────────────

_LINHA_ARQUIVO = re.compile(r"^\s*[-*•]\s+((?:/|~|(?<![A-Za-z])[A-Za-z]:[/\\]).+?)(?: \(\d{2}/\d{2}/\d{4}\))?\s*$", re.M)
_NOME_ARQUIVO = re.compile(r"[^\s/\\:*?\"“”'`<>|(),;]+\.(?:pdf|docx?|odt|txt|md|csv|xlsx?|ods|pptx?|odp|png|jpe?g|webp|gif|mp[34]|wav|"
                           r"mkv|zip|json|py|js|ts|html|css|sql|log|ya?ml)\b", re.I)
_CAMINHO = re.compile(r"(?:~|/(?:home|media|mnt|tmp|Users)|(?<![A-Za-z])[A-Za-z]:[/\\])[^\n\"“”<>|*?]*?\.\w{1,5}\b")
_NUMERADA = re.compile(r"^\s*(?:\*\*)?\d{1,2}[.)](?:\*\*)?\s+(.+)$", re.M)
_MARCADA = re.compile(r"^[-*•]\s+(.+)$", re.M)
_NOTICIA = re.compile(r"\b(?:Primeira|Segunda|Terceira|Quarta|Quinta): (.+?)\.(?= (?:Segunda|Terceira|Quarta|Quinta): |\s*$)")
_PROJETO = re.compile(r"^- (.+?) \(mexido em \d", re.M)


def _arquivos(texto: str) -> list[Item]:
    from services import ferramentas as fx
    caminhos = [m.strip() for m in _LINHA_ARQUIVO.findall(texto)] or [m.strip() for m in _CAMINHO.findall(texto)]
    if not caminhos:                             # o modelo resumiu a busca e so sobrou o nome: acha o caminho de novo
        for nome in list(dict.fromkeys(_NOME_ARQUIVO.findall(texto)))[:4]:
            r = fx.buscar_arquivos(nome)
            achou = [c for c in _LINHA_ARQUIVO.findall(r.texto) if _norm(Path(c).name) == _norm(nome)]
            caminhos += achou[:1]
    nomes = [Path(c).name for c in caminhos]
    return [Item("arquivo", n if nomes.count(n) == 1 else f"{n} (em {Path(c).parent.name})", c)
            for c, n in dict(zip(caminhos, nomes)).items()]


def _na_ordem(texto: str, tipo: str, registros: list[tuple[Any, str, str]]) -> list[Item]:
    """Registros (valor, texto, detalhe) que aparecem na resposta, na ordem em que aparecem."""
    alvo, achados, usados = _norm(texto), [], []
    # o nome mais longo primeiro: "luz" nao pode casar dentro de "conta de luz"
    for valor, nome, detalhe in sorted(registros, key=lambda r: -len(r[1])):
        if len(nome) < 2:
            continue
        for m in re.finditer(rf"(?<!\w){re.escape(_norm(nome))}(?!\w)", alvo):
            if all(m.end() <= i or m.start() >= f for i, f in usados):
                usados.append(m.span())
                achados.append((m.start(), Item(tipo, f"{nome} {detalhe}".strip(), valor)))
                break
    return [i for _, i in sorted(achados, key=lambda x: x[0])]


def _lembretes(texto: str) -> list[Item]:
    from services import lembretes as lb
    if not re.search(r"\b(?:lembr\w+|o senhor tem|compromissos?|rotina|marcad[oa]s?|marquei|agenda|timer)\b", _norm(texto)):
        return []
    with lb._conn() as c:
        rows = c.execute("SELECT id, texto, quando, dias FROM lembretes WHERE feito=0 ORDER BY quando LIMIT 200").fetchall()
    return _na_ordem(texto, "lembrete", [(i, t, lb._falar_quando(q, dias=d)) for i, t, q, d in rows])


def _tarefas(texto: str) -> list[Item]:
    if "tarefa" not in _norm(texto):
        return []
    from productivity import store
    return _na_ordem(texto, "tarefa", [(t["id"], t["title"], "") for t in store.todo_list(include_done=False)[:200]])


def _soltos(texto: str) -> list[Item]:
    if "```" in texto:
        return []
    for rx, tipo in ((_NOTICIA, "noticia"), (_NUMERADA, "item"), (_MARCADA, "item")):
        achados = [re.sub(r"[*_`]{1,3}", "", x).strip(" .;")[:200] for x in rx.findall(texto)]
        if len(achados) > 1:
            return [Item(tipo, x, x) for x in achados]
    return []


def _projetos(pedido: str, resposta: str) -> list[Item]:
    from services import base_pessoal as bp
    nomes = _PROJETO.findall(resposta)
    if not nomes and bp.ligado() and (nome := bp.nome_do_projeto(pedido)):
        p = bp.achar_projeto(nome)
        nomes = [p["nome"] if p else nome]
    return [Item("projeto", n, n) for n in nomes]


def guardar_resposta(mem: Memoria, pedido: str, resposta: str) -> None:
    """Le a resposta (em segundo plano) e guarda o que pode virar "esse" ou "o segundo"."""
    achados: dict[str, list[Item]] = {}
    for tipo, f in (("arquivo", lambda: _arquivos(resposta) or _arquivos(pedido)), ("lembrete", lambda: _lembretes(resposta)),
                    ("tarefa", lambda: _tarefas(resposta)), ("projeto", lambda: _projetos(pedido, resposta))):
        try:
            achados[tipo] = f()
        except Exception:                        # base desligada ou banco ocupado: segue sem esse tipo
            achados[tipo] = []
    lista = next((x for x in achados.values() if len(x) > 1), []) or _soltos(resposta)
    with trava:
        mem.resposta, mem.resposta_ts, mem.resposta_n = resposta[:MAX_RESPOSTA], time.time(), mem.n
        for tipo, itens in achados.items():
            mem.ver(tipo, itens)
        if lista:
            mem.lista, mem.lista_ts = lista[:MAX_ITENS], time.time()


# ── Pessoas ──────────────────────────────────────────────────────────────────

_FALA_COM = re.compile(r"\b(?:mand[ae]|envi[ae]|encaminh[ae]|repass[ae]|lig[au]e?|fal[ae]|escrev[ae]|respond[ae]|avis[ae]|cham[ae]|mensagem|"
                       r"e-?mail|whats(?:app)?|zap|reuniao|encontro|contato|telefone|numero)\b")
_PARENTE = r"(?:minha|meu|a minha|o meu) (?:mãe|mae|pai|irmão|irmao|irmã|irma|namorada|namorado|esposa|marido|chefe|professor|professora|prima|primo|tia|tio|avó|avô)"
_PREP = r"\b(?:[Pp]r[oa]|[Pp]ara(?: [oa])?|[Aa]o|[Cc]om(?: [oa])?|d[oae]|[Aa]visa(?: [oa])?|[Cc]hama(?: [oa])?)"
_NOME = re.compile(rf"{_PREP} ({_PARENTE}|[A-ZÀ-Ý][a-zà-ÿ]+(?: [A-ZÀ-Ý][a-zà-ÿ]+)?)")
_NOME_MINUSCULO = re.compile(r"\b(?:mensagem|e-?mail|zap|whatsapp|liga|ligar|manda isso|manda) (?:pro|pra|para [oa]|para) ([a-zà-ÿ]{3,})\b")
_NAO_E_PESSOA = set("""spotify youtube gmail whatsapp telegram google friday jarvis instagram linkedin github senhor senhora
    segunda terca quarta quinta sexta sabado domingo janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro
    mim ele ela eles elas todos todas casa amanha hoje depois minha meu meus esse essa isso cada gente mesma mesmo lista grupo fim
    lixeira pasta tela impressora celular nuvem drive downloads documentos""".split())


def pessoas_em(texto: str) -> list[str]:
    texto = re.sub(r"“.*?”|\".*?\"", " ", texto, flags=re.S)
    if not _FALA_COM.search(_norm(texto)):
        return []
    nomes = _NOME.findall(texto) or _NOME_MINUSCULO.findall(texto)
    return list(dict.fromkeys(n for n in nomes if _norm(n.split()[0]) not in _NAO_E_PESSOA or re.fullmatch(_PARENTE, n)))


def combina(nome: str, pronome: str) -> bool:
    """"ela" nao e o Pedro, "ele" nao e a Maria; na duvida, serve."""
    p = _norm(nome).split()
    ultimo = p[0] if p[0] not in ("minha", "meu", "a", "o") else p[-1]
    if p[0] in ("minha", "meu") or ultimo in ("mae", "pai"):
        return (p[0] == "minha") == (pronome == "ela")
    return not ultimo.endswith(("o", "os") if pronome == "ela" else ("a",))
