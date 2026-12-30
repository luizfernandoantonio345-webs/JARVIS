"""Transcricao precisa do comando de voz: ruido -> Whisper -> confianca.

O reconhecimento do Chrome nao aceita vocabulario e troca termos em ingles
por palavras parecidas ("o que e Python" virava "o que e pai"). Aqui o audio
do comando (gravado no navegador depois do "Friday") passa por:

  1. Filtro passa-alta (80 Hz): tira ronco de ventilador, vibracao, rede.
  2. Reducao de ruido por mascara espectral: o perfil do ruido e estimado nos
     trechos mais silenciosos do proprio audio e subtraido de cada frequencia.
     Reducao parcial (nao zera), para nao criar artefatos que confundem o
     Whisper.
  3. Whisper local (small, CPU int8) com VAD e um prompt de vocabulario
     (Python, GitHub, Spotify...), em portugues.
  4. Filtro de confianca: audio sem fala, transcricao de baixa probabilidade
     ou as "alucinacoes" classicas do Whisper em ruido ("Legendas pela
     comunidade Amara.org") sao recusados -> a Friday pede para repetir em
     vez de responder a outra coisa.

O navegador ja grava com noiseSuppression/echoCancellation do WebRTC; esta e
a segunda camada.
"""
from __future__ import annotations

import io
import logging
import math
import re
import threading
import time
import wave
from pathlib import Path

import numpy as np

log = logging.getLogger("jarvis.stt")

SR = 16000

VOCABULARIO = (
    # os dois nomes: so com "Friday" aqui, "JARVIS" virava "Javas" e "Jobs"
    "Friday, JARVIS, Luiz. Python, JavaScript, TypeScript, Node, React, GitHub, Git, "
    "Docker, Linux, Ubuntu, VS Code, API, Ollama, GPU, Spotify, YouTube, "
    "WhatsApp, Chrome, Gmail."
)
# NAO por palavras de comando aqui ("proxima musica, pausa"): em audio mudo o
# Whisper repete o prompt, e um silencio virou "Proxima musica, pausa." -> pausava.

# Frases que o Whisper inventa sobre silencio/ruido (treino com legendas).
_ALUCINACOES = re.compile(
    r"amara\.org|legendas? (pela|por)|obrigad[oa] por assistir|inscreva-se|"
    r"ative o sininho|deixe seu like|tchau,? tchau|^\W*(m+|h+m+|ah+|eh+)\W*$",
    re.I,
)

_PALAVRAS_VOCAB = None


def _palavras(t: str) -> list[str]:
    return re.findall(r"[a-zà-ú0-9]+", t.lower())


def _eco_do_vocabulario(texto: str) -> bool:
    """So palavras do prompt de vocabulario, ou a mesma palavra 3+ vezes."""
    global _PALAVRAS_VOCAB
    if _PALAVRAS_VOCAB is None:
        _PALAVRAS_VOCAB = set(_palavras(VOCABULARIO))
    p = _palavras(texto)
    if not p:
        return False
    if len(p) >= 2 and set(p) <= _PALAVRAS_VOCAB:
        return True
    from collections import Counter
    palavra, n = Counter(p).most_common(1)[0]
    return n >= 3 and n / len(p) >= 0.5


# Limiares de confianca (ajustados em teste com voz sintetica + ruido).
MIN_AVG_LOGPROB = -1.0     # ~exp(-1) = 37% de probabilidade media por token
MAX_NO_SPEECH = 0.6        # prob. do Whisper de que o trecho nao tem fala

_modelo = None
_lock = threading.Lock()


# Durante um trabalho de codigo (construtor/programador) o modelo de 7B com 8k
# de contexto precisa dos 6 GB inteiros: com o Whisper junto ele ficava 82% na
# GPU (medido em 29/11) e escrevia mais devagar. Enquanto isso a voz usa a
# copia do Whisper na CPU; llm_antes_do_whisper() devolve tudo no fim.
_so_cpu = False


def whisper_na_cpu() -> None:
    import gc
    global _modelo, _so_cpu
    with _lock:
        _so_cpu = True
        _modelo = None
        try:
            from voice_v2 import input as _vi
            _vi._whisper_model = None
        except Exception:
            pass
        gc.collect()


def _carregar():
    global _modelo
    if _so_cpu:
        return _modelo_cpu()
    with _lock:
        if _modelo is None:
            from voice_v2.input import _load_whisper
            _modelo = _load_whisper()
    return _modelo


