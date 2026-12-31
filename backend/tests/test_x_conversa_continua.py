"""Conversa contínua: a frase logo depois da resposta vale sem "Sexta-Feira", e só ela."""
from __future__ import annotations

import asyncio
import io
import json
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

import extras
from extras import conversa_continua as cc
from services import chat_service as cs
from voice_v2 import escuta_local as el
from voice_v2 import stt_precise as st

RAIZ = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def limpo(monkeypatch):
    monkeypatch.delenv("JARVIS_CONVERSA_S", raising=False)
    monkeypatch.delenv("JARVIS_CONVERSA_SOM", raising=False)


@pytest.fixture
def relogio(monkeypatch):
    agora = [1000.0]
    monkeypatch.setattr(cc.time, "time", lambda: agora[0])
    return agora


# ── a janela ─────────────────────────────────────────────────────────────────

def test_janela_abre_no_fim_da_voz_e_fecha_sozinha(relogio):
    c = cc.Conversa()
    c.abrir()
    assert not c.vale(1001)                         # ninguém chamou
    c.chamou()
    c.abrir()
    assert not c.vale(999) and not c.vale(1000.1)   # começou antes do fim (ou no eco)
    assert c.vale(1001) and c.vale(1008) and not c.vale(1009)
    c.entregou()
    assert not c.vale(1001)                         # a mesma janela não vale duas vezes


def test_renova_ate_dois_minutos_sem_o_nome(relogio):
    c = cc.Conversa()
    c.chamou()
    for t in (1030, 1090, 1119):
        relogio[0] = t
        c.abrir()
        assert c.vale(t + 1)
    relogio[0] = 1121
    c.abrir()
    assert not c.vale(1122)
    c.chamou()
    c.abrir()
    assert c.vale(1122)


def test_encerrada_so_volta_com_o_nome_ou_pergunta(relogio):
    c = cc.Conversa()
    c.chamou()
    c.encerrar()
    c.abrir()
    assert not c.vale(1001)
    c.abrir(pergunta=True)
    assert c.vale(1001)


@pytest.mark.parametrize("valor", ["0", "0,0"])
def test_zero_desliga(monkeypatch, relogio, valor):
    monkeypatch.setenv("JARVIS_CONVERSA_S", valor)
    c = cc.Conversa()
    c.chamou()
    c.abrir()
    c.abrir(pergunta=True)
    assert not c.estado()["aberta"]


def test_valor_errado_ou_extra_desligado(monkeypatch):
    monkeypatch.setenv("JARVIS_CONVERSA_S", "oito")
    assert cc.janela_s() == 8
    monkeypatch.setattr(extras, "_modulos", [])
    assert cc.janela_s() == 0


def test_modo_conversa_dura_ate_cinco_minutos_calado(relogio):
    c = cc.Conversa()
    c.mudar_modo(True)
    relogio[0] = 1290
    assert c.vale(1290)
    c.entregou()                                    # pedido sem resposta falada: segue aberta
    relogio[0] = 1580
    assert c.vale(1580) and c.estado()["modo"]
    relogio[0] = 1600
    c.abrir()                                       # venceu: uma resposta digitada não ressuscita
    assert not c.estado()["modo"] and not c.vale(1601)


def test_a_tela_gravando_cala_a_escuta(relogio):
    c = cc.Conversa()
    c.mudar_modo(True)
    c.tela_ouve()
    relogio[0] = 1005
    assert not c.vale(1003)
    c.tela_parou()
    assert not c.vale(1003) and c.vale(1005)        # o que a tela gravou não vale aqui também


# ── é com ela? ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto", [
    "Qual é a previsão para amanhã?", "Abre o Spotify", "Me explica melhor", "E amanhã?", "E em São Paulo?",
    "Quanto custa?", "O segundo", "Mais detalhes", "Repete por favor", "Quem inventou isso?",
    "Na verdade eu quis dizer Java", "Sai do modo conversa", "Me lembra de ligar para o João às 8",
])
def test_dirigida(texto):
    assert cc.dirigida(texto, "Em Belo Horizonte faz vinte e cinco graus, senhor.")


