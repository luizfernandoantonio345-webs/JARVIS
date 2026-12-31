"""Ficha real da Sexta-Feira e perguntas sobre a vida do usuario."""
from __future__ import annotations

import pytest

from core import jarvis_persona as jp
from services import ficha, internet


def test_ficha_diz_o_modelo_e_a_rota():
    t = ficha.texto()
    assert "Ollama" in t and "Modelo de conversa" in t
    feitos, fazer = ficha.rota()
    assert "Caderno de experiências" in feitos
    assert "Caderno de experiências" not in fazer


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


@pytest.mark.parametrize("pergunta,vai", [
    ("qual modelo de inteligência artificial você usa", True),
    ("o que você melhoraria no seu próprio sistema", True),
    ("quem é você", True),
    ("o que você sabe fazer", True),
    ("qual a capital da Austrália", False),
    ("me ensina a dizer bom dia em inglês", False),
])
def test_ficha_so_quando_a_pergunta_e_sobre_ele(pergunta, vai):
    from ai.client import JarvisAIClient as C
    from core.jarvis_persona import _IDENTITY_TAG
    msgs = C._compress_for_local([{"role": "system", "content": _IDENTITY_TAG + "x" * 900},
                                  {"role": "user", "content": pergunta}])
    assert ("FICHA REAL" in msgs[0]["content"]) is vai
    assert "Não tenho esse registro" in msgs[0]["content"]


def test_rota_concluida_diz_o_que_ainda_melhora(monkeypatch):
    monkeypatch.setattr(ficha, "rota", lambda: (["Caderno de experiências"], []))
    t = ficha.texto()
    assert "O que ainda melhora" in t and "caderno" in t and "Próximas melhorias" not in t
