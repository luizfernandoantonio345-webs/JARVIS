"""Politica do cerebro hibrido: quando pode sair do PC, o que sai e quanto ja saiu.

O modelo grande (Claude/OpenAI) custa e recebe a pergunta fora deste PC. Tudo que
vai para ele passa por `Envio`: so a pergunta, sem historico, memoria, arquivos ou
prompts daqui, e sem dados que identificam alguem. services/llm_service recusa
mandar qualquer outra coisa.
"""
from __future__ import annotations

import logging
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date

from extras import banco

log = logging.getLogger("jarvis.cerebro")

LIMITE_PADRAO = 20
INSTRUCAO = ("Responda em português do Brasil, com precisão, tratando a pessoa por senhor. Vá direto à resposta e seja "
             "conciso. Você não tem acesso ao computador nem à conversa anterior: se faltar informação, diga qual.")


class SemGrande(RuntimeError):
    """O modelo grande nao pode ser usado; o texto e a frase para o Senhor."""


def modo() -> str:
    """perguntar (padrao) | local | auto. Valor errado vira o mais cauteloso que ainda funciona."""
    m = os.getenv("JARVIS_CEREBRO", "").strip().lower()
    return m if m in ("local", "auto") else "perguntar"


def limite() -> int:
    try:
        return max(0, int(os.getenv("JARVIS_CEREBRO_LIMITE", "").strip() or LIMITE_PADRAO))
    except ValueError:
        return LIMITE_PADRAO


# ── O que sai ────────────────────────────────────────────────────────────────

