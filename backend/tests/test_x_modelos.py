"""Um modelo para cada tarefa: escolha, vez na GPU e o que o Senhor diz. Ollama falso."""
from __future__ import annotations

import threading
import time

import pytest
import requests

from ai import client as aic, modelos as mo
from extras import modelos as ex
from services import chat_service as cs, llm_service

CONVERSA, CODIGO, VISAO = "qwen2.5:7b", "qwen2.5-coder:7b", "qwen2.5vl:3b"
TAM = {CONVERSA: 4.7, CODIGO: 4.7, VISAO: 3.2, "nomic-embed-text:latest": 0.3, "llama3.2:latest": 2.0,
       "qwen2.5-coder:1.5b": 1.0, "qwen3-coder:30b": 18.0}
LONGO = "Por que isso trava?\n```python\n" + "\n".join(f"x{i} = calcular({i})" for i in range(20)) + "\n```"


class Ollama:
    """/api/tags, ps, generate e chat. `gpu` = o que esta carregado."""
    def __init__(self):
        self.tem, self.gpu, self.pedidos, self.fora, self.chat = [CONVERSA, CODIGO], {CONVERSA}, [], False, None

    def _r(self, dados, status=200):
        r = requests.Response()
        r.status_code = status
        r.json = lambda **k: dados
        return r

    def get(self, url, **k):
        if self.fora:
            raise requests.ConnectionError("fora")
        if url.endswith("/api/tags"):
            return self._r({"models": [{"name": n, "size": TAM.get(n, 4) * 1e9} for n in self.tem]})
        return self._r({"models": [{"name": n} for n in self.gpu]})

    def post(self, url, json=None, **k):
        if self.fora:
            raise requests.ConnectionError("fora")
        m = json["model"]
        self.pedidos.append((url.rsplit("/", 1)[1], m, json.get("keep_alive")))
        if json.get("keep_alive") == 0:
            self.gpu.discard(m)
            return self._r({})
        if "embed" not in m:                         # esse roda na CPU
            self.gpu.add(m)
        if json.get("messages") and self.chat:
            self.chat(json)
        return self._r({"message": {"content": f"Resposta do {m}."}})

    def respostas(self):
        return [m for rota, m, ka in self.pedidos if rota == "chat"]


