"""Caderno de experiencias: registro, sinais de falha, retorno por voz e a rota."""
from __future__ import annotations

import json
import time

import pytest

from services import caderno


@pytest.fixture
def cad(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    return caderno


def _linhas(cad):
    c = cad._conn()
    try:
        return c.execute("SELECT pergunta, resposta, caminho, origem, resultado FROM experiencias ORDER BY id").fetchall()
    finally:
        c.close()


# ── classificacao sem modelo ─────────────────────────────────────────────────

@pytest.mark.parametrize("resposta,caminho,esperado", [
    ("Às 15h, aula de inglês.", "comando", "neutro"),
    ("Quando devo lembrar o senhor de ir à academia?", "comando", "duvida"),
    ("Desculpe, Senhor, não entendi. Pode repetir?", "modelo", "nao_entendeu"),
    ("Não tenho acesso à internet para ver isso.", "modelo", "recusa"),
    ("Como um modelo de linguagem, eu não tenho opiniões.", "modelo", "recusa"),
    ("timeout", "erro", "erro"),
    ("Python é uma linguagem. Quer um exemplo?", "modelo", "neutro"),
])
def test_classificar(resposta, caminho, esperado):
    assert caderno.classificar(resposta, caminho) == esperado


# ── registro ─────────────────────────────────────────────────────────────────

def test_desligado_nao_grava(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CADERNO", "0")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "c.db"))
    assert caderno.registrar("s", "oi", "ola", "modelo") is None
    assert not (tmp_path / "c.db").exists()


def test_registra_com_origem(cad):
    assert cad.registrar("s", "que horas sao", "São 15h.", "comando", "regra", 12)
    assert _linhas(cad) == [("que horas sao", "São 15h.", "comando", "regra", "neutro")]


def test_pergunta_repetida_marca_a_anterior(cad):
    cad.registrar("s", "me manda um lembrete do horario da academia", "Algo sem sentido.", "modelo")
    cad.registrar("s", "Jarvis, me manda o lembrete do horário da academia!", "Às 19h.", "comando")
    assert [r[4] for r in _linhas(cad)] == ["repetida", "neutro"]


def test_outra_pergunta_nao_marca(cad):
    cad.registrar("s", "que horas sao", "São 15h.", "comando")
    cad.registrar("s", "toca uma musica", "Tocando.", "comando")
    assert [r[4] for r in _linhas(cad)] == ["neutro", "neutro"]


def test_repeticao_depois_da_janela_nao_conta(cad, monkeypatch):
    cad.registrar("s", "que horas sao", "São 15h.", "comando")
    agora = time.time()
    monkeypatch.setattr(caderno.time, "time", lambda: agora + caderno.JANELA_REPETICAO_S + 5)
    cad.registrar("s", "que horas sao", "São 15h02.", "comando")
    assert [r[4] for r in _linhas(cad)] == ["neutro", "neutro"]


def test_repeticao_de_outra_sessao_nao_conta(cad):
    cad.registrar("a", "que horas sao", "São 15h.", "comando")
    cad.registrar("b", "que horas sao", "São 15h.", "comando")
    assert [r[4] for r in _linhas(cad)] == ["neutro", "neutro"]


# ── retorno por voz ──────────────────────────────────────────────────────────

def test_isso_esta_errado_marca_a_ultima(cad):
    cad.registrar("s", "qual a capital da australia", "Sydney.", "modelo", "ollama:x")
    fala = cad.retorno("Jarvis, isso está errado.", "s")
    assert fala and "errada" in fala
    assert _linhas(cad)[-1][4] == "errado"


def test_boa_resposta_aprova(cad):
    cad.registrar("s", "qual a capital da australia", "Camberra.", "modelo")
    assert cad.retorno("boa resposta", "s")
    assert _linhas(cad)[-1][4] == "aprovado"


@pytest.mark.parametrize("frase", ["isso mesmo, e amanhã?", "o que está errado no meu código?", "perfeito para mim"])
def test_retorno_so_com_frase_inteira(cad, frase):
    cad.registrar("s", "x", "y", "modelo")
    assert cad.retorno(frase, "s") is None
    assert _linhas(cad)[-1][4] == "neutro"


def test_retorno_sem_resposta_recente(cad, monkeypatch):
    assert cad.retorno("isso está errado", "s") is None
    cad.registrar("s", "x", "y", "modelo")
    agora = time.time()
    monkeypatch.setattr(caderno.time, "time", lambda: agora + caderno.JANELA_FEEDBACK_S + 1)
    assert cad.retorno("isso está errado", "s") is None


# ── resumo ───────────────────────────────────────────────────────────────────

def test_resumo_conta_e_lista_falhas_sem_repetir(cad):
    cad.registrar("s", "a", "Não entendi.", "modelo", "ollama:x")
    cad.registrar("t", "a", "Não entendi.", "modelo", "ollama:x")
    cad.registrar("s", "b", "ok", "comando", "regra")
    r = cad.resumo(dias=1)
    assert r["total"] == 3
    assert r["por_caminho"] == {"modelo": 2, "comando": 1}
    assert r["por_origem"]["ollama:x"] == 2
    assert r["por_resultado"] == {"nao_entendeu": 2, "neutro": 1}
    assert [f["pergunta"] for f in r["falhas"]] == ["a"]


# ── rota /chat/stream ────────────────────────────────────────────────────────

def _eventos(r):
    return [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]


@pytest.fixture
def rota(cad, monkeypatch):
    from routes import chat as chat_mod
    monkeypatch.setattr(chat_mod, "_with_memory_context", lambda m: m)
    monkeypatch.setattr(chat_mod, "_comando_v6", lambda m: None)
    monkeypatch.setattr(chat_mod, "try_command", lambda m, s: None)
    monkeypatch.setattr(chat_mod, "_try_instant_agent", lambda m: None)
    monkeypatch.setattr(chat_mod, "_modo_dono", lambda m: None)

    class Cls:
        def classify(self, msg):
            return "complex"

        def get_simple_response(self, msg, sid):
            return None
    monkeypatch.setattr(chat_mod, "get_intent_classifier", lambda: Cls())
    return chat_mod


def test_rota_registra_resposta_do_modelo_com_origem(client, rota, monkeypatch):
    from services import llm_service

    def falso(msg, sid):
        llm_service._origem("ollama:qwen-teste")
        yield {"type": "token", "content": "Camberra"}
        yield {"type": "token", "content": "."}
        yield {"type": "done", "action": "chat_fast", "task_id": None}
    monkeypatch.setattr(rota, "process_message_stream", falso)
    r = client.post("/chat/stream", json={"message": "capital da australia?", "session_id": "s"})
    assert r.status_code == 200
    assert _linhas(caderno) == [("capital da australia?", "Camberra.", "modelo", "ollama:qwen-teste", "neutro")]

    r = client.post("/chat/stream", json={"message": "boa resposta", "session_id": "s"})
    assert "boa resposta" in _eventos(r)[0]["response"]
    assert _linhas(caderno)[-1][4] == "aprovado"
    assert len(_linhas(caderno)) == 1  # o retorno em si nao vira experiencia

    resumo = client.get("/chat/caderno?dias=1").json()
    assert resumo["ligado"] and resumo["total"] == 1


def test_rota_registra_comando_como_regra(client, rota, monkeypatch):
    monkeypatch.setattr(rota, "try_command", lambda m, s: {"reply": "São 15h."})
    monkeypatch.setattr(rota, "_instant_para_resposta", lambda inst: ("São 15h.", "São 15h."))
    client.post("/chat/stream", json={"message": "que horas sao", "session_id": "s"})
    assert _linhas(caderno) == [("que horas sao", "São 15h.", "comando", "regra", "neutro")]


def test_rota_erro_vira_falha(client, rota, monkeypatch):
    def quebra(msg, sid):
        raise RuntimeError("ollama fora do ar")
        yield  # pragma: no cover
    monkeypatch.setattr(rota, "process_message_stream", quebra)
    client.post("/chat/stream", json={"message": "oi", "session_id": "s"})
    assert _linhas(caderno)[0][2] == "erro"
    assert _linhas(caderno)[0][4] == "erro"


def test_rota_nao_registra_senha_do_modo_dono(client, rota, monkeypatch):
    monkeypatch.setattr(rota, "_modo_dono", lambda m: "Modo Dono ativado.")
    client.post("/chat/stream", json={"message": "minha senha secreta", "session_id": "s"})
    assert _linhas(caderno) == []
