"""Roda um programa com tempo e saída limitados, sem shell e sem as chaves da Sexta-Feira no ambiente."""
from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

MAX_TOTAL = 50_000_000          # programa em laço infinito escrevendo: para aqui

# O .env da Sexta-Feira está em os.environ: o programa do projeto recebe só o básico do sistema.
_BASICO = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TZ", "TMPDIR", "TEMP", "TMP", "XDG_RUNTIME_DIR",
           "XDG_CONFIG_HOME",
           "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA",
           "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")


def ambiente(**mais: str) -> dict[str, str]:
    return {**{k: os.environ[k] for k in _BASICO if k in os.environ}, **mais}


@dataclass
class Saida:
    codigo: int | None                          # None = não chegou a rodar
    texto: str
    erro: str = ""
    estourou: str = ""                          # "tempo" | "saida" | ""

    @property
    def ok(self) -> bool:
        return self.codigo == 0 and not self.estourou


def matar(proc: subprocess.Popen) -> None:
    """O processo e os filhos dele (o npm abre o node, que abre outros)."""
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        proc.kill()


def rodar(cmd: list[str], pasta: Path, env: dict[str, str], tempo: float, limite: int, *, fim: bool = False,
          juntar_erro: bool = False, ao_abrir: Callable[[subprocess.Popen], None] | None = None) -> Saida:
    """`limite` = caracteres guardados: os primeiros, ou os últimos com fim=True."""
    novo_grupo = {"start_new_session": True} if os.name == "posix" else {
        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    with tempfile.TemporaryFile() as erros:
        try:
            proc = subprocess.Popen(cmd, cwd=pasta, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT if juntar_erro else erros, **novo_grupo)
        except OSError as e:
            return Saida(None, "", str(e))
        if ao_abrir:
            ao_abrir(proc)
        estourou = ""

        def acabou_o_tempo():
            nonlocal estourou
            if proc.poll() is None:              # já saiu e só um filho segura a saída: não foi demora do teste
                estourou = "tempo"
            matar(proc)
        relogio = threading.Timer(tempo, acabou_o_tempo)
        relogio.daemon = True
        relogio.start()
        guardado, total = b"", 0
        try:
            while pedaco := os.read(proc.stdout.fileno(), 65536):
                total += len(pedaco)
                guardado = (guardado + pedaco)[-limite:] if fim else guardado + pedaco[:max(0, limite - len(guardado))]
                if total > MAX_TOTAL or (not fim and total > limite):
                    estourou = estourou or "saida"
                    matar(proc)
                    break
            proc.wait(timeout=15)
        finally:
            relogio.cancel()
            proc.stdout.close()
        erros.seek(0)
        return Saida(proc.returncode, guardado.decode("utf-8", "replace").replace("\r\n", "\n"),
                     erros.read(2000).decode("utf-8", "replace").strip(), estourou)
