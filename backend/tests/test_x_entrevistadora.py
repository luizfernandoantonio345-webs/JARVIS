"""Entrevistadora: pedido, resposta livre, nota por regra, pontos fracos e retomada."""
import asyncio
import re
import time

import pytest

import extras
from extras import entrevistadora as ent
from extras._entrevistadora import memoria
from extras._entrevistadora.correcao import banco, corrigir, pergunta
from routes import jarvis_tts
from services import chat_service as cs, lembretes, revisao

S = "ent-teste"


@pytest.fixture(autouse=True)
def _limpo(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path))
    monkeypatch.setattr(lembretes, "DB", tmp_path / "lembretes.db")
    monkeypatch.setattr(extras, "_modulos", [ent])
    monkeypatch.setattr(extras, "local", lambda *a, **k: "Comece pela definição e feche com um exemplo do seu projeto.")
    monkeypatch.setattr(cs, "_persist_response", lambda *a, **k: None)
    monkeypatch.setattr(ent, "_ingles_ate", 0.0)
    memoria.esquecer_cache()
    ent._recebidas.clear()
    yield
    memoria.esquecer_cache()


def diz(texto, sessao=S):
    r = cs.coletar(cs.responder(texto, sessao))
    return r["response"], r["fala"] or r["response"]


def abre(monkeypatch, *ids, pedido="faz uma entrevista comigo"):
    monkeypatch.setattr(memoria, "escolher", lambda n, temas: list(ids))
    return diz(pedido)


# ── Banco e correcao ─────────────────────────────────────────────────────────

def test_banco_completo():
    b = banco()
    assert len(b["perguntas"]) >= 60 and len(b["por_id"]) == len(b["perguntas"])
    assert {p["tema"] for p in b["perguntas"]} == set(b["temas"])
    for p in b["perguntas"]:
        assert p["p"].endswith("?") and p["en"].endswith("?")          # a janela reabre o microfone no "?"
        assert p["nivel"] in ("junior", "pleno") and len(p["pontos"]) >= 3
        for k in ("r", "r_en"):
            c = corrigir(p, p[k])
            assert c.nota == 10 and not c.erros, (p["id"], k, c)
        assert corrigir(p, p["p"]).nota < 5 and corrigir(p, "não sei").nota == 0, p["id"]


@pytest.mark.parametrize("pid, resposta, de, ate", [
    ("au2", "401 é quando não está autenticado, sem token, e 403 quando não tem permissão", 7, 10),
    ("au2", "401 é sem permissão e 403 é não autenticado", 0, 5),
    ("sq1", "deixa a busca mais rápida", 1, 4),
    ("au5", "uso md5 na senha", 0, 0),
    ("au5", "nunca com md5, sempre bcrypt, que é um hash lento com sal", 10, 10),
    ("py1", "a tupla é mutável", 0, 2),
    ("dk1", "é um bolo de chocolate", 0, 0),
])
def test_nota_vem_da_regra(pid, resposta, de, ate):
    assert de <= corrigir(pergunta(pid), resposta).nota <= ate


# ── Pedidos ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("frase, temas, n, lingua", [
    ("faz uma entrevista comigo", [], 0, "pt"),
    ("Sexta-Feira, vamos fazer uma entrevista técnica?", None, 0, "pt"),
    ("entrevista de backend", None, 0, "pt"),
    ("entrevista sobre Docker, 5 perguntas", ["docker"], 5, "pt"),
    ("entrevista em inglês", [], 0, "en"),
    ("simula uma entrevista de emprego em inglês sobre Redis e Kafka com três perguntas", ["cache", "mensageria"], 3, "en"),
    ("me entrevista sobre postgres", ["sql"], 0, "pt"),
    ("quero treinar para entrevista", [], 0, "pt"),
    ("interview me about docker", ["docker"], 0, "en"),
])
def test_pedidos_que_comecam(frase, temas, n, lingua):
    p = ent._pedido(frase)
    assert p and p["acao"] == "iniciar" and p["n"] == n and p["lingua"] == lingua
    assert "comportamental" not in p["temas"] and len(p["temas"]) > 5 if temas is None else p["temas"] == temas


@pytest.mark.parametrize("frase", [
    "tenho uma entrevista amanhã", "tenho entrevista de backend amanhã às 10", "me lembra da entrevista às 9",
    "marca uma entrevista com o João", "faz uma entrevista com o João amanhã", "entrevista de emprego", "a entrevista foi boa",
    "como foi a entrevista do presidente?", "quero fazer uma entrevista na Google", "o que vestir numa entrevista?",
    "resume essa entrevista em inglês", "entrevista com o Neymar", "ele vai me entrevistar sobre Docker amanhã",
    "que horas é minha entrevista?", "começa a revisão", "me prepara um café", "cancela a entrevista de amanhã",
])
def test_nao_comeca(frase):
    assert ent._pedido(frase) is None and ent.traduzir(frase, S) is None and ent.direto(frase, S) is None


