"""A voz sem internet: Piper neste PC, sempre feminina.

Modelo: JARVIS_PIPER_VOZ, senao qualquer .onnx+.json em portugues de models/piper
(o Faber, masculino, por ultimo). O arquivo nao diz se a voz e de homem ou de
mulher, entao o tom e MEDIDO ao carregar: grave passa pelo timbre.mudar, aguda sai
como esta.
"""
from __future__ import annotations

import importlib.util
import io
import json
import logging
import os
import re
import sys
import threading
import time
import wave
from pathlib import Path

log = logging.getLogger("jarvis.voz_offline")

PASTA = Path(__file__).resolve().parents[3] / "models" / "piper"
SEMITONS, SEMITONS_MAX = 6.0, 9.0
FEMININA_HZ = 160.0        # voz de mulher fica acima disso
MEDIDA = "Olá, senhor. Estou aqui para ajudar com tudo o que for preciso hoje."
PEDIDA_S = 60

_trava = threading.Lock()  # o espeak que o Piper usa nao aceita duas falas juntas
_voz = None
_modelo: Path | None = None
_hz = 0.0                  # tom natural do modelo carregado
_erro = ""
_pedidas: dict[str, float] = {}


def normal(texto: str) -> str:
    return re.sub(r"[^\w%?]+", " ", (texto or "").casefold()).strip()


def pedir(texto: str) -> None:
    """Esta frase sai pela reserva mesmo com internet ("testa sua voz offline")."""
    agora = time.time()
    for k in [k for k, ate in list(_pedidas.items()) if ate < agora]:
        _pedidas.pop(k, None)
    _pedidas[normal(texto)] = agora + PEDIDA_S


def pedida(texto: str) -> bool:
    return bool(_pedidas) and _pedidas.get(normal(texto), 0) > time.time()


def semitons() -> float:
    """Quanto subir uma voz grave. 0 = voz original do modelo."""
    try:
        v = float(os.getenv("JARVIS_VOZ_RESERVA_SEMITONS", "").strip().replace(",", ".") or SEMITONS)
    except ValueError:
        return SEMITONS
    return min(SEMITONS_MAX, max(0.0, v)) if v == v else SEMITONS


def _ficha(p: Path) -> dict | None:
    try:
        d = json.loads(Path(f"{p}.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _portugues(p: Path) -> bool:
    ficha = _ficha(p)
    if ficha is None:
        return False
    lingua = ficha.get("language")
    codigo = lingua.get("code") if isinstance(lingua, dict) else None
    return str(codigo or p.name).lower().startswith("pt")


def escolher() -> Path | None:
    escolhida = os.getenv("JARVIS_PIPER_VOZ", "").strip()
    if escolhida:
        p = Path(escolhida).expanduser()
        if p.suffix == ".onnx" and p.is_file() and _ficha(p) is not None:
            return p
        log.warning("[VOZ] JARVIS_PIPER_VOZ: preciso do .onnx e do .onnx.json juntos; usando os de models/piper")
    try:
        achadas = [p for p in PASTA.glob("*.onnx") if _portugues(p)]
    except OSError:
        return None
    return min(achadas, key=lambda p: ("faber" in p.name.lower(), p.name), default=None)


def instalado(pacote: str) -> bool:
    if pacote in sys.modules:
        return sys.modules[pacote] is not None
    return importlib.util.find_spec(pacote) is not None


def falta() -> str:
    """O que impede a voz de reserva, em uma frase; "" = nada."""
    if escolher() is None:
        return "falta um modelo de voz em português em models/piper (os arquivos .onnx e .onnx.json)"
    if _voz is None and not instalado("piper"):
        return "falta o programa Piper (pip install piper-tts)"
    return _erro


def _falar(texto: str) -> tuple[int, bytes]:
    """(taxa, PCM 16 bits mono) como o modelo entrega."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        _voz.synthesize_wav(texto, w)
    buf.seek(0)
    with wave.open(buf, "rb") as w:
        return w.getframerate(), w.readframes(w.getnframes())


def _amostras(pcm: bytes):
    import numpy as np
    return np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768


def _carregar() -> None:
    global _voz, _modelo, _hz
    if _voz is not None:
        return
    from . import timbre
    modelo = escolher()
    if modelo is None:
        raise FileNotFoundError("nenhum modelo Piper em portugues")
    from piper import PiperVoice
    _voz, _modelo = PiperVoice.load(str(modelo)), modelo
    try:
        sr, pcm = _falar(MEDIDA)
        _hz = timbre.tom_medio(_amostras(pcm), sr)
    except Exception as e:
        _hz = 0.0                                   # sem medida: trata como grave
        log.warning("[VOZ] nao medi o tom de %s: %s", modelo.name, e)
    log.info("[VOZ] reserva: %s (%.0f Hz)", modelo.name, _hz)


def _subida() -> float:
    return 0.0 if _hz >= FEMININA_HZ else semitons()


def _feminina(sr: int, pcm: bytes) -> tuple[int, bytes]:
    st = _subida()
    if not st:
        return sr, pcm
    try:
        import numpy as np
        from . import timbre
        y = timbre.mudar(_amostras(pcm), sr, st)
        return sr, np.clip(np.rint(y * 32767), -32768, 32767).astype("<i2").tobytes()
    except Exception as e:
        # tocar mais rapido tambem sobe o tom: pior que o ajuste fino, mas a
        # voz masculina nao volta
        log.error("[VOZ] ajuste de tom falhou: %s", e)
        return int(sr * 2 ** (st / 12)), pcm


def sintetizar(texto: str) -> bytes | None:
    """WAV da voz de reserva; None se ela nao puder falar."""
    global _erro
    try:
        with _trava:
            _carregar()
            sr, pcm = _falar(texto)
        sr, pcm = _feminina(sr, pcm)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(pcm)
        _erro = ""
        return buf.getvalue()
    except Exception as e:
        _erro = f"o Piper falhou ({type(e).__name__})"
        log.error("[TTS] voz local (Piper) falhou: %s", e)
        return None


def estado() -> dict:
    modelo, motivo = _modelo or escolher(), falta()
    return {"disponivel": not motivo, "falta": motivo, "modelo": modelo.stem if modelo else "",
            "tom_natural_hz": round(_hz) or None,       # None = ainda nao foi usada
            "semitons": _subida() if _voz is not None else semitons()}
