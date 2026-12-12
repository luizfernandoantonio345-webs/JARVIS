"""Acesso a internet: heuristica, busca/leitura (rede simulada), eventos do chat e cliente do modelo."""
from __future__ import annotations

import socket

import pytest

from services import internet


@pytest.fixture(autouse=True)
def _cache_limpo():
    internet._cache.clear()
    yield


# ── heuristica ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("pergunta", [
    "quanto está o dólar hoje?",
    "pesquise na internet o preço do bitcoin",
    "quais as últimas notícias sobre inteligência artificial?",
    "quem ganhou o jogo do flamengo ontem?",
])
def test_precisa_internet(pergunta):
    assert internet.precisa_internet(pergunta)


@pytest.mark.parametrize("pergunta", [
    "abre o spotify",
    "oi jarvis, tudo bem?",
    "abre a pasta downloads no meu pc",
])
def test_nao_precisa_internet(pergunta):
    assert not internet.precisa_internet(pergunta)


# ── privacidade: codigo nao vai para o buscador ─────────────────────────────

_PERGUNTA_COM_CODIGO = ("qual a versão mais recente do requests hoje?\n\n"
                        "Arquivo: app.py, linhas 1-2 (python)\n```python\nimport requests\nSEGREDO = 'x'\n```")


def test_pergunta_com_codigo_nao_precisa_internet():
    assert internet.precisa_internet("qual a versão mais recente do requests hoje?")
    assert not internet.precisa_internet(_PERGUNTA_COM_CODIGO)
    assert not internet.precisa_internet(_PERGUNTA_COM_CODIGO.replace("```", "~~~"))


def test_codigo_nunca_chega_ao_buscador(monkeypatch):
    def rede(*a, **k):
        raise AssertionError("o código foi para a internet")
    monkeypatch.setattr(internet, "_via_ddgs", rede)
    monkeypatch.setattr(internet.httpx, "Client", rede)
    monkeypatch.setattr(internet, "ler_pagina", rede)
    assert internet.buscar(_PERGUNTA_COM_CODIGO) == []
    p = internet.pesquisar(_PERGUNTA_COM_CODIGO)   # caminho da recusa "sem internet"
    assert p.resultados == []
    assert p.contexto == ""


def test_reconhece_recusa():
    assert internet.recusou_internet(
        "Estou limitado por minhas configurações atuais e informações pré-programadas, senhor. "
        "Não tenho acesso à internet em tempo real.")
    assert not internet.recusou_internet("O dólar está em R$ 5,78 [1].")


def test_consulta_tira_ruido():
    c = internet.consulta_de("Jarvis, pesquise na internet o preço do bitcoin")
    assert "jarvis" not in c.lower() and "bitcoin" in c


# ── seguranca da leitura ─────────────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/", "http://localhost/", "http://192.168.0.1/admin",
    "http://169.254.169.254/latest/meta-data", "file:///etc/passwd", "ftp://exemplo.com/",
])
def test_nunca_abre_rede_local(url):
    assert not internet.endereco_publico(url)
    assert internet.ler_pagina(url) is None


def test_endereco_publico(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 0))])
    assert internet.endereco_publico("https://exemplo.com/x")


def test_ferramenta_fetch_recusa_rede_local():
    from core.tools_web import fetch_url
    out = fetch_url("http://127.0.0.1:8000/health")
    assert "local" in out.lower() or "recus" in out.lower() or "bloque" in out.lower()


# ── pesquisa com rede simulada ───────────────────────────────────────────────

def _falsos(monkeypatch, paginas=True):
    res = [internet.Resultado("Dólar hoje", "https://a.com/dolar", "trecho a", "a.com"),
           internet.Resultado("Câmbio", "https://b.com/cambio", "trecho b", "b.com", "2026-12-10")]
    monkeypatch.setattr(internet, "_via_ddgs", lambda c, n, noticias: list(res))

    def ler(url, limite=6000, timeout=internet.TIMEOUT_S):
        if not paginas:
            return None
        return internet.Pagina(url, "t", f"texto completo de {url}", "https://img.com/x.jpg")
    monkeypatch.setattr(internet, "ler_pagina", ler)


def test_pesquisar_monta_contexto_numerado(monkeypatch):
    _falsos(monkeypatch)
    vistos = []
    p = internet.pesquisar("quanto está o dólar hoje?", ao_ler=vistos.append)
    assert vistos == ["a.com", "b.com"]
    assert p.contexto.startswith("[1] Dólar hoje (a.com)\ntexto completo de https://a.com/dolar")
    assert "[2] Câmbio (b.com, 2026-12-10)" in p.contexto
    assert sorted(p.lidas) == ["a.com", "b.com"]
    f = p.fontes()
    assert f[0]["url"] == "https://a.com/dolar" and f[0]["imagem"] == "https://img.com/x.jpg"
    instr = internet.instrucao(p)
    assert instr.startswith("RESULTADOS DA INTERNET") and "[1]" in instr


def test_pesquisar_sem_ler_usa_trechos(monkeypatch):
    _falsos(monkeypatch, paginas=False)
    p = internet.pesquisar("cotação do dólar hoje")
    assert "trecho a" in p.contexto and p.lidas == []


