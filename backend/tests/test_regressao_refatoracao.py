"""Regressao dos bugs achados na analise de 22/12/2026 (um teste por bug)."""
from __future__ import annotations

import json

import pytest
import requests

from core import jarvis_persona as jp


# ── 1. instrucao de tarefa nao some na compactacao ───────────────────────────

def test_instrucao_longa_de_tarefa_chega_ao_modelo():
    """Antes qualquer system com mais de 400 caracteres virava a persona curta:
    planejador, roteador e extrator nunca recebiam a propria instrucao."""
    from ai.client import JarvisAIClient as C
    tarefa = "Você classifica mensagens para o agente correto. " + "Catálogo: x. " * 80
    out = C._compress_for_local([{"role": "system", "content": tarefa}, {"role": "user", "content": "oi"}])
    assert out[0]["content"].startswith(tarefa)


def test_tarefa_dentro_da_persona_e_resgatada():
    """call_llm comum junta a tarefa a persona ("Instruções específicas da
    chamada:"); a compactacao tira a persona e devolve a tarefa."""
    from ai.client import JarvisAIClient as C
    msgs = jp.inject_system_persona([{"role": "system", "content": "Responda SÓ com o nome do agente."},
                                     {"role": "user", "content": "que horas são"}])
    out = C._compress_for_local(msgs)
    sistema = "\n".join(m["content"] for m in out if m["role"] == "system")
    assert "Responda SÓ com o nome do agente." in sistema
    assert jp._IDENTITY_TAG not in sistema


def test_instrucao_do_agente_sobrevive():
    from ai.client import JarvisAIClient as C
    p = jp.build_agent_prompt("reviewer", "Reply APPROVED or REQUEST_CHANGES")
    out = C._compress_for_local([{"role": "system", "content": p}, {"role": "user", "content": "x"}])
    assert any(m["content"] == "Reply APPROVED or REQUEST_CHANGES" for m in out)


# ── 2. nenhuma chamada extra ao modelo depois da resposta ────────────────────

def test_gravar_a_conversa_nao_chama_o_modelo(monkeypatch):
    from services import chat_service as cs
    import services.llm_service as ls
    monkeypatch.setattr(ls, "call_llm", lambda *a, **k: pytest.fail("chamada extra ao modelo"))
    monkeypatch.setattr(cs, "call_llm", lambda *a, **k: pytest.fail("chamada extra ao modelo"))
    monkeypatch.setattr(cs, "save_memory", lambda *a, **k: None)
    monkeypatch.setattr(cs, "append_message", lambda *a, **k: None)
    cs._persist_response("t-reg", "prefiro Python", "Anotado, senhor.", "chat_fast")


# ── 3 e 6. o atalho turbo que quebrava nao existe mais ───────────────────────

@pytest.mark.parametrize("frase", ["faz um review completo", "vou start amanhã",
                                   "Qual foi o resultado da prova de ontem à noite?"])
def test_frases_que_quebravam_o_turbo_vao_ao_modelo(frase, monkeypatch):
    from services import chat_service as cs, internet
    monkeypatch.setattr(cs, "etapas_rapidas", lambda m, s="default", r=None: (None, m))
    monkeypatch.setattr(internet, "precisa_internet", lambda q: False)
    monkeypatch.setattr(cs, "_persist_response", lambda *a, **k: None)
    monkeypatch.setattr(cs, "call_llm_stream", lambda msgs: iter(["Certo, senhor."]))
    evs = list(cs.eventos(frase, "t-reg"))
    assert not any(e["type"] == "error" for e in evs)
    assert evs[-1]["type"] == "done"


# ── 4. data e hora so quando a pergunta e sobre agora ────────────────────────

@pytest.mark.parametrize("frase", ["em que dia caiu o muro de berlim?", "que dia é o natal?",
                                   "que horas é o jogo do flamengo?", "a que horas abre o banco"])
