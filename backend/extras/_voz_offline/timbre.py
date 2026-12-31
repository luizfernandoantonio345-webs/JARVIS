"""Muda o tom de uma voz sem mudar a duracao, so com numpy (TD-PSOLA).

A fala vozeada e cortada em pedacos de dois ciclos, centrados em cada ciclo da
voz, e remontada com os ciclos mais proximos: o tom sobe e a duracao fica. Os
formantes (o "tamanho" da garganta) sobem so a raiz do tom, por reamostragem dos
pedacos; juntos na mesma proporcao dariam voz de desenho animado. Consoantes sem
tom (s, f, x) passam como estao.
"""
from __future__ import annotations

import numpy as np

F0_MIN, F0_MAX = 65.0, 400.0
PASSO_S = 0.010            # um quadro de tom a cada 10 ms
JANELA_S = 0.040
SONORO = 0.45              # autocorrelacao minima para ser voz
CANDIDATOS = 4
TETO = 0.97


def tom(x: np.ndarray, sr: int) -> np.ndarray:
    """F0 (Hz) de cada quadro de 10 ms; 0 = sem voz."""
    passo, n = int(sr * PASSO_S), int(sr * JANELA_S)
    if len(x) < 2:
        return np.zeros(0)
    total = len(x) // passo + 1
    cheio = np.pad(x.astype(np.float64), (n // 2, n + passo))
    q = np.lib.stride_tricks.sliding_window_view(cheio, n)[::passo][:total]
    energia = np.sqrt((q ** 2).mean(axis=1))
    q = (q - q.mean(axis=1, keepdims=True)) * np.hanning(n)
    nf = 1 << int(np.ceil(np.log2(2 * n)))
    ac = np.fft.irfft(np.abs(np.fft.rfft(q, nf)) ** 2, nf)[:, :n]
    ac /= ac[:, :1] + 1e-12
    jan = np.fft.irfft(np.abs(np.fft.rfft(np.hanning(n), nf)) ** 2, nf)[:n]
    a, b = int(sr / F0_MAX), min(int(sr / F0_MIN), int(n * 0.75))
    r = ac[:, a:b] / (jan[a:b] / jan[0])               # tira a queda que a propria janela causa
    pico = np.zeros_like(r)
    m = (r[:, 1:-1] > r[:, :-2]) & (r[:, 1:-1] >= r[:, 2:])
    pico[:, 1:-1] = np.where(m, r[:, 1:-1], 0)
    # leve preferencia pelo ciclo curto: o dobro do ciclo tambem se repete
    nota = np.where(pico > 0, pico - 0.06 * np.log2(np.arange(a, b) / a), -1)
    cand = np.argpartition(-nota, CANDIDATOS, axis=1)[:, :CANDIDATOS]
    pts = np.take_along_axis(nota, cand, axis=1)
    forca = np.take_along_axis(pico, cand, axis=1)
    lag = np.log2(cand + a)

    # caminho mais suave entre os candidatos: sem ele o tom pula de oitava
    volta = np.zeros((total, CANDIDATOS), dtype=int)
    soma = pts[0].copy()
    for i in range(1, total):
        custo = soma[None, :] - 0.5 * np.abs(lag[i][:, None] - lag[i - 1][None, :])
        volta[i] = custo.argmax(axis=1)
        soma = pts[i] + custo.max(axis=1)
    k, f0 = int(soma.argmax()), np.zeros(total)
    limite = max(energia.max() * 0.02, 1e-4)
    for i in range(total - 1, -1, -1):
        if forca[i, k] >= SONORO and energia[i] > limite:
            f0[i] = sr / (cand[i, k] + a)
        k = volta[i, k]
    return f0


def tom_medio(x: np.ndarray, sr: int) -> float:
    """Mediana do tom, em Hz; 0 = nao ha voz bastante para dizer."""
    f = tom(x, sr)
    f = f[f > 0]
    return float(np.median(f)) if len(f) >= 10 else 0.0


def _trechos(f0: np.ndarray, passo: int, fim: int) -> list[tuple[int, int]]:
    """[(inicio, fim)] em amostras dos trechos com voz de pelo menos 3 quadros."""
    v = np.diff(np.concatenate([[0], (f0 > 0).astype(int), [0]]))
    return [(max(0, i * passo - passo // 2), min(fim, j * passo - passo // 2))
            for i, j in zip(np.flatnonzero(v == 1), np.flatnonzero(v == -1)) if j - i >= 3]


def _ciclos(x: np.ndarray, ini: int, fim: int, ciclo, sinal: float) -> list[int]:
    """Um ponto por ciclo da voz, sempre no mesmo lugar do ciclo."""
    meio = (ini + fim) // 2
    t = ciclo(meio)
    a, b = max(ini, meio - t), min(fim, meio + t)
    pontos = [a + int(np.argmax(sinal * x[a:b]))]
    for lado in (-1, 1):
        p, aqui = pontos[0], []
        while True:
            t = ciclo(p)
            h, folga = t // 2, max(2, t // 5)
            c = p + lado * t
            if not ini <= c < fim:
                break
            i, j = c - h - folga, c + h + folga
            if p - h < 0 or p + h > len(x) or i < 0 or j > len(x):
                p = c
            else:
                molde, area = x[p - h:p + h], x[i:j]
                corr = np.correlate(area, molde, "valid")
                en = np.cumsum(np.concatenate([[0.0], area ** 2]))
                corr = corr / np.sqrt(en[2 * h:] - en[:len(en) - 2 * h] + 1e-9)
                p = c - folga + int(corr.argmax())
            aqui.append(p)
        pontos += aqui
    return sorted(pontos)


def _esticar(x: np.ndarray, n: int) -> np.ndarray:
    """O mesmo som em n amostras (reamostragem pelo espectro)."""
    f = np.fft.rfft(x)
    k = n // 2 + 1
    f = f[:k] if len(f) >= k else np.pad(f, (0, k - len(f)))
    return np.fft.irfft(f, n) * (n / len(x))


def _somar(saida: np.ndarray, peso: np.ndarray, onde: int, fonte: np.ndarray, centro: int, h: int) -> None:
    antes = min(h, onde, centro)
    depois = min(h, len(saida) - onde, len(fonte) - centro)
    if h < 2 or depois <= 0 or antes < 0:
        return
    j = np.hanning(2 * h + 1)[h - antes:h + depois]
    saida[onde - antes:onde + depois] += fonte[centro - antes:centro + depois] * j
    peso[onde - antes:onde + depois] += j


def mudar(x: np.ndarray, sr: int, semitons: float, formantes: float | None = None) -> np.ndarray:
    """x (float, -1..1) com o tom `semitons` acima e o mesmo numero de amostras.
    `formantes` = quanto o timbre sobe (1.0 = nada; padrao: raiz da subida do tom)."""
    x = np.asarray(x, dtype=np.float64)
    if not semitons or len(x) < int(sr * JANELA_S):
        return x
    alfa = 2.0 ** (semitons / 12)
    beta = formantes or alfa ** 0.5
    f0 = tom(x, sr)
    passo = int(sr * PASSO_S)
    trechos = _trechos(f0, passo, len(x))
    if not trechos:
        return x
    fino = _esticar(x, max(2, int(round(len(x) / beta))))
    voz = f0 > 0
    f0c = np.interp(np.arange(len(f0)), np.flatnonzero(voz), f0[voz])

    def ciclo(p) -> int:
        return int(round(sr / f0c[min(len(f0c) - 1, max(0, int(round(p / passo))))]))
    sinal = 1.0 if np.mean(x ** 3) >= 0 else -1.0

    saida, peso = np.zeros(len(x)), np.zeros(len(x))
    h = max(2, int(sr * 0.005))

    def copiar(de: int, ate: int) -> None:                    # sem tom: passa como esta
        for c in range(de, ate, h):
            _somar(saida, peso, c, x, c, h)
    cursor = 0
    for ini, fim in trechos:
        pontos = np.array(_ciclos(x, ini, fim, ciclo, sinal))
        copiar(cursor, int(pontos[0]))
        t = float(pontos[0])
        while t < fim:
            c = int(pontos[np.abs(pontos - t).argmin()])
            p = ciclo(c)
            _somar(saida, peso, int(round(t)), fino, int(round(c / beta)), int(round(p / beta)))
            t += p / alfa
        cursor = int(t)
    copiar(cursor, len(x))
    y = saida / np.maximum(peso, 0.5)
    # mesmo volume de antes, sem passar do teto
    y *= np.sqrt((x ** 2).mean() / max((y ** 2).mean(), 1e-12))
    maior = np.abs(y).max()
    return y * (TETO / maior) if maior > TETO else y
