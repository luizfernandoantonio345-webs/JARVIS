"""De uma fala para um vetor que descreve a voz, e a comparacao entre vetores.

Dois jeitos:
  - modelo de verificacao de locutor em ONNX, se JARVIS_MODELO_VOZ apontar para um;
  - so numpy: timbre (MFCC, media e variacao) e altura da voz. Separa vozes bem
    diferentes, confunde as parecidas. Por isso so serve para RESTRINGIR.
"""
from __future__ import annotations

import logging
import os
import threading
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import numpy as np

log = logging.getLogger("jarvis.extras.voz_do_dono")

SR = 16000
QUADRO, PASSO, NFFT = 400, 160, 512
MAX_S = 8.0                 # fala longa nao melhora o vetor e custa tempo
MAX_MODELO_S = 4.0
NUMPY = "numpy"


class Fala(NamedTuple):
    audio: np.ndarray
    ativos: np.ndarray       # quais quadros tem voz
    potencia: np.ndarray     # espectro por quadro
    segundos: float          # so de voz
    snr: float               # dB acima do ruido da sala
    estourado: float         # fracao de amostras no teto


def _quadros(x: np.ndarray, tam: int, passo: int) -> np.ndarray:
    return np.lib.stride_tricks.sliding_window_view(x, tam)[::passo]


def analisar(audio: np.ndarray) -> Fala | None:
    """Separa a voz do silencio. None = nao ha audio que chegue."""
    x = np.asarray(audio, dtype=np.float32).reshape(-1)[:int(MAX_S * SR)]
    if len(x) < QUADRO * 10 or not np.isfinite(x).all():
        return None
    x = x - x.mean()
    pot = np.abs(np.fft.rfft(_quadros(x, QUADRO, PASSO) * np.hanning(QUADRO).astype(np.float32), NFFT)) ** 2
    e = pot[:, 3:].sum(1) + 1e-9                      # abaixo de ~90 Hz e ronco de ventoinha
    db = 10 * np.log10(e)
    piso, topo = np.percentile(db, 10), np.percentile(db, 95)
    ativos = db > max(piso + 0.35 * (topo - piso), topo - 30)
    if topo - piso < 3 or not ativos.any():
        return None
    snr = 10 * np.log10(e[ativos].mean() / 10 ** (piso / 10))
    return Fala(x, ativos, pot, float(ativos.sum() * PASSO / SR), float(snr), float(np.mean(np.abs(audio) >= 0.99)))


