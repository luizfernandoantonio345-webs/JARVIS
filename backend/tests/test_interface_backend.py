"""Contrato do backend com a interface: cabecalhos e rotas usadas no carregamento."""
from __future__ import annotations
import pytest


class TestSecurityHeaders:
    def test_microfone_permitido_para_a_propria_origem(self, client):
        pp = client.get("/").headers.get("permissions-policy", "")
        assert "microphone=(self)" in pp

    def test_csp_libera_so_o_mermaid_no_cdn(self, client):
        csp = client.get("/").headers.get("content-security-policy", "")
        assert "https://cdn.jsdelivr.net/npm/mermaid@10/" in csp
        assert "https://cdn.jsdelivr.net " not in csp and "https://cdn.jsdelivr.net;" not in csp

    def test_csp_permite_audio_data_uri(self, client):
        csp = client.get("/").headers.get("content-security-policy", "")
        assert "media-src 'self' data: blob:" in csp


class TestSecurityRoutesSemGuardian:
    """JARVIS_SECRET_KEY vazia (padrao local): o painel le estas rotas ao carregar."""

    def test_guardian_status_disabled_nao_500(self, client):
        r = client.get("/security/guardian")
        assert r.status_code == 200
        assert r.json()["status"] == "disabled"

    def test_security_status_disabled_nao_500(self, client):
        # /security/status e atendido pela rota de health (formato proprio);
        # o contrato que a interface usa e so: responde, nao 500.
        r = client.get("/security/status")
        assert r.status_code == 200