def test_prova_da_noite_nao_abre_nada():
    assert ent.direto("faz uma entrevista comigo", "prova-1") is None and not memoria.abertas()


# ── A entrevista ─────────────────────────────────────────────────────────────

def test_entrevista_inteira(monkeypatch):
    card, fala = abre(monkeypatch, "sq7", "au5", "dk1")
    assert "Pergunta 1/3" in card and fala.endswith("?")
    # "abro uma transação" nao pode virar pedido de abrir programa, nem dois pedidos
    card, fala = diz("Abro uma transação, travo a linha com select for update e só diminuo se tiver estoque")
    assert "Nota 10/10" in card and "Para melhorar" in card and "Pergunta 2/3" in card and fala.endswith("?")
    card, fala = diz("Guardo com md5")
    assert "Isso está errado" in card and "MD5" in card and "Nota 0/10" in card
    assert len(re.split(r"(?<=[.!?])\s+", fala)) <= 3                  # sem janela, a voz le tres frases
    card, fala = diz("não sei")
    assert "Nota 0/10" in card and "Nota geral: 3,3/10" in card
    assert "Pontos fracos" in card and "O que estudar" in card and "nota geral 3,3" in fala
    assert memoria.aberta(S) is None and ent.traduzir("bom dia", S) is None


def test_pula_repete_dica_e_para(monkeypatch):
    abre(monkeypatch, "sq1", "dk1", "py1")
    p = pergunta("sq1")
    assert diz("repete")[0] == p["p"] and diz("deixa eu pensar")[0] == p["p"]
    dica = diz("me dá uma dica")[0]
    assert p["pontos"][0][0] in dica and dica.endswith("?")
    assert "Nota 8/10" in diz(p["r"])[0]                               # o ponto da dica nao conta
    assert "Pulei" in diz("pula")[0]
    card, _ = diz("para a entrevista")
    assert "Nota geral: 8/10" in card and "Puladas: 1" in card
    assert "Docker" in card                                            # a pulada e ponto fraco


def test_resposta_com_pausa_e_por_partes(monkeypatch):
    abre(monkeypatch, "sq1", "dk1")
    assert diz("Ele deixa a busca mais rápida e")[1].endswith("?")
    assert "Nota 8/10" in diz("não lê a tabela inteira, mas a escrita fica lenta")[0]
    diz("vou responder por partes")
    diz("A imagem é o molde imutável.")
    memoria.esquecer_cache()                                           # o servico reiniciou no meio
    diz("O container é ela em execução, e dá para ter vários containers.")
    assert "Nota 10/10" in diz("terminei")[0]


def test_resposta_enorme(monkeypatch):
    abre(monkeypatch, "sq1", "dk1")
    assert "Nota 10/10" in diz(pergunta("sq1")["r"] + " Além disso, vale medir sempre." * 200)[0]


def test_sobrevive_a_reinicio_e_expira(monkeypatch):
    abre(monkeypatch, "sq1", "dk1")
    memoria.esquecer_cache()
    assert diz("repete")[0] == pergunta("sq1")["p"]
    memoria.abertas()[S]["ts"] -= memoria.EXPIRA_S + 1
    assert ent.traduzir("abre o spotify", S) is None and not memoria.abertas()


def test_pedido_curto_no_meio_passa(monkeypatch):
    abre(monkeypatch, "sq1", "dk1")
    assert ent.traduzir("que horas são?", S) is None and ent.traduzir("aumenta o volume", S) is None
    assert memoria.aberta(S)["i"] == 0
    assert ent.traduzir("aumenta o desempenho da busca", S) == ent._RESPOSTA


def test_sem_modelo_a_correcao_sai(monkeypatch):
    def fora(*a, **k):
        raise ConnectionError
    monkeypatch.setattr(extras, "local", fora)
    abre(monkeypatch, "sq1", "dk1")
    card, _ = diz("deixa a busca mais rápida")
    assert "Nota 2/10" in card and "Faltou" in card and "Para melhorar" not in card


