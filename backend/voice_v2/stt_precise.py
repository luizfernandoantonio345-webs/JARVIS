"""Transcricao precisa do comando de voz: ruido -> Whisper -> confianca.

O reconhecimento do Chrome nao aceita vocabulario e troca termos em ingles
por palavras parecidas ("o que e Python" virava "o que e pai"). Aqui o audio
do comando (gravado no navegador depois do "Friday") passa por:

  1. Tira o nivel DC e passa-alta (80 Hz): ronco de ventilador, vibracao, rede.
  2. Reducao de ruido por mascara espectral: o perfil do ruido e estimado nos
     trechos mais silenciosos do proprio audio e subtraido de cada frequencia.
     Reducao parcial (nao zera), para nao criar artefatos que confundem o
     Whisper. Depois o volume e nivelado: voz baixa sobe, silencio nao.
  3. Whisper local (small, CPU int8) com VAD e um prompt de vocabulario
     (Python, GitHub, Spotify...), em portugues.
  4. Filtro de confianca: audio sem fala, transcricao de baixa probabilidade
     ou as "alucinacoes" classicas do Whisper em ruido ("Legendas pela
     comunidade Amara.org") sao recusados -> a Friday pede para repetir em
     vez de responder a outra coisa.
  5. Confianca baixa num pedido feito a ela: segunda tentativa, com limite de
     tempo, que so vale se a confianca subir (ver melhorar).

O navegador ja grava com noiseSuppression/echoCancellation do WebRTC; esta e
a segunda camada.
"""
from __future__ import annotations

import io
import logging
import math
import os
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

# Nomes que so o dono usa (projetos, JARVIS_STT_TERMOS). Poucos: prompt longo
# faz o Whisper inventar, e ele so aproveita os ultimos ~220 tokens.
VOCAB_CACHE_S = 600.0
MAX_NOMES = 8
MAX_CHARS_NOMES = 160
_nomes: list[str] = []
_nomes_em: float | None = None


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
    # "Friday, agenda" e pedido, mesmo com um projeto chamado agenda: com os nomes
    # do dono, so a lista (3 ou mais itens e nenhuma outra palavra) e eco.
    ditos = [n for n in _nomes if set(_palavras(n)) <= set(p)]
    if ditos:
        resto = set(p) - {w for n in ditos for w in _palavras(n)}
        if resto <= _PALAVRAS_VOCAB and len(ditos) + len(resto - {"friday", "jarvis"}) >= 3:
            return True
    from collections import Counter
    palavra, n = Counter(p).most_common(1)[0]
    return n >= 3 and n / len(p) >= 0.5


def _nomes_do_dono() -> list[str]:
    crus = [t for t in os.getenv("JARVIS_STT_TERMOS", "").split(",") if t.strip()]
    try:
        from services import base_pessoal
        if base_pessoal.ligado():
            crus += [str(p["nome"]) for p in base_pessoal.projetos()]
    except Exception as e:
        log.debug("[STT] projetos fora do vocabulario: %s", e)
    fixas, nomes = set(_palavras(VOCABULARIO)), []
    for cru in crus:
        nome = re.sub(r"[\s_\-.]+", " ", cru).strip()
        p = _palavras(nome)
        if (not re.fullmatch(r"[A-Za-zÀ-ú][A-Za-zÀ-ú0-9 ]{2,29}", nome) or len(p) > 3 or set(p) <= fixas
                or nome.lower() in (n.lower() for n in nomes)):
            continue
        if len(nomes) >= MAX_NOMES or len(", ".join([*nomes, nome])) > MAX_CHARS_NOMES:
            break
        nomes.append(nome)
    return nomes


def _atualizar_nomes() -> None:
    global _nomes
    _nomes = _nomes_do_dono()