@lru_cache(maxsize=2)
def _mel(n: int, fmin: float, fmax: float) -> np.ndarray:
    mel = lambda f: 1127 * np.log1p(np.asarray(f) / 700)
    pontos = np.linspace(mel(fmin), mel(fmax), n + 2)
    f = mel(np.arange(NFFT // 2 + 1) * SR / NFFT)[None, :]
    e, c, d = pontos[:-2, None], pontos[1:-1, None], pontos[2:, None]
    return np.maximum(0, np.minimum((f - e) / (c - e), (d - f) / (d - c))).astype(np.float32)


# ── So numpy ─────────────────────────────────────────────────────────────────

N_MEL, N_CEP = 26, 13
_DCT = (np.sqrt(2 / N_MEL) * np.cos(np.pi / N_MEL * (np.arange(N_MEL) + 0.5)[None, :]
                                    * np.arange(1, N_CEP + 1)[:, None])).astype(np.float32)
# Quanto a mesma voz costuma variar de uma frase para outra em cada numero: com
# cinco frases o desvio medido sozinho seria um chute.
_TIPICO = np.concatenate([np.linspace(1.3, 0.5, N_CEP), np.linspace(0.8, 0.35, N_CEP), [1.5, 1.2]])
# A altura da voz e dois numeros em 28, mas separa mais que um cepstro sozinho.
_PESO = np.concatenate([np.ones(N_CEP), np.full(N_CEP, 0.5), [6.0, 1.0]])


def _altura(f: Fala) -> tuple[float, float]:
    """(mediana, variacao) da altura da voz, em semitons."""
    q = _quadros(f.audio, 640, PASSO * 2)
    idx = np.flatnonzero(f.ativos[::2][:len(q)])
    if len(idx) > 150:
        idx = idx[np.linspace(0, len(idx) - 1, 150).astype(int)]
    if not len(idx):
        return np.nan, np.nan
    jan = np.hanning(640).astype(np.float32)
    ac = np.fft.irfft(np.abs(np.fft.rfft(q[idx] * jan, 1280)) ** 2)[:, :SR // 70 + 1]
    ac = ac / (ac[:, :1] + 1e-9) / (np.fft.irfft(np.abs(np.fft.rfft(jan, 1280)) ** 2)[:SR // 70 + 1] / np.sum(jan ** 2))
    faixa = ac[:, SR // 400:]
    forte = faixa.max(1)
    # o primeiro pico quase tao alto quanto o maior: o maior pode ser uma oitava abaixo
    atraso = SR // 400 + np.argmax(faixa >= 0.9 * forte[:, None], axis=1)
    tons = 12 * np.log2(SR / atraso[forte > 0.5] / 100)
    if len(tons) < 5:
        return np.nan, np.nan
    return float(np.median(tons)), float((np.percentile(tons, 75) - np.percentile(tons, 25)) / 2)


def _vetor_numpy(f: Fala) -> np.ndarray:
    ruido = f.potencia[~f.ativos].mean(0) if (~f.ativos).sum() >= 5 else 0.0
    p = f.potencia[f.ativos]
    p = np.maximum(p - ruido, 0.05 * p)               # tira o ruido da sala, que muda com a hora
    b = np.log(p @ _mel(N_MEL, 100, 7600).T + 1e-7)
    # 25 dB abaixo do pico ja e o ruido da sala, nao a voz: sem isto uma ventoinha
    # ligada fazia o dono parecer outra pessoa
    cep = np.maximum(b, np.percentile(b, 99) - 5.8) @ _DCT.T
    return np.concatenate([cep.mean(0), cep.std(0), _altura(f)])


# ── Modelo ONNX ──────────────────────────────────────────────────────────────

_trava = threading.Lock()
_sessao = None               # (caminho, sessao) ou (caminho, None) se nao carregou


def caminho_modelo() -> Path | None:
    c = os.getenv("JARVIS_MODELO_VOZ", "").strip()
    p = Path(c).expanduser() if c else None
    return p if p and p.is_file() else None


def _modelo():
    global _sessao
    p = caminho_modelo()
    if p is None:
        return None
    with _trava:
        if _sessao is None or _sessao[0] != p:
            try:
                import onnxruntime as ort
                o = ort.SessionOptions()
                o.intra_op_num_threads = 2            # o Whisper e a voz precisam do resto
                o.log_severity_level = 3
                _sessao = (p, ort.InferenceSession(str(p), o, providers=["CPUExecutionProvider"]))
            except Exception as e:
                log.warning("[VOZ] modelo de voz nao carregou (%s): uso o jeito simples", e)
                _sessao = (p, None)
        return _sessao[1]


def tipo() -> str:
    """O que gera o vetor agora. Vetores de tipos diferentes nao se comparam."""
    return f"modelo:{caminho_modelo().name}" if _modelo() is not None else NUMPY


def _fbank(x: np.ndarray) -> np.ndarray:
    """80 bandas no padrao Kaldi, com a media tirada: o que esses modelos esperam."""
    q = _quadros(x * 32768, QUADRO, PASSO)
    q = q - q.mean(1, keepdims=True)
    q = np.concatenate([q[:, :1] * 0.03, q[:, 1:] - 0.97 * q[:, :-1]], axis=1) * np.hamming(QUADRO).astype(np.float32)
    b = np.log(np.maximum(np.abs(np.fft.rfft(q, NFFT)) ** 2 @ _mel(80, 20, SR / 2).T, 1.2e-7))
    return b - b.mean(0)


def _vetor_modelo(s, f: Fala) -> np.ndarray:
    voz = np.repeat(f.ativos, PASSO)[:len(f.audio)]
    x = f.audio[:len(voz)][voz][:int(MAX_MODELO_S * SR)]
    ent = s.get_inputs()[0]
    dados = _fbank(x) if len(ent.shape) == 3 else x
    v = np.asarray(s.run(None, {ent.name: dados[None].astype(np.float32)})[0], dtype=np.float64).reshape(-1)
    n = np.linalg.norm(v)
    if not 64 <= len(v) <= 2048 or not np.isfinite(n) or n == 0:
        raise ValueError(f"saida inesperada do modelo de voz ({len(v)} numeros)")
    return v / n


def vetor(f: Fala) -> np.ndarray:
    s = _modelo()
    return _vetor_numpy(f) if s is None else _vetor_modelo(s, f)


# ── Comparar e calibrar ──────────────────────────────────────────────────────

def nota(v: np.ndarray, ref: np.ndarray, escala: np.ndarray | None) -> float:
    """Quanto as vozes se parecem (maior = mais). Com `escala`: modo numpy."""
    if escala is None:
        return float(v @ ref / (np.linalg.norm(v) * np.linalg.norm(ref) + 1e-12))
    ha = np.isfinite(v) & np.isfinite(ref)            # voz sussurrada nao tem altura
    return float(1 / (1 + np.sqrt(np.sum(_PESO[ha] * ((v - ref)[ha] / escala[ha]) ** 2) / _PESO[ha].sum())))


class Referencia(NamedTuple):
    vetor: np.ndarray
    escala: np.ndarray | None
    alto: float              # a partir daqui e o dono
    baixo: float             # abaixo daqui e outra pessoa; no meio, duvida
    notas: list[float]       # cada frase contra as outras: a que destoa aparece aqui


# piso e teto do limiar: cinco frases iguais demais nao podem exigir o impossivel,
# nem cinco ruins aceitar qualquer voz
_FAIXA = {True: (0.36, 0.46), False: (0.35, 0.65)}
_MINIMA = {True: 0.38, False: 0.35}


def calibrar(vetores: list[np.ndarray], so_numpy: bool) -> Referencia:
    vs = np.stack(vetores)
    escala = np.sqrt((vs.var(0, ddof=1) + _TIPICO ** 2) / 2) if so_numpy else None
    notas = [nota(v, np.delete(vs, i, 0).mean(0), escala) for i, v in enumerate(vs)]
    m, d = float(np.mean(notas)), float(np.std(notas))
    menor, maior = _FAIXA[so_numpy]
    alto = float(np.clip(m - 1.5 * d - (0.04 if so_numpy else 0.05), menor, maior))
    if so_numpy:
        # com a escala tirada delas mesmas, uma voz trocada se esconderia no proprio desvio
        notas = [nota(v, np.median(np.delete(vs, i, 0), 0), _TIPICO) for i, v in enumerate(vs)]
    return Referencia(vs.mean(0), escala, alto, alto - (0.06 if so_numpy else 0.15), notas)


def destoante(r: Referencia, so_numpy: bool) -> int | None:
    """A frase que nao parece da mesma voz que as outras, se houver."""
    i = int(np.argmin(r.notas))
    return i if r.notas[i] < _MINIMA[so_numpy] else None
