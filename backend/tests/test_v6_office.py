"""Fase 5 da v6: escritorio dos agentes (estado, barramento, API, voz, ferramenta)."""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import config
import features
from features import commands


@pytest.fixture
def office(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "db" / "v6.db"))
    for name in features.FLAGS:
        monkeypatch.delenv(f"FEATURE_{name.upper()}", raising=False)
        monkeypatch.delenv(f"JARVIS_FEATURE_{name.upper()}", raising=False)
    monkeypatch.setenv("FEATURE_OFFICE3D", "true")
    config._config = None
    import office.api  # noqa: F401
    from office import state
    fresh = state.Office()
    for mod in ("office.state", "office.api", "office.voice", "office.tools"):
        monkeypatch.setattr(f"{mod}.office", fresh)
    yield fresh
    config._config = None


def ev(agent, kind, goal="", **data):
    return {"agent": agent, "kind": kind, "goal": goal, "data": data}


# ── estado ───────────────────────────────────────────────────────────────────

def test_descobre_embutidos_e_registro(office):
    ids = [a["id"] for a in office.roster()]
    assert ids[:2] == ["jarvis", "orchestrator"]       # embutidos primeiro
    assert len(ids) == len(set(ids))
    assert all(a["status"] == "idle" and a["status_pt"] == "livre" for a in office.roster())


def test_ciclo_de_um_agente(office):
    office.apply(ev("jarvis", "start", "abrir o navegador"), now=100)
    a = office.detail("jarvis")
    assert a["status"] == "thinking" and a["tarefa"] == "abrir o navegador"
    office.apply(ev("jarvis", "tool_call", name="open_app"), now=101)
    a = office.detail("jarvis")
    assert a["status"] == "working" and a["ferramenta"] == "open_app" and a["ferramentas_usadas"] == 1
    office.apply(ev("jarvis", "tool_result"), now=102)
    assert office.detail("jarvis")["ferramenta"] is None
    office.apply(ev("jarvis", "confirm_required"), now=103)
    assert office.detail("jarvis")["status_pt"] == "aguardando você"
    office.apply(ev("jarvis", "done"), now=104)
    a = office.detail("jarvis")
    assert a["status"] == "idle" and a["concluidas"] == 1 and a["desde"] == 104
    assert [x["kind"] for x in a["atividade"]] == ["done", "confirm_required", "tool_result", "tool_call", "start"]


def test_erro_e_escalada(office):
    office.apply(ev("dev", "error", "falhou"), now=1)
    assert office.detail("dev")["status"] == "error" and office.detail("dev")["erros"] == 1
    office.apply(ev("dev", "escalating"), now=2)
    assert office.detail("dev")["status"] == "meeting"


def test_agente_desconhecido_entra_na_hora(office):
    out = office.apply(ev("Tradutor <script>", "start", "traduzir"))
    assert out[0]["id"] == "tradutorscript" and out[0]["descricao"] == "descoberto pela atividade"
    assert office.detail("tradutorscript")["status"] == "thinking"


def test_evento_invalido_e_ignorado(office):
    assert office.apply({"kind": "start"}) == []
    assert office.apply("lixo") == []  # type: ignore[arg-type]


def test_mensagens_do_orquestrador(office):
    out = office.apply(ev("orchestrator", "progress", "🤖 Orchestrator starting | goal=criar API | run_id=abc"), now=10)
    assert office.detail("orchestrator")["tarefa"] == "criar API" and out[0]["status"] == "working"
    out = office.apply(ev("orchestrator", "progress", "▶ Executing [dev]: escrever rotas"), now=11)
    assert {x["id"] for x in out} == {"orchestrator", "dev"}
    dev = office.detail("dev")
    assert dev["status"] == "working" and dev["tarefa"] == "escrever rotas"
    office.apply(ev("orchestrator", "progress", "Critic: approved=False"), now=12)
    assert office.detail("reviewer")["status"] == "working"
    office.apply(ev("orchestrator", "progress", "Critic: approved=True"), now=13)
    assert office.detail("reviewer")["status"] == "idle"
    office.apply(ev("orchestrator", "progress", "✅ Orchestrator done"), now=14)
    o = office.detail("orchestrator")
    assert o["status"] == "idle" and o["concluidas"] == 1


def test_decaimento(office):
    office.apply(ev("dev", "tool_call", name="x"), now=1000)
    office.apply(ev("jarvis", "confirm_required"), now=1000)
    assert office.decay(now=1050) == []
    out = office.decay(now=1000 + 91)
    assert [x["id"] for x in out] == ["dev"]          # quem espera voce nao decai
    assert office.detail("dev")["status"] == "idle" and office.detail("dev")["ferramenta"] is None
    assert office.detail("jarvis")["status"] == "waiting"


# ── API, barramento, voz, ferramenta ─────────────────────────────────────────

def test_api(office):
    from office.api import router
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    office.apply(ev("dev", "start", "tarefa x"))
    roster = c.get("/api/office/agents").json()["agents"]
    assert any(a["id"] == "dev" and a["status"] == "thinking" for a in roster)
    d = c.get("/api/office/agents/dev").json()
    assert d["tarefa"] == "tarefa x" and d["atividade"][0]["kind"] == "start"
    assert c.get("/api/office/agents/ninguem").status_code == 404
    assert c.get("/api/office/activity?limit=1").json()[0]["agent"] == "dev"


def test_evento_do_barramento_vira_publicacao(office, monkeypatch):
    from office import api
    sent = []

    async def publish(topic, kind, data):
        sent.append((topic, kind, data["id"], data["status"]))

    monkeypatch.setattr(api.hub, "publish", publish)
    asyncio.run(api._on_activity(ev("orchestrator", "progress", "▶ Executing [security]: auditar")))
    assert ("office", "office.agent", "security", "working") in sent
    assert ("office", "office.agent", "orchestrator", "working") in sent


def test_flag_desligada_nao_monta(monkeypatch):
    monkeypatch.delenv("FEATURE_OFFICE3D", raising=False)
    monkeypatch.delenv("JARVIS_FEATURE_OFFICE3D", raising=False)
    config._config = None
    assert not features.enabled("office3d")
    assert commands.interceptar("o que os agentes estão fazendo?") is None


def test_voz(office):
    r = commands.interceptar("Sexta-Feira, o que os agentes estão fazendo?")
    assert r.comando == "escritorio_status" and r.ui == {"type": "navigate", "page": "office"}
    assert r.texto.startswith("Todos os") and "livres" in r.texto
    office.apply(ev("dev", "tool_call", name="run_tests"))
    r = commands.interceptar("como estão os agentes")
    assert r.texto == "Agora: Desenvolvedor trabalhando com run_tests."
    assert commands.interceptar("abrir o escritório").comando == "escritorio_status"


def test_exemplos_nao_colidem_com_a_v5(office):
    for c in commands.registrados():
        if c.flag == "office3d":
            for ex in c.exemplos:
                assert any(p.fullmatch(commands.normalizar(ex)) for p in c.padroes), ex
                assert commands.colide_com_v5(ex) is None, ex


def test_ferramenta_so_leitura(office):
    from core.tool_registry import get_tool
    t = get_tool("agents_status")
    assert t.read_only
    office.apply(ev("dev", "start", "x"))
    out = json.loads(t.handler())
    assert {"id": "dev", "nome": "Desenvolvedor", "status_pt": "pensando", "tarefa": "x",
            "ferramenta": None, "concluidas": 0} in out
