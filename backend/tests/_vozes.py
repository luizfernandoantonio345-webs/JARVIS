"""Vozes sinteticas para teste: harmonicos com formantes, cada "pessoa" com seu tom e trato vocal."""
import numpy as np

SR = 16000
_VOGAIS = [(750, 1300, 2600), (400, 2100, 2800), (300, 2300, 3000), (450, 850, 2600), (320, 750, 2500), (600, 1800, 2600)]
DONO = dict(tom=115, trato=1.0, brilho=1.0)
MULHER = dict(tom=215, trato=1.17, brilho=0.8)
HOMEM = dict(tom=88, trato=0.9, brilho=1.5)
PARECIDO = dict(tom=124, trato=1.02, brilho=1.05)


def falar(quem, semente=0, s=2.0, ruido=0.003, volume=0.15, silencio=(0.4, 1.0)):
    r = np.random.default_rng(semente)
    n = int(s * SR)
    t = np.arange(n) / SR
    tom = quem["tom"] * (1 + 0.08 * np.sin(2 * np.pi * r.uniform(0.3, 0.7) * t + r.uniform(0, 6)) + 0.03 * r.normal())
    fase = 2 * np.pi * np.cumsum(tom) / SR
    silabas = max(2, int(s * 5))
    pontos = np.array([_VOGAIS[i] for i in r.integers(0, len(_VOGAIS), silabas)]) * quem["trato"]
    f = [np.interp(np.linspace(0, silabas - 1, n), np.arange(silabas), pontos[:, k]) for k in range(3)]
    x = np.zeros(n)
    for h in range(1, int(5500 / quem["tom"])):
        fh = h * tom
        ganho = sum(a / (1 + ((fh - c) / b) ** 2) for a, c, b in zip((1, 0.6, 0.35), f, (80, 110, 160))) + 0.004
        x += ganho * h ** -quem["brilho"] * np.sin(h * fase)
    x *= 0.25 + np.abs(np.sin(np.pi * t * silabas / s))
    x = np.concatenate([np.zeros(int(silencio[0] * SR)), volume * x / np.abs(x).max() * 3, np.zeros(int(silencio[1] * SR))])
    return np.clip(x + r.normal(0, ruido, len(x)), -1, 1).astype(np.float32)
