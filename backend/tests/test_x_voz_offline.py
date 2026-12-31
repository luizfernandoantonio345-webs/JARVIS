"""Voz sem internet: tom medido, reserva sempre feminina e frases prontas em disco."""
from __future__ import annotations

import asyncio
import io
import json
import sys
import time
import types
import wave

import numpy as np
import pytest

import extras
from extras import voz_offline as vo
from extras._voz_offline import frases, reserva, timbre
from services import chat_service as cs

SR = 22050


def fala(f0=115.0, dur=3.0, seed=0):
    """Vogal com formantes, melodia e silabas, e um chiado entre elas."""
    r, n = np.random.default_rng(seed), int(SR * dur)
    t = np.arange(n) / SR
    f = f0 * (1 + 0.12 * np.sin(2 * np.pi * 0.7 * t))
    fonte = r.normal(0, 0.01, n)
    fonte[1:] += np.diff(np.floor(np.cumsum(f) / SR)) > 0
    w = np.fft.rfftfreq(n, 1 / SR)
    h = np.ones(len(w), complex)
    for fo, b in ((650, 90), (1200, 110), (2500, 160), (3500, 250)):
        h *= fo * fo / ((fo * fo - w * w) + 1j * w * b)
    y = np.fft.irfft(np.fft.rfft(fonte) * h, n)
    env = np.clip(8 * np.abs(np.sin(np.pi * 1.2 * t)) - 1, 0, 1)
    return y / np.abs(y).max() * env * 0.6 + r.normal(0, 0.05, n) * (env < 0.05)


def para_wav(x):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return b.getvalue()


def do_wav(dados):
    with wave.open(io.BytesIO(dados), "rb") as w:
        return w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), dtype="<i2") / 32768


# ── o ajuste de tom ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("f0", [90, 115, 150])
@pytest.mark.parametrize("st", [4, 6])
def test_tom_sobe_o_pedido_e_a_duracao_fica(f0, st):
    x = fala(f0)
    y = timbre.mudar(x, SR, st)
    subiu = 12 * np.log2(timbre.tom_medio(y, SR) / timbre.tom_medio(x, SR))
    assert subiu == pytest.approx(st, abs=0.4)
    assert len(y) == len(x) and np.abs(y).max() <= timbre.TETO and np.isfinite(y).all()
    assert y.std() == pytest.approx(x.std(), rel=0.05)


