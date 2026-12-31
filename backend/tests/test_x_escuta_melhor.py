"""Escuta melhor: audio tratado, vocabulario do dono, segunda tentativa, pergunta e diagnostico."""
from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
import pytest

import extras
from extras import escuta_melhor as em
from services import chat_service as cs
from voice_v2 import escuta_local as el
from voice_v2 import stt_precise as st

RAIZ = Path(__file__).resolve().parents[2]
SR = st.SR


@pytest.fixture(autouse=True)
def limpo(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "extras"))
    for v in ("JARVIS_STT_SEGUNDA", "JARVIS_STT_TERMOS", "JARVIS_CONFIRMA_VOZ"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(em, "_medidas", None)
    monkeypatch.setattr(em, "_duvida", None)
    monkeypatch.setattr(em, "_perguntas", {})
    monkeypatch.setattr(em, "_microfone_limpo", lambda: False)
    monkeypatch.setattr(st, "_nomes", [])
    monkeypatch.setattr(st, "_nomes_em", None)


# ── tratamento do audio ──────────────────────────────────────────────────────

def _ruido(s, nivel):
    return np.random.default_rng(3).normal(0, nivel, int(SR * s)).astype(np.float32)


def _fala(s=1.0, nivel=0.1, freq=300):
    """0,5 s de silencio, "silabas" (tom que liga e desliga) e 0,5 s de silencio."""
    t = np.arange(int(SR * s)) / SR
    voz = nivel * np.sin(2 * np.pi * freq * t) * (np.sin(2 * np.pi * 3 * t) > -0.3)
    q = np.zeros(SR // 2)
    return np.concatenate([q, voz, q]).astype(np.float32)


def _wav(x) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return b.getvalue()


def _forca(x, freq):
    e = np.abs(np.fft.rfft(x))
    return e[int(round(freq * len(x) / SR))] / len(x) * 2


def test_passa_alta_tira_dc_e_ronco_e_deixa_a_voz():
    t = np.arange(SR * 2) / SR
    x = (0.2 + 0.3 * np.sin(2 * np.pi * 40 * t) + 0.1 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
    y = st.passa_alta(x)
    assert len(y) == len(x) and abs(y.mean()) < 1e-3
    assert _forca(y, 40) < 0.01 and _forca(y, 300) == pytest.approx(0.1, rel=0.03)
    assert len(st.passa_alta(np.zeros(0, np.float32))) == 0


@pytest.mark.parametrize("denoise", [True, False])
def test_voz_baixa_sobe_sem_estourar(denoise):
    x = _fala(nivel=0.02) + _ruido(2, 0.001)
    y, ruido, fala = st.preparar(x, denoise)
    assert st.niveis(y)[1] > 5 * st.niveis(x)[1] and np.abs(y).max() <= 0.96
    assert -65 < st.db(ruido) < -55 and -40 < st.db(fala) < -33


def test_silencio_nao_vira_ruido():
    x = _ruido(2, 0.003)
    y, *_ = st.preparar(x)
    assert np.abs(y).max() <= np.abs(x).max() * 1.1


def test_ganho_tem_teto_e_estalo_nao_impede():
    baixinho = _fala(nivel=0.001)
    assert np.abs(st.nivelar(baixinho)).max() == pytest.approx(0.001 * st.GANHO_MAX, rel=0.02)
    x = _fala(nivel=0.02)
    x[100] = 0.9
    y = st.nivelar(x)
    assert st.niveis(y)[1] > 0.1 and np.abs(y).max() <= 0.96


def test_voz_alta_nao_muda():
    x = _fala(nivel=0.4)
    assert np.allclose(st.nivelar(x), x)


def test_tratamento_e_barato():
    x = _fala(4) + _ruido(5, 0.002)
    st.preparar(x)
    t0 = time.perf_counter()
    for _ in range(5):
        st.preparar(x, denoise=False)
    assert (time.perf_counter() - t0) / 5 < 0.1


# ── vocabulario ──────────────────────────────────────────────────────────────

@pytest.fixture
def projetos(monkeypatch):
    from services import base_pessoal
    lidos = []

    def usar(*nomes):
        monkeypatch.setattr(base_pessoal, "ligado", lambda: True)
        monkeypatch.setattr(base_pessoal, "projetos", lambda: lidos.append(1) or [{"nome": n} for n in nomes])
        return lidos
    return usar


def test_vocabulario_leva_os_projetos_e_fica_em_cache(projetos):
    lidos = projetos("workflow-rh", "sistema_acai", "x", "GitHub", "9f8e7d", "um nome comprido demais para ser dito")
    v = st.vocabulario()
    assert v.startswith(st.VOCABULARIO) and v.endswith("workflow rh, sistema acai.")
    assert st.vocabulario() == v and len(lidos) == 1


def test_vocabulario_e_curto_e_aceita_termos_do_env(projetos, monkeypatch):
    monkeypatch.setenv("JARVIS_STT_TERMOS", "GRAMO, Valeton")
    projetos(*[f"projeto {c}aaa" for c in "abcdefghijklmnop"])
    nomes = st._nomes_do_dono()
    assert nomes[:2] == ["GRAMO", "Valeton"] and len(nomes) == st.MAX_NOMES


def test_projetos_com_erro_nao_param_a_voz(monkeypatch):
    from services import base_pessoal
    monkeypatch.setattr(base_pessoal, "projetos", lambda: 1 / 0)
    assert st.vocabulario() == st.VOCABULARIO


def test_eco_do_prompt_com_nomes_do_dono(monkeypatch):
    monkeypatch.setattr(st, "_nomes", ["agenda", "loja virtual", "Gabriela"])
    assert st._eco_do_vocabulario("agenda, loja virtual, Gabriela.")
    assert st._eco_do_vocabulario("WhatsApp, Chrome, Gmail. agenda")
    assert not st._eco_do_vocabulario("Sexta-Feira, agenda")
    assert not st._eco_do_vocabulario("Sexta-Feira, abre a loja virtual no Chrome")


# ── segunda tentativa ────────────────────────────────────────────────────────

class _Seg:
    def __init__(self, texto, conf):
        self.text, self.avg_logprob, self.no_speech_prob, self.start, self.end = texto, float(np.log(conf)), 0.01, 0.0, 1.0


class _Whisper:
    """Uma resposta para a busca normal e outra para a segunda tentativa."""

    def __init__(self, primeira, segunda=None, demora=0.0):
        self.primeira, self.segunda, self.demora, self.beams = primeira, segunda, demora, []
        self.model = type("M", (), {"device": "cuda"})()

    def transcribe(self, x, beam_size, **k):
        self.beams.append(beam_size)
        if len(self.beams) > 1:
            time.sleep(self.demora)
            if isinstance(self.segunda, Exception):
                raise self.segunda
            return iter([_Seg(*self.segunda)]), None
        return iter([_Seg(*self.primeira)]), None


def _ouvir(monkeypatch, w, **k):
    monkeypatch.setattr(st, "_modelo", w)
    monkeypatch.setattr(st, "_so_cpu", False)
    return st.transcrever(_wav(_fala()), **k)


def test_troca_quando_a_confianca_sobe(monkeypatch):
    w = _Whisper(("Sexta-Feira, abre o espotifai", 0.45), ("Sexta-Feira, abre o Spotify", 0.8))
    r = _ouvir(monkeypatch, w)
    assert r["text"] == "Sexta-Feira, abre o Spotify" and r["segunda"] is True and w.beams == [5, st.SEGUNDA_BEAM]
    assert r["accepted"] and r["duration"] and "ruido_db" in r


@pytest.mark.parametrize("segunda", [
    ("Sexta-Feira, abre o Shopify", 0.46),            # quase igual: acaso
    ("abre o Spotify", 0.9),                     # perdeu o chamado
    ("Legendas pela comunidade Amara.org", 0.9),
    RuntimeError("CUDA out of memory"),
])
def test_fica_com_a_primeira(monkeypatch, segunda):
    r = _ouvir(monkeypatch, _Whisper(("Sexta-Feira, abre o Spotify", 0.45), segunda))
    assert r["text"] == "Sexta-Feira, abre o Spotify" and r["confidence"] == 0.45 and r["segunda"] is False


def test_recusada_pode_ser_salva(monkeypatch):
    r = _ouvir(monkeypatch, _Whisper(("Sexta-Feira, abre", 0.3), ("Sexta-Feira, abre o Chrome", 0.7)))
    assert r["accepted"] and r["reason"] == "ok"


@pytest.mark.parametrize("texto,conf,env", [
    ("Sexta-Feira, abre o Spotify", 0.8, None),       # ja confiavel
    ("e agora as notícias do esporte", 0.45, None),   # TV: nao gasta a GPU
    ("Sexta-Feira, abre o Spotify", 0.45, "0"),
])
def test_nao_tenta_de_novo(monkeypatch, texto, conf, env):
    if env:
        monkeypatch.setenv("JARVIS_STT_SEGUNDA", env)
    w = _Whisper((texto, conf))
    assert "segunda" not in _ouvir(monkeypatch, w) and w.beams == [5]


def test_depois_do_bipe_nao_precisa_do_nome(monkeypatch):
    r = _ouvir(monkeypatch, _Whisper(("abre o cromo", 0.45), ("abre o Chrome", 0.8)), esperando_fala=True)
    assert r["text"] == "abre o Chrome"


def test_segunda_tentativa_tem_limite_de_tempo(monkeypatch):
    monkeypatch.setattr(st, "SEGUNDA_BEAM_S", 0.1)
    t0 = time.monotonic()
    r = _ouvir(monkeypatch, _Whisper(("Sexta-Feira, abre", 0.45), ("Sexta-Feira, abre o Chrome", 0.9), demora=0.6))
    assert r["segunda"] is False and time.monotonic() - t0 < 0.5
    with st._segunda_ocupada:                    # a atrasada solta a trava ao terminar
        pass


def test_modelo_maior_so_depois_da_previa(monkeypatch):
    monkeypatch.setenv("JARVIS_STT_SEGUNDA", "medium")
    grande = _Whisper(("Sexta-Feira, abre o Chrome", 0.9))
    monkeypatch.setitem(st._segunda_modelos, "medium", grande)
    w = _Whisper(("Sexta-Feira, abre o cromo", 0.45))
    previa = _ouvir(monkeypatch, w, guardar=False)
    assert previa["confidence"] == 0.45 and grande.beams == [] and w.beams == [5]
    final = st.melhorar(_wav(_fala()), previa)
    assert final["text"] == "Sexta-Feira, abre o Chrome" and grande.beams == [5]
    assert st.melhorar(b"", final) is final      # uma vez so


def test_modelo_maior_ausente_nao_baixa_e_usa_beam(monkeypatch):
    import types
    pedidos = []

    def falta(nome, **k):
        pedidos.append(k)
        raise FileNotFoundError(nome)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=falta))
    monkeypatch.setenv("JARVIS_STT_SEGUNDA", "medium")
    monkeypatch.setattr(st, "_segunda_modelos", {})
    r = _ouvir(monkeypatch, _Whisper(("Sexta-Feira, abre", 0.45), ("Sexta-Feira, abre o Chrome", 0.8)))
    assert r["segunda"] is True
    fim = time.time() + 3
    while st._segunda_modelos["medium"] is not None and time.time() < fim:
        time.sleep(0.01)
    assert pedidos[0]["local_files_only"] is True and st._modelo_segunda("medium") is None


# ── "o senhor disse ...?" ────────────────────────────────────────────────────

def _dizer(q, s="s1"):
    return cs.coletar(cs.responder(q, s))


@pytest.fixture
def pc(monkeypatch):
    """As regras de PC trocadas por um eco: o que chegou ate elas foi executado."""
    feitos = []
    monkeypatch.setattr(cs, "try_command", lambda m, s="": feitos.append(m) or f"feito: {m}")
    monkeypatch.setattr(cs, "_comando_v6", lambda *a, **k: None)
    return feitos


def test_pergunta_antes_e_so_age_com_o_sim(pc):
    assert em.duvidar("abre o Spotify")
    r = _dizer("abre o Spotify")
    assert r["response"] == "Não entendi direito: o senhor disse “abre o Spotify”?" and pc == []
    assert "feito" in _dizer("sim")["response"] and pc == ["abre o Spotify"]
    _dizer("sim")
    assert pc[1:] != ["abre o Spotify"]          # o sim vale uma vez


def test_nao_cancela_e_a_correcao_vale(pc):
    em.duvidar("abre o Spotify")
    _dizer("abre o Spotify")
    assert "não fiz nada" in _dizer("não")["response"] and pc == []
    em.duvidar("abre o Spotify")
    _dizer("abre o Spotify")
    _dizer("não, eu disse abre o Chrome")
    assert pc == ["abre o Chrome"]


def test_sim_de_outra_sessao_ou_depois_de_outro_assunto_nao_vale(pc):
    em.duvidar("abre o Spotify")
    _dizer("abre o Spotify", "pc")
    _dizer("sim", "iphone")
    _dizer("fecha o Chrome", "pc")
    _dizer("sim", "pc")
    assert "abre o Spotify" not in pc


def test_pedido_bem_ouvido_ou_digitado_nao_e_perguntado(pc):
    _dizer("abre o Spotify")
    em.duvidar("fecha o Chrome")
    _dizer("abre o Spotify agora")
    assert pc == ["abre o Spotify", "abre o Spotify agora"]


def test_atalho_aprendido_tambem_pergunta(pc, monkeypatch):
    from services import habilidades
    monkeypatch.setattr(habilidades, "traduzir", lambda t: "fecha o Chrome e o Slack" if "limpar" in t else None)
    monkeypatch.setattr(em, "e_acao", lambda c: True)
    assert em.duvidar("limpar a tela")
    assert "limpar a tela" in _dizer("limpar a tela")["response"] and pc == []
    _dizer("sim")
    assert pc == ["fecha o Chrome e o Slack"]


@pytest.mark.parametrize("cmd,acao", [
    ("abre o Spotify", True), ("volume 30", True), ("desliga o computador", True), ("próxima música", True),
    ("me lembra de pagar a luz amanhã", True), ("manda mensagem para o João", True),
    ("VESHO, VIAMOIRO", False), ("o que é Python", False), ("bom dia", False), ("sim", False), ("para", False), ("chega", False),
    ("quanto está o dólar", False), ("quando eu disser trabalho abre o VS Code", False),
])
def test_so_pergunta_para_acoes(cmd, acao):
    assert em.e_acao(cmd) is acao


@pytest.mark.parametrize("como", ["env", "extra"])
def test_desligado_ignora_como_antes(monkeypatch, como):
    if como == "env":
        monkeypatch.setenv("JARVIS_CONFIRMA_VOZ", "0")
    else:
        monkeypatch.setattr(extras, "_modulos", [])
    assert em.duvidar("abre o Spotify") is False


def _escuta(monkeypatch, falas, *, sem_janela=False, antes=None):
    monkeypatch.setattr(el.EscutaLocal, "_captura", lambda self: None)
    monkeypatch.setattr(st, "registrar", lambda *a, **k: None)
    fila, feitos = iter(falas), []

    def transcrever(*a, **k):
        texto, conf = next(fila)
        return {"accepted": True, "text": texto, "confidence": conf}
    monkeypatch.setattr(st, "transcrever", transcrever)

    async def cenario():
        async def entregar(cmd):
            feitos.append(cmd)
            if sem_janela:
                e.voz("tocando", "Não entendi direito")
                e.voz("fim")
                e.voz_ate = time.time() - 1e-6   # sem esperar o eco da sala
        e = el.EscutaLocal(asyncio.get_running_loop(), entregar)
        if antes:
            antes(e)
        tarefa = asyncio.create_task(e.rodar())
        for _ in falas:
            e.fila.put_nowait(el.Trecho(np.zeros(160, dtype="float32"), time.time() + (1.2 if sem_janela else 0)))
            await asyncio.sleep(0.08)
        e.parar()
        tarefa.cancel()
    asyncio.run(cenario())
    return feitos


def test_acao_mal_ouvida_vira_pergunta(monkeypatch):
    assert _escuta(monkeypatch, [("Sexta-Feira, abre o Spotify.", 0.43)]) == ["abre o Spotify"]
    assert em._duvida["cmd"] == "abre o Spotify"


@pytest.mark.parametrize("fala", ["Sexta-Feira, VESHO, VIAMOIRO", "abre o Spotify", "Sexta-Feira, abre o", "Sexta-Feira."])
def test_o_resto_mal_ouvido_continua_ignorado(monkeypatch, fala):
    assert _escuta(monkeypatch, [(fala, 0.43)]) == [] and em._duvida is None


def test_confianca_normal_age_sem_perguntar(monkeypatch):
    assert _escuta(monkeypatch, [("Sexta-Feira, abre o Spotify.", 0.52)]) == ["abre o Spotify"] and em._duvida is None


def test_para_nunca_e_perguntado(monkeypatch):
    def falando(e):
        e.voz("tocando", "uma resposta comprida")
        e.voz_desde -= 5
    assert _escuta(monkeypatch, [("Sexta-Feira, chega!", 0.4)], antes=falando) == ["chega"] and em._duvida is None
    assert _escuta(monkeypatch, [("Sexta-Feira, para.", 0.9)]) == ["para"]


def test_sem_janela_aceita_o_sim_sem_o_nome_e_ignora_a_tv(monkeypatch):
    feitos = _escuta(monkeypatch, [("Sexta-Feira, abre o Spotify", 0.43), ("e o gol do Cruzeiro", 0.9), ("Sim.", 0.8)], sem_janela=True)
    assert feitos == ["abre o Spotify", "Sim"]


def test_com_janela_quem_ouve_o_sim_e_ela(monkeypatch):
    assert _escuta(monkeypatch, [("Sexta-Feira, abre o Spotify", 0.43), ("Sim.", 0.8)]) == ["abre o Spotify"]


# ── diagnostico ──────────────────────────────────────────────────────────────

def _medir(n=10, conf=0.55, ruido=-34.0, fala=-25.0):
    for _ in range(n):
        em.registrar({"confidence": conf, "ruido_db": ruido, "fala_db": fala, "text": "segredo", "reason": "ok"})


def test_guarda_so_numeros_e_so_as_ultimas_50(monkeypatch):
    _medir(60)
    cru = em._arquivo().read_text(encoding="utf-8")
    assert "segredo" not in cru and len(json.loads(cru)) == 50
    monkeypatch.setattr(em, "_medidas", None)            # reiniciou
    assert em.diagnostico()["frases"] == 50


def test_mede_o_que_foi_dito_a_ela(monkeypatch):
    monkeypatch.setenv("JARVIS_STT_SEGUNDA", "0")
    _ouvir(monkeypatch, _Whisper(("Sexta-Feira, abre o Chrome", 0.7)))
    _ouvir(monkeypatch, _Whisper(("notícias do esporte", 0.7)))
    d = em.diagnostico()
    assert d["frases"] == 1 and d["confianca"] == 70 and d["fala_db"] < 0


@pytest.mark.parametrize("medida,filtro,trecho", [
    ({}, False, "microfone_limpo.sh"),
    ({}, True, "fone com microfone"),
    ({"ruido": -60.0, "fala": -42.0}, False, "chega baixa"),
    ({"ruido": -60.0}, False, "JARVIS_STT_SEGUNDA=medium"),
    ({"ruido": -60.0, "conf": 0.8}, False, "tudo certo"),
    ({"ruido": -60.0, "n": 2}, False, "poucas frases"),
])
def test_sugestao(monkeypatch, medida, filtro, trecho):
    monkeypatch.setattr(em, "_microfone_limpo", lambda: filtro)
    _medir(**medida)
    assert trecho in em.diagnostico()["sugestao"]


@pytest.mark.parametrize("q", ["Sexta-Feira, como está meu microfone?", "meu microfone está ruim", "você está me ouvindo bem?",
                               "faz um diagnóstico do microfone", "testa o microfone"])
def test_pergunta_na_conversa(q):
    _medir()
    r = _dizer(q)
    assert "55%" in r["response"] and "microfone_limpo.sh" in r["response"]
    assert "55%" in r["fala"] and "`" not in r["fala"]


def test_sem_dados_nem_escuta_responde_claro():
    r = _dizer("como está meu microfone?")
    assert "poucas frases" in r["response"] and "desligada" in r["response"]


@pytest.mark.parametrize("q", [
    "qual microfone comprar para gravar música?", "como está meu projeto?", "como funciona um microfone?", "liga o microfone",
    "como está meu dia hoje?", "o microfone do João está ruim", "você está me ouvindo?", "faz um teste de lógica",
    "como vai a senhora?", "meu microfone novo chega amanhã", "sim", "não",
])
def test_nao_rouba_a_conversa(q):
    assert em.traduzir(q, "s9") is None and em.direto(q, "s9") is None


def test_ganchos_sao_rapidos():
    em.duvidar("abre o Spotify")
    t0 = time.perf_counter()
    for _ in range(200):
        em.traduzir("me conta uma história bem comprida sobre dragões", "s")
        em.direto("me conta uma história bem comprida sobre dragões", "s")
    assert (time.perf_counter() - t0) / 200 < 0.005


def test_rota(client):
    _medir()
    d = client.get("/x/escuta_melhor/diagnostico").json()
    assert d["confianca"] == 55 and d["ruido_db"] == -34 and "microfone_limpo" in d["sugestao"]


# ── scripts/microfone_limpo.sh, com um PipeWire de mentira ───────────────────

@pytest.fixture
def mic(tmp_path):
    if not sys.platform.startswith("linux") or not shutil.which("bash"):
        pytest.skip("so no Linux")
    casa, bins = tmp_path / "casa", tmp_path / "bin"
    casa.mkdir(), bins.mkdir()
    conf = casa / ".config/pipewire/pipewire.conf.d/60-jarvis-mic-limpo.conf"
    diario = tmp_path / "diario"
    falsos = {
        "systemctl": f'echo "systemctl $*" >> "{diario}"\n[[ "$*" == *is-active* ]] && exit 3\nexit 0',
        "pw-cli": "printf '\\tid 40, type PipeWire:Interface:Node/3\\n \\t\\tnode.name = \"mic_original\"\\n'\n"
                  f'[[ -f "{conf}" && -z "${{SEM_FILTRO:-}}" ]] && '
                  "printf '\\tid 77, type PipeWire:Interface:Node/3\\n \\t\\tnode.name = \"jarvis_mic_limpo\"\\n'\n"
                  "for i in $(seq 3000); do echo '\tid 900, type x'; done",
        "wpctl": f'echo "wpctl $*" >> "{diario}"\n[[ "$1" == inspect ]] && echo "  * node.name = \\"${{PADRAO:-mic_original}}\\""\nexit 0',
    }
    for nome, corpo in falsos.items():
        (bins / nome).write_text(f"#!/usr/bin/env bash\n{corpo}\n", encoding="utf-8")
        (bins / nome).chmod(0o755)

    def rodar(*args, entrada="", **env):
        diario.write_text("", encoding="utf-8")
        r = subprocess.run(["bash", str(RAIZ / "scripts" / "microfone_limpo.sh"), *args], input=entrada, capture_output=True, text=True, timeout=30,
                           env={"HOME": str(casa), "PATH": f"{bins}{os.pathsep}{os.environ['PATH']}",
                                "JARVIS_MIC_ESPERA": "0", "JARVIS_MIC_TESTE": "1", **env})
        return r, diario.read_text(encoding="utf-8")
    return rodar, conf


def test_script_liga_e_desfaz(mic):
    rodar, conf = mic
    r, fez = rodar("--sim")
    assert r.returncode == 0 and conf.exists() and "wpctl set-default 77" in fez, r.stderr
    rodar("--sim", PADRAO="jarvis_mic_limpo")            # de novo: nao esquece o microfone de antes
    r, fez = rodar("desligar")
    assert r.returncode == 0 and not conf.exists() and "wpctl set-default 40" in fez
    r, fez = rodar("desligar")
    assert r.returncode == 0 and "restart" not in fez


def test_script_explica_e_so_muda_com_o_sim(mic):
    rodar, conf = mic
    for entrada in ("", "n\n"):
        r, fez = rodar(entrada=entrada)
        assert r.returncode == 0 and "wireplumber" in r.stdout and not conf.exists() and fez == ""
    r, fez = rodar("status")
    assert "desligado" in r.stdout and "mic_original" in r.stdout and "restart" not in fez
    assert rodar("quebra")[0].returncode == 2


def test_script_desfaz_sozinho_se_o_filtro_nao_subir(mic):
    rodar, conf = mic
    r, fez = rodar("--sim", SEM_FILTRO="1")
    assert r.returncode == 1 and not conf.exists() and "set-default 40" in fez and fez.count("restart pipewire") == 2