@pytest.mark.parametrize("texto", [
    "E o gol do Cruzeiro", "Boa noite, pessoal", "Ele falou que vem amanhã", "Mãe, cadê a chave?", "Abre a porta, amor",
    "O presidente disse que vai viajar", "Você que está em casa, inscreva-se no canal", "Nossa, que calor",
    "Eu fui ao mercado ontem à noite", "Já jantou?", "Sim", "Que pena", "autorizo", "Pode executar", "Confirmo", "",
])
def test_tv_e_outras_pessoas_sao_ignoradas(texto):
    assert not cc.dirigida(texto, "Em Belo Horizonte faz vinte e cinco graus, senhor.")


def test_resposta_curta_vale_quando_ela_perguntou():
    assert cc.dirigida("Coldplay", "Qual música, senhor?") and cc.dirigida("sim", "Quer que eu abra?")
    assert not cc.dirigida("autorizo", "Quer que eu apague?")
    assert not cc.dirigida("obrigado a todos", "Qual música, senhor?")


@pytest.mark.parametrize("texto,fim", [
    ("Obrigado.", True), ("É só isso, obrigado!", True), ("Tchau", True), ("Para", True), ("Não, obrigado", True),
    ("Valeu, Sexta-Feira", True), ("Só isso mesmo", True), ("Para de tocar", False), ("Para amanhã", False),
    ("Obrigado a todos", False), ("Só isso não resolve", False), ("Boa noite", False),
])
def test_encerra(texto, fim):
    assert cc.encerra(texto) is fim


# ── pela escuta do PC ────────────────────────────────────────────────────────

def _escutar(monkeypatch, falas, sem_janela=False, antes=None, atraso=0.6):
    """falas: (texto, confiança). A voz dela termina antes de cada frase seguinte."""
    monkeypatch.setattr(el.EscutaLocal, "_captura", lambda self: None)
    monkeypatch.setattr(el, "CONTINUA_S", 0.05)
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
                e.voz_ate = 0.0                     # na vida real já passaram segundos
                e.voz("tocando", "Em Belo Horizonte faz sol, senhor.")
                e.voz("fim")
        e = el.EscutaLocal(asyncio.get_running_loop(), entregar)
        if antes:
            antes(e)
        tarefa = asyncio.create_task(e.rodar())
        for _ in falas:
            # silencio=0 e fim no futuro: a fala começa `atraso` depois do fim da voz
            e.fila.put_nowait(el.Trecho(np.zeros(160, dtype="float32"), time.time() + atraso, 0.0))
            await asyncio.sleep(0.12)
        e.parar()
        tarefa.cancel()
        return e
    return feitos, asyncio.run(cenario())


def test_segunda_frase_sem_o_nome(monkeypatch):
    feitos, _ = _escutar(monkeypatch, [("Sexta-Feira, como está o tempo?", .9), ("E amanhã?", .9), ("Me explica melhor", .9)], True)
    assert feitos == ["como está o tempo", "E amanhã", "Me explica melhor"]


def test_sem_aviso_de_fim_da_janela_nao_vale(monkeypatch):
    feitos, _ = _escutar(monkeypatch, [("Sexta-Feira, como está o tempo?", .9), ("E amanhã?", .9)])
    assert feitos == ["como está o tempo"]


def test_tv_e_confianca_baixa_nao_fecham_a_janela(monkeypatch):
    feitos, _ = _escutar(monkeypatch, [("Sexta-Feira, como está o tempo?", .9), ("E o gol do Cruzeiro", .9),
                                       ("E amanhã?", .55), ("E amanhã?", .9)], True)
    assert feitos == ["como está o tempo", "E amanhã"]


def test_obrigado_encerra_calado(monkeypatch):
    feitos, e = _escutar(monkeypatch, [("Sexta-Feira, como está o tempo?", .9), ("Obrigado.", .9), ("E amanhã?", .9)], True)
    assert feitos == ["como está o tempo"] and e.conversa.encerrada