def vocabulario() -> str:
    """O prompt do Whisper: termos fixos + nomes do dono. Le o disco na primeira
    vez; depois renova em segundo plano, para a voz nunca esperar por isso."""
    global _nomes_em
    agora = time.monotonic()
    if _nomes_em is None:
        _nomes_em = agora
        _atualizar_nomes()
    elif agora - _nomes_em > VOCAB_CACHE_S:
        _nomes_em = agora
        threading.Thread(target=_atualizar_nomes, name="stt-vocabulario", daemon=True).start()
    return f"{VOCABULARIO} {', '.join(_nomes)}." if _nomes else VOCABULARIO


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
            vocabulario()
            if _modo_segunda() not in ("", "beam"):
                _modelo_segunda(_modo_segunda())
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


def passa_alta(x: np.ndarray, corte: float = 80.0) -> np.ndarray:
    """Tira o DC e o que esta abaixo de ~80 Hz, sem atraso (Butterworth de 4a
    ordem ida e volta, direto na FFT)."""
    if not len(x):
        return x
    x = x - x.mean()
    folga = SR // 10                     # sem ela o fim do audio vaza no comeco
    n = 1 << (len(x) + folga - 1).bit_length()
    f = np.fft.rfftfreq(n, 1 / SR)
    ganho = np.zeros(len(f))
    ganho[1:] = 1 / (1 + (corte / f[1:]) ** 8)
    return np.fft.irfft(np.fft.rfft(x, n) * ganho, n)[: len(x)].astype(np.float32)


ALVO_FALA = 0.14        # nivel (RMS) das partes fortes da fala, ~-17 dBFS
GANHO_MAX = 20.0
CONTRASTE_FALA = 1.6    # fala/ruido abaixo disso: ninguem falou, nao amplia


