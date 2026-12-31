"""Responder ao lembrete que tocou ("feito", "adia 15 minutos", "hoje nao") e o historico."""
from __future__ import annotations

import time

import pytest

from services import command_agent as ca
from services import lembretes as lb


@pytest.fixture(autouse=True)
def _limpo():
    with lb._conn() as c:
        c.execute("DELETE FROM lembretes")
        c.execute("DELETE FROM historico")
    lb._disparado.clear()
    ca._PENDENTE.clear()
    yield
    lb._disparado.clear()


@pytest.mark.parametrize("frase,esperado", [
    ("feito", {"intent": "lembrete_feito"}),
    ("Sexta-Feira, já fiz", {"intent": "lembrete_feito"}),
    ("tô indo", {"intent": "lembrete_feito"}),
    ("hoje não", {"intent": "lembrete_pulado"}),
    ("pula hoje", {"intent": "lembrete_pulado"}),
    ("adia", {"intent": "lembrete_adiar", "segundos": 600}),
    ("adia 15 minutos", {"intent": "lembrete_adiar", "segundos": 900}),
    ("me lembra de novo daqui a meia hora", {"intent": "lembrete_adiar", "segundos": 1800}),
    ("mais tarde", {"intent": "lembrete_adiar", "segundos": 600}),
])
def test_resposta_ao_lembrete(frase, esperado):
    lb.marcar_disparo("aula de inglês")
    assert ca.entender(frase, "s", usar_llm=False) == esperado


def test_sem_lembrete_recente_nao_intercepta():
    assert ca.entender("feito", "s", usar_llm=False) != {"intent": "lembrete_feito"}
    lb.marcar_disparo("aula de inglês", time.time() - lb.JANELA_RESPOSTA_S - 1)
    assert lb.resposta_ao_disparo("feito") is None


def test_frase_comum_depois_do_lembrete_nao_e_resposta():
    lb.marcar_disparo("aula de inglês")
    assert lb.resposta_ao_disparo("depois eu vejo isso com calma") is None
    assert lb.resposta_ao_disparo("feito o que eu pedi ontem?") is None


def test_timer_nao_pede_resposta():
    lb.marcar_disparo("o tempo acabou")
    assert lb.resposta_ao_disparo("feito") is None


def test_feito_registra_e_conta_estudo():
    lb.marcar_disparo("estudar engenharia de software: Docker e Kubernetes")
    fala = ca.executar(ca.entender("feito", "s", usar_llm=False))
    assert "feito" in fala and "1º estudo da semana" in fala
    assert lb.resposta_ao_disparo("feito") is None          # ja respondido
    assert "Docker e Kubernetes" in lb.historico_da_semana()


def test_adiar_cria_lembrete_unico():
    lb.marcar_disparo("academia")
    fala = ca.executar(ca.entender("adia 15 minutos", "s", usar_llm=False))
    assert "15 minutos" in fala
    with lb._conn() as c:
        (texto, quando, dias), = c.execute("SELECT texto, quando, dias FROM lembretes").fetchall()
    assert texto == "academia" and dias == "" and 880 < quando - time.time() <= 900


def test_historico_da_semana():
    assert "Ainda não há registro" in ca.executar(ca.entender("o que eu estudei essa semana", "s", usar_llm=False))
    for texto, resp in [("estudar engenharia de software: SQL", "feito"), ("academia", "feito"),
                        ("academia", "feito"), ("aula de inglês", "hoje não")]:
        lb.marcar_disparo(texto)
        ca.executar(ca.entender(resp, "s", usar_llm=False))
    h = ca.executar(ca.entender("como foi minha semana", "s", usar_llm=False))
    assert "Estudou 1 vez: SQL" in h and "academia 2 vezes" in h and "Ficou sem: aula de inglês" in h
