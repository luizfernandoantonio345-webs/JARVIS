"""Escuta local da palavra "Sexta-Feira": 100% no PC, sem o Chrome/Google.

Antes o "Sexta-Feira" falado dependia do reconhecimento do Chrome (o audio ia para
o Google) e so funcionava com a janela aberta. O modelo pronto "hey jarvis"
do openWakeWord foi testado nos audios reais do dono e nao serve (notas
0,00-0,41 para "Sexta-Feira" com sotaque brasileiro). O Whisper acerta.

Como funciona (barato: o Whisper so roda quando alguem fala):
  1. microfone continuo, 16 kHz, blocos de 30 ms;
  2. detector de fala por energia com piso de ruido adaptativo (percentil);
  3. trecho de fala terminado (pausa de 1,1 s) -> Whisper na GPU (~0,2 s),
     com os mesmos filtros de ruido/eco/confianca do stt_precise. Com 0,45 s
     de pausa o Whisper ja adianta uma previa: se a pessoa nao voltar a falar,
     ela e o resultado, e "Sexta-Feira, pausa" ou uma pergunta completa nao esperam
     a pausa inteira (ver pausa_para);
     Com musica ou ventilador a energia nunca cai: a cada 0,4 s o detector de voz
     humana (Silero, CPU) diz onde a fala acabou de verdade (ver `fala_ate`).
  4. comeca com "Sexta-Feira"?  "Sexta-Feira, toca X" -> comando X;
                            so "Sexta-Feira" -> bipe e o proximo trecho e o comando.
  5. entrega: com a janela aberta, a janela executa e fala (mesmo caminho do
     Super+J); sem janela, o backend executa e fala pela caixa de som.
  6. enquanto a propria Sexta-Feira fala, o microfone ouve a voz dele: o que foi
     dito por cima da fala dele so vale se for "Sexta-Feira, para". Sem isso uma
     resposta com "Sexta-Feira" no meio virava comando dele mesmo.
  7. conversa continua: depois da resposta falada, por alguns segundos, a frase
     vale sem o nome se parecer dirigida a ela (extras/conversa_continua).
  8. com a voz do dono cadastrada (extras/voz_do_dono), outra voz nao entra na
     conversa sem o nome nem pede ou aprova o que exige confirmacao.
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
from typing import NamedTuple

import numpy as np

from core.identidade import FRIDAY, JARVIS, chamado, sem_repetir, so_o_nome
from extras import conversa_continua, voz_do_dono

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
# Pausa em que o Whisper adianta a transcricao (so com ele na GPU).
PREVIA_S = _env_s("JARVIS_PREVIA_S", 0.45)
# Pergunta completa ("... Python?") encerra antes da pausa inteira.
PAUSA_PERGUNTA_S = _env_s("JARVIS_PAUSA_PERGUNTA_S", 0.8)
CONF_ANTECIPA = 0.6
MAX_S = 20.0
# Com som de fundo, de quanto em quanto tempo conferir se ainda ha voz, e em quanto audio.
VIGIA_S = 0.4
VIGIA_AUDIO_S = 5.0
SEM_VOZ_S = 1.8             # barulho sem voz nenhuma: larga o trecho
# Frase que termina em "e", "que", "para"... nao acabou: espera a continuacao.
CONTINUA_S = _env_s("JARVIS_CONTINUA_S", 2.5)
JANELA_COMANDO_S = 7.0      # depois de so "Sexta-Feira"
PRE_ROLL_S = 0.4
# O trecho traz o pre-roll: a voz comeca ~0,28 s depois do inicio dele.
INICIO_FALA_S = PRE_ROLL_S - 0.12
# Microfone aberto o tempo todo ouve TV/conversa: abaixo disso o Whisper
# inventa ("Sexta-Feira, VESHO, VIAMOIRO" a 43% virou comando no teste real).
CONF_MIN = 0.5
# Depois do fim da fala da Sexta-Feira: eco da sala e o atraso do aviso da janela.
ECO_S = 0.4
# Teto da fala, caso o aviso de fim nunca chegue (janela fechada no meio).
VOZ_MAX_S = 60.0
_PARAR = re.compile(r"(para|pare|parar|chega|silencio|silêncio|cala a boca|cala|stop|cancela)\W*", re.I)

_WAKE = re.compile(rf"^\W*(?:(?:ei|hey|oi|ok)\W+)?({FRIDAY}|{JARVIS})\b\W*", re.I)


_INCOMPLETA = re.compile(
    r"(?:\b(?:e|mas|que|de|do|da|dos|das|para|pra|pro|com|o|a|os|as|um|uma|porque|por|então|entao|ou|se|"
    r"quando|como|no|na|nos|nas|em|sobre|qual|quais|quem|onde|tipo|tambem|também|até|ate|sem|ao|à)|,|\.\.\.|…)"
    r"\W*$", re.I)


def incompleta(texto: str) -> bool:
    """A frase parou no meio ("me fala sobre o")?"""
    return bool(_INCOMPLETA.search((texto or "").strip()))


def tem_chamado(texto: str) -> tuple[bool, str]:
    """("Sexta-Feira, toca X") -> (True, "toca X")."""
    texto = chamado(texto or "")
    if so_o_nome(texto):
        return True, ""
    m = _WAKE.match(texto)
    if not m:
        return False, ""
    return True, texto[m.end():].strip(" ,.!?")


def _comando_fechado(cmd: str) -> bool:
    """Ordem que nao tem continuacao ("pausa", "proxima musica", "volume 30").
    "aumenta o volume" fica fora: pode vir "... para 80"."""
    if _PARAR.fullmatch(cmd):
        return True
    from services import command_agent as ca
    t = ca._norm(cmd).strip(" ,.!?")
    vol = ca._r_volume(t) or {}
    return bool(ca._r_midia(t)) or "nivel" in vol or "mudo" in vol


def pausa_para(res: dict, armado: bool) -> float:
    """Quanto silencio encerra a fala, pelo que a previa ja entendeu.
    Na duvida, a pausa inteira: cortar a frase e pior que esperar."""
    if not res.get("accepted") or (res.get("confidence") or 0) < CONF_ANTECIPA:
        return PAUSA_FIM_S
    texto = res.get("text") or ""
    chamado, cmd = tem_chamado(texto)
    if not chamado and not armado:
        return PAUSA_FIM_S
    if chamado and not cmd:                       # so "Sexta-Feira": bipe logo
        return min(PREVIA_S, PAUSA_FIM_S)
    cmd = cmd or texto.strip(" ,.!?")
    if _comando_fechado(cmd):                     # antes: "para" tambem e preposicao
        return min(PREVIA_S, PAUSA_FIM_S)
    if incompleta(texto):
        return PAUSA_FIM_S
    if texto.rstrip().endswith("?"):
        return min(PAUSA_PERGUNTA_S, PAUSA_FIM_S)
    return PAUSA_FIM_S


# "diga: Sexta-Feira, autorizo" e fala da propria assistente: nunca vale por cima dela.
_AUTORIZA = re.compile(r"\b(autoriz|confirm|pode executar)", re.I)


def _lista(t: str) -> list[str]:
    return re.findall(r"\w+", (t or "").lower())


def _palavras(t: str) -> set[str]:
    return set(_lista(t))


class Trecho(NamedTuple):
    """Uma fala pronta para transcrever."""
    audio: np.ndarray
    fim: float                       # hora em que o trecho foi entregue
    silencio: float | None = None    # pausa no fim do audio (None = PAUSA_FIM_S)
    pausa_id: int = -1               # pausa que encerrou a fala (acha a previa)
    inicio_id: int = -1              # pausa_id de quando a fala comecou


def _wav(x: np.ndarray) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return b.getvalue()


_tocando: subprocess.Popen | None = None


def parar_wav() -> None:
    """Corta no meio o que tocar_wav esta tocando."""
    p = _tocando
    if p and p.poll() is None:
        p.terminate()


def tocar_wav(dados: bytes) -> None:
    """Toca pela saida padrao (PipeWire), sem depender da janela.
    Por arquivo: "pw-play -" (stdin) retorna sem tocar nada (medido: 0,6 s
    para um audio de 2,3 s) -- a voz sem janela saia muda."""
    global _tocando
    import tempfile
    if _instancia:
        _instancia.som_ate = float("inf")
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as f:
            f.write(dados)
            f.flush()
            p = _tocando = subprocess.Popen(["pw-play", f.name], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            try:
                erro = p.communicate(timeout=120)[1] or ""
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()
                raise
            if p.returncode > 0:                  # negativo = parar_wav()
                log.warning("[ESCUTA] pw-play falhou (%s): %s", p.returncode, erro[:120])
    except Exception as e:
        log.warning("[ESCUTA] nao consegui tocar o audio: %s", e)
    finally:
        _tocando = None
        if _instancia:
            _instancia.som_ate = time.time() + ECO_S


def bipe_wav() -> bytes:
    t = np.arange(int(SR * 0.09)) / SR
    env = np.minimum(1, np.minimum(t / 0.01, (0.09 - t) / 0.02))
    a = 0.18 * np.sin(2 * np.pi * 880 * t) * env
    b = 0.18 * np.sin(2 * np.pi * 1320 * t) * env
    return _wav(np.concatenate([a, b]).astype(np.float32))


def fala_ate(x: np.ndarray) -> float | None:
    """Em que segundo de `x` acaba a ultima voz humana. 0 = nenhuma; None = sem detector."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        from voice_v2.stt_precise import VAD_LIMIAR_ESPERANDO
        ts = get_speech_timestamps(x, VadOptions(threshold=VAD_LIMIAR_ESPERANDO, min_silence_duration_ms=300, speech_pad_ms=0))
        return ts[-1]["end"] / SR if ts else 0.0
    except Exception as e:
        log.debug("[ESCUTA] detector de voz: %s", e)
        return None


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
        self.pausa_id = 0        # muda a cada pausa: previa de outra pausa nao vale
        self.inicio_id = 0
        self.previa: tuple[int, np.ndarray] | None = None
        self.encerrou = 0.0      # silencio no fim do ultimo trecho devolvido
        self._antecipada = (-1, 0.0)
        self.fala_id = 0         # muda a cada trecho novo
        self.vigia: tuple[int, np.ndarray] | None = None
        self._vigiado = 0.0
        self._voz: tuple[int, float] | None = None      # (fala, silencio de voz ja confirmado)
        self._teve_voz = False
        self._fechar = -1

    def ouvi(self, fala_id: int, ate: float | None, total: float) -> None:
        """O detector ouviu `total` segundos e a voz acabou em `ate`. De outra thread. Conta
        so o silencio que ele confirmou: com o PC ocupado a resposta atrasa, e supor o
        resto cortaria a frase no meio."""
        if ate is None or fala_id != self.fala_id:
            return
        if ate:
            self._teve_voz = True
        self._voz = (fala_id, total - ate)

    def encerrar(self, fala_id: int) -> None:
        """A frase ja foi entendida e nao muda mais: fecha sem esperar o silencio."""
        self._fechar = fala_id

    def antecipar(self, pausa_id: int, pausa_s: float) -> None:
        """A previa da pausa `pausa_id` diz quanto silencio basta. Chamado de
        outra thread: o id vai junto, e uma pausa que ja acabou e ignorada."""
        self._antecipada = (pausa_id, pausa_s)

    def _pausa_fim(self) -> float:
        pid, s = self._antecipada
        return min(s, PAUSA_FIM_S) if pid == self.pausa_id else PAUSA_FIM_S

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
                self.inicio_id = self.pausa_id
                self.fala_id += 1
                self._vigiado, self._voz, self._teve_voz = 0.0, None, False
            return None

        self.buf.append(x)
        self.dur += dt
        if acima:
            if self.silencio:
                self.pausa_id += 1
            self.silencio = 0.0
        else:
            antes, self.silencio = self.silencio, self.silencio + dt
            if antes < PREVIA_S <= self.silencio and self.dur - self.silencio >= FALA_MIN_S:
                self.previa = (self.pausa_id, np.concatenate(self.buf))
        if self.dur - self._vigiado >= VIGIA_S:
            self._vigiado = self.dur
            self.vigia = (self.fala_id, np.concatenate(self.buf[-int(VIGIA_AUDIO_S / dt):]))
        calado = self.silencio
        if self._voz and self._voz[0] == self.fala_id:
            if not self._teve_voz and self.dur >= SEM_VOZ_S:       # so barulho: a proxima fala comeca limpa
                self.pre = self.buf[-int(PRE_ROLL_S / dt):]
                self.falando, self.buf, self.seguidos = False, [], 0
                return None
            if self._teve_voz:
                calado = max(calado, self._voz[1])
        if calado >= self._pausa_fim() or self.dur >= MAX_S or self._fechar == self.fala_id:
            trecho = np.concatenate(self.buf)
            self.falando, self.buf, self.seguidos = False, [], 0
            self.encerrou = calado
            return trecho if self.dur - calado >= FALA_MIN_S else None
        return None