class TestChatStreamTurbo:
    """Caminho rapido (mensagens simples) do /chat/stream usado pela interface."""

    def test_turbo_emite_turbo_e_done_sem_erro(self, client, monkeypatch):
        import json
        from services import chat_service
        monkeypatch.setattr(chat_service, "try_command", lambda m, s: "Ok, senhor.")
        r = client.post("/chat/stream", json={"message": "oi", "session_id": "t-turbo"})
        assert r.status_code == 200
        evs = [json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:")]
        assert [e["type"] for e in evs] == ["turbo", "done"]
        assert evs[0]["response"] == "Ok, senhor."


class TestMemoriaNoChatRapido:
    def test_fatos_do_usuario_vao_no_system_prompt(self, monkeypatch):
        from services import chat_service
        import actions.save_memory as sm

        monkeypatch.setattr(sm, "load_user_memory", lambda: "[MEMORIA DO USUARIO]\n- identity/name: Luiz")
        monkeypatch.setattr(chat_service, "_seed_history", lambda sid: [])
        msgs = chat_service._build_direct_chat_messages(chat_service.com_contexto("ctx", "Qual e o meu nome?"), "t-mem")
        assert "identity/name: Luiz" in msgs[0]["content"]
        assert msgs[-1] == {"role": "user", "content": "Qual e o meu nome?"}

    def test_compressao_local_preserva_memoria(self):
        from ai.client import JarvisAIClient
        from core.jarvis_persona import _IDENTITY_TAG
        persona = _IDENTITY_TAG + "P" * 2000
        msgs = [{"role": "system", "content": persona + "\n\n[MEMORIA DO USUARIO]\n- identity/name: Luiz"},
                {"role": "user", "content": "Qual e o meu nome?"}]
        out = JarvisAIClient._compress_for_local(msgs)
        sistema = "\n".join(m["content"] for m in out if m["role"] == "system")
        assert "identity/name: Luiz" in sistema
        assert persona not in sistema
        assert out[-1]["role"] == "user"


class TestPrecisao:
    def test_historico_grava_pergunta_sem_contexto(self):
        from services.chat_service import _raw_query
        assert _raw_query("[MEMORIA DO USUARIO]\n- identity/name: Luiz\n\nO que é Python?") == "O que é Python?"
        assert _raw_query("[CONTEXTO RELEVANTE DA BASE]\n\n--- x ---\ndoc\n\nQue horas são") == "Que horas são"
        assert _raw_query("texto normal\n\ncom paragrafo") == "texto normal\n\ncom paragrafo"

    def test_pergunta_vai_ao_modelo_numa_chamada_so(self, monkeypatch):
        """Pergunta longa ou curta: uma chamada ao modelo (antes a longa passava
        por intencao + agentes + planejador: 4 a 8 chamadas)."""
        from services import chat_service as cs, internet
        monkeypatch.setattr(internet, "precisa_internet", lambda q: False)
        monkeypatch.setattr(cs, "_persist_response", lambda *a, **k: None)
        chamadas = []
        monkeypatch.setattr(cs, "call_llm_stream", lambda msgs: chamadas.append(msgs) or iter(["Ok."]))
        longa = "Compare PostgreSQL com MongoDB para um sistema de pedidos com relatórios, " * 3
        for pergunta in ("O que é Python?", longa):
            evs = list(cs.process_message_stream(pergunta, "t-uma"))
            assert evs[-1]["type"] == "done"
        assert len(chamadas) == 2
        assert chamadas[1][-1] == {"role": "user", "content": longa.strip()}

    def test_rag_dos_testes_nao_usa_a_base_real(self):
        from services import rag_service
        assert "data/chroma" not in str(rag_service._CHROMA_DIR).replace("\\", "/")


class TestVozDeReserva:
    def test_edge_fora_do_ar_usa_piper(self, client, monkeypatch):
        import routes.jarvis_tts as tts
        import sys, types

        class _Falha:
            def __init__(self, *a, **k): pass
            async def stream(self):
                raise TimeoutError("sem rede")
                yield  # pragma: no cover

        monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=_Falha))
        monkeypatch.setattr(tts, "_edge_falhou_em", 0.0)
        monkeypatch.setattr(tts, "_sintetizar_piper", lambda t: b"RIFF" + b"\0" * 200)
        r = client.get("/tts-iron/tts", params={"text": "Tocando Coldplay"})
        assert r.status_code == 200 and r.headers["x-jarvis-tts"] == "piper"
        assert r.headers["content-type"] == "audio/wav"
        # logo depois nem tenta o edge (60 s direto no Piper)
        assert tts._edge_falhou_em > 0

    def test_fala_longa_nao_cai_no_piper_se_o_audio_continua_chegando(self, client, monkeypatch):
        """O prazo fixo de 4 s para a fala inteira jogava respostas longas na
        voz local. Vale o travamento: cada pedaco chega a tempo, a soma nao."""
        import asyncio
        import routes.jarvis_tts as tts
        import sys, types
        monkeypatch.setattr(tts, "EDGE_PRIMEIRO_S", 0.3)
        monkeypatch.setattr(tts, "EDGE_PAUSA_S", 0.3)

        class _Lento:
            def __init__(self, *a, **k): pass
            async def stream(self):
                for _ in range(6):          # 6 x 0,1 s = 0,6 s > prazo de 0,3 s
                    await asyncio.sleep(0.1)
                    yield {"type": "audio", "data": b"\xff" * 50}

        monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=_Lento))
        monkeypatch.setattr(tts, "_edge_falhou_em", 0.0)
        monkeypatch.setattr(tts, "_sintetizar_piper", lambda t: pytest.fail("nao deveria cair no Piper"))
        r = client.get("/tts-iron/tts", params={"text": "resposta longa " * 30})
        assert r.status_code == 200 and r.headers["x-jarvis-tts"] == "ok"
        assert len(r.content) == 300

    def test_edge_travado_no_meio_cai_no_piper(self, client, monkeypatch):
        import asyncio
        import routes.jarvis_tts as tts
        import sys, types
        monkeypatch.setattr(tts, "EDGE_PAUSA_S", 0.2)

        class _Trava:
            def __init__(self, *a, **k): pass
            async def stream(self):
                yield {"type": "audio", "data": b"\xff" * 200}
                await asyncio.sleep(5)
                yield {"type": "audio", "data": b"x"}

        monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=_Trava))
        monkeypatch.setattr(tts, "_edge_falhou_em", 0.0)
        monkeypatch.setattr(tts, "_sintetizar_piper", lambda t: b"RIFF" + b"\0" * 200)
        r = client.get("/tts-iron/tts", params={"text": "oi"})
        assert r.headers["x-jarvis-tts"] == "piper"


def test_keep_alive_do_llm_e_aceito_pelo_ollama():
    """'-1' como texto sem unidade da 400 no Ollama em toda chamada."""
    from ai.client import LLM_KEEP_ALIVE
    assert LLM_KEEP_ALIVE == -1 or (isinstance(LLM_KEEP_ALIVE, str) and LLM_KEEP_ALIVE[-1] in "smh")


def test_consolidar_memoria_funciona(client):
    """Chamava MemoryLifecycle, que nunca existiu: 500 sempre."""
    r = client.post("/memory/consolidate")
    assert r.status_code == 200
    d = r.json()
    assert d["depois"] == d["antes"] - d["duplicatas_removidas"] - d["irrelevantes_removidas"]


