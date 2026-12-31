"""Os números da Sexta-Feira por semana, cada um com o tamanho da amostra ao lado.

Só lê o que já é gravado (caderno, registro de ações, correções). Daqui não sai
nenhuma pergunta do Senhor, só contagens. Uma semana só é "melhor" que a outra
com casos suficientes nas duas: 2 aprovadas de 2 não é 100% de acerto.
"""
from __future__ import annotations

import logging
import math
import re
import time
from collections import Counter

import extras
from extras._duvida.fatos import norm

log = logging.getLogger("jarvis.extras.qualidade")

SEMANA_S = 7 * 86400
SEMANAS = 8
MIN_TAXA, MIN_TEMPO, MIN_P90 = 10, 20, 10
TIPOS = {"regra": "Regra, sem modelo", "ferramenta": "Ferramenta", "modelo": "Modelo", "internet": "Internet"}
FALHAS = {"errado": "marcadas como erradas", "repetida": "perguntas que o senhor teve de repetir", "nao_entendeu": "pedidos que não entendi",
          "recusa": "respostas em que disse que não consigo", "erro": "erros do sistema"}


# ── Caderno ──────────────────────────────────────────────────────────────────

def tipo(caminho: str, origem: str) -> str:
    if caminho in ("modelo", "web"):
        return {"modelo": "modelo", "web": "internet"}[caminho]
    if caminho == "erro":
        return ""                                # o tempo até o erro não é tempo de resposta
    return "regra" if origem in ("regra", "cache", "conhecimento") else "ferramenta"


# o contador do extra "duvida" é um total sem data e soma a prova da noite; o caderno tem a data e só conversa real
_PESQUISOU = "resposta LIKE '%não tinha certeza e pesquisei%'"
_SEM_CERTEZA = "resposta LIKE 'Não tenho certeza, senhor.%' OR resposta LIKE 'Não sei, senhor, e não consegui confirmar%'"


def linhas(ini: float, fim: float) -> list[tuple]:
    """(ts, caminho, origem, resultado, ms, pesquisou, sem certeza)"""
    from services import caderno
    if not caderno.ligado():
        return []
    c = caderno._conn()
    try:
        return c.execute(f"SELECT ts, caminho, origem, resultado, ms, {_PESQUISOU}, ({_SEM_CERTEZA}) FROM experiencias "
                         "WHERE ts >= ? AND ts < ?", (ini, fim)).fetchall()
    finally:
        c.close()


def _percentil(v: list[int], p: float) -> int:
    v = sorted(v)
    return v[max(0, math.ceil(p * len(v)) - 1)]


def _tempos(ls: list[tuple]) -> dict:
    por: dict[str, list[int]] = {t: [] for t in TIPOS}
    for _, caminho, origem, _, ms, *_ in ls:
        if (t := tipo(caminho, origem)):
            por[t].append(ms)
    # "pior 10%" de 4 respostas seria só a pior: abaixo de MIN_P90 fica vazio
    return {t: {"n": len(v), "mediana": _percentil(v, .5) if v else None, "p90": _percentil(v, .9) if len(v) >= MIN_P90 else None}
            for t, v in por.items()}


def _conversa(ls: list[tuple]) -> dict:
    res = Counter(x[3] for x in ls)
    certas, erradas = res["aprovado"], res["errado"]
    erros_por = Counter(tipo(x[1], x[2]) or "erro" for x in ls if x[3] in FALHAS)
    return {"conversas": len(ls), "certas": certas, "erradas": erradas, "avaliadas": certas + erradas,
            "falhas": {k: res[k] for k in FALHAS}, "falhas_por_tipo": dict(erros_por), "tempos": _tempos(ls),
            "duvidas": {"pesquisou": sum(bool(x[5]) for x in ls), "sem_certeza": sum(bool(x[6]) for x in ls),
                        "perguntou": res["duvida"] + res["nao_entendeu"]}}


# ── Ações ────────────────────────────────────────────────────────────────────

_MOTIVOS = (
    ("falta instalar ou configurar algo", r"instal\w+|configur\w+|\.env|nao (?:tenho|ha) (?:o )?(?:programa|comando|chave)"),
    ("sem internet ou site fora do ar", r"internet|conexao|\brede\b|fora do ar|\bsite nao"),
    ("demorou demais", r"demor\w+|tempo esgotado|timeout|nao respondeu"),
    ("sem permissão", r"permiss\w+|autoriza\w+|negad[oa]|bloquead[oa]"),
    ("não encontrei o que foi pedido", r"nao (?:encontrei|achei|existe|ha|tem)|nenhum[a]?\b"),
    ("o pedido veio incompleto", r"nao entendi|faltou|\bqual\b|que hora|\?$"),
)
_MOTIVOS = tuple((n, re.compile(p)) for n, p in _MOTIVOS)