def test_busca_cai_para_o_html(monkeypatch):
    monkeypatch.setattr(internet, "_via_ddgs", lambda *a: [])
    html = ('<div class="result results_links"><a class="result__a" href="//duckduckgo.com/l/?uddg='
            'https%3A%2F%2Fexemplo.com%2Fpag&rut=x">Título <b>X</b></a>'
            '<a class="result__snippet" href="#">Resumo &amp; mais</a></div>')

    class R:
        text = html

    class C:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, *a, **k): return R()
    monkeypatch.setattr(internet.httpx, "Client", C)
    res = internet.buscar("algo novo")
    assert res[0].url == "https://exemplo.com/pag" and res[0].titulo == "Título X"
    assert res[0].trecho == "Resumo & mais"


def test_sem_resultado(monkeypatch):
    monkeypatch.setattr(internet, "_via_ddgs", lambda *a: [])
    monkeypatch.setattr(internet, "_via_html", lambda *a: [])
    p = internet.pesquisar("quanto está o dólar hoje?")
    assert p.resultados == [] and p.contexto == ""


# ── eventos do chat ──────────────────────────────────────────────────────────

@pytest.fixture
def chat(monkeypatch):
    from services import chat_service as cs
    monkeypatch.setattr(cs, "_persist_response", lambda *a, **k: None)
    monkeypatch.setattr(cs, "_build_direct_chat_messages",
                        lambda m, s: [{"role": "system", "content": "persona"}, {"role": "user", "content": m}])
    return cs


def _pesquisa_falsa():
    p = internet.Pesquisa("dólar hoje", [internet.Resultado("Dólar", "https://a.com", "x", "a.com")])
    p.contexto, p.lidas = "[1] Dólar (a.com)\nR$ 5,78", ["a.com"]
    return p


def test_stream_pesquisa_antes_de_responder(chat, monkeypatch):
    def pesquisar(q, ao_ler=None, **k):
        ao_ler("a.com")
        return _pesquisa_falsa()
    monkeypatch.setattr(internet, "pesquisar", pesquisar)
    vistas = []

    def llm(msgs):
        vistas.append(msgs)
        yield "R$ 5,78 [1]."
    monkeypatch.setattr(chat, "call_llm_stream", llm)
    evs = list(chat.process_message_stream("quanto está o dólar hoje?", "t"))
    tipos = [e["type"] for e in evs]
    assert tipos.index("step") < tipos.index("sources") < tipos.index("token")
    assert evs[-1] == {"type": "done", "action": "web", "task_id": None}
    fontes = next(e for e in evs if e["type"] == "sources")
    assert fontes["items"][0]["url"] == "https://a.com"
    assert any(e.get("id") == "ler:a.com" and e["estado"] == "ok" for e in evs)
    # a instrucao vai antes da pergunta do usuario
    assert vistas[0][-2]["content"].startswith("RESULTADOS DA INTERNET")
    assert vistas[0][-1]["role"] == "user"


def test_stream_corrige_recusa(chat, monkeypatch):
    monkeypatch.setattr(internet, "precisa_internet", lambda q: False)
    monkeypatch.setattr(chat, "_should_fast_path_chat", lambda m: True)
    monkeypatch.setattr(internet, "pesquisar", lambda q, **k: _pesquisa_falsa())
    respostas = iter([["Não tenho acesso à internet, senhor."], ["Está em R$ 5,78 [1]."]])
    monkeypatch.setattr(chat, "call_llm_stream", lambda msgs: iter(next(respostas)))
    evs = list(chat.process_message_stream("e o dólar?", "t"))
    tipos = [e["type"] for e in evs]
    assert "reset" in tipos and "sources" in tipos
    depois = [e["content"] for e in evs[tipos.index("reset"):] if e["type"] == "token"]
    assert depois == ["Está em R$ 5,78 [1]."]


def test_stream_sem_conexao_avisa_e_segue(chat, monkeypatch):
    monkeypatch.setattr(internet, "pesquisar", lambda q, **k: internet.Pesquisa("x", []))
    monkeypatch.setattr(chat, "_should_fast_path_chat", lambda m: True)
    monkeypatch.setattr(chat, "call_llm_stream", lambda msgs: iter(["Não encontrei o dado agora."]))
    evs = list(chat.process_message_stream("quanto está o dólar hoje?", "t"))
    assert any(e["type"] == "step" and e["estado"] == "erro" for e in evs)
    assert evs[-1]["action"] == "chat_fast"


# ── cliente do modelo ────────────────────────────────────────────────────────

def test_resultados_da_internet_nao_sao_comprimidos():
    from ai.client import JarvisAIClient
    longa = {"role": "system", "content": "RESULTADOS DA INTERNET " + "y" * 2000}
    out = JarvisAIClient._compress_for_local([{"role": "system", "content": "x" * 900}, longa,
                                              {"role": "user", "content": "oi"}])
    assert longa in out and out[-1]["content"] == "oi"
    assert not any(m["content"] == "x" * 900 for m in out)