@pytest.mark.parametrize("rota", ["/security/allowlist", "/security/audit", "/security/metrics", "/security/threats"])
def test_rotas_de_leitura_de_seguranca_sem_guardian(client, rota):
    r = client.get(rota)
    assert r.status_code == 200 and r.json()["status"] == "disabled"


def test_acao_de_seguranca_sem_guardian_e_503(client):
    r = client.post("/security/token/revoke_all")
    assert r.status_code == 503 and "JARVIS_SECRET_KEY" in r.json()["detail"]


def test_historico_tem_as_conversas_do_chat(client):
    from services.session_store import append_message
    append_message("t-hist", "user", "toca Coldplay")
    append_message("t-hist", "assistant", "Tocando Yellow, senhor.")
    r = client.get("/chat/history", params={"session_id": "t-hist", "limit": 5}).json()
    assert [m["content"] for m in r["messages"]][:2] == ["Tocando Yellow, senhor.", "toca Coldplay"]


def test_falha_de_embedding_nao_derruba_o_chat(monkeypatch):
    import ai.client as c
    cli = c.JarvisAIClient() if hasattr(c, "JarvisAIClient") else c.get_ai_client()
    monkeypatch.setattr(c, "_CIRCUIT_OPEN", False)

    def _explode(*a, **k):
        raise TimeoutError("ollama lento")
    monkeypatch.setattr(cli._session, "post", _explode)
    assert cli.embed("oi") == []
    assert c._CIRCUIT_OPEN is False


def test_atalho_ouvir_avisa_a_interface_aberta(client):
    """Super+J -> POST /voice/ouvir -> a janela conectada recebe {'type':'ouvir'}."""
    assert client.post("/voice/ouvir").json() == {"janelas": 0}
    with client.websocket_connect("/ws/jarvis") as ws:
        ws.receive_json()
        assert client.post("/voice/ouvir").json() == {"janelas": 1}
        assert ws.receive_json() == {"type": "ouvir"}


def test_atalho_ouvir_nao_aceita_outro_site(client):
    assert client.post("/voice/ouvir", headers={"origin": "https://site-malicioso.com"}).status_code == 403


@pytest.mark.parametrize("msg,status_do_pc", [
    ("qual a diferença entre RAM e SSD?", False),     # respondia o uso de memoria
    ("o que é CPU", False),
    ("como está o uso de memória?", True),
    ("quanto de RAM estou usando", True),
])
def test_status_do_pc_so_quando_pergunta_o_uso(msg, status_do_pc):
    from services.chat_service import _try_instant_agent
    r = _try_instant_agent(msg)
    assert (r is not None and r.startswith("CPU em")) is status_do_pc


@pytest.mark.parametrize("msg,res", [("15% de 240.", "36"), ("12 x 7", "84")])
def test_conta_sem_quanto_e(msg, res):
    from services.chat_service import _try_instant_agent
    assert _try_instant_agent(msg) == f"O resultado é {res}, senhor."


def test_painel_de_saude(client):
    r = client.get("/status/saude").json()
    nomes = [i["nome"] for i in r["itens"]]
    assert nomes[0] == "Backend" and "Spotify" in nomes and "Backup" in nomes
    assert all({"nome", "ok", "detalhe"} <= set(i) for i in r["itens"])


def test_rag_cria_um_cliente_so_com_buscas_simultaneas(monkeypatch, tmp_path):
    """Duas buscas paralelas logo apos subir criavam dois PersistentClient do
    mesmo diretorio e o chromadb respondia KeyError com o caminho."""
    import sys
    import threading
    import time
    import types
    from services import rag_service as rs
    criados = []

    def cliente(path):
        criados.append(path)
        time.sleep(0.05)                    # alarga a janela da corrida
        return types.SimpleNamespace(get_or_create_collection=lambda **k: types.SimpleNamespace(count=lambda: 0))
    monkeypatch.setitem(sys.modules, "chromadb", types.SimpleNamespace(PersistentClient=cliente))
    monkeypatch.setattr(rs, "_client", None)
    monkeypatch.setattr(rs, "_collection", None)
    monkeypatch.setattr(rs, "_CHROMA_DIR", tmp_path / "chroma")
    ts = [threading.Thread(target=rs._get_collection) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(criados) == 1
