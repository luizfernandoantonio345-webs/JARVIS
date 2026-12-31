"""Conjunto de treino: so o confirmado, nunca Claude, nunca a prova."""
from __future__ import annotations

import pytest

from services import caderno, conhecimento
from training import exportar


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "1")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    from services import memory_service
    monkeypatch.setattr(memory_service, "_embed", lambda t: memory_service._embed_fallback(caderno._norm(t)))
    return tmp_path


def test_so_confirmado_e_sem_claude(db):
    conhecimento.aprender("o que é um deadlock", "Dois processos esperando um pelo outro.", "usuario")
    conhecimento.aprender("o que é um palíndromo", "Palavra igual de trás para frente.", "aprovado:ollama:qwen")
    conhecimento.aprender("o que é OAuth2", "Protocolo de autorização delegada.", "aprovado:ollama:qwen")   # respondeu com a biblioteca
    conhecimento.aprender("o que é Kubernetes", "Orquestrador de containers.", "claude:claude-opus-5-5")
    caderno.registrar("s", "qual o maior planeta", "Júpiter.", "modelo", "ollama:qwen")
    caderno.retorno("boa resposta", "s")
    caderno.registrar("s", "qual a capital do Peru", "Lima.", "modelo", "claude:x")
    caderno.retorno("boa resposta", "s")
    caderno.registrar("s", "qual a capital do Chile", "Santiago.", "modelo", "ollama:qwen")   # sem aprovacao
    perguntas = {e["pergunta"] for e in exportar.exemplos()}
    assert perguntas == {"o que é um deadlock", "o que é um palíndromo", "qual o maior planeta"}


def test_prova_fica_de_fora(db):
    conhecimento.aprender("que horas são", "São 10h.", "usuario")     # pergunta da prova fixa
    assert exportar.exemplos() == []


def test_correcao_vence_e_nao_duplica(db):
    caderno.registrar("s", "o que é OAuth", "Um banco de dados.", "modelo", "ollama:q")
    caderno.retorno("isso está errado", "s")
    conhecimento.correcao("o certo é protocolo de autorização.", "s")
    lista = exportar.exemplos()
    assert [(e["pergunta"], e["resposta"]) for e in lista] == [("o que é OAuth", "Protocolo de autorização.")]


def test_salvar_e_ler(db):
    conhecimento.aprender("o que é um deadlock", "Cabral.", "usuario")
    arq = exportar.salvar(exportar.exemplos(), db / "c.jsonl")
    assert exportar.ler(arq)[0]["resposta"] == "Cabral."


@pytest.mark.parametrize("origem,ok", [("usuario", True), ("aprovado:ollama:q", True), ("claude:opus", False),
                                       ("aprovado:claude:opus", False), ("Anthropic", False)])
def test_permitido(origem, ok):
    assert exportar.permitido(origem) is ok