_TROCAS = [(re.compile(p, re.I), r) for p, r in (
    (r"-----BEGIN [^-]+-----[\s\S]*?(?:-----END [^-]+-----|$)", "[chave removida]"),
    (r"\b(?:sk|pk|rk)[-_][\w-]{12,}|\bgh[pousr]_\w{20,}|\bgithub_pat_\w{20,}|\bAKIA[0-9A-Z]{12,}|\bAIza[\w-]{20,}|"
     r"\beyJ[\w-]{8,}\.[\w-]+(?:\.[\w-]+)?", "[chave removida]"),
    (r"(\b(?:senha|password|passwd|pwd)\s*[:=]\s*)\S+", r"\1[removido]"),
    (r"(\bminha senha(?: d\w+ [\w-]+)? (?:é|eh)\s+)\S+", r"\1[removido]"),
    (r"(\b(?:senha|token|pin|cvv|api[ _-]?key|chave d[ae] api|chave pix|secret)\b[^\n\w]{0,3}(?:é|eh|=|:)?\s*)(?=[^\s]*\d)[^\s]{3,}",
     r"\1[removido]"),
    (r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+", "[e-mail removido]"),
    (r"\b\d{2}\.?\d{3}\.?\d{3}/\d{4}-?\d{2}\b|\b\d{3}\.\d{3}\.\d{3}-\d{2}\b|\b(?<=cpf )\d{11}\b", "[documento removido]"),
    (r"\b(?:\d{4}[ -]?){3}\d{4}\b", "[cartão removido]"),
    (r"(?:\+?55[ -]?)?\(?\b\d{2}\)?[ -]?9\d{4}[ -]?\d{4}\b", "[telefone removido]"),
    (r"(/home/|/Users/|[A-Z]:\\Users\\)[^/\\\s]+", r"\1usuario"),
)]


def sem_dados(texto: str) -> str:
    for padrao, troca in _TROCAS:
        texto = padrao.sub(troca, texto)
    return texto


@dataclass(frozen=True)
class Envio:
    """O unico objeto que sai deste PC para um modelo grande."""
    pergunta: str
    mensagens: list[dict] = field(init=False)

    def __post_init__(self):
        from services.chat_service import _raw_query            # tira memoria/arquivo prefixados ao pedido
        limpa = sem_dados(_raw_query(self.pergunta).strip())
        if not limpa:
            raise SemGrande("Qual é a pergunta, senhor?")
        object.__setattr__(self, "pergunta", limpa)
        object.__setattr__(self, "mensagens", [{"role": "system", "content": INSTRUCAO},
                                               {"role": "user", "content": limpa}])


_PEDE_CONTEXTO = re.compile(r"\b(?:n?iss[oa]|n?ist[oa]|n?ess[ea]s?|aquil[oa]|del[ea]s?|anterior|acima|meus?|minhas?|noss[oa]s?)\b", re.I)


def vai_sozinha(pergunta: str) -> bool:
    """Da para mandar sem ninguem pedir com todas as letras? So pergunta geral, que se
    entende sozinha, sem codigo colado nem nada do Senhor."""
    return (12 <= len(pergunta) <= 2000 and "```" not in pergunta and "~~~" not in pergunta
            and not _PEDE_CONTEXTO.search(pergunta) and sem_dados(pergunta) == pergunta)


# ── Quanto ja saiu ───────────────────────────────────────────────────────────

_TABELA = ("CREATE TABLE IF NOT EXISTS chamadas (id INTEGER PRIMARY KEY, dia TEXT, ts REAL, modelo TEXT, "
           "entrada INTEGER DEFAULT 0, saida INTEGER DEFAULT 0, ok INTEGER DEFAULT 0)")


def usadas_hoje() -> int:
    with banco("cerebro", _TABELA) as c:
        return c.execute("SELECT count(*) FROM chamadas WHERE dia=?", (date.today().isoformat(),)).fetchone()[0]


def frase_limite() -> str:
    n = limite()
    if not n:
        return "O limite de chamadas ao modelo grande está em zero no .env (JARVIS_CEREBRO_LIMITE), senhor."
    return f"Já chegamos ao limite de {n} chamada{'s' if n > 1 else ''} ao modelo grande hoje, senhor."


def _reservar(modelo: str) -> int:
    """Conta ANTES de mandar, num INSERT so: duas perguntas juntas nao furam o teto."""
    hoje = date.today().isoformat()
    with banco("cerebro", _TABELA) as c:
        cur = c.execute("INSERT INTO chamadas (dia, ts, modelo) SELECT ?, ?, ? WHERE "
                        "(SELECT count(*) FROM chamadas WHERE dia=?) < ?", (hoje, time.time(), modelo, hoje, limite()))
        if not cur.rowcount:
            raise SemGrande(frase_limite())
        return cur.lastrowid


@contextmanager
def chamada(modelo: str):
    """`with chamada("claude:x") as uso:` conta a chamada e guarda os tokens postos em `uso`.
    Sem conseguir contar, nao manda. O texto da pergunta nunca e gravado."""
    n = _reservar(modelo)
    uso = {"entrada": 0, "saida": 0}
    ok = 0
    try:
        yield uso
        ok = 1
    finally:
        try:
            with banco("cerebro", _TABELA) as c:
                c.execute("UPDATE chamadas SET entrada=?, saida=?, ok=? WHERE id=?",
                          (int(uso["entrada"] or 0), int(uso["saida"] or 0), ok, n))
        except Exception as e:
            log.warning("[CEREBRO] tokens nao anotados: %s", e)


def _num(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _em_dolar(entrada: int, saida: int) -> str:
    try:
        pe, ps = (float(x) for x in os.environ["JARVIS_CEREBRO_PRECO"].split(","))
    except (KeyError, ValueError):
        return ""
    return f", cerca de US$ {(entrada * pe + saida * ps) / 1e6:.2f}".replace(".", ",")


def resumo() -> tuple[str, str]:
    hoje = date.today().isoformat()
    linhas = []
    with banco("cerebro", _TABELA) as c:
        for filtro in (hoje, hoje[:7] + "%"):
            linhas.append(c.execute("SELECT count(*), coalesce(sum(entrada),0), coalesce(sum(saida),0), "
                                    "coalesce(sum(ok=0),0) FROM chamadas WHERE dia LIKE ?", (filtro,)).fetchone())
    (n, ent, sai, _), (nm, em, sm, falhas) = linhas
    if not nm:
        t = "Nenhuma chamada ao modelo grande neste mês, senhor. Tudo foi respondido pelo modelo local."
        return t, t
    vezes = lambda x: f"{x} chamada{'' if x == 1 else 's'}"
    card = (f"Modelo grande hoje: {vezes(n)} de {limite()}, {_num(ent)} tokens enviados e {_num(sai)} recebidos{_em_dolar(ent, sai)}.\n"
            f"No mês: {vezes(nm)}, {_num(em)} tokens enviados e {_num(sm)} recebidos{_em_dolar(em, sm)}.")
    if falhas:
        card += f"\n{vezes(falhas)} sem resposta completa neste mês (contam no limite)."
    if not _em_dolar(1, 1):
        card += "\nO valor em dinheiro depende do preço do modelo: preencha JARVIS_CEREBRO_PRECO no .env para eu calcular."
    return card, f"Hoje foram {vezes(n)} ao modelo grande, e {nm} no mês, com {_num(em + sm)} tokens{_em_dolar(em, sm)}, senhor."
