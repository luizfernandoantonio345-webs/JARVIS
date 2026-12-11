"""Chamadas internas (intencao, agentes) e o laco do revisor.

O revisor inventava um documento de FastAPI: o RAG/memoria colados na mensagem
viravam "a tarefa", o cliente local trocava o prompt do agente pela persona de
conversa e o critico julgava o veredito do revisor como se fosse a resposta.
"""
from __future__ import annotations

import sys
import types

import pytest

from agents import intent_orchestrator as orq
from core import jarvis_persona as jp
from core.intent_engine import IntentModel
from services import llm_service


# ── persona ──────────────────────────────────────────────────────────────────

def test_persona_nao_duplica_em_prompt_de_agente():
    p = jp.build_agent_prompt("reviewer", "Reply APPROVED or REQUEST_CHANGES")
    out = jp.inject_system_persona([{"role": "system", "content": p}, {"role": "user", "content": "x"}])
    assert out[0]["content"] == p


def test_persona_entra_em_prompt_comum():
    out = jp.inject_system_persona([{"role": "system", "content": "regra curta"}, {"role": "user", "content": "x"}])
    assert out[0]["content"].startswith(jp._IDENTITY_TAG)
    assert out[0]["content"].endswith("regra curta")


# ── call_llm interno ─────────────────────────────────────────────────────────

@pytest.fixture
def llm_local(monkeypatch):
    """call_llm sem chaves de nuvem e com o Ollama 'no ar'; registra a chamada."""
    import ai.client
    monkeypatch.setattr(llm_service, "_ANTHROPIC_KEY", "")
    monkeypatch.setattr(llm_service, "_OPENAI_KEY", "")
    monkeypatch.setattr(ai.client, "is_ollama_available", lambda: True)
    vistas = []

    def ollama(messages, timeout=None, compactar=True):
        vistas.append({"messages": messages, "compactar": compactar})
        return '{"ok": true}'
    monkeypatch.setattr(llm_service, "_call_ollama", ollama)
    return vistas


def test_call_llm_interno_manda_o_prompt_como_esta(llm_local, monkeypatch):
    monkeypatch.setattr(llm_service, "_store_semantic_interaction",
                        lambda *a: pytest.fail("chamada interna nao vai para a memoria"))
    import memory.memory_manager as mm
    monkeypatch.setattr(mm, "get_context_sync", lambda *a, **k: pytest.fail("sem memoria injetada"))
    msgs = [{"role": "system", "content": "Return ONLY JSON " + "x" * 900},
            {"role": "user", "content": "pedido"}]
    assert llm_service.call_llm(msgs, force_api=True, interno=True) == '{"ok": true}'
    assert llm_local[0]["messages"] == msgs          # sem persona, sem memoria
    assert llm_local[0]["compactar"] is False        # o cliente nao troca o prompt


def test_call_llm_comum_continua_com_persona_e_compactacao(llm_local, monkeypatch):
    monkeypatch.setattr(llm_service, "_store_semantic_interaction", lambda *a: None)
    llm_service.call_llm([{"role": "user", "content": "oi, tudo bem com o servidor?"}], force_local=True)
    assert llm_local[0]["compactar"] is True
    assert llm_local[0]["messages"][0]["content"].startswith(jp._IDENTITY_TAG)


def test_cliente_local_nao_compacta_chamada_interna(monkeypatch):
    from ai.client import JarvisAIClient
    c = JarvisAIClient()
    monkeypatch.setattr(JarvisAIClient, "_compress_for_local",
                        staticmethod(lambda m: pytest.fail("nao deveria compactar")))
    enviados = []
    c._chat_supported = True
    monkeypatch.setattr(c, "_post_chat", lambda payload, timeout=None: (enviados.append(payload), "ok")[1])
    c.call([{"role": "system", "content": "y" * 900}, {"role": "user", "content": "x"}], compactar=False)
    assert enviados and enviados[0]["messages"][0]["content"] == "y" * 900


# ── orquestrador: o veredito do revisor decide ───────────────────────────────

@pytest.fixture
def orquestrador(monkeypatch):
    for nome, attr in (("services.self_improver", "get_improver"), ("core.learning_loop", "get_learning_loop")):
        falso = types.ModuleType(nome)
        setattr(falso, attr, lambda: (_ for _ in ()).throw(RuntimeError("fora do teste")))
        monkeypatch.setitem(sys.modules, nome, falso)
    o = orq.IntentOrchestrator()
    monkeypatch.setattr(o, "_persist", lambda *a: None)
    monkeypatch.setattr(o, "_write_files", lambda s, t: types.SimpleNamespace(
        files_written=[], workspace_dir="", summary=lambda: ""))
    return o


def _intencao(domain="api"):
    return IntentModel(goal="criar rota de login", domain=domain, subgoals=["rota", "validar"],
                       ambiguity_score=0.1)


def _agentes(monkeypatch, respostas):
    chamadas = []

    def run(role, goal, context="", correction_hint=""):
        chamadas.append({"role": role, "goal": goal, "context": context, "hint": correction_hint})
        r = respostas[role]
        return r.pop(0) if isinstance(r, list) else r
    monkeypatch.setattr(orq, "_run_agent", run)
    return chamadas


