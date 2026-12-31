"""Revisao falada com perguntas e repeticao espacada."""
from __future__ import annotations

import time
from datetime import datetime

import pytest

from services import command_agent as ca
from services import lembretes as lb
from services import revisao as rv


@pytest.fixture(autouse=True)
def _limpo():
    with rv._conn() as c:
        c.execute("DELETE FROM revisao")
        c.execute("DELETE FROM lembretes")
    rv._sessoes.clear()
    yield
    rv._sessoes.clear()


def _p(pid):
    return next(p for p in rv.banco()["perguntas"] if p["id"] == pid)


def test_banco_valido():
    import re
    b = rv.banco()
    assert len(b["perguntas"]) == 30
    for p in b["perguntas"]:
        assert p["tema"] in b["temas"] and p["chaves"]
        for rx in p["chaves"]:
            re.compile(rx)
        # a resposta de referencia tira nota de certa na propria correcao
        assert rv.nota(p, p["r"]) >= rv.CERTO, p["id"]


@pytest.mark.parametrize("pid,resposta,faixa", [
    ("api1", "JSON Web Token, um token assinado usado para autenticar o usuário", "certo"),
    ("api1", "é um token", "errado"),
    ("doc1", "a imagem é o modelo e o container é a imagem rodando, em execução", "certo"),
    ("sql3", "atomicidade e consistência", "parcial"),
    ("msg4", "porque fica na memória RAM", "parcial"),
])
def test_correcao_por_palavras_chave(pid, resposta, faixa):
    n = rv.nota(_p(pid), resposta)
    assert {"certo": n >= rv.CERTO, "parcial": rv.PARCIAL <= n < rv.CERTO, "errado": n < rv.PARCIAL}[faixa]


def test_tema_de_hoje_pelos_lembretes():
    seg9 = datetime(2026, 11, 30, 9, 0).timestamp()            # segunda
    lb.criar("estudar engenharia de software: Docker e Kubernetes", seg9, dias="0")
    lb.criar("aula de inglês", seg9, dias="01234")
    assert rv.tema_de_hoje(datetime(2026, 12, 7, 20, 0)) == "docker"
    assert rv.tema_de_hoje(datetime(2026, 12, 8, 20, 0)) is None


def test_revisao_inteira_por_voz():
    sessao = "s"
    fala = ca.executar(ca.entender("Sexta-Feira, começar a revisão de Docker", sessao, usar_llm=False))
    assert fala.startswith("Revisão de Docker e Kubernetes, 3 perguntas")
    fila = rv._sessoes[sessao]["fila"]
    assert all(p["tema"] == "docker" for p in fila)
    # 1a: responde com a referencia (certo); 2a: nao sei; 3a: parcial ou certo
    r1 = ca.executar(ca.entender(fila[0]["r"], sessao, usar_llm=False))
    assert r1.startswith("Certo. Próxima:")
    r2 = ca.executar(ca.entender("não sei", sessao, usar_llm=False))
    assert r2.startswith("A resposta é:") and fila[1]["r"] in r2
    r3 = ca.executar(ca.entender(fila[2]["r"], sessao, usar_llm=False))
    assert "Fim da revisão: 2 de 3 certas" in r3 and "voltam amanhã" in r3
    assert not rv.ativa(sessao)
    # a errada volta primeiro (vencida amanha)
    amanha = time.time() + 86400
    assert rv.escolher("docker", agora=amanha)[0]["id"] == fila[1]["id"]


def test_acerto_dobra_o_intervalo():
    agora = time.time()
    for k in range(3):
        rv._guardar("sql1", 1.0, agora)
    with rv._conn() as c:
        caixa, proxima = c.execute("SELECT caixa, proxima FROM revisao WHERE id='sql1'").fetchone()
    assert caixa == 3 and 3.9 < (proxima - agora) / 86400 < 4.1


def test_parar_no_meio():
    ca.executar(ca.entender("começar revisão", "s", usar_llm=False))
    assert "encerrada" in ca.executar(ca.entender("parar", "s", usar_llm=False))
    assert ca.entender("parar", "s", usar_llm=False) != {"intent": "revisao_parar", "sessao": "s"}


def test_conversa_normal_nao_abre_revisao():
    for frase in ("o que é revisão de código", "revisei o texto ontem", "toca uma música"):
        r = ca.entender(frase, "s", usar_llm=False)
        assert not (r and r["intent"].startswith("revisao_")), frase


def test_lembrete_de_revisao_convida():
    assert "começar revisão" in lb.mensagem_de_disparo("revisão de memória do estudo da manhã", time.time())
    assert "começar revisão" not in lb.mensagem_de_disparo("academia", time.time())