def test_silabas_ficam_no_lugar():
    x = fala()
    y = timbre.mudar(x, SR, 6)
    vol = lambda s: np.sqrt((s[: len(s) // 662 * 662].reshape(-1, 662) ** 2).mean(axis=1))
    assert np.corrcoef(vol(x), vol(y))[0, 1] > 0.95


def _formante(x):
    n = 2048
    q = np.lib.stride_tricks.sliding_window_view(x, n)[::512] * np.hanning(n)
    k = np.hanning(33) / np.hanning(33).sum()
    s = np.convolve(np.sqrt((np.abs(np.fft.rfft(q)) ** 2).mean(axis=0)), k, "same")
    w = np.fft.rfftfreq(n, 1 / SR)
    m = (w > 2000) & (w < 3300)
    return w[m][s[m].argmax()]


def test_formantes_sobem_menos_que_o_tom():
    x = fala()
    razao = _formante(timbre.mudar(x, SR, 6)) / _formante(x)
    assert 1.1 < razao < 1.28                    # o tom subiu 1,41


def test_volume_no_talo_nao_estoura():
    x = fala()
    y = timbre.mudar(x / np.abs(x).max(), SR, 6)
    assert np.abs(y).max() <= timbre.TETO


def test_e_rapido_o_bastante():
    x = fala(dur=6)
    timbre.mudar(x[:SR], SR, 6)
    gasto = []
    for _ in range(3):                           # a menor: a maquina de testes e dividida
        t = time.perf_counter()
        timbre.mudar(x, SR, 6)
        gasto.append(time.perf_counter() - t)
    assert min(gasto) < 0.3 * 6


@pytest.mark.parametrize("x", [np.zeros(0), np.zeros(100), np.zeros(SR), np.random.default_rng(1).normal(0, 0.1, SR)])
def test_sem_voz_passa_como_esta(x):
    y = timbre.mudar(x, SR, 6)
    assert len(y) == len(x) and np.isfinite(y).all()


# ── a reserva ────────────────────────────────────────────────────────────────

@pytest.fixture
def piper(monkeypatch, tmp_path):
    """Piper de mentira; cada modelo tem o seu tom."""
    tons, ditas = {"pt_BR-faber-medium": 115.0}, []

    class Voz:
        def __init__(self, f0):
            self.f0 = f0

        @classmethod
        def load(cls, caminho):
            return cls(next(v for k, v in tons.items() if k in caminho))

        def synthesize_wav(self, texto, w):
            ditas.append(texto)
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes((fala(self.f0, 1.5) * 32767).astype("<i2").tobytes())

    def modelo(nome, f0, lingua="pt_BR"):
        tons[nome] = f0
        a = tmp_path / f"{nome}.onnx"
        a.write_bytes(b"x")
        (tmp_path / f"{nome}.onnx.json").write_text(json.dumps({"language": {"code": lingua}}), encoding="utf-8")
        return a
    monkeypatch.setitem(sys.modules, "piper", types.SimpleNamespace(PiperVoice=Voz))
    monkeypatch.setattr(reserva, "PASTA", tmp_path)
    for k, v in (("_voz", None), ("_modelo", None), ("_hz", 0.0), ("_erro", ""), ("_pedidas", {})):
        monkeypatch.setattr(reserva, k, v)
    monkeypatch.delenv("JARVIS_PIPER_VOZ", raising=False)
    monkeypatch.delenv("JARVIS_VOZ_RESERVA_SEMITONS", raising=False)
    modelo("pt_BR-faber-medium", 115.0)
    return types.SimpleNamespace(modelo=modelo, ditas=ditas)


def _hz(dados):
    sr, x = do_wav(dados)
    return timbre.tom_medio(x, sr)


def test_faber_sai_feminino(piper):
    dados = reserva.sintetizar("Bom dia, senhor.")
    assert _hz(dados) == pytest.approx(115 * 2 ** 0.5, rel=0.05)
    assert len(do_wav(dados)[1]) == pytest.approx(1.5 * SR, rel=0.03)
    assert reserva.estado()["semitons"] == reserva.SEMITONS


def test_modelo_feminino_tem_preferencia_e_sai_intacto(piper):
    piper.modelo("pt_BR-zelia-medium", 205.0)
    piper.modelo("en_US-amy-low", 210.0, "en_US")
    assert reserva.escolher().stem == "pt_BR-zelia-medium"
    assert _hz(reserva.sintetizar("oi")) == pytest.approx(205, rel=0.05) and reserva.estado()["semitons"] == 0


def test_outro_modelo_masculino_tambem_e_ajustado(piper, monkeypatch):
    a = piper.modelo("pt_BR-outro-medium", 110.0)
    monkeypatch.setenv("JARVIS_PIPER_VOZ", str(a))
    assert _hz(reserva.sintetizar("oi")) > 145


def test_zero_e_a_voz_original(piper, monkeypatch):
    monkeypatch.setenv("JARVIS_VOZ_RESERVA_SEMITONS", "0")
    assert _hz(reserva.sintetizar("oi")) == pytest.approx(115, rel=0.05)


@pytest.mark.parametrize("valor,st", [("", 6), ("abc", 6), ("nan", 6), ("4,5", 4.5), ("-3", 0), ("50", 9)])
def test_semitons_do_env(monkeypatch, valor, st):
    monkeypatch.setenv("JARVIS_VOZ_RESERVA_SEMITONS", valor)
    assert reserva.semitons() == st


def test_ajuste_quebrado_nao_traz_a_voz_masculina(piper, monkeypatch):
    monkeypatch.setattr(timbre, "mudar", lambda *a: 1 / 0)
    assert _hz(reserva.sintetizar("oi")) > 150


def test_caminho_errado_no_env_usa_a_pasta(piper, monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_PIPER_VOZ", str(tmp_path / "nao_existe.onnx"))
    assert reserva.escolher().stem == "pt_BR-faber-medium"


def test_sem_modelo_diz_o_que_falta(piper, monkeypatch, tmp_path):
    monkeypatch.setattr(reserva, "PASTA", tmp_path / "vazia")
    assert reserva.sintetizar("oi") is None and "models/piper" in reserva.falta()


# ── a conversa ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("q", [
    "testa sua voz offline", "Sexta-Feira, testa a sua voz offline.", "teste a voz de reserva", "quero ouvir sua voz offline",
    "me mostra sua voz sem internet", "testa sua voz off-line por favor", "faz um teste da sua voz offline",
    "pode testar sua voz sem internet, senhora?"])
def test_pedidos_que_casam(q):
    assert vo.serve(q, "s")


@pytest.mark.parametrize("q", [
    "testa sua voz", "testa a internet", "bom dia", "como funciona síntese de voz offline?", "minha voz está offline no discord",
    "toca the voice", "me lembra de testar a voz offline amanhã às 9h", "pesquisa voz offline em português",
    "cria um site com voz offline", "fala com a minha mãe", "testa o modo offline do spotify", "usa a voz do ultron"])
def test_conversa_comum_nao_casa(q):
    assert not vo.serve(q, "s")


@pytest.fixture
def so_este(monkeypatch):
    monkeypatch.setattr(extras, "_modulos", [vo])


@pytest.fixture
def tts(monkeypatch, tmp_path):
    import routes.jarvis_tts as m
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "dados"))
    monkeypatch.setattr(m, "_edge_falhou_em", 0.0)
    monkeypatch.setattr(m, "_edge_ok_em", 0.0)
    m._cache.clear()
    yield m
    m._cache.clear()


