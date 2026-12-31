"""Treino noturno: pula sem dados, so promove o que passa no portao, nunca o Claude."""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from training import evaluator, exportar, model_manager, noturno, trainer


@pytest.fixture
def pastas(tmp_path, monkeypatch):
    monkeypatch.setattr(exportar, "PASTA", tmp_path / "treino")
    monkeypatch.setattr(noturno, "ESTADO", tmp_path / "treino" / "estado.json")
    monkeypatch.setattr(noturno, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(noturno, "ATUAL", tmp_path / "runs" / "atual.json")
    monkeypatch.setenv("JARVIS_TREINO_MIN", "10")
    return tmp_path


def _lista(n):
    return [{"pergunta": f"pergunta numero {i}", "resposta": f"resposta {i}", "origem": "usuario", "ts": i}
            for i in range(n)]


def _falso(monkeypatch, perda_base, perda_nova, prova_base, prova_nova):
    monkeypatch.setattr(trainer, "carregar", lambda base: ("base", "tok"))
    medidas = iter([(perda_base, prova_base), (perda_nova, prova_nova)])

    def medir(modelo, tok, val, casos):
        p, a = next(medidas)
        return {"perda": p, "prova": {"acertos": a, "total": 12}}
    monkeypatch.setattr(noturno, "_medir", medir)

    def treinar(treino, pasta, cfg, modelo=None, tok=None):
        pasta.mkdir(parents=True)
        return {"ok": True, "perdas": [1.0, 0.5], "segundos": 1.0, "modelo": "novo", "tok": "tok"}
    monkeypatch.setattr(trainer, "treinar", treinar)


def test_pula_com_poucos_exemplos(pastas):
    rel = noturno.rodar(lista=_lista(3), casos=[])
    assert not rel["promovido"] and "poucos exemplos" in rel["motivo"]
    assert list((pastas / "treino").glob("relatorio-*.json"))


def test_promove_quando_melhora(pastas, monkeypatch):
    _falso(monkeypatch, 2.0, 1.2, 8, 8)
    rel = noturno.rodar(lista=_lista(12), casos=[])
    assert rel["promovido"], rel["motivo"]
    atual = json.loads((pastas / "runs" / "atual.json").read_text())
    assert atual["adaptador"] == rel["treino"]["pasta"]
    assert rel["treino"]["exemplos_validacao"] == 2 and rel["treino"]["exemplos_treino"] == 10


def test_nao_promove_se_piora_na_prova(pastas, monkeypatch):
    _falso(monkeypatch, 2.0, 1.2, 8, 6)
    rel = noturno.rodar(lista=_lista(12), casos=[])
    assert not rel["promovido"] and "prova" in rel["motivo"]
    assert not (pastas / "runs" / "atual.json").exists()


def test_sem_novidade_nao_treina_de_novo(pastas, monkeypatch):
    _falso(monkeypatch, 2.0, 1.2, 8, 8)
    noturno.rodar(lista=_lista(12), casos=[])
    rel = noturno.rodar(lista=_lista(13), casos=[])
    assert not rel["promovido"] and "novo" in rel["motivo"]


def test_separar_validacao_fixa():
    treino, val = noturno.separar(_lista(10))
    assert [e["ts"] for e in val] == [4, 9] and len(treino) == 8


@pytest.mark.parametrize("base,novo,ok", [
    ((2.0, 5), (1.5, 5), True),
    ((2.0, 5), (2.1, 6), False),     # perda subiu
    ((2.0, 5), (1.5, 4), False),     # piorou na prova
])
def test_portao(base, novo, ok):
    b = {"perda": base[0], "prova": {"acertos": base[1]}}
    n = {"perda": novo[0], "prova": {"acertos": novo[1]}}
    assert evaluator.aprovar(b, n)[0] is ok


def test_casos_da_prova_sao_so_de_modelo():
    casos = evaluator.casos()
    assert casos and all(c["cat"] in evaluator.CATEGORIAS and "caminho" not in c and "max_ms" not in c for c in casos)
    assert evaluator.nota_na_prova(lambda p: "a media divide pela quantidade", casos)["total"] == len(casos)


def test_nota_na_prova_usa_o_corretor():
    casos = [{"id": "nome", "cat": "identidade", "pergunta": "qual é o seu nome", "deve": ["sexta-feira"]}]
    assert evaluator.nota_na_prova(lambda p: "Sou a Sexta-Feira, Senhor.", casos)["acertos"] == 1
    assert evaluator.nota_na_prova(lambda p: "Sou um assistente.", casos)["acertos"] == 0


def test_segundos_ate_as_3h():
    assert noturno.segundos_ate(3, datetime(2026, 12, 11, 2, 0)) == 3600
    assert noturno.segundos_ate(3, datetime(2026, 12, 11, 4, 0)) == 23 * 3600


def test_modelo_proprio_sem_marcador(tmp_path):
    m = model_manager.FineTunedModelManager(tmp_path / "atual.json")
    assert not m.available() and m.gerar([{"role": "user", "content": "oi"}]) is None


def test_tokenizar_so_a_resposta_ensina():
    class Tok:
        def apply_chat_template(self, msgs, tokenize=False, add_generation_prompt=False):
            corpo = "|".join(m["content"] for m in msgs if m["role"] != "assistant") + "|A"   # como o ChatML
            resposta = [m["content"] for m in msgs if m["role"] == "assistant"]
            return corpo + (f"|{resposta[0]}|FIM" if resposta else "")

        def __call__(self, texto, add_special_tokens=False):
            return {"input_ids": list(range(len(texto.split("|"))))}
    ids, labels = trainer.tokenizar(Tok(), {"pergunta": "p", "resposta": "r"}, 100)
    assert len(ids) == len(labels) and labels[:2] == [-100, -100] and labels[-1] != -100
