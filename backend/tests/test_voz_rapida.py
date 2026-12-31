"""Velocidade da voz: previa durante a pausa, encerramento antecipado e audio ao vivo."""
from __future__ import annotations

import asyncio
import io
import sys
import time
import types

import numpy as np
import pytest

from voice_v2 import escuta_local as el
from voice_v2 import stt_precise


def _res(texto, conf=0.9, ok=True):
    return {"accepted": ok, "text": texto, "confidence": conf}


# ── quanto esperar ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto,armado,pausa", [
    ("Sexta-Feira, pausa.", False, el.PREVIA_S),
    ("Sexta-Feira, próxima música.", False, el.PREVIA_S),
    ("Sexta-Feira, volume 30.", False, el.PREVIA_S),
    ("Sexta-Feira, para!", False, el.PREVIA_S),
    ("Sexta-Feira.", False, el.PREVIA_S),                          # bipe logo
    ("Pausa.", True, el.PREVIA_S),                            # depois do bipe
    ("Sexta-Feira, o que é Python?", False, el.PAUSA_PERGUNTA_S),
    ("Sexta-Feira, aumenta o volume.", False, el.PAUSA_FIM_S),     # "... para 80"
    ("Sexta-Feira, toca Coldplay.", False, el.PAUSA_FIM_S),        # "... no YouTube"
    ("Sexta-Feira, pesquisa pra mim o", False, el.PAUSA_FIM_S),
    ("Pausa.", False, el.PAUSA_FIM_S),                        # conversa/TV
])
def test_pausa_para(texto, armado, pausa):
    assert el.pausa_para(_res(texto), armado) == pausa


def test_na_duvida_espera_a_pausa_inteira():
    assert el.pausa_para(_res("Sexta-Feira, pausa.", conf=0.5), False) == el.PAUSA_FIM_S
    assert el.pausa_para(_res("Sexta-Feira, pausa.", ok=False), False) == el.PAUSA_FIM_S


# ── segmentador ──────────────────────────────────────────────────────────────

def _silencio(s):
    return np.random.default_rng(0).normal(0, 0.002, int(el.SR * s)).astype(np.float32)


def _voz(s):
    t = np.arange(int(el.SR * s)) / el.SR
    return (0.15 * np.sin(2 * np.pi * 180 * t)).astype(np.float32) + _silencio(s)


def _passar(x, na_previa):
    """[(segundos do trecho, silencio no fim)] e quantas previas houve."""
    seg, trechos, previas = el.Segmentador(), [], 0
    for i in range(0, len(x) - el.BLOCO, el.BLOCO):
        r = seg.bloco(x[i:i + el.BLOCO])
        if seg.previa:
            previas += 1
            na_previa(seg, seg.previa[0])
            seg.previa = None
        if r is not None:
            trechos.append((len(r) / el.SR, seg.encerrou))
    return trechos, previas


def test_comando_fechado_encerra_antes_da_pausa_inteira():
    x = np.concatenate([_silencio(2), _voz(1), _silencio(2)])
    (lento,), _ = _passar(x, lambda seg, pid: None)
    (rapido,), previas = _passar(x, lambda seg, pid: seg.antecipar(pid, el.PREVIA_S))
    assert previas == 1
    assert lento[1] == pytest.approx(el.PAUSA_FIM_S, abs=0.05)
    assert rapido[1] < 0.55


def test_previa_de_pausa_que_acabou_nao_corta_a_frase():
    """A resposta chegou atrasada, quando a pessoa ja tinha voltado a falar."""
    x = np.concatenate([_silencio(2), _voz(1), _silencio(0.6), _voz(1), _silencio(2)])
    ids = []

    def atrasada(seg, pid):
        ids.append(pid)
        if len(ids) == 2:
            seg.antecipar(ids[0], el.PREVIA_S)
    trechos, previas = _passar(x, atrasada)
    assert previas == 2 and len(set(ids)) == 2
    assert len(trechos) == 1 and trechos[0][0] > 2.6      # as duas partes juntas


# ── a previa e aproveitada ───────────────────────────────────────────────────

def _cenario(monkeypatch, mesma_pausa, gpu=True):
    chamadas, feitos = [], []
    monkeypatch.setattr(stt_precise, "rapido", lambda: gpu)
    monkeypatch.setattr(stt_precise, "_guardar_clipe", lambda *a: None)
    monkeypatch.setattr(stt_precise, "transcrever",
                        lambda d, *a, **k: chamadas.append(len(d)) or _res("Sexta-Feira, pausa."))
    monkeypatch.setattr(el.EscutaLocal, "_captura", lambda self: None)

    async def entregar(cmd):
        feitos.append(cmd)

    async def rodar():
        e = el.EscutaLocal(asyncio.get_running_loop(), entregar)
        tarefa = asyncio.create_task(e.rodar())
        audio, seg = np.zeros(1600, dtype="float32"), el.Segmentador()
        e.adiantar(seg, 7, audio)
        await asyncio.sleep(0.1)
        e.fila.put_nowait(el.Trecho(audio, time.time(), 0.5, 7 if mesma_pausa else 8))
        await asyncio.sleep(0.2)
        e.parar()
        tarefa.cancel()
        return seg
    return asyncio.run(rodar()), chamadas, feitos