def _edge(monkeypatch, audio=b"\xff" * 4000):
    pedidas = []

    class Falso:
        def __init__(self, texto, voz, **k):
            pedidas.append((texto, voz))

        async def stream(self):
            if isinstance(audio, Exception):
                raise audio
            yield {"type": "audio", "data": audio}

    async def vozes():
        return []
    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=Falso, list_voices=vozes))
    return pedidas


def test_testa_sua_voz_sai_pela_reserva_mesmo_com_internet(client, so_este, piper, tts, monkeypatch):
    pedidas = _edge(monkeypatch)
    ev = [e for e in cs.responder("testa sua voz offline", "voz1") if e.get("response")][-1]
    assert ev["fala"] == vo.FRASE and "faber" in ev["response"] and "6 semitons" in ev["response"]
    r = client.get("/tts-iron/tts", params={"text": ev["fala"], "stream": 1})
    assert r.headers["x-jarvis-tts"] == "piper" and _hz(r.content) > 150 and not pedidas
    assert _hz(asyncio.run(tts.sintetizar_wav(ev["fala"]))) > 150
    # so aquela frase: o resto continua com a voz de sempre
    assert client.get("/tts-iron/tts", params={"text": "Bom dia"}).headers["x-jarvis-tts"] == "ok"


def test_sem_piper_explica_e_nao_finge(so_este, piper, monkeypatch, tmp_path):
    monkeypatch.setattr(reserva, "PASTA", tmp_path / "vazia")
    ev = [e for e in cs.responder("testa sua voz offline", "voz2") if e.get("response")][-1]
    assert "Não tenho voz" in ev["response"] and not reserva.pedida(vo.FRASE)


def test_estado(client, piper, tts, monkeypatch):
    _edge(monkeypatch)
    e = client.get("/x/voz_offline/estado").json()
    assert e["em_uso"] == "pt-BR-FranciscaNeural" and not e["internet_falhou"] and e["reserva"]["disponivel"]
    _edge(monkeypatch, OSError("sem rede"))
    assert client.get("/tts-iron/tts", params={"text": "O senhor tem dois lembretes."}).headers["x-jarvis-tts"] == "piper"
    e = client.get("/x/voz_offline/estado").json()
    assert e["em_uso"] == "pt_BR-faber-medium" and e["internet_falhou"] and e["reserva"]["tom_natural_hz"] > 100


