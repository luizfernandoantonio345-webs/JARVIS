"""Escuta local da palavra Sexta-Feira (sem Chrome/Google)."""
from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest

from voice_v2 import escuta_local as el


@pytest.mark.parametrize("texto,chamado,cmd", [
    ("Sexta-Feira, toca Coldplay.", True, "toca Coldplay"),
    ("Sexta-Feira.", True, ""),
    ("Ei, Sexta-Feira, que horas são?", True, "que horas são"),
    ("JavaScript, abre o Visual Studio.", True, "abre o Visual Studio"),   # Whisper ouvindo "Sexta-Feira"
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
    assert _rodar_com(monkeypatch, ["Sexta-Feira, abre o spotify"]) == ["abre o spotify"]


def test_continuacao_junta_sem_repetir_o_nome(monkeypatch):
    feitos = _rodar_com(monkeypatch, ["Sexta-Feira, pesquisa pra mim o preço do", "dólar hoje"])
    assert feitos == ["pesquisa pra mim o preço do dólar hoje"]


def test_sem_continuacao_executa_o_que_ouviu(monkeypatch):
    assert _rodar_com(monkeypatch, ["Sexta-Feira, me fala sobre o"]) == ["me fala sobre o"]


# ── a propria voz da Sexta-Feira ──────────────────────────────────────────────────

def _falando(e):
    e.voz("tocando")
    e.voz_desde -= 5   # comecou a falar antes do trecho

def test_voz_do_jarvis_nao_vira_comando(monkeypatch):
    feitos = _rodar_com(monkeypatch, ["Sexta-Feira, seu assistente, às suas ordens."],
                        antes=_falando)
    assert feitos == []


def test_jarvis_para_interrompe_a_fala(monkeypatch):
    assert _rodar_com(monkeypatch, ["Sexta-Feira, para!"], antes=_falando) == ["para"]


def test_depois_do_fim_volta_ao_normal(monkeypatch):
    def antes(e):
        e.voz("tocando")
        e.voz("fim")
        e.voz_ate = time.time() - 5   # o eco ja passou
        e.voz_desde = e.voz_ate - 3
    assert _rodar_com(monkeypatch, ["Sexta-Feira, abre o spotify"], antes=antes) == ["abre o spotify"]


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


# ── som de fundo (log real de 30/12: "que horas sao?" levou 11 s) ────────────

def _com_musica(voz_s: float, total_s: float) -> np.ndarray:
    """Musica que varia o tempo todo: a energia nunca fica 1,1 s abaixo do limite."""
    rng = np.random.default_rng(3)
    n = int(el.SR * total_s)
    t = np.arange(n) / el.SR
    fundo = rng.normal(0, 0.05, n) * (0.15 + np.abs(np.sin(2 * np.pi * 0.9 * t)))
    return np.concatenate([rng.normal(0, 0.002, el.SR * 2), fundo]).astype(np.float32)


def _cortar_vigiado(x, voz_ate: float):
    """Como a escuta: a cada pedido do segmentador, o detector diz onde a voz acabou."""
    seg, trechos, comeco = el.Segmentador(), [], None
    for i in range(0, len(x) - el.BLOCO, el.BLOCO):
        r = seg.bloco(x[i:i + el.BLOCO])
        if seg.falando and comeco is None:
            comeco = i / el.SR - el.PRE_ROLL_S
        if seg.vigia:
            (fala, audio), seg.vigia = seg.vigia, None
            total = len(audio) / el.SR
            inicio = seg.dur - total
            seg.ouvi(fala, max(0.0, min(total, voz_ate - inicio)) if voz_ate else 0.0, total)
        if r is not None:
            trechos.append(len(r) / el.SR)
    return trechos


def test_musica_de_fundo_nao_segura_a_resposta():
    x = _com_musica(2.5, 12)
    assert not _cortar(x) or _cortar(x)[0] > 8                 # so pela energia: espera quase tudo
    trechos = _cortar_vigiado(x, voz_ate=2.5)
    assert trechos and trechos[0] <= 2.5 + el.PAUSA_FIM_S + el.VIGIA_S + 0.2


def test_barulho_sem_voz_e_largado_e_nao_vira_trecho():
    assert _cortar_vigiado(_com_musica(0, 8), voz_ate=0) == []


def test_resposta_atrasada_do_detector_nao_corta_a_frase():
    seg = el.Segmentador()
    x = _com_musica(9, 6)
    for i in range(0, len(x) - el.BLOCO, el.BLOCO):
        assert seg.bloco(x[i:i + el.BLOCO]) is None or seg.dur > 5
        if seg.falando and seg.dur < 1.2:
            seg.ouvi(seg.fala_id, 1.0, 1.0)                    # respondeu uma vez, com voz ate o fim, e atrasou
    seg.ouvi(seg.fala_id - 1, 0.5, 5.0)                        # resposta de outra fala: ignorada
    assert not seg._voz or seg._voz[1] < 5


def test_frase_igual_em_duas_previas_fecha():
    e = el.EscutaLocal(None, None)
    r = {"accepted": True, "text": "Sexta-feira, que horas são?", "confidence": 0.71}
    assert not e._frase_firme(1, r)
    assert not e._frase_firme(1, r)                            # cedo demais
    e._dito = (1, e._dito[1], e._dito[2] - 1)
    assert e._frase_firme(1, r)
    e._dito = (1, e._dito[1], e._dito[2] - 1)
    assert not e._frase_firme(2, r)                            # outra fala
    assert not e._frase_firme(2, {**r, "text": "me passa o sal"})
    assert not e._frase_firme(2, {**r, "text": "Sexta-feira, me fala sobre o"})


def test_detector_de_verdade():
    pytest.importorskip("faster_whisper")
    from _vozes import DONO, falar
    rng = np.random.default_rng(0)
    assert el.fala_ate(rng.normal(0, 0.02, el.SR * 3).astype(np.float32)) == 0.0
    ate = el.fala_ate(falar(DONO, s=2.0, silencio=(0.3, 2.0)))
    assert ate == 0.0 or ate < 3.2                             # voz sintetica: se ouvir, tem de parar no fim dela