def test_pergunta_de_conhecimento_sobre_datas_nao_vira_data_de_hoje(frase):
    from services import command_agent as ca
    assert ca._r_hora(ca.Frase(frase).t) is None


# ── 5. "listar arquivos" nao lista a pasta do backend ────────────────────────

def test_listar_arquivos_nao_mostra_a_pasta_do_servidor():
    from services.chat_service import _try_instant_agent
    assert _try_instant_agent("listar arquivos da pasta Documentos") is None


# ── 7. disjuntor so abre quando o Ollama recusa conexao ──────────────────────

def test_timeout_de_leitura_nao_abre_o_disjuntor(monkeypatch):
    import ai.client as c
    cli = c.JarvisAIClient()
    monkeypatch.setattr(c, "_CIRCUIT_OPEN", False)

    def lento(*a, **k):
        raise requests.ReadTimeout("modelo lento")
    monkeypatch.setattr(cli._session, "post", lento)
    with pytest.raises(c.OllamaErro):
        cli.responder([{"role": "user", "content": "oi"}], timeout=1)
    assert c._CIRCUIT_OPEN is False


def test_conexao_recusada_abre_o_disjuntor(monkeypatch):
    import ai.client as c
    cli = c.JarvisAIClient()
    monkeypatch.setattr(c, "_CIRCUIT_OPEN", False)

    def fora(*a, **k):
        raise requests.ConnectionError("recusado")
    monkeypatch.setattr(cli._session, "post", fora)
    with pytest.raises(c.OllamaIndisponivel):
        cli.responder([{"role": "user", "content": "oi"}])
    assert c._CIRCUIT_OPEN is True
    monkeypatch.setattr(c, "_CIRCUIT_OPEN", False)


# ── 8. falha do modelo nao vira resposta gravada ─────────────────────────────

def test_modelo_fora_do_ar_vira_erro_e_nao_e_gravado(monkeypatch):
    from ai.client import OllamaIndisponivel
    from services import chat_service as cs, internet
    monkeypatch.setattr(internet, "precisa_internet", lambda q: False)
    gravados = []
    monkeypatch.setattr(cs, "_persist_response", lambda *a, **k: gravados.append(a))

    def fora(msgs):
        raise OllamaIndisponivel("Sexta-Feira offline - Ollama nao responde")
        yield  # pragma: no cover
    monkeypatch.setattr(cs, "call_llm_stream", fora)
    evs = list(cs.process_message_stream("explica recursão", "t-reg"))
    assert evs[-1]["type"] == "error" and "offline" in evs[-1]["detail"]
    assert gravados == []
    assert cs.coletar(evs)["response"].startswith("Sexta-Feira offline")


# ── 9. um pedido ao Ollama, sempre com o mesmo contexto e keep_alive ─────────

def test_resumo_de_pentest_usa_o_contexto_do_chat(monkeypatch):
    import httpx
    from ai.client import LLM_KEEP_ALIVE, LLM_NUM_CTX
    from pentest import summarize
    monkeypatch.delenv("JARVIS_PENTEST_MODEL", raising=False)
    monkeypatch.setenv("JARVIS_PENTEST_RESUMO", "1")
    enviados = []

    class _R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "Resumo."}}
    monkeypatch.setattr(httpx, "post", lambda url, json=None, **k: enviados.append(json) or _R())
    assert summarize.summarize("nmap", "rapido", "127.0.0.1", {"achados": []}, "saida")["texto"] == "Resumo."
    assert enviados[0]["options"]["num_ctx"] == LLM_NUM_CTX
    assert enviados[0]["keep_alive"] == LLM_KEEP_ALIVE


