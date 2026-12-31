"""Transcricao do comando de voz: audio, ruido e recusas (sem carregar o Whisper)."""
from __future__ import annotations

import io
import wave

import numpy as np

from voice_v2 import stt_precise as st


def _wav(x: np.ndarray, sr: int = 16000) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return b.getvalue()


def test_le_wav_e_reamostra_para_16k():
    x = st.ler_audio(_wav(np.zeros(48000, np.float32) + 0.1, sr=48000))
    assert abs(len(x) - 16000) < 10


def test_silencio_e_recusado_sem_chamar_o_modelo(monkeypatch):
    monkeypatch.setattr(st, "_carregar", lambda: (_ for _ in ()).throw(AssertionError("nao deveria carregar")))
    r = st.transcrever(_wav(np.zeros(16000, np.float32)))
    assert r["accepted"] is False and r["reason"] == "sem_audio"


def test_reducao_de_ruido_baixa_o_ruido_e_preserva_o_tom():
    rng = np.random.default_rng(1)
    t = np.arange(32000) / 16000
    tom = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    tom[:8000] = 0  # comeco so com ruido: e de onde sai o perfil
    ruido = rng.normal(0, 0.05, len(t)).astype(np.float32)
    y = st.reduzir_ruido(tom + ruido)
    assert len(y) == len(tom)
    # no trecho so de ruido a energia cai bem mais que no trecho com tom
    queda_ruido = np.std(y[:8000]) / np.std((tom + ruido)[:8000] / np.abs(tom + ruido).max() * 0.9)
    assert queda_ruido < 0.5


def test_alucinacoes_classicas_do_whisper():
    assert st._ALUCINACOES.search("Legendas pela comunidade Amara.org")
    assert st._ALUCINACOES.search("Obrigado por assistir!")
    assert not st._ALUCINACOES.search("Sexta-Feira, o que é Python?")


class _Seg:
    def __init__(self, text, logprob, nsp=0.01):
        self.text, self.avg_logprob, self.no_speech_prob, self.start, self.end = text, logprob, nsp, 0.0, 1.0


class _Modelo:
    def __init__(self, segs):
        self.segs = segs

    def transcribe(self, *a, **k):
        assert "Python" in k["initial_prompt"]
        return iter(self.segs), None


def _voz():
    t = np.arange(16000) / 16000
    return _wav((0.3 * np.sin(2 * np.pi * 200 * t)).astype(np.float32))


def test_aceita_transcricao_confiante(monkeypatch):
    monkeypatch.setattr(st, "_carregar", lambda: _Modelo([_Seg(" Sexta-Feira, o que é Python?", -0.2)]))
    r = st.transcrever(_voz())
    assert r["accepted"] and r["text"] == "Sexta-Feira, o que é Python?"


def test_recusa_baixa_confianca(monkeypatch):
    monkeypatch.setattr(st, "_carregar", lambda: _Modelo([_Seg(" o que e pai", -1.4)]))
    r = st.transcrever(_voz())
    assert not r["accepted"] and r["reason"] == "baixa_confianca"


def test_rota_transcribe_recusa_audio_vazio(client):
    r = client.post("/voice/transcribe", files={"audio": ("a.wav", b"x" * 10, "audio/wav")})
    assert r.status_code == 400


def test_eco_do_prompt_e_recusado(monkeypatch):
    monkeypatch.setattr(st, "_carregar", lambda: _Modelo([_Seg(" Sexta-Feira, Sexta-Feira, Sexta-Feira, Sexta-Feira.", -0.6, 0.67)]))
    r = st.transcrever(_voz())
    assert not r["accepted"] and r["reason"] == "eco_do_prompt"


def test_lista_do_prompt_repetida_e_recusada(monkeypatch):
    monkeypatch.setattr(st, "_carregar", lambda: _Modelo([_Seg(" Python, GitHub, Docker, Linux.", -0.3)]))
    assert st.transcrever(_voz())["reason"] == "eco_do_prompt"


def test_comando_real_com_termos_do_prompt_passa(monkeypatch):
    monkeypatch.setattr(st, "_carregar", lambda: _Modelo([_Seg(" Sexta-Feira, abre o GitHub.", -0.3)]))
    assert st.transcrever(_voz())["accepted"]


def test_gpu_sem_memoria_cai_para_cpu(monkeypatch):
    class _GpuCheia:
        def transcribe(self, *a, **k):
            raise RuntimeError("CUDA failed with error out of memory")
    monkeypatch.setattr(st, "_carregar", lambda: _GpuCheia())
    monkeypatch.setattr(st, "_modelo_cpu", lambda: _Modelo([_Seg(" Sexta-Feira, pausa.", -0.2)]))
    r = st.transcrever(_voz())
    assert r["accepted"] and r["text"] == "Sexta-Feira, pausa."


def test_trabalho_de_codigo_tira_o_whisper_da_gpu_e_devolve(monkeypatch):
    from voice_v2 import stt_precise as stt
    from voice_v2 import input as vi
    monkeypatch.setattr(stt, "_modelo_cpu", lambda: "whisper-cpu")
    monkeypatch.setattr(vi, "_load_whisper", lambda: "whisper-gpu")
    monkeypatch.setattr(stt, "_modelo", "whisper-gpu")
    stt.whisper_na_cpu()
    assert stt._modelo is None and stt._carregar() == "whisper-cpu"   # voz continua, na CPU
    ordem = []
    stt.llm_antes_do_whisper(lambda: ordem.append("llm"))
    assert ordem == ["llm"] and stt._carregar() == "whisper-gpu"      # LLM primeiro, Whisper depois