def test_friday_obrigado_responde_e_nao_reabre(monkeypatch):
    feitos, _ = _escutar(monkeypatch, [("Sexta-Feira, obrigado", .9), ("E amanhã?", .9)], True)
    assert feitos == ["obrigado"]


def _modo(e):
    e.conversa.mudar_modo(True)


def test_a_propria_voz_nunca_responde_a_si_mesma(monkeypatch):
    def falando(e):
        _modo(e)
        e.voz("tocando", "Qual é a previsão?")
    assert _escutar(monkeypatch, [("Qual é a previsão?", .9)], antes=falando)[0] == []

    def entre_frases(e):                            # a 1ª frase acabou, a 2ª já começou
        falando(e)
        e.voz_desde = time.time() + 5
    assert _escutar(monkeypatch, [("Qual é a previsão?", .9)], antes=entre_frases)[0] == []

    def no_eco(e):
        falando(e)
        e.voz("fim")
    assert _escutar(monkeypatch, [("Qual é a previsão?", .9)], antes=no_eco, atraso=0.0)[0] == []


def test_aviso_pela_caixa_de_som_nao_vira_pedido(monkeypatch):
    e = el.EscutaLocal(None, None)
    _modo(e)
    e.conversa.desde -= 10
    monkeypatch.setattr(el, "_instancia", e)
    durante = []

    class Toca:
        returncode = 0

        def __init__(self, *a, **k):
            pass

        def communicate(self, timeout=None):
            durante.append(e._em_conversa(time.time()))
            return "", ""
    monkeypatch.setattr(el.subprocess, "Popen", Toca)
    assert e._em_conversa(time.time() - 1)
    el.tocar_wav(b"RIFF")
    assert durante == [False] and not e._em_conversa(time.time() - 1)
    assert e._em_conversa(time.time() + el.ECO_S)


# ── modo conversa, pelo chat ─────────────────────────────────────────────────

@pytest.fixture
def escuta(monkeypatch):
    e = el.EscutaLocal(None, None)
    e.conversa.sessao = "janela-pc"
    monkeypatch.setattr(el, "_instancia", e)
    return e


def _dizer(texto, sessao="janela-pc"):
    return next(ev for ev in cs.responder(texto, sessao) if ev.get("response"))


def test_entra_e_sai_do_modo(escuta):
    assert "ligado" in _dizer("fica no modo conversa")["fala"] and escuta.conversa.modo
    assert "Saí" in _dizer("Sai do modo conversa.")["response"] and not escuta.conversa.modo


def test_celular_nao_abre_o_microfone_do_pc(escuta):
    assert "janela do PC" in cc.direto("fica no modo conversa", "iphone")[0] and not escuta.conversa.modo


def test_modo_sem_escuta_ou_desligado(escuta, monkeypatch):
    monkeypatch.setenv("JARVIS_CONVERSA_S", "0")
    assert "desligada" in cc.direto("fica no modo conversa", "janela-pc")[0] and not escuta.conversa.modo
    monkeypatch.setattr(el, "_instancia", None)
    assert "desligada" in cc.direto("fica no modo conversa", "janela-pc")[0]


@pytest.mark.parametrize("texto", [
    "resume a conversa de ontem", "tive uma conversa com o Edilson", "abre a conversa da Gabriela", "conversa comigo",
    "apaga essa conversa", "o que é o modo conversa?", "fica em silêncio", "liga o modo escuro", "exporta a conversa",
])
def test_frases_comuns_nao_mudam_o_modo(escuta, texto):
    assert cc.direto(texto, "janela-pc") is None


# ── rotas ────────────────────────────────────────────────────────────────────

