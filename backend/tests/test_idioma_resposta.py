"""Resposta que troca para o chines no meio (o Qwen 2.5 faz isso) volta em portugues.

Pedir de novo nao resolve: depois de "Sim, senhor, é" o modelo escolhe 完全
("completamente") quase sempre. Traduzir frase por frase o trecho em chines
resolve (medido: 4 de 4 amostras reais).
"""
from __future__ import annotations

import pytest

from core import resposta_guard as guard
from services import chat_service as cs

CHINES = "Sim, senhor, é完全可能的。这需要时间和努力。"
PORTUGUES = "Sim, Senhor, é possível: estude um pouco todo dia e construa projetos."
TRADUCOES = {"完全可能的。": "É totalmente possível.", "这需要时间和努力。": "Isso exige tempo e esforço.",
             "副产品。": "Subproduto."}


def test_detecta_outro_alfabeto():
    assert guard.fora_do_portugues(CHINES)
    assert guard.fora_do_portugues("こんにちは") and guard.fora_do_portugues("안녕하세요")
    assert not guard.fora_do_portugues(PORTUGUES)
    assert not guard.fora_do_portugues("Café, ação, pôr — “aspas” e 1º lugar.")


def test_traducao_em_ingles_nao_vale():
    assert guard.parece_ingles("First, determine which technology stack you want to focus on.")
    assert not guard.parece_ingles("Primeiro, escolha a stack que você quer estudar, como Python e FastAPI.")
    assert not guard.parece_ingles("Use o Docker e o React no frontend.")
    assert not guard.parece_ingles("Estude as linguagens, as ferramentas e as boas práticas do mercado.")


def test_trechos_fora_do_portugues():
    texto = "Claro, Senhor. Estude todo dia e use 框架 como FastAPI. 然后你会成功。\nFim."
    trechos = [(texto[i:c], texto[c:f]) for i, c, f in guard.trechos_fora(texto)]
    assert trechos == [(" Estude todo dia e use ", "框架 como FastAPI."), (" ", "然后你会成功。")]


def test_traducao_que_fala_da_traducao_nao_vale():
    assert guard.limpar_traducao("A tradução para o português do Brasil é: Isso exige tempo.") == "Isso exige tempo."
    assert guard.limpar_traducao("Tradução: Isso exige tempo.") == "Isso exige tempo."
    assert guard.limpar_traducao("uma resposta completa em chinês: Claro.") is None
    assert guard.limpar_traducao("Estude todos os dias.") == "Estude todos os dias."


def test_juntar_mantem_o_portugues_da_frase():
    assert guard.juntar(" A planta produz oxigênio como ", "Subproduto.") == " A planta produz oxigênio como subproduto."
    assert guard.juntar("Sim, senhor, é", "É totalmente possível.") == "É totalmente possível."   # comeco curto sai
    assert guard.juntar(" Você pode estudar a área", "Área de dados também.") == " Você pode estudar a área de dados também."
    assert guard.juntar(" ", "Isso exige tempo.") == " Isso exige tempo."


@pytest.fixture
def modelo(monkeypatch):
    from services import internet
    monkeypatch.setattr(internet, "precisa_internet", lambda q: False)
    monkeypatch.setattr(cs, "_seed_history", lambda sid: [])
    monkeypatch.setattr(cs, "_registrar_idioma", lambda n: None)   # nao grava no banco da v6
    respostas, traducoes = [], []

    def falso(msgs):
        yield respostas.pop(0)
    monkeypatch.setattr(cs, "call_llm_stream", falso)

    def tradutor(msgs, force_local=False, interno=False, **kw):
        assert force_local and interno            # sem persona e sem gravar memoria
        frase = msgs[-1]["content"].rsplit("\n", 1)[-1]
        traducoes.append(frase)
        return TRADUCOES.get(frase, frase)        # desconhecida: devolve em chines
    monkeypatch.setattr(cs, "call_llm", tradutor)
    return respostas, traducoes


def _stream(pergunta):
    eventos = list(cs.process_message_stream(pergunta, "prova-idioma"))
    texto = ""
    for e in eventos:
        if e["type"] == "reset":
            texto = ""
        elif e["type"] == "token":
            texto += e["content"]
    return eventos, texto


def test_resposta_em_chines_volta_traduzida(modelo):
    respostas, _ = modelo
    respostas.append(CHINES)
    eventos, texto = _stream("será que consigo ser desenvolvedor?")
    assert texto == "É totalmente possível. Isso exige tempo e esforço."
    assert any(e["type"] == "reset" for e in eventos)


def test_portugues_da_frase_e_o_resto_da_resposta_ficam(modelo):
    """Caso real de 18/12: 'Produto secundario.' era tudo o que sobrava da resposta."""
    respostas, _ = modelo
    respostas.append("A fotossíntese usa a luz solar e libera oxigênio como 副产品。\n\nEla ocorre nos cloroplastos.")
    _, texto = _stream("em uma frase, o que é fotossíntese")
    assert texto == "A fotossíntese usa a luz solar e libera oxigênio como subproduto.\n\nEla ocorre nos cloroplastos."


def test_frase_que_nao_traduz_sai_da_resposta(modelo):
    respostas, traducoes = modelo
    respostas.append("Claro, Senhor. Estude todo dia. 然后你会成功。")
    _, texto = _stream("será que consigo ser desenvolvedor?")
    assert texto == "Claro, Senhor. Estude todo dia."
    assert len(traducoes) == 2                    # duas tentativas para a frase


def test_sem_nada_em_portugues_pede_para_repetir(modelo):
    respostas, _ = modelo
    respostas.append("完全可能")
    _, texto = _stream("será que consigo ser desenvolvedor?")
    assert texto == guard.SEM_PORTUGUES


def test_pergunta_sobre_o_idioma_nao_e_corrigida(modelo):
    respostas, traducoes = modelo
    respostas.append("Em japonês, obrigado é ありがとう (arigatou).")
    _, texto = _stream("como se diz obrigado em japonês?")
    assert "ありがとう" in texto and not traducoes


def test_resposta_normal_nao_e_mexida(modelo):
    respostas, traducoes = modelo
    respostas.append(PORTUGUES)
    eventos, texto = _stream("será que consigo ser desenvolvedor?")
    assert texto == PORTUGUES and not traducoes
    assert not any(e["type"] == "reset" for e in eventos)
