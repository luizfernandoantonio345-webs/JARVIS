"""Som -> arquivo PCM (16 kHz, mono, 16 bits), do microfone ou do computador.

PCM cru, e nao WAV: o tamanho do arquivo ja diz quanto foi gravado, entao uma
queda de energia no meio da aula nao estraga o que ja estava no disco.
"""
from __future__ import annotations

import logging
import os
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

log = logging.getLogger("jarvis.reunioes")

SR = 16000
BYTES_S = SR * 2
RESERVA = 200_000_000          # a gravacao nunca enche o disco do Senhor
CONFERE_DISCO_S = 30
SEM_SOM_S = 10.0
PRIMEIRO_SOM_S = 3.0


class SemFonte(RuntimeError):
    """Nao da para gravar; a mensagem diz o que falta."""


def cria_privado(p: Path) -> None:
    """Arquivo vazio que so o dono le, desde a criacao (sem janela com 0644)."""
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    os.close(os.open(p, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600))


def livre(pasta: Path) -> int:
    pasta.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(pasta).free


# ── De onde vem o som ────────────────────────────────────────────────────────
# Uma fonte e fonte(receber) -> fechar(). O PipeWire entrega o mesmo microfone a
# varios programas: a escuta do "Sexta-Feira" continua aberta para ouvir o "para".

def _so_no_pc() -> None:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        raise SemFonte("aqui não há microfone nem som para gravar")


def _microfone(receber: Callable[[bytes | None], None]) -> Callable[[], None]:
    _so_no_pc()
    try:
        import sounddevice as sd
        s = sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=SR // 10,
                           callback=lambda dados, n, t, st: receber(dados.tobytes()))
        s.start()
    except Exception as e:                       # sem PortAudio, sem microfone, ocupado
        log.warning("[REUNIAO] microfone: %s", e)
        raise SemFonte("não consegui abrir o microfone") from e

    def fechar():
        s.stop()
        s.close()
    return fechar


def _monitor() -> str:
    """O "monitor" da saida padrao: o que esta tocando nas caixas ou no fone."""
    if not shutil.which("pactl") or not shutil.which("parec"):
        raise SemFonte("para gravar o som do computador falta o pacote pulseaudio-utils")
    try:
        saida = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=5).stdout.strip()
        fontes = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError) as e:
        raise SemFonte("o servidor de som não respondeu") from e
    nome = f"{saida}.monitor"
    if not saida or nome not in fontes.split():
        raise SemFonte("não achei como ouvir a saída de som deste computador")
    return nome


def _computador(receber: Callable[[bytes | None], None]) -> Callable[[], None]:
    _so_no_pc()
    p = subprocess.Popen(["parec", f"--device={_monitor()}", "--format=s16le", f"--rate={SR}", "--channels=1", "--raw"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def ler():
        while (b := p.stdout.read(BYTES_S // 10)):
            receber(b)
        receber(None)
    threading.Thread(target=ler, name="reuniao-monitor", daemon=True).start()

    def fechar():
        p.terminate()
        try:
            p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            p.kill()
    return fechar


FONTES: dict[str, Callable] = {"microfone": _microfone, "computador": _computador}


# ── Gravar ───────────────────────────────────────────────────────────────────

class Gravador:
    """Uma gravacao. `ao_acabar(motivo)` roda quando ela para sozinha:
    limite, disco, sem_som ou fonte."""

    def __init__(self, fonte: str, arquivo: Path, limite_s: float, ao_acabar: Callable[[str], None]):
        self.fonte, self.arquivo, self.limite_s, self.ao_acabar = fonte, arquivo, limite_s, ao_acabar
        self.bytes = 0
        self.inicio = time.time()
        self._fila: queue.Queue[bytes | None] = queue.Queue()
        self._parar = threading.Event()
        self._fechar: Callable[[], None] | None = None
        self._thread: threading.Thread | None = None

    @property
    def segundos(self) -> float:
        return self.bytes / BYTES_S

    def comecar(self) -> None:
        cria_privado(self.arquivo)
        try:
            self._fechar = FONTES[self.fonte](self._fila.put)
            if self.fonte == "microfone":        # so diz "gravando" depois de ouvir o microfone de verdade
                try:
                    self._fila.put(self._fila.get(timeout=PRIMEIRO_SOM_S))
                except queue.Empty:
                    self._fechar()
                    raise SemFonte("o microfone abriu, mas não mandou som") from None
        except SemFonte:
            self.arquivo.unlink(missing_ok=True)
            raise
        self._thread = threading.Thread(target=self._gravar, name="reuniao-gravador", daemon=True)
        self._thread.start()

    def _gravar(self) -> None:
        motivo, ultimo, disco = "", time.monotonic(), 0
        try:
            with open(self.arquivo, "ab", buffering=0) as f:
                while not motivo:
                    try:
                        b = self._fila.get(timeout=0.2)
                    except queue.Empty:
                        if self._parar.is_set():
                            break
                        # o monitor se cala quando nada toca; o microfone, so se foi desligado
                        if self.fonte == "microfone" and time.monotonic() - ultimo > SEM_SOM_S:
                            motivo = "sem_som"
                        b = b""
                    if b is None:
                        motivo = "" if self._parar.is_set() else "fonte"
                        break
                    if b:
                        ultimo = time.monotonic()
                        f.write(b)
                        self.bytes += len(b)
                    if max(self.segundos, time.time() - self.inicio) >= self.limite_s:
                        motivo = "limite"
                    elif self.bytes - disco >= CONFERE_DISCO_S * BYTES_S:
                        disco = self.bytes
                        if livre(self.arquivo.parent) < RESERVA:
                            motivo = "disco"
        except OSError as e:
            log.warning("[REUNIAO] gravacao interrompida: %s", e)
            motivo = "disco"
        if motivo and not self._parar.is_set():
            self.ao_acabar(motivo)

    def parar(self) -> None:
        self._parar.set()
        try:
            if self._fechar:
                self._fechar()
        except Exception as e:
            log.debug("[REUNIAO] fechar a fonte: %s", e)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
