"""Autodiagnostico: cada defeito real e percebido, o aviso e educado e nada trava."""
import os
import subprocess
import time
from datetime import datetime

import pytest

import extras
from extras import autodiagnostico as ad
from extras._autodiagnostico import base, checagens, janelas, lentidao, versao
from extras._autodiagnostico.base import Checagem, Resultado
from services import agir, chat_service as cs

DIA = datetime(2026, 12, 30, 15, 0).timestamp()
LOCAL = {"origin": "http://localhost:8000", "host": "localhost:8000"}


@pytest.fixture(autouse=True)
def limpo(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "dados"))
    monkeypatch.setattr(janelas, "_janelas", {})
    monkeypatch.setattr(janelas, "_forcar", set())
    monkeypatch.setattr(ad, "_contas", {})
    monkeypatch.setattr(ad, "_ultimo", {"em": 0.0, "itens": []})
    monkeypatch.setattr(base, "_presas", {})
    monkeypatch.setattr(versao, "_copias", {"em": -versao.COPIAS_S, "lista": []})
    monkeypatch.setattr(versao, "_onde_procurar", lambda: [tmp_path / "casa"])


def item(estado="ok", nome="modelo", **k):
    return {"nome": nome, "rotulo": nome, "estado": estado, "significa": "o Ollama caiu.", "conserto": "Ligue.",
            "oferta": "", "incerto": False, **k}


def janela(id_, ip="127.0.0.1", agora=None, **k):
    return janelas.batida({"id": id_, "endereco": "localhost", "ws": True, "mic": True, "bloqueada": False,
                           "versoes": [], "falas": [], **k}, ip, agora)


def usar(monkeypatch, *itens):
    monkeypatch.setattr(ad, "rodada", lambda: list(itens))


# ── Nada trava ───────────────────────────────────────────────────────────────

def test_checagem_presa_ou_com_erro_nao_segura_as_outras():
    def quebra():
        raise ValueError
    vezes = []
    lista = [Checagem("presa", "P", lambda: (vezes.append(1), time.sleep(1.5)), "", 0.2),
             Checagem("erro", "E", quebra, "", 1), Checagem("boa", "B", lambda: Resultado("ok", "certo"), "", 1)]
    t0 = time.monotonic()
    r = base.examinar(lista)
    assert time.monotonic() - t0 < 1.2
    assert [x["incerto"] for x in r] == [True, True, False] and r[2]["estado"] == "ok"
    assert base.examinar(lista)[0]["incerto"] and len(vezes) == 1        # nao empilha threads presas


# ── Aviso ────────────────────────────────────────────────────────────────────

@pytest.fixture
def falas(monkeypatch):
    ditas = []
    monkeypatch.setattr(extras, "avisar", lambda t: ditas.append(t) or True)
    monkeypatch.setattr("extras.iniciativa._ocupado", lambda agora: False)
    monkeypatch.setattr("extras.tom.silencioso", lambda: False)
    monkeypatch.delenv("JARVIS_INICIATIVA_SILENCIO", raising=False)
    return ditas


def test_avisa_na_segunda_rodada_uma_vez_e_quando_volta(falas):
    ad.avisar_mudancas([item("erro")], DIA)
    assert falas == []
    for k in range(1, 6):
        ad.avisar_mudancas([item("erro")], DIA + k * 120)
    assert len(falas) == 1 and "o Ollama caiu" in falas[0]
    ad.avisar_mudancas([item()], DIA + 900)
    ad.avisar_mudancas([item()], DIA + 1020)
    assert len(falas) == 2 and "voltou ao normal" in falas[1]
    ad.avisar_mudancas([item("erro")], DIA + 1200)                      # caiu de novo antes das 6 h
    ad.avisar_mudancas([item("erro")], DIA + 1320)
    assert len(falas) == 2


def test_reiniciar_nao_repete_o_aviso(falas, monkeypatch):
    for k in range(2):
        ad.avisar_mudancas([item("erro")], DIA + k)
    monkeypatch.setattr(ad, "_contas", {})
    for k in range(3):
        ad.avisar_mudancas([item("erro")], DIA + 60 + k)
    assert len(falas) == 1


