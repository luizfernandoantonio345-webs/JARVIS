"""Pergunta sobre codigo (extensao do VSCode) vai direto ao modelo, com a pergunta inteira.

Antes: o pedido era recortado na ultima linha em branco (sobrava so o codigo)
e o bloco de codigo mandava tudo para a cadeia de agentes, que devolvia um
documento "[ARCHITECT]" em 28-39 s sem responder a pergunta.
"""
from __future__ import annotations

from services import chat_service as cs

MEMORIA = "[MEMORIA DO USUARIO]\n- identity/name: Luiz"


def _do_vscode(pergunta: str) -> str:
    # o mesmo formato de vscode-extension/jarvis-api.js (perguntaSobreTrecho)
    return (f"{pergunta}\n\nArquivo: util.py, linhas 1-3 (python)\n"
            "```python\ndef media(xs):\n    return sum(xs) / len(xs)\n```")


def test_pedido_inteiro_sobrevive_ao_contexto():
    pedido = _do_vscode("Tem algum bug aqui?")
    assert cs._raw_query(cs.com_contexto(MEMORIA, pedido)) == pedido
    assert cs.com_contexto("", pedido) == pedido


def test_formato_antigo_continua_valendo():
    assert cs._raw_query(MEMORIA + "\n\nO que é Python?") == "O que é Python?"


def test_codigo_muito_longo_corta_o_meio_e_mantem_a_pergunta(monkeypatch):
    """O Ollama corta o COMECO do prompt que passa do contexto (la estao as
    instrucoes): o pedido longo perde o meio, nunca a pergunta."""
    monkeypatch.setattr(cs, "_seed_history", lambda sid: [])
    codigo = "x = 1\n" * 3000
    msgs = cs._build_direct_chat_messages(_do_vscode("Tem algum bug aqui?") + codigo, "prova-t")
    ultimo = msgs[-1]["content"]
    assert len(ultimo) <= cs.PEDIDO_MAX_CHARS + 200
    assert ultimo.startswith("Tem algum bug aqui?") and "cortado" in ultimo


def test_modelo_recebe_pergunta_e_codigo(monkeypatch):
    monkeypatch.setattr(cs, "_seed_history", lambda sid: [])
    msgs = cs._build_direct_chat_messages(cs.com_contexto(MEMORIA, _do_vscode("Tem algum bug aqui?")), "prova-t")
    assert msgs[-1]["role"] == "user"
    assert "Tem algum bug aqui?" in msgs[-1]["content"] and "len(xs)" in msgs[-1]["content"]
    assert "[MEMORIA DO USUARIO]" not in msgs[-1]["content"]


def test_stream_responde_sem_plano_de_agentes(monkeypatch):
    from services import internet
    monkeypatch.setattr(internet, "precisa_internet", lambda q: False)
    monkeypatch.setattr(cs, "_seed_history", lambda sid: [])
    vistas = []

    def modelo(msgs):
        vistas.append(msgs[-1]["content"])
        yield "Lista vazia divide por zero."
    monkeypatch.setattr(cs, "call_llm_stream", modelo)
    eventos = list(cs.process_message_stream(cs.com_contexto(MEMORIA, _do_vscode("Tem algum bug aqui?")), "prova-t"))
    tipos = [e["type"] for e in eventos]
    assert "plan" not in tipos and tipos[-1] == "done"
    assert "".join(e.get("content", "") for e in eventos if e["type"] == "token") == "Lista vazia divide por zero."
    assert "len(xs)" in vistas[0]