def test_previa_poupa_a_segunda_transcricao(monkeypatch):
    seg, chamadas, feitos = _cenario(monkeypatch, mesma_pausa=True)
    assert feitos == ["pausa"] and len(chamadas) == 1
    assert seg._antecipada == (7, el.PREVIA_S)


def test_previa_de_outra_pausa_e_descartada(monkeypatch):
    _, chamadas, feitos = _cenario(monkeypatch, mesma_pausa=False)
    assert feitos == ["pausa"] and len(chamadas) == 2


def test_sem_gpu_nao_ha_previa(monkeypatch):
    _, chamadas, feitos = _cenario(monkeypatch, mesma_pausa=True, gpu=False)
    assert feitos == ["pausa"] and len(chamadas) == 1


def test_rota_de_previa(client, monkeypatch):
    monkeypatch.setattr(stt_precise, "transcrever", lambda *a, **k: _res("Sexta-Feira, pausa."))
    arq = lambda: {"audio": ("c.wav", io.BytesIO(b"\0" * 2000), "audio/wav")}
    monkeypatch.setattr(stt_precise, "rapido", lambda: False)
    r = client.post("/voice/transcribe", files=arq(), data={"previa": "1"}).json()
    assert r["reason"] == "previa_indisponivel"
    monkeypatch.setattr(stt_precise, "rapido", lambda: True)
    r = client.post("/voice/transcribe", files=arq(), data={"previa": "1"}).json()
    assert r["encerrar_ms"] == int(el.PREVIA_S * 1000)
    assert "encerrar_ms" not in client.post("/voice/transcribe", files=arq()).json()
    assert client.post("/voice/retomar").json() == {"ok": True}


# ── voz ao vivo e cache ──────────────────────────────────────────────────────

@pytest.fixture
def edge(monkeypatch):
    import routes.jarvis_tts as tts
    chamadas = []

    class Falso:
        pedacos = [b"\xff" * 80, b"\xfe" * 80]

        def __init__(self, texto, *a, **k):
            chamadas.append(texto)

        async def stream(self):
            for p in Falso.pedacos:
                if isinstance(p, Exception):
                    raise p
                yield {"type": "audio", "data": p}

    async def perfil(_):
        return {"voice": "v", "rate": "+0%", "pitch": "+0Hz"}
    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=Falso))
    monkeypatch.setattr(tts, "_perfil_de_voz", perfil)
    monkeypatch.setattr(tts, "_edge_falhou_em", 0.0)
    monkeypatch.setattr(tts, "_sintetizar_piper", lambda t: b"RIFF" + b"\0" * 200)
    tts._cache.clear()
    yield types.SimpleNamespace(tts=tts, chamadas=chamadas, Falso=Falso)
    tts._cache.clear()


def test_voz_ao_vivo_nao_e_segurada_pelo_gzip(client, edge):
    r = client.get("/tts-iron/tts", params={"text": "Pois não, senhor.", "stream": 1})
    assert r.content == b"".join(edge.Falso.pedacos)
    assert r.headers["content-encoding"] == "identity" and "content-length" not in r.headers


def test_fala_repetida_sai_do_cache(client, edge):
    um = client.get("/tts-iron/tts", params={"text": "Volume em 30%.", "stream": 1})
    dois = client.get("/tts-iron/tts", params={"text": "Volume em 30%.", "stream": 1})
    assert um.content == dois.content and len(edge.chamadas) == 1
    assert "content-length" in dois.headers               # a tela toca o arquivo inteiro


def test_fala_longa_nao_ocupa_o_cache(client, edge):
    client.get("/tts-iron/tts", params={"text": "a" * (edge.tts.CACHE_TEXTO_MAX + 1)})
    assert not edge.tts._cache


def test_ao_vivo_com_o_edge_fora_usa_a_voz_local(client, edge):
    edge.Falso.pedacos = [TimeoutError("sem rede")]
    r = client.get("/tts-iron/tts", params={"text": "oi", "stream": 1})
    assert r.headers["x-jarvis-tts"] == "piper"


async def test_queda_no_meio_nao_vai_para_o_cache(edge):
    edge.Falso.pedacos = [b"\xff" * 200, TimeoutError("travou")]
    resp = await edge.tts._edge_ao_vivo("oi", {"voice": "v", "rate": "", "pitch": ""})
    with pytest.raises(TimeoutError):
        async for _ in resp.body_iterator:
            pass
    assert not edge.tts._cache and edge.tts._edge_falhou_em > 0


async def test_jarvis_para_nao_espera_continuacao(monkeypatch):
    """"para" tambem e preposicao: "Sexta-Feira, para" esperava 2,5 s pelo resto."""
    monkeypatch.setattr(stt_precise, "transcrever", lambda *a, **k: _res("Sexta-Feira, para."))
    monkeypatch.setattr(el.EscutaLocal, "_captura", lambda self: None)
    feitos = []

    async def entregar(cmd):
        feitos.append(cmd)
    e = el.EscutaLocal(asyncio.get_running_loop(), entregar)
    tarefa = asyncio.create_task(e.rodar())
    e.fila.put_nowait(el.Trecho(np.zeros(1600, dtype="float32"), time.time()))
    await asyncio.sleep(0.3)
    e.parar()
    tarefa.cancel()
    assert feitos == ["para"]
