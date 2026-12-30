"""Rotinas no SQLite e a conta de quais estao na hora.

A trava contra repetir e a linha (rotina, dia) em `execucoes`, gravada ANTES de
rodar: relogio que volta, horario de verao, reinicio ou dois processos nao
conseguem gravar a mesma linha duas vezes.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import extras

JANELA_S = 600                 # passou disso, nao executa atrasada
CONTA_PERDIDA_S = 20 * 3600    # perdida ha mais tempo nem se comenta (a de hoje ja esta para rodar)
MAX_ROTINAS = 30
MAX_FALHAS = 3

_TABELAS = (
    "CREATE TABLE IF NOT EXISTS rotinas (id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT NOT NULL DEFAULT '', gatilho TEXT NOT NULL, "
    "hora TEXT NOT NULL DEFAULT '', dias TEXT NOT NULL DEFAULT '', pedidos TEXT NOT NULL, ativa INTEGER NOT NULL DEFAULT 1, "
    "apagada INTEGER NOT NULL DEFAULT 0, desde REAL NOT NULL, falhas INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS execucoes (rotina INTEGER NOT NULL, dia TEXT NOT NULL, ts REAL NOT NULL, estado TEXT NOT NULL, "
    "resumo TEXT NOT NULL DEFAULT '', UNIQUE (rotina, dia))",
)
_CAMPOS = ("nome", "gatilho", "hora", "dias", "pedidos", "ativa", "apagada", "desde", "falhas")

relogio = time.time            # os testes trocam


@dataclass
class Rotina:
    id: int
    nome: str
    gatilho: str
    hora: str
    dias: str
    pedidos: list[str] = field(default_factory=list)
    ativa: bool = True
    desde: float = 0.0
    falhas: int = 0

    @property
    def hm(self) -> str:
        from services.lembretes import _hm
        return _hm(*map(int, self.hora.split(":"))) if self.hora else ""

    @property
    def chamada(self) -> str:
        """Como falar dela: "das 8h", "da manhã", "de ligar o PC"."""
        if self.nome:
            return f"“{self.nome}”"
        if self.gatilho == "ligar":
            return "de ligar o PC"
        return "do meio-dia" if self.hora == "12:00" else f"d{'a' if self.hora[:2] in ('00', '01') else 'as'} {self.hm}"

    @property
    def quando(self) -> str:
        from services.lembretes import _falar_dias
        if self.gatilho == "ligar":
            return "quando o senhor ligar o PC"
        return f"{_falar_dias(self.dias)} {'à' if self.hora[:2] in ('00', '01') else 'às'} {self.hm}"


def _banco():
    return extras.banco("rotinas", *_TABELAS)


def todas() -> list[Rotina]:
    with _banco() as c:
        rows = c.execute("SELECT id, nome, gatilho, hora, dias, pedidos, ativa, desde, falhas FROM rotinas WHERE apagada=0 "
                         "ORDER BY gatilho, hora, id").fetchall()
    return [Rotina(r[0], r[1], r[2], r[3], r[4], json.loads(r[5]), bool(r[6]), r[7], r[8]) for r in rows]


def uma(ident: int) -> Rotina | None:
    return next((r for r in todas() if r.id == ident), None)


def criar(nome: str, gatilho: str, hora: str, dias: str, pedidos: list[str]) -> int:
    with _banco() as c:
        return c.execute("INSERT INTO rotinas (nome, gatilho, hora, dias, pedidos, desde) VALUES (?, ?, ?, ?, ?, ?)",
                         (nome, gatilho, hora, dias, json.dumps(pedidos, ensure_ascii=False), relogio())).lastrowid


def gravar(ident: int, **campos) -> None:
    nomes = [k for k in campos if k in _CAMPOS]
    with _banco() as c:
        c.execute(f"UPDATE rotinas SET {', '.join(f'{k}=?' for k in nomes)} WHERE id=?", (*(campos[k] for k in nomes), ident))


def soltar_perdida(ident: int, agora: float) -> None:
    """Mudou o horario de uma que se perdeu hoje: a nova hora de hoje ainda vale."""
    with _banco() as c:
        c.execute("DELETE FROM execucoes WHERE rotina=? AND dia=? AND estado='perdida'", (ident, f"{datetime.fromtimestamp(agora):%Y-%m-%d}"))


def _reservar(c, ident: int, dia: str, ts: float, estado: str) -> bool:
    return c.execute("INSERT OR IGNORE INTO execucoes (rotina, dia, ts, estado) VALUES (?, ?, ?, ?)", (ident, dia, ts, estado)).rowcount == 1


def _antes_de_existir(r: Rotina, alvo: float, agora: float) -> bool:
    # `desde` no futuro = o relogio foi acertado para tras depois de criar: nao vale como trava
    return r.desde <= agora and alvo < r.desde


def devidas(agora: float | None = None) -> tuple[list[tuple[Rotina, str]], list[Rotina]]:
    """(para rodar agora, perdidas), ja reservadas: cada dia de cada rotina sai daqui uma vez so."""
    agora = relogio() if agora is None else agora
    hoje = datetime.fromtimestamp(agora).date()
    rodar, perdidas = [], []
    ativas = [r for r in todas() if r.ativa and r.gatilho == "hora"]
    if not ativas:
        return rodar, perdidas
    with _banco() as c:
        for r in ativas:
            h, m = map(int, r.hora.split(":"))
            for dia in (hoje - timedelta(days=1), hoje):              # ontem: a das 23h55 vista a meia-noite
                alvo = datetime(dia.year, dia.month, dia.day, h, m).timestamp()
                atraso = agora - alvo
                if str(dia.weekday()) not in r.dias or not 0 <= atraso <= CONTA_PERDIDA_S or _antes_de_existir(r, alvo, agora):
                    continue
                if atraso <= JANELA_S:
                    if _reservar(c, r.id, str(dia), agora, "rodando"):
                        rodar.append((r, str(dia)))
                elif _reservar(c, r.id, str(dia), agora, "perdida"):
                    perdidas.append(r)
    return rodar, perdidas


def ao_ligar(ligado_em: float, agora: float | None = None) -> list[tuple[Rotina, str]]:
    """As de "quando eu ligar o PC". Reinicio so do servico, ou religar no mesmo dia, nao repete."""
    agora = relogio() if agora is None else agora
    dia = f"{datetime.fromtimestamp(agora):%Y-%m-%d}"
    saida = []
    alvos = [r for r in todas() if r.ativa and r.gatilho == "ligar" and not _antes_de_existir(r, ligado_em, agora)]
    if not alvos:
        return saida
    with _banco() as c:
        for r in alvos:
            ja = c.execute("SELECT 1 FROM execucoes WHERE rotina=? AND ts>=? AND dia NOT LIKE 'manual%'", (r.id, ligado_em)).fetchone()
            if not ja and _reservar(c, r.id, dia, agora, "rodando"):
                saida.append((r, dia))
    return saida


def registrar(ident: int, dia: str, estado: str, resumo: str) -> None:
    with _banco() as c:
        c.execute("INSERT INTO execucoes (rotina, dia, ts, estado, resumo) VALUES (?, ?, ?, ?, ?) "
                  "ON CONFLICT (rotina, dia) DO UPDATE SET estado=excluded.estado, resumo=excluded.resumo",
                  (ident, dia, relogio(), estado, resumo[:500]))


def ultima(ident: int) -> tuple[float, str, str] | None:
    with _banco() as c:
        return c.execute("SELECT ts, estado, resumo FROM execucoes WHERE rotina=? ORDER BY ts DESC, rowid DESC LIMIT 1", (ident,)).fetchone()


def interrompidas() -> list[Rotina]:
    """Ficaram pela metade porque ela foi desligada: nao recomecam (parte ja foi feita)."""
    with _banco() as c:
        ids = [r[0] for r in c.execute("SELECT DISTINCT rotina FROM execucoes WHERE estado='rodando'")]
        c.execute("UPDATE execucoes SET estado='interrompida' WHERE estado='rodando'")
    return [r for r in todas() if r.id in ids]