def motivo(acao: str, detalhe: dict) -> str:
    """O porquê em categoria: o texto original pode ter coisa pessoal e a tela também abre no celular."""
    if acao == "nao_consigo":
        return "ainda não sei fazer"
    t = norm(str(detalhe.get("erro") or detalhe.get("resultado") or ""))
    return next((n for n, p in _MOTIVOS if p.search(t)), "outro motivo")


def _acoes(ini: float, fim: float) -> dict:
    from extras import historico_acoes as h
    from features import actionlog
    feitas = actionlog.entre(ini, fim, h.AREAS, actionlog.MAX_ROWS)
    ruins = [x for x in feitas if not x["ok"] or x["action"] == "nao_consigo"]
    return {"total": len(feitas), "falhas": len(ruins),
            "motivos": Counter(motivo(x["action"], x["detail"]) for x in ruins).most_common(4),
            "onde": Counter(h._titulo(x["action"]) for x in ruins).most_common(4)}


def _correcoes(ini: float, fim: float) -> int:
    from extras import correcoes
    return sum(x["origem"] in ("correcao", "usuario") and ini <= x["ts"] < fim for x in correcoes._itens())


# ── Microfone: a escuta só guarda as 50 últimas frases; aqui ficam os números das semanas ─

_MIC = "CREATE TABLE IF NOT EXISTS microfone (quando INTEGER PRIMARY KEY, conf REAL NOT NULL)"


def colher_microfone() -> None:
    from extras import escuta_melhor as em
    with em._trava:
        ms = [(int(m["quando"]), float(m["conf"])) for m in em._lidas() if m.get("quando")]
    with extras.banco("qualidade", _MIC) as c:
        c.executemany("INSERT OR IGNORE INTO microfone VALUES (?, ?)", ms)
        c.execute("DELETE FROM microfone WHERE quando < ?", (time.time() - (SEMANAS + 1) * SEMANA_S,))


def _microfone(ini: float, fim: float) -> dict:
    with extras.banco("qualidade", _MIC) as c:
        n, media = c.execute("SELECT COUNT(*), AVG(conf) FROM microfone WHERE quando >= ? AND quando < ?", (ini, fim)).fetchone()
    return {"n": n, "confianca": round(100 * media) if n else None}


# ── Uma semana, e uma contra a outra ─────────────────────────────────────────

def _ou(f, padrao, *args):
    """Uma fonte fora do ar não apaga as outras medidas."""
    try:
        return f(*args)
    except Exception as e:
        log.warning("[QUALIDADE] %s: %s", f.__name__, e)
        return padrao


def medir(ini: float, fim: float) -> dict:
    return {**_conversa(linhas(ini, fim)), "acoes": _ou(_acoes, {"total": 0, "falhas": 0, "motivos": [], "onde": []}, ini, fim),
            "correcoes": _ou(_correcoes, 0, ini, fim), "microfone": _ou(_microfone, {"n": 0, "confianca": None}, ini, fim)}


def duas_semanas(agora: float | None = None) -> tuple[dict, dict]:
    agora = agora or time.time() + 1
    _ou(colher_microfone, None)
    return medir(agora - SEMANA_S, agora), medir(agora - 2 * SEMANA_S, agora - SEMANA_S)