@pytest.mark.parametrize("hora", [0, 3, 5, 23])
def test_de_noite_guarda_para_de_manha(falas, hora):
    noite = datetime(2026, 12, 30, hora, 0).timestamp()
    for k in range(3):
        ad.avisar_mudancas([item("erro")], noite + k)
    assert falas == []
    ad.avisar_mudancas([item("erro")], datetime(2026, 12, 31, 9, 0).timestamp())
    assert len(falas) == 1


def test_madrugada_e_muda_mesmo_com_o_silencio_reconfigurado(falas, monkeypatch):
    monkeypatch.setenv("JARVIS_INICIATIVA_SILENCIO", "12-13")
    for k in range(3):
        ad.avisar_mudancas([item("erro")], datetime(2026, 12, 30, 3, 0).timestamp() + k)
    assert falas == []


def test_nao_avisa_piscada_atencao_incerteza_nem_o_disco(falas):
    for k, i in enumerate([item("erro"), item(), item("erro"), item("atencao"), item("atencao")]):
        ad.avisar_mudancas([i, item("erro", "voz", incerto=True), item("erro", "disco")], DIA + k)
    assert falas == []


def test_aviso_que_ninguem_ouviu_e_tentado_de_novo(falas, monkeypatch):
    monkeypatch.setattr(extras, "avisar", lambda t: False)
    for k in range(3):
        assert ad.avisar_mudancas([item("erro")], DIA + k) is None
    monkeypatch.setattr(extras, "avisar", lambda t: True)
    assert ad.avisar_mudancas([item("erro")], DIA + 5)


# ── Janelas e voz duplicada ──────────────────────────────────────────────────

def test_janela_desconectada(monkeypatch):
    monkeypatch.setattr(janelas, "_ligadas", lambda: 0)
    assert janelas.checar().estado == "ok"
    janela("celular", ip="100.9.9.9", ws=False)
    assert janelas.checar().estado == "ok"                              # tela do iPhone apagada nao e defeito
    janela("janela1", ws=False)
    r = janelas.checar()
    assert r.estado == "erro" and "desconectada" in r.significa


def test_janela_com_tela_antiga_pede_recarga(monkeypatch, tmp_path):
    monkeypatch.setattr(janelas, "FRENTE", tmp_path)
    monkeypatch.setattr(janelas, "_ligadas", lambda: 1)
    js = tmp_path / "app.js"
    js.write_text("x", encoding="utf-8")
    velho = int(time.time()) - 3600
    os.utime(js, (velho, velho))
    assert janela("janela1", versoes=[f"/static/app.js?v={velho}"])["recarregar"] == ""
    assert janelas.checar().estado == "ok"
    assert janela("janela1", versoes=["/static/app.js?v=1", "/static/../../.env?v=1"])["recarregar"] == str(velho)
    assert "app.js" in janelas.checar().significa
    os.utime(js)                                                        # acabou de salvar: ainda esta editando
    assert janela("janela1", versoes=["/static/app.js?v=1"])["recarregar"] == ""


def test_janela_sem_batida_e_codigo_antigo(monkeypatch):
    monkeypatch.setattr(janelas, "_ligadas", lambda: 2)
    janela("janela1")
    assert "código antigo" in janelas.checar().significa


def test_voz_duplicada_quando_duas_janelas_falam_juntas(monkeypatch):
    monkeypatch.setattr(janelas, "_ligadas", lambda: 2)
    janela("janela1", falas=[(9000, 4000)])
    janela("janela2", falas=[(3000, 1000)])
    assert janelas.checar_voz_dupla().estado == "ok"
    janela("janela2", falas=[(8000, 1000)])
    r = janelas.checar_voz_dupla()
    assert r.estado == "erro" and "ao mesmo tempo" in r.significa


def test_voz_duplicada_por_endereco_e_por_configuracao(monkeypatch):
    monkeypatch.setattr(janelas, "deste_pc", lambda ip: True)
    monkeypatch.setattr(janelas, "_ligadas", lambda: 1)
    janela("janela1")
    monkeypatch.setattr("voice_v2.output._saida_configurada", lambda: "both")
    assert "JARVIS_TTS_OUTPUT" in janelas.checar_voz_dupla().conserto
    monkeypatch.setattr("voice_v2.output._saida_configurada", lambda: "browser")
    assert janelas.checar_voz_dupla().estado == "ok"
    janela("janela2", endereco="100.1.1.1")
    assert "endereços diferentes" in janelas.checar_voz_dupla().significa


