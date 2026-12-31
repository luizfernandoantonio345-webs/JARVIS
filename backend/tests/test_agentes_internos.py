"""Chamadas internas (intencao, agentes) e o laco do revisor.

O revisor inventava um documento de FastAPI: o RAG/memoria colados na mensagem
viravam "a tarefa", o cliente local trocava o prompt do agente pela persona de
conversa e o critico julgava o veredito do revisor como se fosse a resposta.
"""
from __future__ import annotations

import sys
import types

import pytest

from core import jarvis_persona as jp
from services import llm_service


# ── persona ──────────────────────────────────────────────────────────────────

def test_persona_nao_duplica_em_prompt_de_agente():
    p = jp.build_agent_prompt("reviewer", "Reply APPROVED or REQUEST_CHANGES")
    out = jp.inject_system_persona([{"role": "system", "content": p}, {"role": "user", "content": "x"}])
    assert out[0]["content"] == p


def test_persona_entra_em_prompt_comum():
    out = jp.inject_system_persona([{"role": "system", "content": "regra curta"}, {"role": "user", "content": "x"}])
    assert out[0]["content"].startswith(jp._IDENTITY_TAG)
    assert out[0]["content"].endswith("regra curta")


# ── call_llm interno ─────────────────────────────────────────────────────────

@pytest.fixture
def llm_local(monkeypatch):
    """call_llm sem chaves de nuvem e com o Ollama 'no ar'; registra a chamada."""
    import ai.client
    monkeypatch.setattr(llm_service, "_ANTHROPIC_KEY", "")
    monkeypatch.setattr(llm_service, "_OPENAI_KEY", "")
    monkeypatch.setattr(ai.client, "is_ollama_available", lambda: True)
    vistas = []

    def ollama(messages, timeout=None, compactar=True):
        vistas.append({"messages": messages, "compactar": compactar})
        return '{"ok": true}'
    monkeypatch.setattr(llm_service, "_call_ollama", ollama)
    return vistas


def test_call_llm_interno_manda_o_prompt_como_esta(llm_local):
    msgs = [{"role": "system", "content": "Return ONLY JSON " + "x" * 900},
            {"role": "user", "content": "pedido"}]
    assert llm_service.call_llm(msgs, force_api=True, interno=True) == '{"ok": true}'
    assert llm_local[0]["messages"] == msgs          # sem persona, sem memoria
    assert llm_local[0]["compactar"] is False        # o cliente nao troca o prompt


def test_call_llm_comum_continua_com_persona_e_compactacao(llm_local):
    llm_service.call_llm([{"role": "user", "content": "oi, tudo bem com o servidor?"}], force_local=True)
    assert llm_local[0]["compactar"] is True
    assert llm_local[0]["messages"][0]["content"].startswith(jp._IDENTITY_TAG)


def test_chamada_interna_que_falha_levanta(monkeypatch):
    """Falha de chamada interna nao vira texto "Sexta-Feira offline" que um parser
    de JSON ou a traducao tomariam por resposta."""
    import ai.client
    monkeypatch.setattr(llm_service, "_ANTHROPIC_KEY", "")
    monkeypatch.setattr(llm_service, "_OPENAI_KEY", "")

    def fora(*a, **k):
        raise ai.client.OllamaIndisponivel("fora")
    monkeypatch.setattr(llm_service, "_call_ollama", fora)
    with pytest.raises(llm_service.LLMIndisponivel):
        llm_service.call_llm([{"role": "user", "content": "x"}], interno=True)
    monkeypatch.setattr(ai.client, "is_ollama_available", lambda: True)
    monkeypatch.setattr(llm_service, "is_ollama_available", lambda: True)
    assert llm_service.call_llm([{"role": "user", "content": "x"}]).startswith("Sexta-Feira offline")


def test_cliente_local_nao_compacta_chamada_interna(monkeypatch):
    from ai.client import JarvisAIClient
    c = JarvisAIClient()
    monkeypatch.setattr(JarvisAIClient, "_compress_for_local",
                        staticmethod(lambda m: pytest.fail("nao deveria compactar")))
    enviados = []
    c._chat_supported = True
    monkeypatch.setattr(c, "_post_chat", lambda payload, timeout=None: (enviados.append(payload), "ok")[1])
    c.call([{"role": "system", "content": "y" * 900}, {"role": "user", "content": "x"}], compactar=False)
    assert enviados and enviados[0]["messages"][0]["content"] == "y" * 900