def serie(agora: float | None = None) -> list[dict]:
    """As últimas 8 semanas (de 7 dias, até agora), da mais antiga para a atual."""
    agora = agora or time.time() + 1
    baldes: list[list[tuple]] = [[] for _ in range(SEMANAS)]
    for x in linhas(agora - SEMANAS * SEMANA_S, agora):
        baldes[SEMANAS - 1 - min(SEMANAS - 1, int((agora - x[0]) // SEMANA_S))].append(x)
    saida = []
    for i, ls in enumerate(baldes):
        r = _conversa(ls)
        saida.append({"fim": agora - (SEMANAS - 1 - i) * SEMANA_S, "conversas": r["conversas"], "certas": r["certas"],
                      "avaliadas": r["avaliadas"], "modelo": r["tempos"]["modelo"]})
    return saida


def sinal_taxa(a: int, na: int, b: int, nb: int, minimo: int = MIN_TAXA) -> int | None:
    """1 subiu, -1 caiu, 0 sem diferença que se possa afirmar, None = poucos casos."""
    if min(na, nb) < minimo:
        return None
    p = (a + b) / (na + nb)
    folga = max(.05, 1.64 * math.sqrt(p * (1 - p) * (1 / na + 1 / nb)))
    d = a / na - b / nb
    return 0 if abs(d) < folga else 1 if d > 0 else -1


def comparar(atual: dict, antes: dict) -> list[dict]:
    """[{sinal, nome, texto}]: sinal 1 = melhorou, -1 = piorou, 0 = igual, None = poucos casos."""
    saida = []

    def por(sinal, nome, texto):
        saida.append({"sinal": sinal, "nome": nome, "texto": texto})
    por(sinal_taxa(atual["certas"], atual["avaliadas"], antes["certas"], antes["avaliadas"]), "respostas certas",
        f"{atual['certas']} certas de {atual['avaliadas']} avaliadas; antes, {antes['certas']} de {antes['avaliadas']}")
    for t, nome in (("modelo", "tempo do modelo"), ("internet", "tempo com internet")):
        a, b = atual["tempos"][t], antes["tempos"][t]
        if not a["n"] or not b["n"]:
            continue
        razao = a["mediana"] / max(1, b["mediana"])
        s = None if min(a["n"], b["n"]) < MIN_TEMPO else 1 if razao <= .8 else -1 if razao >= 1.25 else 0
        por(s, nome, f"{segundos(a['mediana'])} em {a['n']} respostas; antes, {segundos(b['mediana'])} em {b['n']}")
    a, b = atual["acoes"], antes["acoes"]
    if a["total"] and b["total"]:
        s = sinal_taxa(a["total"] - a["falhas"], a["total"], b["total"] - b["falhas"], b["total"])
        por(s, "ações que deram certo", f"{a['falhas']} {'falha' if a['falhas'] == 1 else 'falhas'} em {a['total']}; antes, {b['falhas']} em {b['total']}")
    a, b = atual["microfone"], antes["microfone"]
    if a["n"] and b["n"]:
        d = a["confianca"] - b["confianca"]
        s = None if min(a["n"], b["n"]) < MIN_TEMPO else 1 if d >= 5 else -1 if d <= -5 else 0
        por(s, "confiança do microfone", f"{a['confianca']}% em {a['n']} frases; antes, {b['confianca']}% em {b['n']}")
    return saida


def segundos(ms: int | None) -> str:
    if ms is None:
        return "sem dados"
    return f"{ms} ms" if ms < 1000 else f"{ms / 1000:.1f} s".replace(".", ",")


def fazer(atual: dict, prova: dict) -> list[str]:
    """O que o Senhor pode fazer, do mais útil para o menos. No máximo três."""
    saida = []
    if atual["erradas"] >= 2 and atual["correcoes"] < atual["erradas"]:
        saida.append("Quando eu errar, diga “o certo é” e a resposta: assim não erro a mesma pergunta de novo.")
    m = atual["tempos"]["modelo"]
    if m["n"] >= MIN_P90 and m["mediana"] > 8000:
        saida.append("O modelo está lento: feche jogos e programas pesados que usam a placa de vídeo.")
    if atual["acoes"]["falhas"] >= 2:
        porque, n = atual["acoes"]["motivos"][0]
        dica = {"falta instalar ou configurar algo": "Abra o histórico de ações para ver o que falta instalar.",
                "sem internet ou site fora do ar": "Confira a internet deste PC.",
                "sem permissão": "Abra o histórico de ações para ver qual permissão faltou.",
                "o pedido veio incompleto": "Nos pedidos, diga o nome e o horário na mesma frase."}.get(porque)
        saida.append(dica or "Abra o histórico de ações para ver o que não deu certo.")
    if atual["microfone"]["n"] >= 5 and atual["microfone"]["confianca"] < 65:
        saida.append("Estou ouvindo mal: pergunte “como está meu microfone?”.")
    if not prova["valendo"] and not prova["revisar"]:
        saida.append("Diga “monta minha prova” para eu me medir toda semana com perguntas suas.")
    elif prova["revisar"]:
        saida.append(f"Faltam {prova['revisar']} respostas da prova para o senhor conferir. Diga “abre minha prova”.")
    elif prova["atrasada"]:
        saida.append("A prova não roda há mais de uma semana, porque só roda de madrugada com o PC parado. Diga “roda minha prova”.")
    if atual["conversas"] and atual["avaliadas"] < MIN_TAXA:
        saida.append("Avalie mais respostas: diga “boa resposta” ou “isso está errado”.")
    return saida[:3]
