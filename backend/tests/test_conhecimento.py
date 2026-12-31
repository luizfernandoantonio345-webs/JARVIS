"""Conhecimento proprio: aprender com 'boa resposta' e com a correcao do Senhor."""
from __future__ import annotations

import json

import pytest

from services import caderno, conhecimento as cn


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "1")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    from services import memory_service
    # embedding determinístico (sem Ollama): saco de palavras
    monkeypatch.setattr(memory_service, "_embed", lambda t: memory_service._embed_fallback(caderno._norm(t)))
    cn._trava_pendente.clear()
    return cn


@pytest.mark.parametrize("a,b,igual", [
    ("o que é JWT", "Sexta-Feira, o que significa JWT e para que serve?", True),
    ("qual a capital da Austrália", "qual é a capital da Áustria", False),
    ("quem descobriu o Brasil", "quem foi que descobriu o Brasil?", True),
    ("o que é Docker", "o que é Kubernetes", False),
])
def test_chave(a, b, igual):
    assert (cn.chave(a) == cn.chave(b)) is igual


def test_aprende_e_responde_sem_modelo(con):
    con.aprender("o que é JWT", "JWT é JSON Web Token, um token assinado para autenticação.", "usuario")
    assert con.responder("Sexta-Feira, o que é JWT?").startswith("JWT é JSON Web Token")
    assert con.responder("o que é Docker") is None


def test_pais_parecido_nao_responde(con):
    con.aprender("qual é a capital da Austrália e sua população", "Camberra.", "usuario")
    assert con.responder("qual é a capital da Áustria e sua população") is None
    assert "Camberra" in con.dica("qual é a capital da Áustria e sua população")   # vira so dica


def test_aprender_de_novo_troca_a_resposta(con):
    con.aprender("o que é JWT", "errado", "aprovado:ollama:x")
    con.aprender("o que é JWT", "JSON Web Token.", "usuario")
    assert con.responder("o que é JWT") == "JSON Web Token."
    assert con.resumo()["itens"] == 1


def test_desligado(con, monkeypatch):
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "0")
    assert con.aprender("o que é JWT", "x", "usuario") is None
    assert con.responder("o que é JWT") is None


# ── pelo caderno ─────────────────────────────────────────────────────────────

def test_boa_resposta_vira_conhecimento(con):
    caderno.registrar("s", "quem descobriu o Brasil", "Pedro Álvares Cabral, em 1500.", "modelo", "ollama:q")
    assert caderno.retorno("boa resposta", "s")
    assert con.responder("quem foi que descobriu o Brasil?") == "Pedro Álvares Cabral, em 1500."
    assert con.resumo()["por_origem"] == {"aprovado:ollama:q": 1}


def test_comando_aprovado_nao_vira_conhecimento(con):
    caderno.registrar("s", "que horas são", "São 15h.", "comando", "regra")
    caderno.retorno("boa resposta", "s")
    assert con.responder("que horas são") is None


def test_isso_esta_errado_e_o_certo_e(con):
    caderno.registrar("s", "o que é JWT", "Token de Acesso JSON.", "modelo", "ollama:q")
    fala = caderno.retorno("isso está errado", "s")
    assert "o certo é" in fala
    assert con.correcao("o certo é JSON Web Token, um token assinado.", "s").startswith("Aprendido")
    assert con.responder("o que é JWT?") == "JSON Web Token, um token assinado."
    assert con.correcao("o certo é outra coisa", "s") is None       # uma correcao por erro


def test_correcao_sem_erro_antes_nao_aprende(con):
    assert con.correcao("o certo é X", "s") is None


def test_errado_em_resposta_do_conhecimento_desativa(con):
    con.aprender("o que é JWT", "Resposta velha.", "usuario")
    caderno.registrar("s", "o que é JWT", "Resposta velha.", "conhecimento", "conhecimento")
    caderno.retorno("isso está errado", "s")
    assert con.responder("o que é JWT") is None


# ── rota ─────────────────────────────────────────────────────────────────────

def test_rota_responde_do_conhecimento(client, con, monkeypatch):
    from services import chat_service as chat_mod
    monkeypatch.setattr(chat_mod, "_comando_v6", lambda m, s="": None)
    monkeypatch.setattr(chat_mod, "try_command", lambda m, s: None)
    monkeypatch.setattr(chat_mod, "_try_instant_agent", lambda m: None)
    monkeypatch.setattr(chat_mod, "_modo_dono", lambda m: None)
    monkeypatch.setattr(chat_mod, "process_message_stream", lambda m, s: (_ for _ in ()).throw(AssertionError("modelo")))
    con.aprender("o que é JWT", "JSON Web Token.", "usuario")
    r = client.post("/chat/stream", json={"message": "o que é JWT?", "session_id": "s"})
    ev = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
    assert ev[0] == {"type": "turbo", "tier": "conhecimento", "response": "JSON Web Token."}
    c = caderno._conn()
    assert c.execute("SELECT caminho, origem FROM experiencias").fetchall() == [("conhecimento", "conhecimento")]
    c.close()


def test_dica_vai_para_o_modelo_local():
    from ai.client import JarvisAIClient as C
    dica = "CONHECIMENTO CONFIRMADO PELO SENHOR (use se servir para a pergunta):\nP: " + "x" * 500
    from core.jarvis_persona import _IDENTITY_TAG
    msgs = C._compress_for_local([{"role": "system", "content": _IDENTITY_TAG + "y" * 900},
                                  {"role": "system", "content": dica},
                                  {"role": "user", "content": "oi"}])
    assert any(m["content"] == dica for m in msgs)


def test_vetor_reserva_e_o_mesmo_depois_de_reiniciar():
    import os
    import subprocess
    import sys
    from pathlib import Path
    cod = "from services.memory_service import _embed_fallback as f; v = f('quem descobriu o brasil'); print([i for i, x in enumerate(v) if x])"
    raiz = str(Path(__file__).resolve().parents[1])
    saidas = {subprocess.run([sys.executable, "-c", cod], cwd=raiz, capture_output=True, text=True,
                             env={**os.environ, "PYTHONHASHSEED": n, "PYTHONPATH": raiz}).stdout.strip().split("\n")[-1] for n in ("1", "2")}
    assert len(saidas) == 1 and "[" in saidas.pop()
