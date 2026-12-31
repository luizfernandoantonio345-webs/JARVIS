""""Por que você está lenta?": mede cada etapa de verdade e aponta a pior."""
from __future__ import annotations

import socket
import time
from dataclasses import dataclass

from .base import com_prazo, log

FRASE = "Estou medindo a minha própria voz, senhor."
_ESCRITA = "Conte de um a dez por extenso, em uma linha."


@dataclass
class Medida:
    nome: str
    texto: str
    peso: float | None           # tempo medido / tempo aceitavel; None = nao deu para medir
    causa: str = ""


def _n(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


def _rede() -> Medida:
    t0 = time.monotonic()
    try:
        socket.create_connection(("speech.platform.bing.com", 443), 3).close()
    except OSError:
        return Medida("Rede", "sem conexão com a internet", 10, "a internet não responde")
    g = time.monotonic() - t0
    return Medida("Rede", f"{g * 1000:.0f} ms para alcançar o serviço de voz", g / 0.4, "a internet está lenta")


def _modelo() -> Medida:
    import requests
    from ai.client import ollama_url, payload
    from ai.modelos import ModeloIndisponivel, conversa
    from routes.saude import modelo_carregado
    corpo = payload([{"role": "user", "content": _ESCRITA}], num_predict=40)
    t0 = time.monotonic()
    try:
        with conversa(corpo["model"]):
            r = requests.post(f"{ollama_url()}/api/chat", json=corpo, timeout=(3, 25))
        r.raise_for_status()
        d = r.json()
    except ModeloIndisponivel as e:
        return Medida("Modelo", f"ocupado: {e}", 10, "a placa de vídeo está com outra tarefa minha")
    except requests.RequestException:
        return Medida("Modelo", "o Ollama não respondeu", 10, "o Ollama está fora do ar ou travado")
    g = time.monotonic() - t0
    carga = (d.get("load_duration") or 0) / 1e9
    vel = (d.get("eval_count") or 0) / ((d.get("eval_duration") or 0) / 1e9 or 1e9)
    causa = "o modelo está escrevendo devagar"
    if carga > 1:
        causa = f"o modelo estava fora da memória e levou {_n(carga)} s para carregar"
    else:
        try:
            _, gpu = modelo_carregado()
            if gpu is not None and gpu < 99:
                causa = f"só {gpu}% do modelo cabe na placa de vídeo; o resto roda no processador"
        except Exception:
            pass
    peso = max(g / 4, 15 / vel if vel else 0)
    return Medida("Modelo", f"{_n(g)} s para uma frase curta, {vel:.0f} pedaços de palavra por segundo", peso, causa)


def _voz(guardar: dict) -> Medida:
    import asyncio
    from routes import jarvis_tts as tts

    async def medir():
        t0 = time.monotonic()
        primeiro, partes = 0.0, []
        async for p in tts._edge_pedacos(FRASE, {"voice": "pt-BR-FranciscaNeural", "rate": "+0%", "pitch": "+0Hz"}):
            primeiro = primeiro or time.monotonic() - t0
            partes.append(p)
        return primeiro, b"".join(partes)
    try:
        g, guardar["mp3"] = asyncio.run(medir())
    except Exception as e:
        log.info("[DIAG] voz: %s", type(e).__name__)
        return Medida("Voz", "o serviço de voz da internet não respondeu", 5, "o serviço de voz não responde e eu espero por ele")
    return Medida("Voz", f"{_n(g)} s até começar a falar", g / 1.5, "o serviço de voz da internet está lento")


def _escuta(mp3: bytes | None) -> Medida:
    from voice_v2 import stt_precise as stt
    if stt._modelo is None and not stt._so_cpu:
        return Medida("Escuta", "não medi: o Whisper não está carregado", None)
    if not mp3:
        return Medida("Escuta", "não medi: precisava da voz para testar", None)
    t0 = time.monotonic()
    stt.transcrever(mp3, True, True, False)
    g = time.monotonic() - t0
    onde = "na placa de vídeo" if stt.rapido() else "no processador"
    return Medida("Escuta", f"{_n(g)} s para entender uma frase ({onde})", g / 1.2, f"o Whisper está lento {onde}")


def _pc() -> Medida:
    import psutil
    cpu, ram = psutil.cpu_percent(interval=0.4), psutil.virtual_memory().percent
    causa = f"o processador está em {cpu:.0f}%" if cpu >= ram else f"a memória está em {ram:.0f}%"
    return Medida("Computador", f"processador em {cpu:.0f}% e memória em {ram:.0f}%", max(cpu, ram) / 92, causa)


def medir() -> list[Medida]:
    """Uma de cada vez: juntas, uma atrasaria a outra. O computador primeiro, antes do esforco."""
    guardar: dict = {}
    saida = []
    for nome, f, prazo in (("Computador", _pc, 3), ("Rede", _rede, 4), ("Modelo", _modelo, 30),
                           ("Voz", lambda: _voz(guardar), 10), ("Escuta", lambda: _escuta(guardar.get("mp3")), 10)):
        try:
            saida.append(com_prazo(f"lentidao-{nome}", f, prazo))
        except TimeoutError:
            saida.append(Medida(nome, f"não terminou em {prazo} s", 20, f"{nome.lower()}: travou na medida"))
        except Exception as e:
            log.info("[DIAG] medida de %s: %s", nome, e)
            saida.append(Medida(nome, "não consegui medir", None))
    return saida


def relato(medidas: list[Medida]) -> tuple[str, str]:
    linhas = "\n".join(f"- {m.nome}: {m.texto}" for m in medidas)
    pior = max((m for m in medidas if m.peso is not None), key=lambda m: m.peso, default=None)
    if pior is None:
        fim = "Não consegui medir nada agora, senhor."
    elif pior.peso <= 1:
        fim = "Medi tudo e agora estou no ritmo normal, senhor. Se foi há pouco, já passou."
    else:
        fim = f"O gargalo é {pior.nome.lower()}, senhor: {pior.causa}."
    return f"{fim}\n\n{linhas}", fim if pior is None or pior.peso <= 1 else f"{fim} Medi {pior.texto}."