@pytest.fixture
def ollama(monkeypatch):
    o = Ollama()
    monkeypatch.setattr(requests, "get", o.get)
    monkeypatch.setattr(requests, "post", o.post)
    monkeypatch.setattr(requests.Session, "post", lambda s, url, **k: o.post(url, **k))
    monkeypatch.setenv("JARVIS_MODEL", CONVERSA)
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "0")
    for v in ("JARVIS_MODEL_CODIGO", "JARVIS_MODEL_VISAO", "JARVIS_MODEL_RAPIDO", "JARVIS_GPU_GB", "JARVIS_TROCA_AUTO"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(mo, "_cache", {"lista": None, "em": 0.0})
    for nome, v in (("_escolha", None), ("_sessao", ""), ("_dono", None), ("_passo", False), ("_esperando", 0),
                    ("_falando", 0), ("_entrou_conversa", False), ("_cond", threading.Condition())):
        monkeypatch.setattr(mo, nome, v)
    monkeypatch.setattr(aic, "_CIRCUIT_OPEN", False)
    yield o
    livre()                                          # nenhuma thread de volta vaza para o proximo teste


def livre(segundos=5):
    fim = time.time() + segundos
    while time.time() < fim:
        if not mo._dono and not any(t.name.startswith("modelos-") for t in threading.enumerate()):
            return
        time.sleep(0.01)
    raise AssertionError("a GPU nao foi devolvida")


# ── Escolha ──────────────────────────────────────────────────────────────────

def test_cada_tarefa_com_o_seu_modelo(ollama):
    ollama.tem = list(TAM)
    assert [mo.modelo_para(t) for t in ("conversa", "codigo", "visao", "rapido")] == [CONVERSA, CODIGO, VISAO, CONVERSA]
    assert not any(mo.como_instalar(t) for t in mo.TAREFAS)


def test_forcar_por_variavel(ollama, monkeypatch):
    ollama.tem = list(TAM)
    monkeypatch.setenv("JARVIS_MODEL_CODIGO", "qwen3-coder:30b")
    monkeypatch.setenv("JARVIS_MODEL_RAPIDO", "llama3.2")
    assert mo.modelo_para("codigo") == "qwen3-coder:30b"
    assert mo.modelo_para("rapido") == "llama3.2"
    monkeypatch.setenv("JARVIS_MODEL_CODIGO", "naoexiste:7b")
    assert mo.modelo_para("codigo") == CODIGO
    assert mo.como_instalar("codigo") == "ollama pull naoexiste:7b"


def test_sem_o_ideal_usa_o_melhor_e_diz_o_comando(ollama):
    ollama.tem = [CONVERSA, "qwen2.5-coder:1.5b", "qwen3-coder:30b"]     # um fraco e um que nao cabe
    assert mo.modelo_para("codigo") == CONVERSA
    assert mo.como_instalar("codigo").startswith("ollama pull qwen2.5-coder:7b")
    with pytest.raises(mo.SemModelo, match="ollama pull qwen2.5vl:3b"):
        mo.modelo_para("visao")
    assert not ollama.pedidos                        # nunca baixa sozinha


def test_ollama_fora_do_ar_nao_quebra(ollama):
    ollama.fora = True
    assert mo.modelo_para("conversa") == CONVERSA and mo.modelo_para("codigo") == CODIGO
    assert mo.como_instalar("codigo") == ""
    assert "não respondeu" in ex.direto("quais modelos você tem?", "s")[0]


def test_lista_em_cache(ollama, monkeypatch):
    mo.instalados()
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("foi a rede"))
    assert len(mo.instalados()) == 2


def test_conversa_configurada_nao_instalada_usa_a_reserva(ollama):
    ollama.tem = ["llama3.2:latest", CODIGO, "nomic-embed-text:latest"]
    assert aic.modelo_conversa() == CONVERSA         # antes da lista, sem rede
    mo.instalados()
    assert aic.modelo_conversa() == "llama3.2:latest"
    ollama.tem.append(CONVERSA)
    mo._cache["em"] = 0.0
    assert aic.modelo_conversa() == CONVERSA         # instalou: volta sozinha


def test_so_o_de_conversa_fica_para_sempre_na_gpu(ollama):
    msgs = [{"role": "user", "content": "oi"}]
    assert aic.payload(msgs)["keep_alive"] == aic.LLM_KEEP_ALIVE
    assert aic.payload(msgs, model=CODIGO)["keep_alive"] == aic.KEEP_ALIVE_OUTROS


# ── A vez na GPU ─────────────────────────────────────────────────────────────

def test_pesado_troca_avisa_e_volta(ollama):
    avisos = []
    with mo.pesado("codigo", "montando o site", aviso=avisos.append) as nome:
        assert nome == CODIGO and CONVERSA not in ollama.gpu
        assert mo.em_andamento() == "montando o site"
    livre()
    assert len(avisos) == 1 and ollama.gpu == {CONVERSA}


def test_volta_mesmo_com_erro(ollama):
    ollama.gpu = {CONVERSA}
    with pytest.raises(ZeroDivisionError), mo.pesado("codigo"):
        1 / 0
    livre()
    assert CONVERSA in ollama.gpu


def test_mesmo_modelo_nao_troca(ollama):
    ollama.tem = [CONVERSA]
    with mo.pesado("codigo") as nome:
        assert nome == CONVERSA
    assert not ollama.pedidos and not mo._dono


def test_uma_pesada_por_vez_e_fila_com_limite(ollama):
    ocupada = []

    def outra():
        try:
            with mo.pesado("codigo", espera=0.05):
                pass
        except mo.GpuOcupada as e:
            ocupada.append(str(e))
    with mo.pesado("codigo", "montando o site"):
        t = threading.Thread(target=outra)
        t.start()
        t.join(5)
    assert "montando o site" in ocupada[0]
    livre()
    with mo.pesado("codigo", espera=2) as nome:       # depois da primeira, entra
        assert nome == CODIGO


