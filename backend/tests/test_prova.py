"""Prova fixa: correcao por regras e sessoes de prova fora da memoria."""
from __future__ import annotations

import json

from avaliacao import prova


def test_correcao_por_regras():
    caso = {"deve": ["camberra|canberra"], "nao": ["sydney e a capital"], "caminho": "modelo"}
    assert prova.corrigir(caso, {"resposta": "A capital é Camberra.", "caminho": "modelo", "erro": ""}) == []
    falhas = prova.corrigir(caso, {"resposta": "Sydney é a capital.", "caminho": "cache", "erro": ""})
    assert len(falhas) == 3


def test_casos_validos():
    import re
    casos = json.loads((prova.AQUI / "prova.json").read_text())["casos"]
    assert len({c["id"] for c in casos}) == len(casos)
    for c in casos:
        assert c["pergunta"] and c["cat"] and c.get("deve")
        for rx in c.get("deve", []) + c.get("nao", []):
            re.compile(rx)
            assert rx == prova.normalizar(rx), f"regex com acento ou maiuscula em {c['id']}"


def test_sessao_de_prova_nao_vira_memoria(monkeypatch):
    from services import chat_service
    gravou = []
    monkeypatch.setattr(chat_service, "append_message", lambda *a: gravou.append(a))
    monkeypatch.setattr(chat_service, "save_memory", lambda *a, **k: gravou.append(a))
    chat_service._persist_response("prova-123", "oi", "ola", "chat")
    assert gravou == []
