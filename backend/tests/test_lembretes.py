"""Lembretes, timers e rotina de bom dia."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime

import pytest

from services import command_agent as ca
from services import lembretes as lb

AGORA = datetime(2026, 11, 28, 14, 0)


@pytest.fixture(autouse=True)
def _limpo():
    with lb._conn() as c:
        c.execute("DELETE FROM lembretes")
    ca._PENDENTE.clear()
    yield
    ca._PENDENTE.clear()


def _quando(frase):
    i = lb.entender(ca._norm(frase), AGORA)
    return i, datetime.fromtimestamp(i["quando"]).strftime("%d/%m %H:%M") if i and "quando" in i else None


@pytest.mark.parametrize("frase,hora,texto", [
    ("me lembra em 20 minutos de tirar o bolo", "28/11 14:20", "tirar o bolo"),
    ("JARVIS, me lembra às 15h30 de ligar para o João", "28/11 15:30", "ligar para o joao"),
    ("me lembra amanhã às 9 da reunião", "29/11 09:00", "reuniao"),
    ("me avisa daqui a uma hora e meia pra buscar as crianças", "28/11 15:30", "buscar as criancas"),
    ("me lembra em meia hora de beber água", "28/11 14:30", "beber agua"),
    ("lembrete às 3 da tarde de pagar o boleto", "28/11 15:00", "pagar o boleto"),
    ("me lembra às 8 da noite de tomar o remédio", "28/11 20:00", "tomar o remedio"),
    ("me lembra em 1 hora e 15 minutos de sair", "28/11 15:15", "sair"),
])
def test_lembrete(frase, hora, texto):
    i, h = _quando(frase)
    assert (i["intent"], h, i["texto"]) == ("lembrete_criar", hora, texto)


def test_timer():
    i, h = _quando("timer de 5 minutos")
    assert h == "28/11 14:05" and i["timer"] is True


def test_pergunta_sobre_lembrete_nao_e_pedido():
    assert lb.entender("o que e um lembrete", AGORA) is None


@pytest.mark.parametrize("resposta,hora", [
    ("daqui a 2 horas", "28/11 16:00"), ("às 18h", "28/11 18:00"), ("18 horas", "28/11 18:00"),
    ("20 minutos", "28/11 14:20"), ("amanhã às 7", "29/11 07:00"), ("às 7 da noite", "28/11 19:00"),
])
def test_resposta_ao_quando(resposta, hora):
    assert datetime.fromtimestamp(lb.quando_de(ca._norm(resposta), AGORA)).strftime("%d/%m %H:%M") == hora


def test_sem_horario_pergunta_quando_e_entende_a_resposta():
    p = ca.entender("me lembra de comprar pão", "s", usar_llm=False)
    assert p == {"intent": "perguntar", "texto": "Quando devo lembrar o senhor de comprar pão?"}
    i = ca.entender("daqui a 2 horas", "s", usar_llm=False)
    assert i["intent"] == "lembrete_criar" and i["texto"] == "comprar pão"


def test_criar_listar_cancelar():
    agora = time.time()
    assert "tirar o bolo" in lb.criar("tirar o bolo", agora + 1200)
    lb.criar("ligar para o joao", agora + 7200)
    lista = lb.listar()
    assert lista.startswith("O senhor tem 2 lembretes") and "tirar o bolo" in lista
    assert lb.cancelar("bolo") == "Cancelei o lembrete de tirar o bolo."
    assert lb.listar().startswith("O senhor tem 1 lembrete:")
    assert lb.cancelar(None, todos=True) == "Cancelei o lembrete de ligar para o joao."
    assert lb.listar() == "O senhor não tem lembretes marcados."


def test_disparo_na_hora_e_atrasado():
    falado = []

    async def falar(m):
        falado.append(m)

    agora = time.time()
    lb.criar("tirar o bolo", agora - 1)            # venceu agora
    lb.criar("reuniao", agora - 3600)              # venceu com o PC desligado
    lb.criar("futuro", agora + 3600)

    async def uma_volta():
        t = asyncio.create_task(lb.laco(falar))
        await asyncio.sleep(0.2)
        t.cancel()
    asyncio.run(uma_volta())
    assert any(m == "Senhor, lembrete: tirar o bolo." for m in falado)
    assert any("atrasado" in m and "reuniao" in m for m in falado)
    assert not any("futuro" in m for m in falado)
    assert lb.vencidos() == []                     # nao repete


def test_rotina_bom_dia(monkeypatch):
    from services import info_tempo_real as info
    monkeypatch.setattr(info, "clima", lambda c, dia=0: "Em Ibirité, agora faz 22 graus, céu limpo.")
    monkeypatch.setattr(info, "manchetes", lambda tema="", n=3: ("", [{"titulo": "Notícia X.", "link": ""}]))
    lb.criar("reuniao", time.time() + 60)
    assert ca.entender("bom dia jarvis", "r", usar_llm=False) == {"intent": "rotina", "tipo": "manha"}
    r = ca.executar({"intent": "rotina", "tipo": "manha"})
    assert r.startswith("Bom dia, senhor") and "22 graus" in r and "reuniao" in r and "Notícia X" in r
    assert r.endswith("Quer uma música para começar o dia?")


def test_bom_dia_sim_toca_playlist():
    ca.entender("bom dia", "m", usar_llm=False)
    assert ca.entender("sim, pode", "m", usar_llm=False) == {
        "intent": "tocar", "busca": "bom dia", "plataforma": None, "tipo": "playlist"}


def test_bom_dia_nao():
    ca.entender("bom dia", "n", usar_llm=False)
    assert ca.entender("não, obrigado", "n", usar_llm=False) == {"intent": "cancelado"}


def test_texto_do_lembrete_guarda_acento():
    i = ca.entender("me lembra às 20h de comprar pão", "ac", usar_llm=False)
    assert i["texto"] == "comprar pão"
    p = ca.entender("me lembra de ligar pra Lúcia", "ac2", usar_llm=False)
    assert p["texto"] == "Quando devo lembrar o senhor de ligar pra lúcia?"
    lb.criar("comprar pão", time.time() + 600)
    assert lb.cancelar("pao") == "Cancelei o lembrete de comprar pão."