@pytest.mark.parametrize("fala_do_modelo", ["Excelente resposta, parabéns pelo domínio.", "Eu daria nota 9 para essa resposta.", "回答很好，继续努力学习数据库索引和事务知识点吧。"])
def test_comentario_que_contradiz_sai(monkeypatch, fala_do_modelo):
    monkeypatch.setattr(extras, "local", lambda *a, **k: fala_do_modelo)
    abre(monkeypatch, "sq1", "dk1")
    assert "Para melhorar" not in diz("deixa a busca mais rápida")[0]


def test_encerrada_durante_a_correcao(monkeypatch):
    abre(monkeypatch, "sq1", "dk1")
    monkeypatch.setattr(extras, "local", lambda *a, **k: memoria.fechar(S) or "")
    assert "Pergunta 2" not in diz("deixa a busca mais rápida")[0] and memoria.aberta(S) is None


def test_fecha_a_revisao(monkeypatch):
    revisao._sessoes[S] = {"fila": [], "i": 0, "acertos": 0, "ts": time.time()}
    abre(monkeypatch, "sq1")
    assert S not in revisao._sessoes


# ── Pontos fracos, evolucao e agenda ─────────────────────────────────────────

def test_fracas_voltam_primeiro_e_boas_esperam():
    for pid, n in (("sq1", 10), ("dk1", 5), ("py1", 0), ("gi1", None)):
        memoria.anotar("e1", pergunta(pid), n)
    fila = memoria.escolher(6, [])
    assert set(fila[:2]) == {"py1", "gi1"} and fila[2] == "dk1" and "sq1" not in fila
    assert memoria.escolher(50, ["sql"])[-1] == "sq1"
    assert all(pergunta(i)["tema"] == "docker" for i in memoria.escolher(3, ["docker"]))


def test_evolucao():
    assert "ainda não" in diz("como estou para entrevista?")[0]
    memoria.anotar("e1", pergunta("sq1"), 3)
    memoria.anotar("e2", pergunta("dk1"), 9)
    card, fala = diz("como eu estou para a entrevista?")
    assert "Entrevistas feitas: 2" in card and "subiu" in fala and "PostgreSQL" in fala


def test_prepara_com_e_sem_agenda():
    assert "Não achei entrevista marcada" in diz("me prepara para a entrevista")[0]
    memoria.fechar(S)
    lembretes.criar("estudar para entrevista", time.time() + 3600)
    lembretes.criar("entrevista na Acme", time.time() + 90000)
    card, _ = diz("me prepara para a entrevista de amanhã")
    assert "entrevista na Acme" in card and "Pergunta 1/4" in card
    assert any(pergunta(i)["tema"] == "comportamental" for i in memoria.aberta(S)["fila"])


# ── Ingles ───────────────────────────────────────────────────────────────────

def test_em_ingles_fala_com_voz_inglesa(monkeypatch):
    card, _ = abre(monkeypatch, "sq1", "dk1", pedido="entrevista em inglês")
    assert pergunta("sq1")["en"] in card and ent.escuta()["idioma"] == "en"
    card, _ = diz(pergunta("sq1")["r_en"])
    assert "Score 10/10" in card and "Question 2/2" in card

    async def perfil(nome):                                            # a de verdade consulta a lista na internet
        return {"voice": "pt-BR-FranciscaNeural", "rate": "+4%", "pitch": "+0Hz"}
    monkeypatch.setattr("voice_v2.voice_profiles.parametros_de_fala", perfil)

    async def voz_de(texto):
        extras.ao_falar(texto)
        return await jarvis_tts._perfil_de_voz("friday")
    assert asyncio.run(voz_de("What is the difference between an image and a container?"))["voice"].startswith("en-US")
    assert not asyncio.run(voz_de("Senhor, lembrete: tomar o remédio."))["voice"].startswith("en-US")
    assert "Interview over" in diz("stop the interview")[0]


def test_com_todos_os_extras_e_sem_pedir_modelo_para_a_marca(monkeypatch):
    from services import command_agent as ca
    assert not any(ca._CARA_DE_COMANDO.search(ca.Frase(m).t) for m in (ent._RESPOSTA, ent._COMANDO))
    monkeypatch.setattr(extras, "_modulos", None)
    abre(monkeypatch, "sq1", "dk1")
    assert "Pergunta 2/2" in diz("O certo é usar índice: a busca fica rápida sem ler a tabela inteira")[0]
    assert "Nota geral" in diz("para a entrevista")[0]


def test_mensagem_comum_e_barata():
    ent.traduzir("aquece", S)
    t0 = time.perf_counter()
    for _ in range(200):
        ent.traduzir("tenho uma entrevista amanhã às 10", S)
        ent.direto("tenho uma entrevista amanhã às 10", S)
    assert (time.perf_counter() - t0) / 200 < 0.005
