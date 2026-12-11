"""Escuta local da palavra JARVIS (sem Chrome/Google)."""
from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest

from voice_v2 import escuta_local as el


@pytest.mark.parametrize("texto,chamado,cmd", [
    ("JARVIS, toca Coldplay.", True, "toca Coldplay"),
    ("Jarvis.", True, ""),
    ("Ei, Jarvis, que horas são?", True, "que horas são"),
    ("JavaScript, abre o Visual Studio.", True, "abre o Visual Studio"),   # Whisper ouvindo "JARVIS"
    ("E agora vamos para as notícias do esporte.", False, ""),
    ("O que é JavaScript?", False, ""),
])
def test_chamado(texto, chamado, cmd):
    assert el.tem_chamado(texto) == (chamado, cmd)


def _fala_simulada(seg_fala=1.0, ruido=0.002):
    rng = np.random.default_rng(0)
    sr = el.SR
    silencio = lambda s: rng.normal(0, ruido, int(sr * s)).astype(np.float32)
    t = np.arange(int(sr * seg_fala)) / sr
    voz = (0.15 * np.sin(2 * np.pi * 180 * t) * (1 + np.sin(2 * np.pi * 4 * t))).astype(np.float32)
    return np.concatenate([silencio(2.0), voz + silencio(seg_fala), silencio(1.5)])


def _cortar(x):
    seg, trechos = el.Segmentador(), []
    for i in range(0, len(x) - el.BLOCO, el.BLOCO):
        r = seg.bloco(x[i:i + el.BLOCO])
        if r is not None:
            trechos.append(len(r) / el.SR)
    return trechos


def test_segmenta_uma_fala_no_meio_do_silencio():
    trechos = _cortar(_fala_simulada(1.0))
    assert len(trechos) == 1 and 1.0 <= trechos[0] <= 1.0 + el.PRE_ROLL_S + el.PAUSA_FIM_S + 0.3  # fala + pre-roll + pausa


def test_so_ruido_nao_gera_trecho():
    rng = np.random.default_rng(1)
    assert _cortar(rng.normal(0, 0.003, el.SR * 5).astype(np.float32)) == []


def test_bipe_e_wav_valido():
    b = el.bipe_wav()
    assert b[:4] == b"RIFF" and len(b) > 5000


async def test_com_janela_aberta_quem_executa_e_a_janela(monkeypatch):
    import main
    enviados = []

    async def para_locais(msg):
        enviados.append(msg)
        return 1
    monkeypatch.setattr(main.manager, "enviar_locais", para_locais)
    await main._executar_comando_voz("toca Coldplay")
    assert enviados == [{"type": "comando_voz", "texto": "toca Coldplay"}]


def test_comando_falado_no_pc_nao_vai_para_o_iphone(client):
    """Janela do PC (localhost) recebe; a do iPhone (Tailscale) nao: senao a
    mesma ordem seria executada duas vezes."""
    import main
    with client.websocket_connect("/ws/jarvis", headers={"origin": "http://localhost:8000", "host": "localhost:8000"}) as pc:
        pc.receive_json()
        assert len(main.manager.janelas_locais()) == 1
        r = client.post("/voice/ouvir")
        assert r.json() == {"janelas": 1}
        assert pc.receive_json() == {"type": "ouvir"}
    assert main.manager.janelas_locais() == []


@pytest.mark.parametrize("texto,parou", [
    ("me fala sobre o", True), ("pesquisa o preço do dólar e", True), ("abre o spotify", False),
    ("qual a previsão para", True), ("toca música,", True), ("quanto está o dólar hoje?", False),
])
def test_frase_incompleta(texto, parou):
    assert el.incompleta(texto) is parou


def _rodar_com(monkeypatch, falas, espera=0.6, antes=None):
    """Roda o laço com transcricoes falsas; devolve os comandos executados."""
    import numpy as np
    monkeypatch.setattr(el, "CONTINUA_S", 0.3)
    monkeypatch.setattr(el.EscutaLocal, "_captura", lambda self: None)
    fila = iter(falas)
    monkeypatch.setattr("voice_v2.stt_precise.transcrever",
                        lambda *a, **k: {"accepted": True, "text": next(fila), "confidence": 0.9})
    feitos = []

    async def entregar(cmd):
        feitos.append(cmd)

    async def cenario():
        e = el.EscutaLocal(asyncio.get_running_loop(), entregar)
        if antes:
            antes(e)
        tarefa = asyncio.create_task(e.rodar())
        for _ in falas:
            e.fila.put_nowait((np.zeros(1600, dtype="float32"), time.time()))
            await asyncio.sleep(0.05)
        await asyncio.sleep(espera)
        e.parar()
        tarefa.cancel()
    asyncio.run(cenario())
    return feitos


def test_frase_completa_executa_na_hora(monkeypatch):
    assert _rodar_com(monkeypatch, ["JARVIS, abre o spotify"]) == ["abre o spotify"]


def test_continuacao_junta_sem_repetir_o_nome(monkeypatch):
    feitos = _rodar_com(monkeypatch, ["JARVIS, pesquisa pra mim o preço do", "dólar hoje"])
    assert feitos == ["pesquisa pra mim o preço do dólar hoje"]


def test_sem_continuacao_executa_o_que_ouviu(monkeypatch):
    assert _rodar_com(monkeypatch, ["JARVIS, me fala sobre o"]) == ["me fala sobre o"]


# ── a propria voz do JARVIS ──────────────────────────────────────────────────

def _falando(e):
    e.voz("tocando")
    e.voz_desde -= 5   # comecou a falar antes do trecho

def test_voz_do_jarvis_nao_vira_comando(monkeypatch):
    feitos = _rodar_com(monkeypatch, ["JARVIS, seu assistente, às suas ordens."],
                        antes=_falando)
    assert feitos == []


def test_jarvis_para_interrompe_a_fala(monkeypatch):
    assert _rodar_com(monkeypatch, ["JARVIS, para!"], antes=_falando) == ["para"]


def test_depois_do_fim_volta_ao_normal(monkeypatch):
    def antes(e):
        e.voz("tocando")
        e.voz("fim")
        e.voz_ate = time.time() - 5   # o eco ja passou
        e.voz_desde = e.voz_ate - 3
    assert _rodar_com(monkeypatch, ["JARVIS, abre o spotify"], antes=antes) == ["abre o spotify"]


def test_intervalo_da_voz(monkeypatch):
    agora = [1000.0]
    monkeypatch.setattr(el.time, "time", lambda: agora[0])
    e = el.EscutaLocal(None, None)
    assert not e.sobre_a_voz(990, 995)            # nunca falou
    e.voz("tocando")                              # 1000
    agora[0] = 1004
    e.voz("tocando")                              # segunda frase: o inicio continua 1000
    agora[0] = 1008
    e.voz("fim")                                  # fim + eco = 1008,4
    assert e.voz_desde == 1000
    assert e.sobre_a_voz(1002, 1003)              # durante
    assert e.sobre_a_voz(995, 1001)               # comecou antes e entrou na fala
    assert e.sobre_a_voz(1008.2, 1009)            # no eco
    assert not e.sobre_a_voz(990, 999)            # antes
    assert not e.sobre_a_voz(1008.5, 1010)        # depois do eco
    agora[0] = 1020
    e.voz("tocando")                              # nova fala: novo inicio
    assert e.voz_desde == 1020
    assert not e.sobre_a_voz(1010, 1015)
