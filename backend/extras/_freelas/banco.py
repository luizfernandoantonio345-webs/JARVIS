"""Os freelas guardados neste PC (SQLite do extra). Valores em centavos, datas em ISO."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

import extras
from services.ferramentas import _norm

from .datas import hoje

_TABELAS = (
    "CREATE TABLE IF NOT EXISTS freelas (id INTEGER PRIMARY KEY AUTOINCREMENT, cliente TEXT, projeto TEXT, valor INTEGER, "
    "entrega TEXT, escopo TEXT, estado TEXT, criado TEXT, terminado TEXT)",
    "CREATE TABLE IF NOT EXISTS parcelas (freela INTEGER, n INTEGER, valor INTEGER, marco TEXT, vence TEXT, PRIMARY KEY (freela, n))",
    "CREATE TABLE IF NOT EXISTS pagamentos (id INTEGER PRIMARY KEY AUTOINCREMENT, freela INTEGER, valor INTEGER, dia TEXT)",
    "CREATE TABLE IF NOT EXISTS avisos (freela INTEGER, tipo TEXT, alvo TEXT, marco INTEGER, PRIMARY KEY (freela, tipo, alvo, marco))",
)
_CAMPOS = ("cliente", "projeto", "valor", "entrega", "escopo", "estado", "criado", "terminado")
MARCOS = (0, 1, 3)


def abrir():
    return extras.banco("freelas", *_TABELAS)


def _data(x: str | None) -> date | None:
    return date.fromisoformat(x) if x else None


@dataclass
class Parcela:
    valor: int
    marco: str                                   # data, entrega ou indefinido (nao combinou: conto na entrega)
    vence: date | None = None


@dataclass
class Freela:
    id: int
    cliente: str
    projeto: str
    valor: int
    entrega: date | None
    escopo: str
    estado: str                                  # aberto, terminado, cancelado
    criado: date
    terminado: date | None
    parcelas: list[Parcela] = field(default_factory=list)
    pagos: list[tuple[int, int, date]] = field(default_factory=list)

    @property
    def nome(self) -> str:
        return f"{self.projeto or 'freela'} de {self.cliente}"

    @property
    def ref(self) -> str:
        return f"{self.nome} (nº {self.id})"

    @property
    def pago(self) -> int:
        return sum(v for _, v, _ in self.pagos)

    @property
    def saldo(self) -> int:
        return max(0, self.valor - self.pago)

    def vence(self, p: Parcela) -> date | None:
        return p.vence if p.marco == "data" else self.terminado or self.entrega

    def em_aberto(self) -> list[tuple[int, int, date | None]]:
        """(numero da parcela, quanto falta dela, vencimento). O pago quita na ordem."""
        sobra, saida = self.pago, []
        for n, p in enumerate(self.parcelas, 1):
            usa = min(sobra, p.valor)
            sobra -= usa
            if p.valor > usa:
                saida.append((n, p.valor - usa, self.vence(p)))
        return saida

    def vencidas(self) -> list[tuple[int, int, date]]:
        return [x for x in self.em_aberto() if x[2] and x[2] < hoje()]


def todos(estados: tuple[str, ...] = ("aberto", "terminado")) -> list[Freela]:
    with abrir() as c:
        fs = {r[0]: Freela(r[0], r[1], r[2], r[3], _data(r[4]), r[5] or "", r[6], _data(r[7]), _data(r[8]))
              for r in c.execute("SELECT id, " + ", ".join(_CAMPOS) + " FROM freelas ORDER BY id")}
        for f, v, m, d in c.execute("SELECT freela, valor, marco, vence FROM parcelas ORDER BY freela, n"):
            if f in fs:
                fs[f].parcelas.append(Parcela(v, m, _data(d)))
        for i, f, v, d in c.execute("SELECT id, freela, valor, dia FROM pagamentos ORDER BY dia, id"):
            if f in fs:
                fs[f].pagos.append((i, v, _data(d)))
    return [f for f in fs.values() if f.estado in estados]


def um(ident: int) -> Freela | None:
    return next((f for f in todos(("aberto", "terminado", "cancelado")) if f.id == ident), None)


def criar(cliente: str, projeto: str, valor: int, entrega: date | None, escopo: str, parcelas: list[Parcela], pago: int = 0) -> int:
    iso = lambda d: d.isoformat() if d else None
    with abrir() as c:
        i = c.execute("INSERT INTO freelas (cliente, projeto, valor, entrega, escopo, estado, criado) VALUES (?,?,?,?,?,'aberto',?)",
                      (cliente, projeto, valor, iso(entrega), escopo, iso(hoje()))).lastrowid
        c.executemany("INSERT INTO parcelas VALUES (?,?,?,?,?)", [(i, n, p.valor, p.marco, iso(p.vence)) for n, p in enumerate(parcelas, 1)])
        if pago:
            c.execute("INSERT INTO pagamentos (freela, valor, dia) VALUES (?,?,?)", (i, pago, iso(hoje())))
    marcar_perto(um(i))
    return i


def descriar(ident: int, pagamentos: int) -> None:
    f = um(ident)
    if not f or len(f.pagos) != pagamentos or f.estado != "aberto":
        raise RuntimeError("esse freela já mudou depois do cadastro")
    with abrir() as c:
        for tabela, col in (("freelas", "id"), ("parcelas", "freela"), ("pagamentos", "freela"), ("avisos", "freela")):
            c.execute(f"DELETE FROM {tabela} WHERE {col}=?", (ident,))


def mudar(ident: int, antes: dict, depois: dict) -> None:
    """Troca os campos so se ainda estiverem como em `antes`."""
    assert set(antes) == set(depois) <= set(_CAMPOS)
    with abrir() as c:
        cur = c.execute(f"UPDATE freelas SET {', '.join(f'{k}=?' for k in depois)} WHERE id=? AND {' AND '.join(f'{k} IS ?' for k in antes)}",
                        (*depois.values(), ident, *antes.values()))
        if not cur.rowcount:
            raise RuntimeError("esse freela mudou depois disso")


def pagar(ident: int, valor: int, dia: date) -> int:
    with abrir() as c:
        return c.execute("INSERT INTO pagamentos (freela, valor, dia) VALUES (?,?,?)", (ident, valor, dia.isoformat())).lastrowid


def despagar(pagamento: int) -> None:
    with abrir() as c:
        if not c.execute("DELETE FROM pagamentos WHERE id=?", (pagamento,)).rowcount:
            raise RuntimeError("esse pagamento já não existe")


# ── Avisos: 3 dias, 1 dia e no dia, uma vez cada ─────────────────────────────

def _marco(dias: int) -> int | None:
    """Com o PC desligado no terceiro dia, o aviso sai no segundo."""
    return next((m for m in MARCOS if dias <= m), None) if dias >= 0 else None


def proximos(f: Freela) -> list[tuple[str, date, int, int]]:
    """(tipo, alvo, marco, centavos) do que vence em ate 3 dias."""
    alvos = [("entrega", f.entrega, 0)] if f.estado == "aberto" and f.entrega else []
    if f.estado != "cancelado":
        alvos += [(f"parcela{n}", d, v) for n, v, d in f.em_aberto() if d]
    return [(t, d, m, v) for t, d, v in alvos if (m := _marco((d - hoje()).days)) is not None]


def ja_avisou(f: Freela, tipo: str, alvo: date, marco: int) -> bool:
    with abrir() as c:
        return bool(c.execute("SELECT 1 FROM avisos WHERE freela=? AND tipo=? AND alvo=? AND marco=?",
                              (f.id, tipo, alvo.isoformat(), marco)).fetchone())


def avisado(ident: int, tipo: str, alvo: date, marco: int) -> None:
    with abrir() as c:
        c.execute("INSERT OR IGNORE INTO avisos VALUES (?,?,?,?)", (ident, tipo, alvo.isoformat(), marco))


def marcar_perto(f: Freela | None) -> None:
    """O Senhor acabou de dizer a data: o aviso de agora seria repetir o que ele disse."""
    for tipo, alvo, marco, _ in proximos(f) if f else []:
        avisado(f.id, tipo, alvo, marco)


# ── Achar pelo nome dito ─────────────────────────────────────────────────────

GENERICAS = set("freela freelas freelance projeto trabalho trampo job servico".split())
_LIGACAO = set("a o as os da do das dos de e pra pro para meu minha com senhor dona seu".split())


def _som(w: str) -> str:
    """O Whisper escreve Anna, Ana, Luiz, Luis: vale o som. Anabela continua outra."""
    w = w.replace("ph", "f").replace("y", "i")
    w = re.sub(r"(?<![cln])h", "", w)
    return re.sub(r"z$", "s", re.sub(r"(.)\1+", r"\1", w))


GENERICAS |= {_som(w) for w in GENERICAS}


def tokens(t: str, exato: bool = False) -> set[str]:
    ws = [w for w in re.findall(r"\w+", _norm(t)) if w not in _LIGACAO]
    return set(ws) if exato else {_som(w) for w in ws}


def achar(dito: str, lista: list[Freela], so_cliente: bool = False) -> list[Freela]:
    """Todas as palavras ditas tem de estar no cliente (ou no projeto), inteiras."""
    for exato in (True, False):
        alvo = tokens(dito, exato) - (set() if so_cliente else GENERICAS)
        if not alvo:
            return []
        certos = [f for f in lista if alvo == tokens(f.cliente, exato)]
        certos = certos or [f for f in lista if alvo <= tokens(f.cliente if so_cliente else f"{f.cliente} {f.projeto}", exato)
                            and (so_cliente or alvo & tokens(f.cliente, exato) or not tokens(f.cliente, exato) or alvo <= tokens(f.projeto, exato))]
        if certos:
            return certos
    return []
