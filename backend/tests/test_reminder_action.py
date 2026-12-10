"""
Lembrete agendado pelo SO (actions/reminder.py) sem injecao de comando.

Antes a mensagem era interpolada num comando executado com shell=True:
um lembrete como '"; rm -rf ~ #' rodava no shell. Estes testes garantem que
o texto do usuario so chega ao SO como dado.
"""
from __future__ import annotations

import shlex
import subprocess
from types import SimpleNamespace

import pytest

from actions import reminder as mod

PAYLOAD = 'oi"; rm -rf ~ #$(whoami)`id`\nsegunda linha'


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.delenv("JARVIS_TEST_MODE", raising=False)
    recorded = []

    def fake_run(args, **kwargs):
        recorded.append(SimpleNamespace(args=args, kwargs=kwargs))
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    return recorded


def _params():
    return {"date": "2030-01-02", "time": "08:30", "message": PAYLOAD}


def test_linux_usa_at_sem_shell(calls, monkeypatch):
    monkeypatch.setattr(mod.platform, "system", lambda: "Linux")
    out = mod.reminder(_params())
    assert "Lembrete agendado" in out
    (call,) = calls
    assert call.args == ["at", "08:30", "2030-01-02"]
    assert not call.kwargs.get("shell")
    job = call.kwargs["input"]
    # o script do `at` tem exatamente: notify-send JARVIS <mensagem citada>
    tokens = shlex.split(job)
    assert tokens[:2] == ["notify-send", "JARVIS"]
    assert tokens[2] == PAYLOAD
    assert len(tokens) == 3


def test_macos_escapa_applescript(calls, monkeypatch):
    monkeypatch.setattr(mod.platform, "system", lambda: "Darwin")
    mod.reminder(_params())
    (call,) = calls
    assert not call.kwargs.get("shell")
    tokens = shlex.split(call.kwargs["input"])
    assert tokens[:2] == ["osascript", "-e"] and len(tokens) == 3
    script = tokens[2]
    # aspas do usuario escapadas dentro da string AppleScript
    assert '\\"; rm -rf' in script
    assert "\n" not in script


def test_windows_sem_shell_e_vbs_escapado(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(mod.platform, "system", lambda: "Windows")
    monkeypatch.setattr(mod.Path, "home", staticmethod(lambda: tmp_path))
    mod.reminder(_params())
    (call,) = calls
    assert isinstance(call.args, list) and call.args[0] == "schtasks"
    assert not call.kwargs.get("shell")
    vbs = next(tmp_path.glob("jarvis_reminder_*.vbs")).read_text()
    popup = next(line for line in vbs.splitlines() if "Popup" in line)
    # a aspa do usuario aparece dobrada: continua dentro do literal VBS
    assert 'oi""; rm -rf' in popup
    assert "segunda linha" in popup  # quebra de linha virou espaco


def test_falha_do_at_e_reportada(monkeypatch):
    monkeypatch.delenv("JARVIS_TEST_MODE", raising=False)
    monkeypatch.setattr(mod.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        mod.subprocess, "run",
        lambda args, **kw: subprocess.CompletedProcess(args, 1, "", "at: not found"),
    )
    assert "Erro" in mod.reminder(_params())


def test_data_invalida():
    out = mod.reminder({"date": "02/01/2030", "time": "8h", "message": "x"})
    assert "inválido" in out