def test_revisor_pede_mudanca_e_o_dev_corrige(orquestrador, monkeypatch):
    chamadas = _agentes(monkeypatch, {
        "architect": "ARQ", "dev": ["CODIGO v1", "CODIGO v2"],
        "reviewer": "REQUEST_CHANGES — - valide senha vazia",
        "security": "SECURE — ok",
    })
    r = orquestrador.orchestrate(_intencao(), "faça a rota de login", "t")
    papeis = [c["role"] for c in chamadas]
    assert papeis == ["architect", "dev", "reviewer", "dev", "security"]
    correcao = chamadas[3]
    assert correcao["hint"].startswith("REQUEST_CHANGES")
    assert chamadas[4]["context"] == "CODIGO v2"            # seguranca recebe o codigo, nao o veredito
    assert "CODIGO v2" in r.output and "CODIGO v1" not in r.output
    assert "(pedido aplicado na versão acima)\nREQUEST_CHANGES" in r.output
    assert 'Original user request: "faça a rota de login"' in chamadas[2]["goal"]


def test_revisor_aprova_e_nada_e_refeito(orquestrador, monkeypatch):
    chamadas = _agentes(monkeypatch, {"dev": "CODIGO", "reviewer": "APPROVED — correto"})
    r = orquestrador.orchestrate(_intencao("system"), "escreva um codigo que soma dois numeros", "t")
    assert [c["role"] for c in chamadas] == ["dev", "reviewer"]
    assert r.output.count("CODIGO") == 1


@pytest.mark.parametrize("veredito,corrige", [
    ("APPROVED — ok", False), ("**REQUEST_CHANGES** — x", True),
    ("VULNERABILITIES_FOUND:\n - [HIGH] sqli", True), ("SECURE — ok", False), ("", False),
])
def test_veredito(veredito, corrige):
    assert orq._pede_correcao(veredito) is corrige


def test_prompt_do_agente_cabe_no_contexto_local():
    # cabecalho + instrucoes do revisor: bem abaixo dos ~2 mil tokens da persona
    p = orq._CABECALHO_AGENTE.format(role="reviewer") + orq._AGENT_PROMPTS["reviewer"]
    assert len(p) < 1500 and "Never invent" in p


# ── chat: intencao e agentes recebem so o pedido ─────────────────────────────

def test_agentes_recebem_so_o_pedido_sem_memoria_e_rag(monkeypatch):
    from services import chat_service as cs, internet
    monkeypatch.setattr(cs, "get_cached", lambda *a: None)
    monkeypatch.setattr(internet, "precisa_internet", lambda q: False)
    monkeypatch.setattr(cs, "_should_fast_path_chat", lambda m: False)
    monkeypatch.setattr(cs, "is_autonomous_goal", lambda m: False)
    monkeypatch.setattr(cs, "needs_full_autodev", lambda im: False)
    monkeypatch.setattr(cs, "_persist_response", lambda *a, **k: None)
    vistos = {}

    def rota(msg, sid):
        vistos["rota"] = msg
        return "chat", msg, _intencao()
    monkeypatch.setattr(cs, "route_with_intent", rota)

    class Orq:
        def orchestrate(self, im, msg, sid):
            vistos["agentes"] = msg
            return types.SimpleNamespace(output="feito")
    monkeypatch.setattr(cs, "get_intent_orchestrator", lambda: Orq())
    enriquecida = ("[CONTEXTO RELEVANTE DA BASE DE CONHECIMENTO]\n--- Fonte 1: test_doc.txt ---\n"
                   "FastAPI é um framework web\n\nescreva um código que soma dois números")
    assert cs.process_message(enriquecida, "t") == "feito"
    assert vistos == {"rota": "escreva um código que soma dois números",
                      "agentes": "escreva um código que soma dois números"}


# ── atalho turbo: adaptar resposta parecida ──────────────────────────────────

def test_turbo_adapta_sem_gravar_o_prompt_na_memoria(monkeypatch):
    """Gravado, o prompt 'Adapt this previous...' virava a lembranca mais parecida
    da proxima pergunta e se aninhava (40 camadas na memoria de uma instancia)."""
    import core.intent_classifier as ic
    c = ic.IntentClassifier()
    monkeypatch.setattr(c, "classify", lambda q: "simple")
    monkeypatch.setattr(ic, "fast_path_intent", lambda q: None)
    monkeypatch.setattr(ic, "cache_get", lambda q: None)
    parecida = types.SimpleNamespace(distance=0.1, text="User: como passar cafe\nAssistant: Use filtro.")
    monkeypatch.setattr(c.memory, "query_similar", lambda q, top_k=1: [parecida])
    chamadas = []
    monkeypatch.setattr(llm_service, "call_llm", lambda msgs, **k: (chamadas.append(k), "Use filtro de papel.")[1])
    assert c.get_simple_response("como passo um cafe coado?") == "Use filtro de papel."
    assert chamadas == [{"interno": True}]


def test_rota_manda_so_a_pergunta_para_o_atalho_turbo(client, monkeypatch):
    from routes import chat as chat_mod
    monkeypatch.setattr(chat_mod, "_with_memory_context", lambda m: "[MEMORIA DO USUARIO]\n- identity/name: X\n\n" + m)
    vistas = []

    class Cls:
        def classify(self, msg):
            return "simple"

        def get_simple_response(self, msg, sid):
            vistas.append(msg)
            return "ok"
    monkeypatch.setattr(chat_mod, "get_intent_classifier", lambda: Cls())
    r = client.post("/chat/stream", json={"message": "como passo um cafe coado?", "session_id": "t"})
    assert r.status_code == 200
    assert vistas == ["como passo um cafe coado?"]