def rapido() -> bool:
    """Whisper na GPU (~0,2 s por comando): da para transcrever durante a pausa.
    Na CPU (~1,6 s) a previa atrasaria a transcricao de verdade."""
    return not _so_cpu and getattr(getattr(_modelo, "model", None), "device", "") == "cuda"


def llm_antes_do_whisper(carregar_llm) -> None:
    """Recarrega o LLM com a GPU livre do Whisper e devolve o Whisper depois.

    Com o Whisper ja na GPU, o Ollama calcula a VRAM com folga e poe 13% do
    modelo de conversa na CPU (medido em 28/11 depois de construir um site).
    Transcricoes que chegarem no meio esperam pela trava (~10 s)."""
    import gc
    global _modelo, _so_cpu
    with _lock:
        _so_cpu = False
        _modelo = None
        try:  # o voice_v2.input guarda outra referencia: sem soltar as duas, a VRAM nao volta
            from voice_v2 import input as _vi
            _vi._whisper_model = None
        except Exception:
            pass
        gc.collect()
        try:
            carregar_llm()
        finally:
            from voice_v2.input import _load_whisper
            _modelo = _load_whisper()


def _esperar_llm_na_gpu(limite_s: float = 120.0) -> None:
    """O Whisper (GPU, ~450 MB) so sobe depois do LLM. Na ordem inversa o
    Ollama calcula a VRAM livre ja sem esses 450 MB e poe parte do modelo na
    CPU. Se o LLM nao estiver carregado, pede a carga (keep_alive infinito)."""
    try:
        import httpx
        from ai.client import carregar_modelo_sync, modelo_conversa, ollama_url
        modelo = modelo_conversa()
        carregar_modelo_sync()
        fim = time.time() + limite_s
        while time.time() < fim:
            ps = httpx.get(f"{ollama_url()}/api/ps", timeout=5).json().get("models", [])
            if any(m.get("name", "").startswith(modelo) for m in ps):
                return
            time.sleep(1)
    except Exception as e:
        log.warning("[STT] nao confirmei o LLM carregado antes do Whisper: %s", e)