def niveis(x: np.ndarray) -> tuple[float, float]:
    """(ruido, fala) em RMS: os quadros de 30 ms mais calmos e os mais fortes."""
    n = SR * 30 // 1000
    if len(x) < n:
        r = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
        return r, r
    q = x[: len(x) // n * n].reshape(-1, n)
    rms = np.sqrt((q * q).mean(axis=1))
    return float(np.quantile(rms, 0.1)), float(np.quantile(rms, 0.95))


def db(v: float) -> float:
    return round(20 * math.log10(max(v, 1e-5)), 1)


def nivelar(x: np.ndarray, tem_fala: bool = True) -> np.ndarray:
    """Voz baixa sobe ate ALVO_FALA (no maximo GANHO_MAX). Um estalo alto no
    meio nao impede: o pico passa por um limitador suave, sem estourar."""
    fala = niveis(x)[1]
    if tem_fala and 0 < fala < ALVO_FALA:
        x = x * min(ALVO_FALA / fala, GANHO_MAX)
    a = np.abs(x)
    if len(a) and a.max() > 0.8:
        x = np.where(a > 0.8, np.sign(x) * (0.8 + 0.15 * np.tanh((a - 0.8) / 0.15)), x)
    return x.astype(np.float32)


def preparar(x: np.ndarray, denoise: bool = True) -> tuple[np.ndarray, float, float]:
    """Audio pronto para o Whisper e os niveis (ruido, fala) do microfone."""
    limpo = passa_alta(x)
    ruido, fala = niveis(limpo)
    if denoise:
        limpo = _mascara(limpo)
    return nivelar(limpo, fala > ruido * CONTRASTE_FALA), ruido, fala


def reduzir_ruido(x: np.ndarray, reducao: float = 0.85) -> np.ndarray:
    """Passa-alta + mascara espectral com perfil de ruido do proprio audio."""
    return _mascara(passa_alta(x), reducao)


def _mascara(x: np.ndarray, reducao: float = 0.85) -> np.ndarray:
    if len(x) < SR // 4:
        return x
    from scipy.signal import istft, stft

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
    return y[: len(x)].astype(np.float32)


# ── Clipes para diagnostico ───────────────────────────────────────────────────

CLIPES_DIR = Path(__file__).resolve().parents[1] / "data" / "voice_clips"
MAX_CLIPES = 50


def _guardar_clipe(dados: bytes, res: dict) -> None:
    """Guarda os ultimos comandos (audio + o que foi entendido) SO neste PC,
    para medir a precisao com a voz real do dono. JARVIS_VOICE_CLIPS=0 desliga."""
    import json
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


def _rodar_whisper(modelo, x, vad_limiar: float = VAD_LIMIAR, beam: int = 5):
    try:
        from extras import entrevistadora
        idioma = (entrevistadora.escuta() or {}).get("idioma") or "pt"     # entrevista em ingles
    except Exception:
        idioma = "pt"
    segs, _info = modelo.transcribe(
        x,
        language=idioma,
        beam_size=beam,
        initial_prompt=vocabulario(),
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


def _avaliar(segs: list) -> dict:
    """O texto e o quanto ele merece confianca."""
    texto = corrigir_termos(" ".join(s.text.strip() for s in segs).strip())
    if not segs or not texto:
        return {"accepted": False, "text": "", "reason": "sem_fala"}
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
    return res


# ── Segunda tentativa ─────────────────────────────────────────────────────────

SEGUNDA_BEAM = 10
SEGUNDA_BEAM_S = 1.0        # na GPU leva ~0,3 s; passou disso, fica a primeira
SEGUNDA_GANHO = 0.03        # diferenca menor que isso e acaso
_segunda_ocupada = threading.Lock()
_segunda_modelos: dict[str, object] = {}      # nome -> modelo, "carregando" ou None (nao ha)


def _modo_segunda() -> str:
    """"" (desligada), "beam" ou o nome de um modelo maior, na CPU."""
    v = os.getenv("JARVIS_STT_SEGUNDA", "beam").strip()
    if v.lower() in ("", "0", "off", "nao", "não", "false"):
        return ""
    return "beam" if v.lower() in ("1", "beam", "true", "sim") else v


def _numero(nome: str, padrao: float) -> float:
    try:
        return float(os.getenv(nome, "").replace(",", ".") or padrao)
    except ValueError:
        return padrao


def _modelo_segunda(nome: str):
    """O modelo maior, ou None enquanto carrega. Nunca baixa sozinho (o medium
    tem 1,5 GB): sem ele no PC, avisa no log e fica a tentativa com beam."""
    if nome not in _segunda_modelos:
        _segunda_modelos[nome] = "carregando"

        def _rodar():
            pasta = Path(__file__).resolve().parents[2] / "models" / "whisper"
            try:
                from faster_whisper import WhisperModel
                _segunda_modelos[nome] = WhisperModel(
                    nome, device="cpu", compute_type="int8", cpu_threads=min(8, os.cpu_count() or 4),
                    download_root=str(pasta), local_files_only=True)
                log.info("[STT] segunda tentativa com '%s' na CPU", nome)
            except Exception as e:
                _segunda_modelos[nome] = None
                log.warning("[STT] '%s' nao esta em %s (%s). Para baixar: python -c \"from faster_whisper import "
                            "download_model; download_model('%s', cache_dir='%s')\"", nome, pasta, type(e).__name__, nome, pasta)
        threading.Thread(target=_rodar, name="stt-segunda", daemon=True).start()
    m = _segunda_modelos[nome]
    return None if m == "carregando" else m


def _com_limite(modelo, x, vad: float, beam: int, limite: float) -> list | None:
    """Os trechos, ou None se passar do limite. A thread que atrasou para no
    proximo trecho; ate la, outra segunda tentativa nem comeca."""
    if not _segunda_ocupada.acquire(blocking=False):
        return None
    saida: dict[str, list] = {}
    fim = time.monotonic() + limite

    def _rodar():
        try:
            segs = []
            for s in _rodar_whisper(modelo, x, vad, beam):
                segs.append(s)
                if time.monotonic() > fim:
                    return
            saida["segs"] = segs
        except Exception as e:
            log.debug("[STT] segunda tentativa: %s", e)
        finally:
            _segunda_ocupada.release()
    t = threading.Thread(target=_rodar, name="stt-segunda", daemon=True)
    t.start()
    t.join(limite)
    return saida.get("segs")


def melhorar(dados: bytes, res: dict, esperando_fala: bool = False, previa: bool = False) -> dict:
    """Tenta de novo quando a confianca foi baixa; so troca se ela subir.

    Vale so para o que foi dito a Friday: conversa e TV nao gastam a GPU. O
    segundo ouvido recebe o audio SEM a mascara de ruido, que as vezes come
    consoantes. O modelo maior nao roda na previa: a fala ainda pode continuar."""
    modo, conf = _modo_segunda(), res.get("confidence")
    if (not modo or _so_cpu or "segunda" in res or conf is None
            or res.get("reason") not in ("ok", "baixa_confianca")
            or conf >= _numero("JARVIS_STT_SEGUNDA_CONF", 0.6)):
        return res
    from voice_v2.escuta_local import tem_chamado
    chamou = tem_chamado(res["text"])[0]
    if not chamou and not esperando_fala:
        return res
    grande = None
    if modo != "beam":
        grande = _modelo_segunda(modo)
        if grande is not None and previa:
            return res
    if grande is None and not rapido():
        return res
    modelo, beam, limite = ((grande, 5, _numero("JARVIS_STT_SEGUNDA_S", 2.5)) if grande is not None
                            else (_carregar(), SEGUNDA_BEAM, SEGUNDA_BEAM_S))
    x = preparar(ler_audio(dados), denoise=False)[0]
    segs = _com_limite(modelo, x, VAD_LIMIAR_ESPERANDO if esperando_fala else VAD_LIMIAR, beam, limite)
    novo = _avaliar(segs) if segs else {"accepted": False}
    if novo["accepted"] and novo["confidence"] >= conf + SEGUNDA_GANHO and (not chamou or tem_chamado(novo["text"])[0]):
        log.info("[STT] segunda tentativa: %.0f%% -> %.0f%%", 100 * conf, 100 * novo["confidence"])
        return {**res, **novo, "segunda": True}
    return {**res, "segunda": False}


def registrar(res: dict, esperando_fala: bool = False) -> None:
    """Numeros (nunca o texto) para "como está meu microfone?". So do que foi dito
    a ela: a TV ao fundo estragaria a media."""
    try:
        from voice_v2.escuta_local import tem_chamado
        if res.get("confidence") is None or res.get("reason") not in ("ok", "baixa_confianca"):
            return
        if esperando_fala or tem_chamado(res.get("text", ""))[0]:
            from extras import escuta_melhor
            escuta_melhor.registrar(res)
    except Exception as e:
        log.debug("[STT] medida nao guardada: %s", e)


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
    x, ruido, fala = preparar(x, denoise)

    try:
        segs = list(_rodar_whisper(modelo, x, vad))
    except RuntimeError as e:
        # GPU sem memoria (6 GB divididos com o LLM): tenta de novo na CPU em
        # vez de perder o comando. A copia na CPU so e carregada se precisar.
        if "CUDA" not in str(e) and "out of memory" not in str(e):
            raise
        log.warning("[STT] GPU falhou (%s) — transcrevendo na CPU", str(e)[:60])
        segs = list(_rodar_whisper(_modelo_cpu(), x, vad))
    res = melhorar(dados, _avaliar(segs), esperando_fala, previa=not guardar)
    res.update(ruido_db=db(ruido), fala_db=db(fala))

    if esperando_fala:
        res["esperando_fala"] = True
    res["duration"] = round(dur, 2)
    res["ms"] = int((time.monotonic() - t0) * 1000)
    if guardar:
        _guardar_clipe(dados, res)
        registrar(res, esperando_fala)
    log.info("[STT] %s (%s, conf=%s, %dms): %r", "OK" if res["accepted"] else "RECUSADO",
             res["reason"], res.get("confidence"), res["ms"], res.get("text", "")[:120])
    return res