def test_agente_local_usa_o_endpoint_nativo(monkeypatch):
    import httpx
    from ai.client import LLM_KEEP_ALIVE, LLM_NUM_CTX
    from core import agent_loop
    enviados = {}

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "", "tool_calls": [
                {"function": {"name": "read_file", "arguments": {"path": "a.py"}}}]}}

    class _Cli:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, **k):
            enviados["url"], enviados["corpo"] = url, json
            return _Resp()
    monkeypatch.setattr(httpx, "Client", _Cli)
    turno = agent_loop._ollama_turn([{"role": "user", "content": "lê a.py"}], [])
    assert enviados["url"].endswith("/api/chat")
    assert enviados["corpo"]["options"]["num_ctx"] == LLM_NUM_CTX
    assert enviados["corpo"]["keep_alive"] == LLM_KEEP_ALIVE
    assert turno["calls"][0].name == "read_file" and turno["calls"][0].arguments == {"path": "a.py"}
    # a resposta volta no formato que o laco guarda e reenvia
    assert json.loads(turno["raw"]["tool_calls"][0]["function"]["arguments"]) == {"path": "a.py"}
    volta = agent_loop._para_ollama(turno["raw"])
    assert volta["tool_calls"][0]["function"]["arguments"] == {"path": "a.py"}


def test_modelo_unico_para_todo_o_sistema(monkeypatch):
    """Antes o cliente usava o config e outros modulos a variavel: dois
    modelos se revezavam na GPU."""
    from ai.client import get_ai_client, modelo_conversa
    monkeypatch.setenv("JARVIS_MODEL", "qwen3:8b")
    assert modelo_conversa() == "qwen3:8b" == get_ai_client().model


def test_qwen3_usa_a_amostragem_recomendada(monkeypatch):
    from ai.client import opcoes
    monkeypatch.delenv("JARVIS_LLM_TEMPERATURE", raising=False)
    o = opcoes("qwen3:8b")
    assert (o["temperature"], o["top_p"], o["top_k"]) == (0.7, 0.8, 20)
    assert opcoes("qwen2.5:7b")["temperature"] == 0.3


# ── 11. WebSocket: mesmo caminho da tela, sem texto repetido ─────────────────

def test_ws_responde_comando_com_fala_e_card(client, monkeypatch):
    from services import chat_service as cs
    monkeypatch.setattr(cs, "try_command", lambda m, s: {"card": "## Relatório\nlinha", "fala": "Relatório pronto."})
    monkeypatch.setattr(cs, "_comando_v6", lambda m, s="": None)
    with client.websocket_connect("/ws/jarvis") as ws:
        ws.receive_json()
        ws.send_text("me mostra o relatório")
        for _ in range(10):
            m = ws.receive_json()
            if m.get("type") == "done":
                assert m["full_response"].startswith("## Relatório")
                return
    raise AssertionError("sem done")


# ── /chat e /chat/stream dao a mesma resposta ────────────────────────────────

def test_chat_sincrono_usa_o_mesmo_caminho(client, monkeypatch):
    from services import chat_service as cs
    monkeypatch.delenv("JARVIS_TEST_MODE", raising=False)
    monkeypatch.setattr(cs, "try_command", lambda m, s: {"card": "Card longo.", "fala": "Curto."})
    monkeypatch.setattr(cs, "_comando_v6", lambda m, s="": None)
    r = client.post("/chat", json={"message": "status da rede", "session_id": "t-sync"}).json()
    assert r["response"] == "Card longo." and r["fala"] == "Curto."


# ── Bancada de pentest com porta ocupada nao derruba a Sexta-Feira ────────────────

def test_bancada_com_porta_ocupada_nao_sobe_e_nao_derruba(monkeypatch):
    """Com a 8077 ocupada (segunda instancia), o uvicorn da bancada fazia
    sys.exit(1) dentro da task e o servidor principal morria na partida."""
    import asyncio
    import socket

    from pentest import server as ps
    ocupada = socket.socket()
    ocupada.bind(("127.0.0.1", 0))
    ocupada.listen()
    monkeypatch.setenv("JARVIS_PENTEST_KEY", "k" * 40)
    monkeypatch.setenv("JARVIS_PENTEST_HOST", "127.0.0.1")
    monkeypatch.setenv("JARVIS_PENTEST_PORT", str(ocupada.getsockname()[1]))
    try:
        assert asyncio.run(ps.start_background()) is None
    finally:
        ocupada.close()