def test_rota_da_janela(client, escuta):
    def ev(evento, **k):
        return client.post("/x/conversa_continua/evento", json={"evento": evento, **k}).json()
    assert not ev("abrir", sessao="s9")["aberta"] and escuta.conversa.sessao == "s9"
    ev("chamou", texto="abre o Spotify")
    assert ev("abrir")["aberta"] and client.get("/x/conversa_continua/estado").json()["aberta"]
    assert not ev("tela_ouve")["aberta"]
    ev("tela_parou", texto="não, obrigado")
    assert not ev("abrir")["aberta"] and ev("pergunta")["aberta"]
    assert ev("qualquer coisa")["escuta"]


def test_sem_escuta_no_pc(client, monkeypatch):
    monkeypatch.setattr(el, "_instancia", None)
    r = client.post("/x/conversa_continua/evento", json={"evento": "pergunta"}).json()
    assert r["aberta"] is False and r["escuta"] is False


def test_transcricao_do_celular_diz_se_e_com_ela(client, monkeypatch):
    def ouvir(texto, conf=0.9, **dados):
        monkeypatch.setattr(st, "transcrever", lambda *a, **k: {"accepted": True, "text": texto, "confidence": conf})
        return client.post("/voice/transcribe", files={"audio": ("c.wav", io.BytesIO(b"\0" * 2000), "audio/wav")}, data=dados).json()
    assert "dirigida" not in ouvir("E amanhã?")
    assert ouvir("E amanhã?", conversa="1")["dirigida"] is True
    assert ouvir("E amanhã?", 0.55, conversa="1")["dirigida"] is False
    assert ouvir("E o gol do Cruzeiro", conversa="1")["dirigida"] is False
    r = ouvir("Obrigado", conversa="1")
    assert r["encerra"] and not r["dirigida"]


# ── a tela: quando avisa que a voz acabou ────────────────────────────────────

_SIMULA = r"""
const posts=[],mostrados=[];
let _vozOcupada=false,currentStream={},_JANELA_DO_PC=true,_sessionId='s1',som={tocando:true,fila:2,bloqueado:false};
const API_URL='',_bearerHeaders=()=>({}),espera=ms=>new Promise(r=>setTimeout(r,ms));
globalThis.window=globalThis;window.JarvisTTS={diag:()=>som};
globalThis.CustomEvent=class{constructor(t,o){this.detail=o.detail}};window.dispatchEvent=e=>mostrados.push(e.detail.aberta);
globalThis.fetch=async(u,o)=>{posts.push(JSON.parse(o.body).evento);return{ok:true,json:async()=>({aberta:true})}};
//BLOCO
(async()=>{
  const saida={};
  _conv.turno='abrir';_conv.falou=true;
  await _convVozAcabou();saida.falando=[...posts];
  som={tocando:false,fila:0,bloqueado:false};
  await _convVozAcabou();saida.modelo_escrevendo=[...posts];
  currentStream=null;
  await _convVozAcabou();await _convVozAcabou();saida.acabou=[...posts];saida.mostrou=mostrados.at(-1);
  posts.length=0;_conv.turno='';await _convVozAcabou();saida.aviso=[...posts];
  window._outraJanelaFala=true;_conv.turno='abrir';await _convVozAcabou();saida.outra_janela=[...posts];
  console.log(JSON.stringify(saida));
})();
"""


@pytest.mark.skipif(not shutil.which("node"), reason="sem node")
def test_tela_so_abre_no_fim_real_e_na_janela_principal(tmp_path):
    js = (RAIZ / "frontend/app.js").read_text(encoding="utf-8")
    bloco = js[js.index("// ── CONVERSA CONTINUA ──"):js.index("// ── PALAVRA DE ATIVACAO ──")]
    arq = tmp_path / "simula.js"
    arq.write_text(_SIMULA.replace("//BLOCO", bloco), encoding="utf-8")
    r = subprocess.run([shutil.which("node"), str(arq)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    s = json.loads(r.stdout)
    assert s["falando"] == s["modelo_escrevendo"] == [] and s["acabou"] == ["abrir"] and s["mostrou"] is True
    assert s["aviso"] == s["outra_janela"] == []
