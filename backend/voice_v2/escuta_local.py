"""Escuta local da palavra "JARVIS": 100% no PC, sem o Chrome/Google.

Antes o "JARVIS" falado dependia do reconhecimento do Chrome (o audio ia para
o Google) e so funcionava com a janela aberta. O modelo pronto "hey jarvis"
do openWakeWord foi testado nos audios reais do dono e nao serve (notas
0,00-0,41 para "JARVIS" com sotaque brasileiro). O Whisper acerta.

Como funciona (barato: o Whisper so roda quando alguem fala):
  1. microfone continuo, 16 kHz, blocos de 30 ms;
  2. detector de fala por energia com piso de ruido adaptativo (percentil);
  3. trecho de fala terminado (pausa de 0,7 s) -> Whisper na GPU (~0,2 s),
     com os mesmos filtros de ruido/eco/confianca do stt_precise;
  4. comeca com "JARVIS"?  "JARVIS, toca X" -> comando X;
                            so "JARVIS" -> bipe e o proximo trecho e o comando.
  5. entrega: com a janela aberta, a janela executa e fala (mesmo caminho do
     Super+J); sem janela, o backend executa e fala pela caixa de som.
  6. enquanto o proprio JARVIS fala, o microfone ouve a voz dele: o que foi
     dito por cima da fala dele so vale se for "JARVIS, para". Sem isso uma
     resposta com "JARVIS" no meio virava comando dele mesmo.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import subprocess
import threading
import time
import wave

import numpy as np

log = logging.getLogger("jarvis.escuta")

SR = 16000
BLOCO = 480                 # 30 ms


def _env_s(nome: str, padrao: float) -> float:
    try:
        return max(0.3, float(os.getenv(nome, "").replace(",", ".") or padrao))
    except ValueError:
        return padrao


# 0,7 s cortava a frase na primeira respiracao ("pesquisa pra mim o ..." ia
# sem o resto). 1,1 s ainda responde rapido em comando curto.
PAUSA_FIM_S = _env_s("JARVIS_PAUSA_FIM_S", 1.1)
FALA_MIN_S = 0.3
MAX_S = 20.0
# Frase que termina em "e", "que", "para"... nao acabou: espera a continuacao.
CONTINUA_S = _env_s("JARVIS_CONTINUA_S", 2.5)
JANELA_COMANDO_S = 7.0      # depois de so "JARVIS"
PRE_ROLL_S = 0.4
# Microfone aberto o tempo todo ouve TV/conversa: abaixo disso o Whisper
# inventa ("JARVIS, VESHO, VIAMOIRO" a 43% virou comando no teste real).
CONF_MIN = 0.5
# Depois do fim da fala do JARVIS: eco da sala e o atraso do aviso da janela.
ECO_S = 0.4
# Teto da fala, caso o aviso de fim nunca chegue (janela fechada no meio).
VOZ_MAX_S = 60.0
_PARAR = re.compile(r"(para|pare|parar|chega|silencio|silêncio|cala a boca|cala|stop|cancela)\W*", re.I)

_WAKE = re.compile(r"^\W*(?:(?:ei|hey|oi|ok)\W+)?(jarvis|jarves|jarvas|jervis|javis|djarvis|jarvi|jarbis|"
                   r"charvis|garvis|harvis|javascript|jax)\b\W*", re.I)


_INCOMPLETA = re.compile(
    r"(?:\b(?:e|mas|que|de|do|da|dos|das|para|pra|pro|com|o|a|os|as|um|uma|porque|por|então|entao|ou|se|"
    r"quando|como|no|na|nos|nas|em|sobre|qual|quais|quem|onde|tipo|tambem|também|até|ate|sem|ao|à)|,|\.\.\.|…)"
    r"\W*$", re.I)


def incompleta(texto: str) -> bool:
    """A frase parou no meio ("me fala sobre o")?"""
    return bool(_INCOMPLETA.search((texto or "").strip()))


def tem_chamado(texto: str) -> tuple[bool, str]:
    """("JARVIS, toca X") -> (True, "toca X")."""
    m = _WAKE.match(texto or "")
    if not m:
        return False, ""
    return True, texto[m.end():].strip(" ,.!?")


def _wav(x: np.ndarray) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return b.getvalue()


def tocar_wav(dados: bytes) -> None:
    """Toca pela saida padrao (PipeWire), sem depender da janela.
    Por arquivo: "pw-play -" (stdin) retorna sem tocar nada (medido: 0,6 s
    para um audio de 2,3 s) -- a voz sem janela saia muda."""
    import tempfile
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as f:
            f.write(dados)
            f.flush()
            r = subprocess.run(["pw-play", f.name], timeout=120, capture_output=True, text=True)
            if r.returncode != 0:
                log.warning("[ESCUTA] pw-play falhou (%s): %s", r.returncode, r.stderr[:120])
    except Exception as e:
        log.warning("[ESCUTA] nao consegui tocar o audio: %s", e)


def bipe_wav() -> bytes:
    t = np.arange(int(SR * 0.09)) / SR
    env = np.minimum(1, np.minimum(t / 0.01, (0.09 - t) / 0.02))
    a = 0.18 * np.sin(2 * np.pi * 880 * t) * env
    b = 0.18 * np.sin(2 * np.pi * 1320 * t) * env
    return _wav(np.concatenate([a, b]).astype(np.float32))


class Segmentador:
    """Corta o audio continuo em trechos de fala (energia vs piso de ruido)."""

    def __init__(self):
        self.hist: list[float] = []
        self.piso = 0.003
        self.buf: list[np.ndarray] = []
        self.pre: list[np.ndarray] = []
        self.falando = False
        self.seguidos = 0
        self.silencio = 0.0
        self.dur = 0.0

    def bloco(self, x: np.ndarray) -> np.ndarray | None:
        """Recebe 30 ms; devolve um trecho de fala completo quando termina."""
        rms = float(np.sqrt(np.mean(x * x)) + 1e-9)
        self.hist.append(rms)
        if len(self.hist) > 100:          # ~3 s
            self.hist.pop(0)
        if len(self.hist) >= 10:
            self.piso = max(sorted(self.hist)[len(self.hist) // 5], 0.0008)
        dt = len(x) / SR
        # 2,0x o piso: o microfone cru (sem a supressao do Chrome) tem piso alto
        # (~0,018 medido neste notebook) e 2,5x perdia voz mais baixa.
        acima = rms > max(self.piso * 2.0, 0.004)

        if not self.falando:
            self.pre.append(x)
            if len(self.pre) > int(PRE_ROLL_S / dt):
                self.pre.pop(0)
            self.seguidos = self.seguidos + 1 if acima else 0
            if self.seguidos >= 4:        # ~120 ms seguidos acima do ruido
                self.falando, self.buf, self.dur, self.silencio = True, list(self.pre), len(self.pre) * dt, 0.0
                self.pre = []
            return None

        self.buf.append(x)
        self.dur += dt
        self.silencio = 0.0 if acima else self.silencio + dt
        if self.silencio >= PAUSA_FIM_S or self.dur >= MAX_S:
            trecho = np.concatenate(self.buf)
            self.falando, self.buf, self.seguidos = False, [], 0
            return trecho if self.dur - self.silencio >= FALA_MIN_S else None
        return None


class EscutaLocal:
    def __init__(self, loop: asyncio.AbstractEventLoop, entregar):
        """entregar(cmd: str) -> coroutine: executa o comando (janela ou backend)."""
        self.loop = loop
        self.entregar = entregar
        self.ativo = False
        self.armado_ate = 0.0
        self.pausado_ate = 0.0   # a janela esta gravando (Super+J): nao duplica
        # (trecho, hora em que terminou) para saber se caiu sobre a voz do JARVIS
        self.fila: "asyncio.Queue[tuple[np.ndarray, float]]" = asyncio.Queue()
        self.ultimo_texto = ""
        self.voz_desde = 0.0     # intervalo em que o proprio JARVIS esta falando
        self.voz_ate = 0.0

    def pausar(self, s: float) -> None:
        self.pausado_ate = max(self.pausado_ate, time.time() + s)

    def voz(self, estado: str) -> None:
        """Aviso da fala do JARVIS: 'tocando' (comecou) ou 'fim'/'erro'/'bloqueado'."""
        agora = time.time()
        if estado == "tocando":
            if agora >= self.voz_ate:
                self.voz_desde = agora
            self.voz_ate = agora + VOZ_MAX_S
        elif estado in ("fim", "erro", "bloqueado"):
            self.voz_ate = min(self.voz_ate, agora + ECO_S)

    def sobre_a_voz(self, inicio: float, fim: float) -> bool:
        """O trecho [inicio, fim] cruzou a fala do JARVIS?"""
        return inicio < self.voz_ate and fim > self.voz_desde

    # thread do microfone -> fila do asyncio
    def _captura(self):
        import sounddevice as sd
        seg = Segmentador()

        def cb(indata, frames, t, status):
            trecho = seg.bloco(indata[:, 0].copy())
            if trecho is not None:
                self.loop.call_soon_threadsafe(self.fila.put_nowait, (trecho, time.time()))

        with sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCO, callback=cb):
            log.info("[ESCUTA] microfone aberto: diga \"JARVIS\" (100% local)")
            while self.ativo:
                time.sleep(0.2)

    async def _executar(self, cmd: str) -> None:
        log.info("[ESCUTA] comando: %s", cmd)
        try:
            await self.entregar(cmd)
        except Exception as e:
            log.warning("[ESCUTA] falha ao executar %r: %s", cmd, e)

    async def rodar(self):
        from voice_v2.stt_precise import transcrever
        self.ativo = True
        threading.Thread(target=self._captura, name="escuta-local", daemon=True).start()
        pendente, pendente_ate = "", 0.0
        while self.ativo:
            if pendente:
                try:
                    trecho, fim = await asyncio.wait_for(self.fila.get(), max(0.05, pendente_ate - time.time()))
                except asyncio.TimeoutError:
                    # nao veio continuacao: executa o que foi dito
                    cmd, pendente = pendente, ""
                    await self._executar(cmd)
                    continue
            else:
                trecho, fim = await self.fila.get()
            if time.time() < self.pausado_ate:
                continue
            # o trecho termina com PAUSA_FIM_S de silencio: a fala acabou antes
            inicio = fim - len(trecho) / SR
            sobre_voz = self.sobre_a_voz(inicio, max(inicio, fim - PAUSA_FIM_S))
            armado = time.time() < self.armado_ate
            res = await asyncio.to_thread(transcrever, _wav(trecho), True, armado)
            if not res.get("accepted"):
                log.info("[ESCUTA] fala de %.1fs ignorada (%s)", len(trecho) / SR, res.get("reason"))
                continue
            texto = res["text"]
            if (res.get("confidence") or 0) < CONF_MIN:
                log.info("[ESCUTA] fala de %.1fs com confianca baixa (%.0f%%), ignorada",
                         len(trecho) / SR, 100 * (res.get("confidence") or 0))
                continue
            if sobre_voz:
                chamado, cmd = tem_chamado(texto)
                if chamado and _PARAR.fullmatch(cmd or ""):
                    pendente = ""
                    await self._executar(cmd)
                else:
                    # a propria voz do JARVIS (ou alguem falando por cima): nunca o texto no log
                    log.info("[ESCUTA] fala de %.1fs durante a voz do JARVIS (ignorada)", len(trecho) / SR)
                continue
            if pendente:
                # continuacao da frase anterior: nao precisa dizer "JARVIS" de novo
                cmd = f"{pendente} {texto.strip(' ,.!?')}".strip()
                if incompleta(cmd) and len(cmd) < 400:
                    pendente, pendente_ate = cmd, time.time() + CONTINUA_S
                    continue
                pendente = ""
                await self._executar(cmd)
                continue
            chamado, cmd = tem_chamado(texto)
            if not chamado and not armado:
                # conversa ambiente / TV: registra so que houve fala, nunca o texto
                log.info("[ESCUTA] fala de %.1fs sem \"JARVIS\" (ignorada)", len(trecho) / SR)
                continue
            if chamado and not cmd:
                self.armado_ate = time.time() + JANELA_COMANDO_S
                log.info("[ESCUTA] chamado — aguardando o comando")
                await asyncio.to_thread(tocar_wav, bipe_wav())
                continue
            self.armado_ate = 0.0
            cmd = cmd or texto.strip(" ,.!?")
            if incompleta(texto):
                log.info("[ESCUTA] frase parou no meio, aguardando a continuacao")
                pendente, pendente_ate = cmd, time.time() + CONTINUA_S
                continue
            log.info("[ESCUTA] confianca %.0f%%", 100 * (res.get("confidence") or 0))
            await self._executar(cmd)

    def parar(self):
        self.ativo = False


_instancia: EscutaLocal | None = None


def instancia() -> EscutaLocal | None:
    return _instancia


def iniciar(loop: asyncio.AbstractEventLoop, entregar) -> EscutaLocal:
    global _instancia
    _instancia = EscutaLocal(loop, entregar)
    loop.create_task(_instancia.rodar())
    return _instancia