# ── frases prontas ───────────────────────────────────────────────────────────

def test_frase_pronta_mantem_a_voz_quando_a_internet_cai(client, piper, tts, monkeypatch):
    pedidas = _edge(monkeypatch)
    assert asyncio.run(frases.preparar(tts.mp3_da_internet, pausa=0)) == len(frases._CHAVES)
    assert {v for _, v in pedidas} == {"pt-BR-FranciscaNeural"} and not tts._cache
    assert asyncio.run(frases.preparar(tts.mp3_da_internet, pausa=0)) == 0       # ja estao la
    _edge(monkeypatch, OSError("sem rede"))
    for _ in range(2):                                                       # a queda, e os 60 s seguintes
        r = client.get("/tts-iron/tts", params={"text": "Não entendi, senhor.", "stream": 1})
        assert r.headers["x-jarvis-tts"] == "disco" and r.content == b"\xff" * 4000
    assert client.get("/tts-iron/tts", params={"text": "Seu saldo é 10."}).headers["x-jarvis-tts"] == "piper"


def test_frase_pronta_ilegivel_cai_na_reserva(piper, tts, monkeypatch):
    _edge(monkeypatch)
    asyncio.run(frases.preparar(tts.mp3_da_internet, pausa=0))
    monkeypatch.setattr(tts, "_edge_falhou_em", time.time())
    assert _hz(asyncio.run(tts.sintetizar_wav("Pausado."))) > 150


VP = {"voice": "pt-BR-FranciscaNeural", "rate": "+4%", "pitch": "+0Hz"}


def test_so_frase_fixa_vai_para_o_disco(tts):
    assert not frases.guardar("Sua senha é 1234.", VP, b"x" * 5000) and not frases.guardar("Certo.", VP, b"curto")
    assert frases.guardar("certo", VP, b"x" * 5000) and frases.buscar("Certo.") == b"x" * 5000
    assert frases.buscar("Certo.", "ultron") is None                          # outra voz, outra pasta


def test_limite_e_troca_de_voz(tts, monkeypatch):
    velha = {**VP, "rate": "+0%"}
    frases.guardar("Certo.", velha, b"x" * 5000)
    for f in frases.FRASES[:6]:
        frases.guardar(f, VP, b"x" * 5000)
    monkeypatch.setattr(frases, "MAX_ARQUIVOS", 4)
    frases._limpar(VP)
    assert frases.prontas() == 4 and not frases._pasta(velha).exists()


def test_sem_internet_o_preparo_para_na_primeira(tts, monkeypatch):
    pedidas = _edge(monkeypatch, OSError("sem rede"))
    with pytest.raises(OSError):
        asyncio.run(frases.preparar(tts.mp3_da_internet, pausa=0))
    assert len(pedidas) == 1 and frases.prontas() == 0


def test_lista_de_vozes_travada_nao_cala_a_friday(tts, monkeypatch):
    from voice_v2 import voice_profiles as vp

    async def trava(*a):
        await asyncio.sleep(30)
    monkeypatch.setattr(vp, "parametros_de_fala", trava)
    monkeypatch.setattr(tts, "EDGE_PRIMEIRO_S", 0.05)
    assert asyncio.run(tts._perfil_de_voz("friday"))["voice"] == "pt-BR-FranciscaNeural"


# ── o script ─────────────────────────────────────────────────────────────────

def test_script_grava_as_amostras(piper, tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    monkeypatch.setenv("JARVIS_VOZ_RESERVA_SEMITONS", "6")                      # devolvida no fim do teste
    spec = importlib.util.spec_from_file_location("voz_reserva", Path(__file__).parents[2] / "scripts" / "voz_reserva.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.main(["--saida", str(tmp_path / "s"), "--semitons", "0", "5"]) == 0
    assert sorted(a.name for a in (tmp_path / "s").iterdir()) == ["pt_BR-faber-medium_0.wav", "pt_BR-faber-medium_5.wav"]
    assert m.main(["--modelo", str(tmp_path / "nada.onnx")]) == 1