def aquecer() -> None:
    """Carrega o modelo e o VAD em segundo plano: a primeira transcricao real
    levava ~4 s (carga preguicosa) contra ~1,7 s das seguintes."""
    def _rodar():
        try:   # importar o scipy leva ~0,9 s: caia no primeiro comando de voz
            reduzir_ruido(np.zeros(SR, dtype=np.float32) + 1e-4)
        except Exception as e:
            log.debug("[STT] aquecimento do filtro: %s", e)
        _esperar_llm_na_gpu()
        m = _carregar()
        if m is None:
            return
        t = np.arange(SR) / SR
        tom = (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        try:
            list(m.transcribe(tom, language="pt", vad_filter=True, beam_size=5)[0])
        except Exception as e:
            log.debug("[STT] aquecimento: %s", e)
    threading.Thread(target=_rodar, name="stt-warmup", daemon=True).start()


# ── Audio ─────────────────────────────────────────────────────────────────────

def ler_audio(dados: bytes) -> np.ndarray:
    """WAV PCM16 (o navegador envia 16 kHz mono) ou qualquer formato via av."""
    if dados[:4] == b"RIFF":
        with wave.open(io.BytesIO(dados)) as w:
            if w.getsampwidth() == 2:
                x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
                if w.getnchannels() > 1:
                    x = x.reshape(-1, w.getnchannels()).mean(axis=1)
                if w.getframerate() != SR:
                    x = _reamostrar(x, w.getframerate())
                return x
    import av
    with av.open(io.BytesIO(dados)) as c:
        r = av.AudioResampler(format="s16", layout="mono", rate=SR)
        pcm = b"".join(
            bytes(f.planes[0])[: f.samples * 2]
            for p in c.decode(c.streams.audio[0]) for f in r.resample(p)
        )
    return np.frombuffer(pcm, np.int16).astype(np.float32) / 32768


def _reamostrar(x: np.ndarray, sr: int) -> np.ndarray:
    from scipy.signal import resample_poly
    g = math.gcd(sr, SR)
    return resample_poly(x, SR // g, sr // g).astype(np.float32)


def reduzir_ruido(x: np.ndarray, reducao: float = 0.85) -> np.ndarray:
    """Passa-alta + mascara espectral com perfil de ruido do proprio audio."""
    from scipy.signal import butter, istft, sosfiltfilt, stft

    if len(x) < SR // 4:
        return x
    x = sosfiltfilt(butter(4, 80, "highpass", fs=SR, output="sos"), x).astype(np.float32)

    nper = 512
    _, _, Z = stft(x, fs=SR, nperseg=nper, noverlap=nper * 3 // 4)
    mag = np.abs(Z)
    energia = mag.sum(axis=0)
    # Perfil do ruido: 20% de quadros mais silenciosos (pausas entre palavras,
    # o comeco antes da fala). Mediana por frequencia, mais robusta que media.
    quietos = energia <= np.quantile(energia, 0.2)
    ruido = np.median(mag[:, quietos], axis=1, keepdims=True) + 1e-8

    # Mascara suave: ~1 onde o sinal passa bem do ruido, ~(1-reducao) onde e so ruido.
    snr = mag / (ruido * 1.5)
    mascara = np.clip((snr - 1.0) / 2.0, 0.0, 1.0)
    # Suaviza no tempo e na frequencia (evita "agua"/musical noise).
    from scipy.ndimage import uniform_filter
    mascara = uniform_filter(mascara, size=(3, 5))
    ganho = (1.0 - reducao) + reducao * mascara

    _, y = istft(Z * ganho, fs=SR, nperseg=nper, noverlap=nper * 3 // 4)
    y = y[: len(x)].astype(np.float32)
    pico = float(np.abs(y).max()) or 1.0
    return (y / pico * 0.9).astype(np.float32)


# ── Clipes para diagnostico ───────────────────────────────────────────────────

CLIPES_DIR = Path(__file__).resolve().parents[1] / "data" / "voice_clips"
MAX_CLIPES = 50


def _guardar_clipe(dados: bytes, res: dict) -> None:
    """Guarda os ultimos comandos (audio + o que foi entendido) SO neste PC,
    para medir a precisao com a voz real do dono. JARVIS_VOICE_CLIPS=0 desliga."""
    import json
    import os
    if os.getenv("JARVIS_VOICE_CLIPS", "1") == "0" or os.getenv("JARVIS_NO_DESKTOP") == "1":
        return
    # Ruido puro (a escuta continua manda ~5 por minuto) nao entra: empurrava
    # para fora, em 10 min, os clipes de fala que servem para medir a precisao.
    # Mas o que era esperado como fala e nao foi entendido, esse sim fica.
    if res.get("reason") in ("sem_fala", "sem_audio") and not res.get("text") and not res.get("esperando_fala"):
        return
    try:
        CLIPES_DIR.mkdir(parents=True, exist_ok=True)
        nome = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        (CLIPES_DIR / f"{nome}.wav").write_bytes(dados)
        (CLIPES_DIR / f"{nome}.json").write_text(json.dumps(res, ensure_ascii=False))
        antigos = sorted(CLIPES_DIR.glob("*.wav"))[:-MAX_CLIPES]
        for w in antigos:
            w.unlink(missing_ok=True)
            w.with_suffix(".json").unlink(missing_ok=True)
    except Exception as e:
        log.debug("[STT] clipe nao salvo: %s", e)


_modelo_cpu_cache = None


def _modelo_cpu():
    global _modelo_cpu_cache
    if _modelo_cpu_cache is None:
        import os
        from faster_whisper import WhisperModel
        _modelo_cpu_cache = WhisperModel("small", device="cpu", compute_type="int8",
                                         cpu_threads=min(8, os.cpu_count() or 4))
    return _modelo_cpu_cache


# Detector de fala (Silero) do Whisper: 0,5 e o padrao. Quando a fala e
# ESPERADA (depois do bipe do "Friday" ou com o botao do microfone apertado),
# 0,3: frase dita baixo logo apos o bipe era descartada como "sem fala" e o
# comando sumia. A protecao contra ruido continua na confianca do texto.
VAD_LIMIAR = 0.5
VAD_LIMIAR_ESPERANDO = 0.3


def _rodar_whisper(modelo, x, vad_limiar: float = VAD_LIMIAR):
    segs, _info = modelo.transcribe(
        x,
        language="pt",
        beam_size=5,
        initial_prompt=VOCABULARIO,
        condition_on_previous_text=False,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400, "speech_pad_ms": 200, "threshold": vad_limiar},
    )
    return segs


# ── Transcricao ───────────────────────────────────────────────────────────────

# Termos tecnicos que o Whisper escreve "como soa" em portugues. Visto no uso
# real: "o que e pai tom" (Python) virou uma explicacao inventada.
_TERMOS = [
    (r"\b(?:pai\s?tom|pai\s?ton|paito[nm]?|p[aá]iton|pyton|phyton)\b", "Python"),
    (r"\bjava\s+script\b", "JavaScript"),
    (r"\btype\s+script\b", "TypeScript"),
    (r"\b(?:git|guit|gui)\s*r?\s*hub\b|\bguitar\s*hub\b", "GitHub"),
    (r"\b(?:chat\s*(?:gpt|g\s?p\s?t|gepete|gêpetê|dji\s?pi\s?ti))\b", "ChatGPT"),
    (r"\bd[oó]\s?quer\b", "Docker"),
    (r"\bri[aá]\s?(?:qui|que|ct)\b", "React"),
    (r"\bnod[ei]\s?(?:jei\s?[eé]s|js)\b", "Node.js"),
    (r"\bvi[sz]\s?code\b|\bv\s?s\s?code\b", "VS Code"),
    (r"\bspot\s?f[aá]i\b|\bespot[ií]f[aá]i\b", "Spotify"),
    (r"\bi[uú]\s?tubi?\b", "YouTube"),
]


def corrigir_termos(texto: str) -> str:
    for rx, certo in _TERMOS:
        texto = re.sub(rx, certo, texto, flags=re.I)
    return texto


def transcrever(dados: bytes, denoise: bool = True, esperando_fala: bool = False,
                guardar: bool = True) -> dict:
    """esperando_fala: o usuario acabou de ser chamado a falar (bipe/botao).
    guardar=False: previa feita durante a pausa; quem a aproveita guarda o clipe."""
    vad = VAD_LIMIAR_ESPERANDO if esperando_fala else VAD_LIMIAR
    t0 = time.monotonic()
    x = ler_audio(dados)
    dur = len(x) / SR
    if dur < 0.3 or float(np.abs(x).max()) < 1e-3:
        return {"accepted": False, "text": "", "reason": "sem_audio", "duration": dur}
    modelo = _carregar()
    if modelo is None:
        return {"accepted": False, "text": "", "reason": "stt_indisponivel"}
    if denoise:
        x = reduzir_ruido(x)

    try:
        segs = list(_rodar_whisper(modelo, x, vad))
    except RuntimeError as e:
        # GPU sem memoria (6 GB divididos com o LLM): tenta de novo na CPU em
        # vez de perder o comando. A copia na CPU so e carregada se precisar.
        if "CUDA" not in str(e) and "out of memory" not in str(e):
            raise
        log.warning("[STT] GPU falhou (%s) — transcrevendo na CPU", str(e)[:60])
        segs = list(_rodar_whisper(_modelo_cpu(), x, vad))
    texto = corrigir_termos(" ".join(s.text.strip() for s in segs).strip())

    if not segs or not texto:
        res = {"accepted": False, "text": "", "reason": "sem_fala"}
    else:
        # Media ponderada pela duracao de cada trecho.
        pesos = [max(s.end - s.start, 0.1) for s in segs]
        logprob = sum(s.avg_logprob * w for s, w in zip(segs, pesos)) / sum(pesos)
        no_speech = min(s.no_speech_prob for s in segs)
        res = {
            "text": texto,
            "confidence": round(math.exp(logprob), 3),
            "no_speech_prob": round(no_speech, 3),
        }
        if _ALUCINACOES.search(texto):
            res.update(accepted=False, reason="alucinacao")
        elif _eco_do_vocabulario(texto):
            # Sem fala, o Whisper repete o prompt: "Friday, Friday, Friday..."
            # (aconteceu de verdade em 28/11 11:03).
            res.update(accepted=False, reason="eco_do_prompt")
        elif logprob < MIN_AVG_LOGPROB:
            res.update(accepted=False, reason="baixa_confianca")
        elif no_speech > MAX_NO_SPEECH and logprob < -0.5:
            res.update(accepted=False, reason="sem_fala")
        else:
            res.update(accepted=True, reason="ok")

    if esperando_fala:
        res["esperando_fala"] = True
    res["duration"] = round(dur, 2)
    res["ms"] = int((time.monotonic() - t0) * 1000)
    if guardar:
        _guardar_clipe(dados, res)
    log.info("[STT] %s (%s, conf=%s, %dms): %r", "OK" if res["accepted"] else "RECUSADO",
             res["reason"], res.get("confidence"), res["ms"], res.get("text", "")[:120])
    return res