def test_think_desligado_so_nos_modelos_que_pensam():
    from ai.client import _think_flag
    assert _think_flag("qwen3:8b") == {"think": False}
    assert _think_flag("hf.co/x/deepseek-r1:7b") == {"think": False}
    assert _think_flag("qwen2.5:7b") == {} and _think_flag("llama3.2") == {}


def test_filtro_de_think_no_fluxo():
    from ai.client import _ThinkFilter, strip_think
    f = _ThinkFilter()
    toks = ["Olá ", "<th", "ink>raciocínio", " longo</thi", "nk>\n\nResposta", " a < b", " <"]
    assert "".join(f.feed(t) for t in toks) + f.flush() == "Olá Resposta a < b <"
    assert strip_think("<think>x</think>\nOi") == "Oi"
    assert strip_think("Oi <think>sem fim") == "Oi "


def test_mesmo_num_ctx_em_todo_lugar():
    """Cada num_ctx diferente faz o Ollama recarregar o modelo (~5 s)."""
    from pathlib import Path
    raiz = Path(__file__).resolve().parent.parent
    for arq in ("ai/client.py", "services/command_agent.py", "voice_v2/stt_precise.py"):
        assert '"num_ctx": 2048' not in (raiz / arq).read_text(encoding="utf-8"), arq


def test_sse_nao_e_comprimido(monkeypatch):
    """gzip no text/event-stream fazia os eventos chegarem em lotes."""
    from fastapi import FastAPI
    from fastapi.middleware.gzip import GZipMiddleware
    from fastapi.testclient import TestClient
    from routes import chat as rchat
    monkeypatch.setattr(rchat, "_comando_v6", lambda t: "x" * 3000)
    app = FastAPI()
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.include_router(rchat.router, prefix="/chat")
    r = TestClient(app).post("/chat/stream", json={"message": "abrir o globo", "session_id": "t"},
                             headers={"Accept-Encoding": "gzip"})
    assert r.headers.get("content-encoding") != "gzip"
    assert '"tier": "v6"' in r.text


# ── atalho turbo (classificador) ─────────────────────────────────────────────

class _Mem:
    def __init__(self, dist):
        self.dist = dist

    def query_similar(self, q, top_k=1):
        from types import SimpleNamespace
        return [SimpleNamespace(distance=self.dist, text="resposta antiga sobre outra coisa")]


def _classificador(dist):
    from core.intent_classifier import IntentClassifier
    c = IntentClassifier.__new__(IntentClassifier)
    c.memory = _Mem(dist)
    c.simple_patterns = []
    return c


def test_assunto_atual_nunca_vai_para_o_atalho():
    """'jogo' casava com a intencao 'games' e a resposta vinha de memoria velha."""
    c = _classificador(0.01)
    assert c.classify("quem ganhou o jogo do flamengo ontem?") == "complex"
    assert c.get_simple_response("quem ganhou o jogo do flamengo ontem?") is None


def test_memoria_distante_nao_e_adaptada(monkeypatch):
    from services import llm_service
    monkeypatch.setattr(llm_service, "call_llm", lambda m: pytest.fail("nao deveria chamar o modelo"))
    c = _classificador(1.22)
    assert c.get_simple_response("pesquisa receitas de bolo de cenoura") is None


def test_anuncio_do_buscador_nao_vira_fonte(monkeypatch):
    import sys
    from types import SimpleNamespace

    class D:
        def __init__(self, **k): pass

        def text(self, *a, **k):
            return [{"href": "https://www.bing.com/aclick?ld=abc", "title": "Oferta", "body": "x"},
                    {"href": "https://duckduckgo.com/y.js?ad_domain=x", "title": "Ad", "body": "x"},
                    {"href": "https://www.kabum.com.br/iphone-17", "title": "iPhone 17", "body": "y"}]
    monkeypatch.setitem(sys.modules, "ddgs", SimpleNamespace(DDGS=D))
    res = internet._via_ddgs("preço do iphone 17", 6, False)
    assert [r.site for r in res] == ["kabum.com.br"]


# ── modelo de embeddings ─────────────────────────────────────────────────────

def test_embeddings_usa_copia_local_e_uma_instancia(monkeypatch):
    """Sem local_files_only, cada carga consultava o HuggingFace (HTTP 429 travava ~30 s)."""
    import sys
    from types import SimpleNamespace
    from memory import embedding_service as es
    chamadas = []

    def st(nome, device=None, local_files_only=False):
        chamadas.append(local_files_only)
        return SimpleNamespace(nome=nome)
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=st))
    monkeypatch.setattr(es, "_modelo", None)
    assert es.modelo() is es.modelo()
    assert chamadas == [True]


def test_embeddings_baixa_se_nao_houver_copia(monkeypatch):
    import sys
    from types import SimpleNamespace
    from memory import embedding_service as es
    chamadas = []

    def st(nome, device=None, local_files_only=False):
        chamadas.append(local_files_only)
        if local_files_only:
            raise OSError("sem copia")
        return SimpleNamespace(nome=nome)
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=st))
    monkeypatch.setattr(es, "_modelo", None)
    es.modelo()
    assert chamadas == [True, False]