def test_tarefa_dentro_de_tarefa_nao_trava(ollama):
    ollama.tem.append(VISAO)
    with mo.pesado("codigo"):
        with mo.pesado("codigo") as nome:
            assert nome == CODIGO
        with pytest.raises(mo.GpuOcupada), mo.pesado("visao"):
            pass
        with mo.conversa():                          # a propria tarefa pode conversar
            pass


def test_conversa_entra_entre_dois_passos(ollama):
    ordem = []

    def perguntar():
        with mo.conversa():
            ordem.append("conversa")
            time.sleep(0.05)
    with mo.pesado("codigo", longa=True):
        assert not mo.conversa_espera()
        with mo.passo():
            t = threading.Thread(target=perguntar)
            t.start()
            while not mo._esperando:
                time.sleep(0.005)
            ordem.append("passo 1")
        ollama.gpu.add(CONVERSA)                     # a conversa trouxe o modelo dela de volta
        with mo.passo():
            ordem.append("passo 2")
            assert CONVERSA not in ollama.gpu
        t.join(5)
    assert ordem == ["passo 1", "conversa", "passo 2"]


def test_ninguem_espera_para_sempre(ollama, monkeypatch):
    monkeypatch.setattr(mo, "CONVERSA_ESPERA_S", 0.05)
    monkeypatch.setattr(mo, "CEDE_S", 0.05)
    passou = []

    def perguntar():
        with mo.conversa():
            passou.append(1)
    with mo.pesado("codigo"):
        t = threading.Thread(target=perguntar)
        t.start()
        t.join(5)
    assert passou == [1]
    livre()
    solta = threading.Event()

    def conversa_presa():
        with mo.conversa():
            solta.wait(5)
    t = threading.Thread(target=conversa_presa)
    t.start()
    while not mo._falando:
        time.sleep(0.005)
    with mo.pesado("codigo") as nome:
        assert nome == CODIGO
    solta.set()
    t.join(5)


def test_passo_fora_de_tarefa_nao_faz_nada(ollama):
    with mo.passo():
        assert not mo._passo
    assert not ollama.pedidos


# ── O que o Senhor diz ───────────────────────────────────────────────────────

@pytest.mark.parametrize("frase,p", [
    ("Qual modelo você está usando?", "qual"), ("Sexta-Feira, que modelo você usa?", "qual"), ("qual é o seu modelo?", "qual"),
    ("qual modelo de IA você está usando agora?", "qual"), ("que modelo está na GPU?", "qual"),
    ("Quais modelos você tem?", "quais"), ("quais são os seus modelos?", "quais"), ("lista os modelos instalados", "quais"),
    ("usa o modelo de código", "usar:codigo"), ("Sexta-Feira, muda para o modelo de programação, por favor", "usar:codigo"),
    ("troca pro modelo de código", "usar:codigo"), ("volta para o modelo normal", "usar:conversa"),
    ("volta pro modelo de conversa", "usar:conversa"), ("para de usar o modelo de código", "usar:conversa"),
    ("usa o modelo de imagem", "usar:visao"),
])
def test_entende(frase, p):
    assert ex.pedido(frase) == p


@pytest.mark.parametrize("frase", [
    "qual modelo de celular você recomenda?", "qual o modelo do meu notebook?", "que modelo de carro você usa como exemplo?",
    "quais modelos de machine learning existem?", "quais modelos de carro você conhece?", "usa o modelo de contrato que te mandei",
    "usa o modelo grande para responder", "o que é um modelo de código aberto?", "cria um modelo de currículo",
    "usa o modelo de código que está na pasta aula", "qual modelo de linguagem é melhor para código?", "volta para o começo",
    "me explica o modelo OSI", "quais modelos de negócio dão certo?",
])
def test_nao_rouba_a_conversa(frase):
    assert ex.pedido(frase) == "" and not ex.compensa(frase)