# ── JARVIS_VOICE_ENABLED=false desliga a voz de verdade ──────────────────────

def test_voz_desligada_nao_carrega_whisper(monkeypatch):
    import asyncio

    import main
    import voice_v2.stt_precise as stt
    monkeypatch.setattr(stt, "aquecer", lambda: (_ for _ in ()).throw(AssertionError("subiu o Whisper")))
    monkeypatch.setenv("JARVIS_VOICE_ENABLED", "false")
    asyncio.run(main._init_voice())


# ── Camadas na GPU: forca na carga e volta ao automatico se nao couber ───────

class _Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text


def _carga(monkeypatch, valor, respostas):
    import asyncio

    import ai.client as aic
    pedidos = []

    def post(url, timeout=None, json=None):
        pedidos.append(json["options"])
        return respostas.pop(0)

    monkeypatch.setattr(aic.requests, "post", post)
    if valor is None:
        monkeypatch.delenv("JARVIS_LLM_NUM_GPU", raising=False)
    else:
        monkeypatch.setenv("JARVIS_LLM_NUM_GPU", valor)
    asyncio.run(aic.carregar_modelo())
    return pedidos


def test_carga_sem_num_gpu_deixa_o_ollama_decidir(monkeypatch):
    assert _carga(monkeypatch, None, [_Resp(200)]) == [{"num_ctx": 4096}]


def test_carga_com_num_gpu_que_cabe(monkeypatch):
    assert _carga(monkeypatch, "37", [_Resp(200)]) == [{"num_ctx": 4096, "num_gpu": 37}]


def test_carga_sem_memoria_volta_ao_automatico(monkeypatch):
    pedidos = _carga(monkeypatch, "37", [_Resp(500, "cudaMalloc failed: out of memory"), _Resp(200)])
    assert pedidos == [{"num_ctx": 4096, "num_gpu": 37}, {"num_ctx": 4096}]


# ── Uma carga so do modelo de conversa (partida, Whisper e construtor) ──────

def test_whisper_usa_a_carga_unica_do_modelo(monkeypatch):
    """stt_precise carregava o modelo com /api/generate por conta propria,
    sem o num_gpu da partida: o Ollama podia carregar dividido."""
    import ai.client as aic
    import httpx
    import voice_v2.stt_precise as stt
    chamadas = []
    monkeypatch.setattr(aic, "carregar_modelo_sync", lambda: chamadas.append("carga"))

    class _Ps:
        def json(self):
            return {"models": [{"name": aic.modelo_conversa()}]}

    monkeypatch.setattr(httpx, "get", lambda *a, **k: _Ps())
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("carga paralela")))
    stt._esperar_llm_na_gpu(limite_s=2)
    assert chamadas == ["carga"]


# ── Sem "from backend.": o mesmo modulo carregado duas vezes ─────────────────

def test_codigo_nao_importa_com_prefixo_backend():
    """O servidor roda da raiz: "from backend.x" carregava uma SEGUNDA copia
    do modulo. O Guardian ficava "nao inicializado" na copia, metricas e
    eventos do TTS iam para um registro que ninguem lia."""
    import pathlib
    import re
    raiz = pathlib.Path(__file__).resolve().parents[1]
    padrao = re.compile(r"^\s*(from|import)\s+backend\.", re.M)
    achados = [str(p.relative_to(raiz)) for p in raiz.rglob("*.py")
               if "tests" not in p.parts and ".venv" not in p.parts and "moldes" not in p.parts
               and padrao.search(p.read_text(errors="ignore"))]
    assert achados == []
