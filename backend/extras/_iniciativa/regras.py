"""O que vale a pena avisar: cada regra le uma fonte que ja existe e devolve Sugestao.

So regra, sem modelo. A oferta e preparada (Sugestao.preparar) apenas na hora de
falar: procurar nas notas a cada minuto, por um aviso ja dado, seria desperdicio.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, Iterator

from services import base_pessoal as bp, lembretes as lb
from services.ferramentas import _norm

log = logging.getLogger("jarvis.iniciativa")

DIA_S = 86400
TIPOS = {"compromisso": "compromissos", "prazo": "prazos", "bateria": "bateria",
         "estudo": "estudo", "projeto": "projetos parados", "disco": "disco"}


@dataclass
class Oferta:
    pergunta: str                                # "Quer revisar JWT?"
    pedido: str = ""                             # o "sim" vira esta frase, pelo caminho normal
    ferramenta: tuple[str, dict] | None = None   # ou esta ferramenta, com os dados ja certos


@dataclass
class Sugestao:
    tipo: str
    chave: str                                   # a mesma chave nao se repete antes de `espera`
    texto: str
    preparar: Callable[[], Oferta | None] = lambda: None
    espera: float = DIA_S


# ── Compromisso chegando ─────────────────────────────────────────────────────

ANTES_S = 3600
MINIMO_S = 600                                   # a menos de 10 min, o proprio lembrete ja vai tocar
_IMPORTANTE = re.compile(r"\b(entrevista|prova|exame|reuniao|consulta|audiencia)\b")
# "estudar para a prova" e "marcar consulta" sao tarefas, nao o compromisso
_TAREFA = re.compile(r"^(?!(?:ir|ter|fazer|participar)\b)\w+(?:ar|er|ir)\b")
_TEMA = re.compile(r"\b(jwt|sql|joins?|banco de dados|apis?|docker|kubernetes|k8s|containers?|mensageria|redis|kafka|"
                   r"rabbitmq|testes automatizados|ci/cd|git)\b")
_SIGLAS = {"jwt", "sql", "api", "apis", "ci/cd"}


def _falta(seg: float) -> str:
    n = max(1, round(seg / 60))
    return "1 hora" if 55 <= n <= 65 else f"{n} minuto{'s' if n > 1 else ''}"


def compromissos(agora: float, horizonte: float) -> Iterator[Sugestao]:
    with lb._conn() as c:
        linhas = c.execute("SELECT texto, quando, dias FROM lembretes WHERE feito=0 AND quando BETWEEN ? AND ? ORDER BY quando",
                           (agora + MINIMO_S, agora + horizonte)).fetchall()
    for texto, quando, dias in linhas:
        t = _norm(texto)
        m = _IMPORTANTE.search(t)
        if not m or _TAREFA.match(t) or (dias != lb.MENSAL and len(dias) > 2):     # reuniao de todo dia e rotina
            continue
        falta = quando - agora
        em = f"em {_falta(falta)}" if falta <= 3900 else lb._falar_quando(quando, agora)
        yield Sugestao("compromisso", f"compromisso:{t}:{date.fromtimestamp(quando)}", f"{texto} {em}.",
                       lambda a=(m.group(1), texto, quando, falta): _oferta_compromisso(*a, agora))


def _notas_sobre(que: str, texto: str) -> tuple[str, str]:
    """(assunto, trechos das notas que falam dele). So conta trecho com o nome do
    compromisso ("Acme"); "entrevista" sozinha acharia qualquer uma."""
    if not bp.ligado():
        return "", ""
    nomes = [w for w in bp.palavras(texto) if w != que and not w.isdigit()]
    alvo = nomes or [que]
    trechos = [a["texto"] for a in bp.buscar(" ".join(alvo), limite=4)
               if all(re.search(rf"\b{re.escape(w)}\b", _norm(f"{a['texto']} {a['arquivo']} {a['projeto']}")) for w in alvo)]
    return " ".join(alvo), "\n".join(trechos)


def _tem_curriculo() -> bool:
    if not bp.ligado():
        return False
    with bp._conn() as c:
        return any("curriculo" in _norm(n) for (n,) in c.execute("SELECT nome FROM arquivos"))


def _oferta_compromisso(que: str, texto: str, quando: float, falta: float, agora: float) -> Oferta | None:
    assunto, notas = _notas_sobre(que, texto)
    if que in ("entrevista", "prova", "exame"):
        m = _TEMA.search(_norm(texto)) or _TEMA.search(_norm(notas))
        if m:
            nome = m.group(1).upper() if m.group(1) in _SIGLAS else m.group(1)
            return Oferta(f"Quer revisar {nome}?", f"começar a revisão de {nome}")
    if que == "entrevista" and _tem_curriculo():
        return Oferta("Quer que eu localize seu currículo?", ferramenta=("buscar_arquivos", {"nome": "curriculo"}))
    if notas:
        return Oferta(f"Quer ver o que o senhor anotou sobre {assunto}?", f"o que eu anotei sobre {assunto}?")
    if falta >= 1500:
        hora = lb._hora(quando - 900)
        return Oferta(f"Quer que eu lembre de novo às {hora}?",
                      ferramenta=("criar_lembretes", {"itens": [{"texto": texto, "quando": f"às {hora}"}]}))
    return None


# ── Prazo escrito em nota de projeto ─────────────────────────────────────────

_MESES = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
_PRAZO = re.compile(r"\b(?:ate|prazo|deadline|entregar?|vence|vencimento)\b[^\d\n]{0,25}\b(\d{1,2})"
                    rf"(?:/(\d{{1,2}})(?:/(\d{{4}}|\d{{2}}))?|(?:o)? de ({'|'.join(_MESES)})(?: de (\d{{4}}))?)(?![\d/])")
_ESCRITA = re.compile(r"^\s*(?:[-*+]\s*)?(\d{2})/(\d{2})/(\d{4}):\s*")   # base_pessoal.anotar poe a data na frente


def prazo_de(linha: str, hoje: date) -> date | None:
    """'entregar até 15/01' -> a data. Sem ano: a proxima a partir de quando foi escrito."""
    ref = hoje
    if (e := _ESCRITA.match(linha)):
        try:
            ref = date(int(e[3]), int(e[2]), int(e[1]))
        except ValueError:
            pass
        linha = linha[e.end():]
    m = _PRAZO.search(_norm(linha))
    if not m:
        return None
    mes = int(m[2]) if m[2] else _MESES.index(m[4]) + 1
    ano = m[3] or m[5]
    try:
        if ano:
            return date(int(ano) + (2000 if len(ano) == 2 else 0), mes, int(m[1]))
        d = date(ref.year, mes, int(m[1]))
        return d if d >= ref - timedelta(days=30) else d.replace(year=ref.year + 1)
    except ValueError:                           # 31/02, 45/13
        return None


def _linhas(p: dict) -> Iterator[str]:
    nota = bp._nota_de(p["nome"])
    if nota.is_file():
        yield from (li for li in bp._limpo(bp.texto_de(nota)).splitlines() if li.strip() and not bp._FEITO.match(li))
    if p.get("pasta"):
        yield from (x for x, arq in bp.pendencias(p) if arq != nota.name)


def _oferta_projeto(p: dict) -> Oferta | None:
    return Oferta("Quer ver o que falta?", f"o que falta no projeto {p['nome']}?") if bp.pendencias(p) else None


def prazos(agora: float, dias: int = 3) -> Iterator[Sugestao]:
    if not bp.ligado():
        return
    hoje = date.fromtimestamp(agora)
    achados = []
    for p in bp.projetos():
        for li in _linhas(p):
            d = prazo_de(li, hoje)
            if d and 0 <= (d - hoje).days <= dias:
                achados.append((d, p["nome"], p, li))
    for d, nome, p, li in sorted(achados, key=lambda x: x[:2]):
        n = (d - hoje).days
        texto = re.sub(r"^\s*[-*+]\s*(?:\[ \]\s*)?", "", _ESCRITA.sub("", li)).strip(" .")[:120]
        quando = "hoje" if n == 0 else "amanhã" if n == 1 else f"em {n} dias"
        # duas faixas (3 dias e 1 dia): cada prazo avisa no maximo duas vezes
        yield Sugestao("prazo", f"prazo:{_norm(nome)}:{d}:{_norm(texto)[:60]}:{1 if n <= 1 else 3 if n <= 3 else 7}",
                       f"o prazo do projeto {nome} é {quando}: {texto}.", lambda p=p: _oferta_projeto(p), 30 * DIA_S)


# ── Projeto parado, estudo atrasado, este PC ─────────────────────────────────

PARADO_DIAS = 7


def projeto_parado(agora: float) -> Iterator[Sugestao]:
    if not bp.ligado():
        return
    for p in bp.projetos():                      # do mais recente para o mais antigo
        dias = int((agora - p["mexido"]) // DIA_S)
        if dias < PARADO_DIAS:
            continue
        n = len(bp.pendencias(p))
        if n:
            # chave do tipo, nao do projeto: um por semana, nao uma cobranca por dia
            yield Sugestao("projeto", "projeto", f"o projeto {p['nome']} está parado há {dias} dias, com {n} "
                           f"pendência{'s' if n > 1 else ''}.", lambda p=p: _oferta_projeto(p), 7 * DIA_S)
            return


def estudo_atrasado(agora: float) -> Iterator[Sugestao]:
    from services import revisao
    with revisao._conn() as c:
        vencidas = c.execute("SELECT count(*) FROM revisao WHERE proxima <= ?", (agora - DIA_S,)).fetchone()[0]
        feitos = [ts for ts, t in c.execute("SELECT ts, texto FROM historico WHERE estado='feito' AND ts <= ?", (agora,))
                  if "estud" in _norm(t)]
    oferta = Oferta("Quer fazer algumas perguntas agora?", "começar a revisão")
    if vencidas >= 3:
        yield Sugestao("estudo", "estudo", f"há {vencidas} perguntas de revisão atrasadas.", lambda: oferta)
        return
    if not feitos:                               # nunca disse "feito": nao da para saber se estudou
        return
    marcados = "".join(d for t, _, d in lb._ativos() if d and "estud" in _norm(t))
    ultimo, hoje = date.fromtimestamp(max(feitos)), date.fromtimestamp(agora)
    n = (hoje - ultimo).days
    perdidos = sum(str((ultimo + timedelta(days=i)).weekday()) in marcados for i in range(1, min(n, 60)))
    if perdidos >= 2:
        yield Sugestao("estudo", "estudo", f"o último estudo registrado foi há {n} dias.", lambda: oferta)


def bateria(agora: float) -> Iterator[Sugestao]:
    from pc_health import metrics
    b = metrics._battery()
    if b and not b["plugged"] and b["percent"] <= 20:
        yield Sugestao("bateria", "bateria", f"a bateria está em {b['percent']:.0f}%. Convém ligar o carregador.")


def disco(agora: float) -> Iterator[Sugestao]:
    from pc_health import metrics
    d = next((x for x in metrics.disks() if x["system"]), None)
    if d and d["percent"] >= 90:
        livre = f"{d['free'] / 1024 ** 3:.1f}".replace(".", ",")
        yield Sugestao("disco", "disco", f"o disco está {d['percent']:.0f}% cheio, com {livre} GB livres.",
                       lambda: Oferta("Quer ver o que dá para limpar?", "limpar arquivos temporários"), 3 * DIA_S)


# ── Juntar, por importancia ──────────────────────────────────────────────────

def coletar(agora: float, lentas: bool = True, pedida: bool = False) -> list[Sugestao]:
    """`pedida`: o Senhor perguntou, entao o alcance e maior (24 h e 7 dias)."""
    regras = [lambda: compromissos(agora, DIA_S if pedida else ANTES_S), lambda: bateria(agora)]
    if lentas:
        regras[1:1] = [lambda: prazos(agora, 7 if pedida else 3)]
        regras += [lambda: estudo_atrasado(agora), lambda: projeto_parado(agora), lambda: disco(agora)]
    saida: list[Sugestao] = []
    for r in regras:
        try:
            saida += r()
        except Exception as e:                   # uma fonte com defeito nao cala as outras
            log.warning("[INICIATIVA] fonte falhou: %s: %s", type(e).__name__, e)
    return saida


def hora_do_dia(agora: float) -> int:
    return datetime.fromtimestamp(agora).hour