class EscutaLocal:
    def __init__(self, loop: asyncio.AbstractEventLoop, entregar):
        """entregar(cmd: str) -> coroutine: executa o comando (janela ou backend)."""
        self.loop = loop
        self.entregar = entregar
        self.ativo = False
        self.armado_ate = 0.0
        self.pausado_ate = 0.0   # a janela esta gravando (Super+J): nao duplica
        # Trecho: a hora em que terminou diz se caiu sobre a voz da Sexta-Feira
        self.fila: "asyncio.Queue[Trecho]" = asyncio.Queue()
        self._previa: tuple[int, asyncio.Task] | None = None
        self._vigia: asyncio.Task | None = None
        self._dito: tuple[int, str, float] = (-1, "", 0.0)    # (fala, texto da previa, quando)
        self._chamado_em = -1    # pausa em que uma previa ouviu "Sexta-Feira"
        self.voz_texto = ""      # o que ela esta dizendo
        self.ultimo_texto = ""
        self.voz_desde = 0.0     # intervalo em que a propria Sexta-Feira esta falando
        self.voz_ate = 0.0
        self.so_sim_ate = 0.0    # perguntou "o senhor disse ...?": sem o nome, so sim ou nao
        self.seg: Segmentador | None = None
        self.som_ate = 0.0       # som pela caixa (aviso sem janela), que voz() nao ve
        self.conversa = conversa_continua.Conversa()
        self._locutor: asyncio.Task | None = None    # de quem e a ultima fala

    def pausar(self, s: float) -> None:
        self.pausado_ate = max(self.pausado_ate, time.time() + s)

    def voz(self, estado: str, texto: str = "") -> None:
        """Aviso da fala da Sexta-Feira: 'tocando' (comecou) ou 'fim'/'erro'/'bloqueado'."""
        agora = time.time()
        if estado == "tocando":
            if agora >= self.voz_ate:
                self.voz_desde, self.voz_texto = agora, ""
            self.voz_texto += " " + texto
            self.voz_ate = agora + VOZ_MAX_S
        elif estado in ("fim", "erro", "bloqueado"):
            self.voz_ate = min(self.voz_ate, agora + ECO_S)

    def sobre_a_voz(self, inicio: float, fim: float) -> bool:
        """O trecho [inicio, fim] cruzou a fala da Sexta-Feira?"""
        return inicio < self.voz_ate and fim > self.voz_desde

    def _em_conversa(self, inicio: float) -> bool:
        """O trecho dispensa o nome? So se a fala comecou dentro da janela e depois
        de todo som da Sexta-Feira: a voz dela nunca responde a ela mesma."""
        fala = inicio + INICIO_FALA_S
        return (fala >= max(self.voz_ate, self.som_ate) and time.time() >= self.so_sim_ate
                and self.conversa.vale(fala))

    def _propria_voz(self, cmd: str) -> bool:
        """O microfone ouviu a propria assistente? Sem saber o que ela dizia, sim."""
        p = _palavras(cmd)
        if _AUTORIZA.search(cmd) or not p or not self.voz_texto.strip():
            return True
        return len(p & _palavras(self.voz_texto)) / len(p) >= 0.5

    def _chamou_antes(self, inicio_id: int, pausa_id: int) -> bool:
        """"Sexta-Feira. O que e Python?": o Whisper ouviu o nome na previa e o perdeu
        na transcricao inteira. O chamado desta mesma fala continua valendo."""
        return 0 <= inicio_id <= self._chamado_em <= pausa_id

    # thread do microfone -> fila do asyncio
    def _captura(self):
        import sounddevice as sd
        seg = self.seg = Segmentador()

        def cb(indata, frames, t, status):
            trecho = seg.bloco(indata[:, 0].copy())
            if seg.previa is not None:
                previa, seg.previa = seg.previa, None
                if trecho is None:
                    self.loop.call_soon_threadsafe(self.adiantar, seg, *previa)
            if seg.vigia is not None:
                vigia, seg.vigia = seg.vigia, None
                if trecho is None:
                    self.loop.call_soon_threadsafe(self.vigiar, seg, *vigia)
            if trecho is not None:
                self.loop.call_soon_threadsafe(
                    self.fila.put_nowait, Trecho(trecho, time.time(), seg.encerrou, seg.pausa_id, seg.inicio_id))
                seg.pausa_id += 1

        with sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCO, callback=cb):
            log.info("[ESCUTA] microfone aberto: diga \"Sexta-Feira\" (100% local)")
            while self.ativo:
                time.sleep(0.2)

    def vigiar(self, seg: Segmentador, fala_id: int, audio: np.ndarray) -> None:
        """Som de fundo (musica, ventilador) nao deixa a energia cair, e ela esperava os
        20 s do limite. Quem diz se ainda ha alguem falando e o detector de voz."""
        if self._vigia and not self._vigia.done():
            return

        async def _rodar():
            seg.ouvi(fala_id, await asyncio.to_thread(fala_ate, audio), len(audio) / SR)
        self._vigia = self.loop.create_task(_rodar())

    def _frase_firme(self, fala_id: int, res: dict) -> bool:
        """Duas previas seguidas da mesma fala iguais, com o nome e um pedido inteiro: e
        isso, mesmo com alguem cantando ao fundo."""
        texto = res.get("text") or ""
        chamado, cmd = tem_chamado(texto)
        if not (res.get("accepted") and chamado and cmd and (res.get("confidence") or 0) >= CONF_ANTECIPA) or incompleta(texto):
            return False
        antes, self._dito = self._dito, (fala_id, " ".join(_lista(texto)), time.time())
        return antes[0] == fala_id and antes[1] == self._dito[1] and self._dito[2] - antes[2] >= 0.8

    def adiantar(self, seg: Segmentador, pausa_id: int, audio: np.ndarray) -> None:
        """Transcreve durante a pausa. Uma por vez, e so com o Whisper na GPU."""
        from voice_v2 import stt_precise
        if (self._previa and not self._previa[1].done()) or time.time() < self.pausado_ate:
            return
        if not stt_precise.rapido():
            return
        armado = time.time() < self.armado_ate
        inicio_id, fala_id = seg.inicio_id, seg.fala_id
        conversa = self._em_conversa(time.time() - len(audio) / SR)

        async def _rodar():
            res = await asyncio.to_thread(stt_precise.transcrever, _wav(audio), True, armado, False)
            if (res.get("accepted") and (res.get("confidence") or 0) >= CONF_MIN
                    and tem_chamado(res.get("text", ""))[0]):
                self._chamado_em = pausa_id
            if self._frase_firme(fala_id, res):
                seg.encerrar(fala_id)
            seg.antecipar(pausa_id, pausa_para(res, armado or conversa or self._chamou_antes(inicio_id, pausa_id)))
            return res, armado
        self._previa = (pausa_id, self.loop.create_task(_rodar()))

    async def _transcrever(self, t: Trecho, armado: bool) -> dict:
        """A previa, se foi feita nesta mesma pausa; senao transcreve agora."""
        from voice_v2 import stt_precise
        if self._previa and self._previa[0] == t.pausa_id:
            _, tarefa = self._previa
            self._previa = None
            try:
                res, com_armado = await tarefa
                if com_armado == armado:
                    return await asyncio.to_thread(self._aproveitar, _wav(t.audio), res, armado)
            except Exception as e:
                log.debug("[ESCUTA] previa falhou, transcrevendo de novo: %s", e)
        return await asyncio.to_thread(stt_precise.transcrever, _wav(t.audio), True, armado)

    @staticmethod
    def _aproveitar(dados: bytes, res: dict, armado: bool) -> dict:
        from voice_v2 import stt_precise
        res = stt_precise.melhorar(dados, res, armado)
        stt_precise._guardar_clipe(dados, res)
        stt_precise.registrar(res, armado)
        return res

    async def _mal_ouvido(self, texto: str, sobre_voz: bool) -> bool:
        """Chamou a Sexta-Feira, mas a confianca e baixa. Acao: pergunta antes de agir.
        True = tratado; False = ignora (TV, conversa, frase sem pedido)."""
        chamado, cmd = tem_chamado(texto)
        if not chamado or not cmd:
            return False
        if _PARAR.fullmatch(cmd):                 # calar a voz nunca espera confirmacao
            if sobre_voz:
                await self._executar(cmd)
            return sobre_voz
        if sobre_voz or incompleta(texto):
            return False
        from extras import escuta_melhor
        if not await asyncio.to_thread(escuta_melhor.duvidar, cmd):
            return False
        self.conversa.chamou()
        t0 = time.time()
        await self._executar(cmd)                 # a conversa responde com a pergunta
        if self.voz_desde >= t0:
            # sem janela, a pergunta saiu por aqui e a resposta tambem vem por aqui;
            # com janela, quem ouve o "sim" e ela
            self.armado_ate = self.so_sim_ate = max(self.voz_ate, time.time()) + JANELA_COMANDO_S
        return True

    def _ouvir_quem(self, audio: np.ndarray) -> None:
        """Confere a voz junto com a transcricao: quando ela acaba, isto ja acabou."""
        self._locutor = (self.loop.create_task(asyncio.to_thread(voz_do_dono.conferir, audio))
                         if voz_do_dono.cadastrado() else None)

    async def _estranho(self) -> bool:
        v = await self._locutor if self._locutor else None
        return v is not None and v.quem == "outra"

    async def _permitido(self, cmd: str) -> str:
        """O comando, ou "" se exige o dono e a voz nao e a dele (ela ja explicou)."""
        if not self._locutor:
            return cmd
        try:
            tipo = voz_do_dono.sensivel(cmd)
            if not tipo:
                return cmd
            cmd_ok, recusa = voz_do_dono.decidir(cmd, tipo, await self._locutor)
        except Exception as e:
            log.warning("[ESCUTA] nao conferi a voz: %s", e)
            return cmd
        if recusa:
            await self._dizer(recusa)
        return cmd_ok

    async def _dizer(self, texto: str) -> None:
        """Fala daqui mesmo: na janela, se aberta; senao na caixa de som. Sem a
        notificacao no celular que extras.avisar manda."""
        try:
            import main
            if await main.manager.enviar_locais(main.speaking_msg(texto)):
                return
            from routes.jarvis_tts import sintetizar_wav
            if (audio := await sintetizar_wav(texto)):
                self.voz("tocando", texto)
                try:
                    await asyncio.to_thread(tocar_wav, audio)
                finally:
                    self.voz("fim")
        except Exception as e:
            log.warning("[ESCUTA] nao consegui falar: %s", e)

    async def _cadastrar(self, t: Trecho, inicio: float) -> None:
        """As frases do "aprende a minha voz" nao sao comandos."""
        if inicio + INICIO_FALA_S < max(self.voz_ate, self.som_ate):
            return                                # a voz dela nunca entra no cadastro
        res = await self._transcrever(t, True)
        if res.get("text") and (msg := await asyncio.to_thread(
                voz_do_dono.receber, t.audio, res["text"], inicio + INICIO_FALA_S)):
            await self._dizer(msg)

    async def _executar(self, cmd: str) -> None:
        cmd = sem_repetir(cmd)
        if not (cmd := await self._permitido(cmd)):
            return
        log.info("[ESCUTA] comando: %s", cmd)
        self.conversa.entregou()
        t0 = time.time()
        try:
            await self.entregar(cmd)
        except Exception as e:
            log.warning("[ESCUTA] falha ao executar %r: %s", cmd, e)
        if self.voz_desde >= t0 and self.voz_ate <= time.time() + ECO_S:
            self.conversa.abrir()     # sem janela: a resposta ja saiu por aqui, inteira

    async def rodar(self):
        self.ativo = True
        threading.Thread(target=self._captura, name="escuta-local", daemon=True).start()
        pendente, pendente_ate = "", 0.0
        while self.ativo:
            if pendente:
                try:
                    t = Trecho(*await asyncio.wait_for(self.fila.get(), max(0.05, pendente_ate - time.time())))
                except asyncio.TimeoutError:
                    # nao veio continuacao: executa o que foi dito
                    cmd, pendente = pendente, ""
                    await self._executar(cmd)
                    continue
            else:
                t = Trecho(*await self.fila.get())
            trecho, fim = t.audio, t.fim
            if time.time() < self.pausado_ate:
                continue
            # o trecho termina com a pausa que o encerrou: a fala acabou antes
            silencio = PAUSA_FIM_S if t.silencio is None else t.silencio
            inicio = fim - len(trecho) / SR
            sobre_voz = self.sobre_a_voz(inicio, max(inicio, fim - silencio))
            if voz_do_dono.cadastrando():
                pendente = ""
                try:
                    await self._cadastrar(t, inicio)
                except Exception as e:
                    log.warning("[ESCUTA] cadastro da voz: %s", e)
                continue
            armado = time.time() < self.armado_ate
            conversa = self._em_conversa(inicio)
            self._ouvir_quem(trecho)
            res = await self._transcrever(t, armado)
            if not res.get("accepted"):
                log.info("[ESCUTA] fala de %.1fs ignorada (%s)", len(trecho) / SR, res.get("reason"))
                continue
            texto = res["text"]
            if (res.get("confidence") or 0) < CONF_MIN:
                if await self._mal_ouvido(texto, sobre_voz):
                    continue
                log.info("[ESCUTA] fala de %.1fs com confianca baixa (%.0f%%), ignorada",
                         len(trecho) / SR, 100 * (res.get("confidence") or 0))
                continue
            if not tem_chamado(texto)[0] and self._chamou_antes(t.inicio_id, t.pausa_id):
                texto = f"Sexta-Feira, {texto}"
            if tem_chamado(texto)[0] and not (sobre_voz and self._propria_voz(tem_chamado(texto)[1])):
                self.conversa.chamou()
            if sobre_voz and not conversa:
                chamado, cmd = tem_chamado(texto)
                if chamado and _PARAR.fullmatch(cmd or ""):
                    pendente = ""
                    self.conversa.encerrar()
                    await self._executar(cmd)
                    continue
                if not (chamado and cmd) or self._propria_voz(cmd):
                    # a propria voz (ou alguem falando por cima): nunca o texto no log
                    log.info("[ESCUTA] fala de %.1fs durante a voz da Sexta-Feira (ignorada)", len(trecho) / SR)
                    continue
                # chamou por cima da fala dela: e uma pergunta nova
            if pendente:
                # continuacao da frase anterior: nao precisa dizer "Sexta-Feira" de novo
                cmd = f"{pendente} {texto.strip(' ,.!?')}".strip()
                if incompleta(cmd) and len(cmd) < 400:
                    pendente, pendente_ate = cmd, time.time() + CONTINUA_S
                    continue
                pendente = ""
                await self._executar(cmd)
                continue
            chamado, cmd = tem_chamado(texto)
            if chamado and cmd and conversa_continua.encerra(cmd):
                self.conversa.encerrar()          # "Sexta-Feira, obrigado": responde e nao reabre
            if conversa and not chamado and not armado:
                if conversa_continua.encerra(texto):
                    self.conversa.encerrar()
                    log.info("[ESCUTA] conversa encerrada")
                    if not conversa_continua.recusa(texto, self.voz_texto):
                        continue
                    armado = True
                else:
                    armado = ((res.get("confidence") or 0) >= conversa_continua.CONF_MIN
                              and conversa_continua.dirigida(texto, self.voz_texto))
                if armado and await self._estranho():
                    armado = False
                    log.info("[ESCUTA] fala de %.1fs de outra voz (ignorada)", len(trecho) / SR)
            if armado and not chamado and time.time() < self.so_sim_ate:
                from extras import escuta_melhor
                armado = escuta_melhor.e_resposta(texto)
            if not chamado and not armado:
                # conversa ambiente / TV: registra so que houve fala, nunca o texto
                log.info("[ESCUTA] fala de %.1fs sem \"Sexta-Feira\" (ignorada)", len(trecho) / SR)
                continue
            if chamado and not cmd and armado and so_o_nome(texto):
                chamado, cmd = False, texto.strip(" ,.!?")      # "Que dia, senhor?" "Sexta-feira."
            if chamado and not cmd:
                self.armado_ate, self.so_sim_ate = time.time() + JANELA_COMANDO_S, 0.0
                log.info("[ESCUTA] chamado — aguardando o comando")
                await asyncio.to_thread(tocar_wav, bipe_wav())
                continue
            self.armado_ate = self.so_sim_ate = 0.0
            cmd = cmd or texto.strip(" ,.!?")
            if incompleta(texto) and not _comando_fechado(cmd):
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
