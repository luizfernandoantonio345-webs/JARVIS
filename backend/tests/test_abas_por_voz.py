"""'Abra Globo', 'abre as tarefas': abre a aba da v6 em vez de procurar um aplicativo.

Antes so "abre/abrir o globo" funcionava; "Abra Globo" caia no command_agent,
que nao achava o aplicativo e pesquisava no navegador.
"""
from __future__ import annotations

import pytest

import features
import config
from features import abas, commands


@pytest.fixture
def ligado(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "v6.db"))
    for name in features.FLAGS:
        monkeypatch.delenv(f"FEATURE_{name.upper()}", raising=False)
        monkeypatch.delenv(f"JARVIS_FEATURE_{name.upper()}", raising=False)
    for flag in ("GLOBE", "PRODUCTIVITY", "PC_HEALTH", "OFFICE3D", "CONNECTORS"):
        monkeypatch.setenv(f"FEATURE_{flag}", "true")
    config._config = None
    import connectors.voice, globe.voice, office.voice  # noqa: F401,E401  comandos proprios de abrir
    abas.registrar()
    yield
    config._config = None


@pytest.mark.parametrize("frase,pagina", [
    ("Abra Globo", "globe"), ("Abra Globo.", "globe"), ("abra o globo", "globe"), ("abrir globo", "globe"),
    ("Sexta-Feira, abre o globo terrestre", "globe"),
    ("abra tarefas", "todos"), ("abre a lista de tarefas", "todos"), ("abrir os lembretes", "reminders"),
    ("abra a aba de hábitos", "habits"), ("abre os timers", "timers"), ("abre as rotinas", "routines"),
    ("vai para o escritório", "office"), ("abra as conexões", "connections"),
    ("abra a aba meu pc", "pc"), ("abre o gravador de tela", "recorder"),
])
def test_abre_a_aba(ligado, frase, pagina):
    r = commands.interceptar(frase)
    assert r is not None and r.ui == {"type": "navigate", "page": pagina}, frase


def test_aplicativos_continuam_com_o_command_agent(ligado):
    for frase in ("abra o spotify", "abre o meu pc", "abrir o navegador", "abra globo play", "abre o vscode"):
        assert commands.interceptar(frase) is None, frase


def test_aba_desligada_nao_responde(ligado, monkeypatch):
    monkeypatch.setenv("FEATURE_PRODUCTIVITY", "false")
    config._config = None
    assert commands.interceptar("abra os lembretes") is None