def test_caminho_real_websocket_batida_e_rota(client, monkeypatch):
    monkeypatch.setattr(checagens, "TODAS", [c for c in checagens.TODAS if c.nome in ("janelas", "voz_dupla")])
    with client.websocket_connect("/ws/jarvis", headers=LOCAL) as a:
        a.receive_json()
        assert client.get("/x/autodiagnostico").json()["ok"] is False   # conectada, mas ainda sem batida
        r = client.post("/x/autodiagnostico/janela", json={"id": "janela1", "endereco": "localhost", "ws": True})
        assert r.status_code == 200 and r.json()["recarregar"] == ""
        ad._ultimo["em"] = -100.0
        d = client.get("/x/autodiagnostico").json()
        assert d["ok"] and d["janelas"][0]["ws"] and d["versao"]["pasta"]
    assert client.post("/x/autodiagnostico/janela", json={"id": "../x"}).status_code == 422
    nomes = {i["nome"]: i for i in client.get("/status/saude").json()["itens"]}
    assert nomes["Autodiagnóstico"]["ok"]


# ── Versao e copias ──────────────────────────────────────────────────────────

def projeto(raiz, texto="a = 1\n"):
    for rel in ("backend/main.py", "backend/routes/jarvis_tts.py", "frontend/app.js"):
        p = raiz / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8")
    return raiz


def test_versao_nova_no_disco(monkeypatch, tmp_path):
    raiz = projeto(tmp_path / "p")
    monkeypatch.setattr(versao, "INICIO", versao.Retrato(raiz))
    arq = raiz / "backend" / "main.py"
    os.utime(arq, (1, 1))                                               # data mudou, conteudo nao
    assert versao.checar().estado == "ok"
    arq.write_text("a = 22\n", encoding="utf-8")
    assert versao.checar().estado == "atencao"                          # ainda editando
    os.utime(arq, (time.time() - 3600,) * 2)
    r = versao.checar()
    assert r.estado == "erro" and "versão nova no disco" in r.significa and "einicie" in r.conserto
    assert "main.py" in r.significa and "Tem versão nova" in ad.responder("que versão você está rodando?", "s")[0]


