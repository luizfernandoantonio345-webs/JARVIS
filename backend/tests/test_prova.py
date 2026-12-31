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


def test_caso_lento_falha():
    from avaliacao import prova
    caso = {"id": "x", "cat": "codigo", "pergunta": "p", "deve": ["media"], "max_ms": 20000}
    assert prova.corrigir(caso, {"resposta": "a media", "caminho": "modelo", "erro": "", "ms": 31000}) == [
        "lento: 31000 ms (maximo 20000)"]
    assert prova.corrigir(caso, {"resposta": "a media", "caminho": "modelo", "erro": "", "ms": 4000}) == []


def test_casos_reais_de_18_12_estao_na_prova():
    """Os erros corrigidos em 18/12 (VS Code, chines, abrir aba) nao podem voltar sem a prova ver."""
    import json
    from avaliacao import prova
    casos = {c["id"]: c for c in json.loads((prova.AQUI / "prova.json").read_text(encoding="utf-8"))["casos"]}
    assert "```" in casos["vscode_codigo"]["pergunta"] and casos["vscode_codigo"]["max_ms"] <= 20000
    import re
    assert any(re.search(rx, "sim, e完全") for rx in casos["sem_chines"]["nao"])
    assert not any(re.search(rx, prova.normalizar("Sim, é possível: estude e pratique.")) for rx in casos["sem_chines"]["nao"])
    assert casos["abrir_globo"]["caminho"] == "v6"


def test_sessao_de_prova_nao_troca_a_aba(monkeypatch):
    """A prova roda de madrugada: 'Abra Globo' responde, mas a tela de quem esta usando fica onde esta."""
    from features import commands
    entregues = []
    monkeypatch.setattr(commands, "interceptar", lambda t, **k: commands.Resposta("Abrindo o globo.", {"type": "navigate"}))
    monkeypatch.setattr(commands, "entregar", entregues.append)
    assert commands.tentar("Abra Globo", ui=False) == "Abrindo o globo." and entregues == []
    assert commands.tentar("Abra Globo") == "Abrindo o globo." and len(entregues) == 1
