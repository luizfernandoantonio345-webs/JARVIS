"""Ficha real do JARVIS e perguntas sobre a vida do usuario."""
from __future__ import annotations

import pytest

from core import jarvis_persona as jp
from services import ficha, internet


def test_ficha_diz_o_modelo_e_a_rota():
    t = ficha.texto()
    assert "Ollama" in t and "Modelo de conversa" in t
    feitos, fazer = ficha.rota()
    assert "Caderno de experiências" in feitos
    assert fazer and "Caderno de experiências" not in fazer


def test_persona_sem_promessas_falsas():
    p = jp._build_identity()
    assert "FICHA REAL" in p and "Não tenho esse registro" in p
    for falso in ("lembra TUDO", "voz britânica", "headset", "SUPERIORIDADE"):
        assert falso not in p


def test_ficha_quebrada_nao_derruba_a_persona(monkeypatch):
    def quebra():
        raise RuntimeError("x")
    monkeypatch.setattr(ficha, "texto", quebra)
    assert "Assistente local" in jp._build_identity()


@pytest.mark.parametrize("pergunta", ["qual foi a minha nota na prova de ontem", "com quem eu almocei ontem",
                                      "onde eu deixei minhas chaves hoje"])
def test_vida_do_usuario_nao_vai_para_a_internet(pergunta):
    assert not internet.precisa_internet(pergunta)


def test_pedido_explicito_de_pesquisa_continua():
    assert internet.precisa_internet("pesquisa a cotação do dólar hoje")