def _dizer(frase, sessao="s-modelos"):
    r = cs.coletar(cs.responder(frase, sessao))
    return r["response"], r["fala"]


def test_escolha_vale_para_a_sessao_e_volta(ollama):
    card, fala = _dizer("usa o modelo de código")
    assert CODIGO in card and "qwen 2.5 coder" in fala
    livre()
    assert ollama.gpu == {CODIGO}
    assert "que o senhor pediu" in _dizer("qual modelo você está usando?")[0]
    assert aic.payload([])["model"] == CODIGO
    mo.sessao_da_vez("celular")                       # outra sessao: o normal
    assert aic.modelo_conversa() == CONVERSA
    livre()
    mo.sessao_da_vez("s-modelos")
    assert aic.modelo_conversa() == CODIGO
    livre()
    assert "Voltando" in _dizer("volta para o modelo normal")[0]
    livre()
    assert ollama.gpu == {CONVERSA} and aic.modelo_conversa() == CONVERSA
    assert "Já estou no modelo normal" in _dizer("volta para o modelo normal")[0]


def test_escolha_esquecida_vence(ollama):
    mo.escolher("s", "codigo")
    livre()
    mo._escolha["ate"] = 0
    assert aic.modelo_conversa() == CONVERSA
    mo.expirar()
    livre()
    assert ollama.gpu == {CONVERSA} and mo._escolha is None


def test_pedir_codigo_sem_ter_o_modelo(ollama):
    ollama.tem = [CONVERSA]
    card, fala = _dizer("usa o modelo de código")
    assert "ollama pull qwen2.5-coder:7b" in card and "ollama" not in fala
    assert aic.modelo_conversa() == CONVERSA and not ollama.pedidos


def test_quais_modelos(ollama):
    card, fala = _dizer("quais modelos você tem?")
    assert CONVERSA in card and CODIGO in card and "`ollama pull qwen2.5vl:3b`" in card
    assert "imagem" in fala and ":" not in fala


# ── Troca automatica ─────────────────────────────────────────────────────────

@pytest.fixture
def conversa_simples(ollama, monkeypatch):
    monkeypatch.setattr(cs, "_build_direct_chat_messages", lambda q, s: [{"role": "user", "content": q}])
    mo.instalados()
    return ollama


def test_codigo_longo_vai_ao_modelo_de_codigo_e_volta(conversa_simples):
    evs = list(cs.responder(LONGO, "s-auto"))
    assert any(e["type"] == "step" and "modelo de código" in e["texto"] for e in evs)
    assert CODIGO in cs.coletar(evs)["response"]
    assert llm_service.ultima_origem() == f"ollama:{CODIGO}"
    livre()
    assert conversa_simples.gpu == {CONVERSA}


@pytest.mark.parametrize("frase", ["como declaro uma lista em Python?", "o que faz ```print(1)```?",
                                   "escreve uma função que soma dois números"])
def test_duvida_curta_nao_troca(conversa_simples, frase):
    assert not ex.serve(frase, "s")


def test_troca_automatica_desligada_e_prova(conversa_simples, monkeypatch):
    assert ex.serve(LONGO, "s") and not ex.serve(LONGO, "prova-1")
    monkeypatch.setenv("JARVIS_TROCA_AUTO", "0")
    assert not ex.serve(LONGO, "s")


def test_modelo_de_codigo_falhou_responde_o_de_conversa(conversa_simples):
    def falhar(corpo):
        if corpo["model"] == CODIGO:
            raise requests.ReadTimeout("lento")
    conversa_simples.chat = falhar
    assert CONVERSA in ex.responder(LONGO, "s")[0]
    assert conversa_simples.respostas()[-1] == CONVERSA


def test_pergunta_na_fila_mostra_o_motivo(conversa_simples):
    visto = []

    def perguntar():
        visto.append(ex.serve("me explica o que é entropia", "s"))
        visto.append(ex.PASSO)
    with mo.pesado("codigo", "montando o site"):
        t = threading.Thread(target=perguntar)
        t.start()
        t.join(5)
    assert visto == [True, "Na fila da placa de vídeo: estou montando o site"]