def test_commit_lido_sem_abrir_o_git(tmp_path):
    assert versao.commit(tmp_path) == ""
    g = tmp_path / ".git"
    (g / "refs" / "heads").mkdir(parents=True)
    (g / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (g / "packed-refs").write_text("0123456789abcdef refs/heads/main\n", encoding="utf-8")
    assert versao.commit(tmp_path) == "01234567"
    (g / "refs" / "heads" / "main").write_text("fedcba9876543210\n", encoding="utf-8")
    assert versao.commit(tmp_path) == "fedcba98"


def test_outra_copia_editada_por_ultimo(monkeypatch, tmp_path):
    casa = tmp_path / "casa"
    minha, outra = projeto(casa / "friday"), projeto(casa / "jarvis-antigo")
    monkeypatch.setattr(versao, "RAIZ", minha.resolve())
    for p in (outra / "backend").rglob("*.py"):
        os.utime(p, (1000, 1000))
    assert versao.checar_copias().estado == "ok"
    for p in (outra / "backend").rglob("*.py"):
        os.utime(p, (time.time() + 60,) * 2)
    versao._copias["em"] = -versao.COPIAS_S
    r = versao.checar_copias()
    assert r.estado == "erro" and "jarvis-antigo" in r.significa


# ── Modelo, placa, voz, microfone, disco ─────────────────────────────────────

def test_modelo(monkeypatch):
    def fora():
        raise OSError
    monkeypatch.setattr("routes.saude.modelo_carregado", fora)
    assert checagens._modelo().estado == "erro"
    monkeypatch.setattr("routes.saude.modelo_carregado", lambda: ("m:7b", 60))
    assert "60%" in checagens._modelo().significa
    monkeypatch.setattr("routes.saude.modelo_carregado", lambda: ("m:7b", 100))
    assert checagens._modelo().estado == "ok"


@pytest.mark.parametrize("v,estado", [(None, "ok"), ((3000, 6000), "ok"), ((5750, 6000), "atencao"), ((5900, 6000), "erro")])
def test_placa(monkeypatch, v, estado):
    monkeypatch.setattr("routes.saude.vram", lambda: v)
    assert checagens._gpu().estado == estado


def test_voz(monkeypatch):
    r = {"disponivel": True, "falta": "", "modelo": "faber", "tom_natural_hz": 110, "semitons": 6.0}
    monkeypatch.setattr("extras._voz_offline.reserva.estado", lambda: r)
    monkeypatch.setattr("routes.jarvis_tts.sem_internet", lambda: False)
    assert checagens._voz().estado == "ok"
    monkeypatch.setattr("routes.jarvis_tts.sem_internet", lambda: True)
    assert checagens._voz().estado == "atencao"
    r["semitons"] = 0
    assert "masculina" in checagens._voz().significa
    r.update(disponivel=False, falta="falta o Piper")
    assert "sem voz" in checagens._voz().significa


def test_microfone_parado(monkeypatch):
    import types
    monkeypatch.delenv("JARVIS_NO_DESKTOP")
    monkeypatch.setenv("JARVIS_ESCUTA_LOCAL", "1")
    monkeypatch.setattr("voice_v2.escuta_local._instancia", None)
    assert checagens._microfone().estado == "atencao"
    monkeypatch.setattr("voice_v2.escuta_local._instancia", types.SimpleNamespace(ativo=True, seg=None))
    assert checagens._microfone().estado == "erro"


@pytest.mark.parametrize("livre,cheio,estado", [(100, 50, "ok"), (30, 93, "atencao"), (1, 99, "erro")])
def test_disco(monkeypatch, livre, cheio, estado):
    monkeypatch.setattr("pc_health.metrics.disks", lambda: [{"system": True, "free": livre * 1024 ** 3, "percent": cheio}])
    assert checagens._disco().estado == estado


def test_limpa_so_o_audio_velho_dela(monkeypatch, tmp_path):
    monkeypatch.setattr(checagens, "_TTS", tmp_path)
    for n in ("velho.mp3", "novo.mp3", "velho.txt"):
        (tmp_path / n).write_bytes(b"123")
    for n in ("velho.mp3", "velho.txt"):
        os.utime(tmp_path / n, (1, 1))
    assert checagens.limpar_cache() == 3
    assert sorted(p.name for p in tmp_path.iterdir()) == ["novo.mp3", "velho.txt"]


def test_ronda_nunca_abre_processo_que_mata_ou_reinicia(monkeypatch, falas):
    chamados = []
    monkeypatch.setattr(subprocess, "run", lambda a, *r, **k: chamados.append(a) or (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(checagens, "refazer_voz", lambda: False)
    ad.ronda()
    assert all(a[0] == "nvidia-smi" for a in chamados)


# ── Conversa ─────────────────────────────────────────────────────────────────

SIM = ["você está bem?", "Sexta-Feira, você está bem?", "se diagnostica", "faz um autodiagnóstico", "tudo certo com você?",
       "o que está com defeito?", "tem algo errado com você?", "por que você está lenta?", "você tá muito lenta hoje",
       "por que você está demorando tanto pra responder?", "que versão você está rodando?", "de onde você está rodando?"]
NAO = ["tudo bem?", "eu não estou bem", "por que a internet está lenta?", "como está meu microfone?", "o que está errado?",
       "o que está com defeito nesse código?", "faz um diagnóstico do microfone", "o PC está lento", "fala mais lenta",
       "por que o Python é lento?", "você está bem informada sobre a Copa?", "qual a versão do Python?",
       "como você está?", "meu carro está com defeito", "conserta esse código", "qual o seu nome?"]


@pytest.mark.parametrize("q", SIM)
def test_casa(q):
    assert ad.serve(q, "s")


@pytest.mark.parametrize("q", NAO)
def test_nao_rouba_a_conversa(q):
    assert not ad.serve(q, "s")


def test_voce_esta_bem_pela_conversa(monkeypatch):
    usar(monkeypatch, item(), item(nome="voz"))
    r = cs.coletar(cs.responder("Sexta-Feira, você está bem?", "diag1"))
    assert "Estou bem, senhor" in r["response"] and "2 checagens" in r["response"]


def test_defeito_oferece_conserto_e_so_faz_com_sim(monkeypatch):
    feitos = []
    usar(monkeypatch, item("atencao", oferta="modelo"), item(nome="voz"))
    monkeypatch.setattr("ai.client.carregar_modelo_sync", lambda: feitos.append(1))
    monkeypatch.setattr("routes.saude.modelo_carregado", lambda: ("m:7b", 100))
    r = cs.coletar(cs.responder("o que está com defeito?", "diag2"))
    assert "Quer que eu recarregue o modelo" in r["response"] and "voz" not in r["response"] and not feitos
    assert "não fiz nada" in cs.coletar(cs.responder("não", "diag2"))["response"] and not feitos
    list(cs.responder("o que está com defeito?", "diag2"))
    assert "100%" in cs.coletar(cs.responder("sim", "diag2"))["response"] and feitos == [1]


def test_conserto_diz_a_verdade_quando_falha(monkeypatch):
    monkeypatch.setattr("ai.client.carregar_modelo_sync", lambda: None)
    monkeypatch.setattr("routes.saude.modelo_carregado", lambda: ("m:7b", None))
    assert not ad.consertar("modelo").ok
    assert not ad.consertar("janelas").ok
    janela("janela1")
    assert ad.consertar("janelas").ok and janela("janela1")["forcar"] and not janela("janela1")["forcar"]


def test_a_prova_nao_deixa_conserto_pendente(monkeypatch):
    usar(monkeypatch, item("erro", oferta="modelo"))
    assert "Quer que eu" not in ad.responder("se diagnostica", "prova-1")[0]
    assert "prova-1" not in agir._pendentes


def test_lenta_aponta_o_gargalo_com_numeros(monkeypatch):
    M = lentidao.Medida
    monkeypatch.setattr(lentidao, "_pc", lambda: M("Computador", "processador em 20%", 0.2))
    monkeypatch.setattr(lentidao, "_rede", lambda: M("Rede", "30 ms", 0.1))
    monkeypatch.setattr(lentidao, "_modelo", lambda: M("Modelo", "9,0 s para uma frase curta", 2.2, "só 60% cabe na placa"))
    monkeypatch.setattr(lentidao, "_voz", lambda g: g.update(mp3=b"x") or M("Voz", "0,5 s", 0.3))
    monkeypatch.setattr(lentidao, "_escuta", lambda mp3: M("Escuta", f"ouvi {mp3}", 0.2))
    card, fala = ad.responder("por que você está lenta?", "s")
    assert "gargalo é modelo" in fala and "9,0 s" in fala and "ouvi b'x'" in card
    monkeypatch.setattr(lentidao, "_modelo", lambda: M("Modelo", "1,0 s", 0.3))
    assert "ritmo normal" in ad.responder("você está lenta", "s")[1]


def test_lenta_com_uma_etapa_quebrada_ainda_responde(monkeypatch):
    def quebra(*a):
        raise RuntimeError
    for f in ("_pc", "_rede", "_modelo", "_voz", "_escuta"):
        monkeypatch.setattr(lentidao, f, quebra)
    assert "Não consegui medir" in lentidao.relato(lentidao.medir())[0]


def test_medida_do_modelo_sai_dos_numeros_do_ollama(monkeypatch):
    import types
    resposta = types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
        "load_duration": 5e9, "eval_count": 40, "eval_duration": 1e9})
    monkeypatch.setattr("requests.post", lambda *a, **k: resposta)
    m = lentidao._modelo()
    assert "40 pedaços" in m.texto and "5,0 s para carregar" in m.causa


def test_rosto_parado_aparece_no_diagnostico():
    """"O rosto trava": a janela conta quanto tempo ficou sem desenhar."""
    d = {"id": "janela-r", "endereco": "localhost", "ws": True, "mic": True, "bloqueada": False, "versoes": [], "falas": []}
    janelas.batida({**d, "rosto": {"fps": 30, "pior": 120}}, "127.0.0.1")
    assert janelas.checar().estado == base.OK
    janelas.batida({**d, "rosto": {"fps": 4, "pior": 5200}}, "127.0.0.1")
    r = janelas.checar()
    assert r.estado == base.ATENCAO and "parou por 5 segundos" in r.significa
