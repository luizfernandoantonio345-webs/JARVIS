"""Corrigiu uma vez, nao erra mais: correcao de comando, regra, prova da noite."""
from __future__ import annotations

import json
import time

import pytest

import extras
from extras import correcoes as cr
from services import agir, caderno, chat_service as cs, command_agent as ca, conhecimento as cn, prova_noturna as pn


@pytest.fixture
def feitos(tmp_path, monkeypatch):
    """Sexta-Feira inteira, com os efeitos no PC trocados por uma lista."""
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "1")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    monkeypatch.setenv("JARVIS_LEMBRETES_DB", str(tmp_path / "lembretes.db"))
    monkeypatch.setattr(extras, "_modulos", [cr])
    monkeypatch.setattr(extras, "_falhas", {})
    monkeypatch.setattr(ca, "_DESFAZER", None)
    ca._PENDENTE.clear()
    agir._pendentes.clear()
    for d in (cn.voltas, cn._trava_pendente, cr._corrigida):
        d.clear()
    lista = []
    real = ca.executar

    def executar(i):
        if i["intent"] in ("abrir", "tocar", "midia", "volume"):
            lista.append(i)
            return {"abrir": "Abrindo ", "tocar": "Tocando "}.get(i["intent"], "Feito ") + str(i.get("alvo") or i.get("busca") or "")
        return real(i)
    monkeypatch.setattr(ca, "executar", executar)
    monkeypatch.setattr(cs, "call_llm_stream", lambda m, **k: iter(["Conversa normal."]))
    monkeypatch.setattr(agir, "_turno", lambda *a: {"content": "Conversa normal."})
    yield lista
    assert extras._falhas == {}


def diz(texto, sessao="s"):
    return cs.coletar(cs.eventos(texto, sessao))["response"]


# ── corrigir o comando ───────────────────────────────────────────────────────

def test_corrige_faz_na_hora_e_nao_erra_mais(feitos):
    diz("bota pra rodar")
    assert feitos.pop()["intent"] == "tocar"                        # entendeu errado
    r = diz("não era pra tocar música, era pra abrir o VS Code")
    assert "Aprendido" in r and "“bota pra rodar” é “abrir o VS Code”" in r and "Abrindo vs code" in r
    assert feitos == [{"intent": "abrir", "alvo": "vs code"}]
    for variacao in ("bota pra rodar", "Sexta-Feira, bota para rodar!", "botar pra rodar aí, por favor"):
        diz(variacao)
    assert [f["alvo"] for f in feitos] == ["vs code"] * 4


def test_lembrete_leva_o_conteudo_da_frase_errada(feitos):
    diz("toca comprar pão amanhã às 9h")
    r = diz("não era pra tocar música, era pra criar lembrete")
    assert "me lembra de comprar pão amanhã às 9h" in r and "9" in r
    from services import lembretes
    with lembretes._conn() as c:
        assert ("comprar pão",) in c.execute("SELECT texto FROM lembretes WHERE feito=0").fetchall()


@pytest.mark.parametrize("pedido,frase,esperado", [
    ("criar um lembrete", "anota aí ligar pro banco às 15h", "me lembra de ligar pro banco às 15h"),
    ("criar lembrete amanhã às 9h", "bota comprar pão", "me lembra de comprar pão amanhã às 9h"),
    ("tocar no YouTube", "toca Sprinter no Spotify", "toca Sprinter no YouTube"),
    ("pesquisar na internet", "abre preço da gasolina", "pesquisa preço da gasolina na internet"),
    ("me dizer que horas são", "abre hora", "que horas são"),
    ("abrir o VS Code", "bota pra rodar", "abrir o VS Code"),
    ("tocar música", "toca", "tocar música"),
])
def test_completar(pedido, frase, esperado):
    assert cr.completar(pedido, frase) == esperado


@pytest.mark.parametrize("fala", [
    "era pra abrir o VS Code", "não, era para abrir o VS Code", "eu quis dizer abrir o VS Code",
    "você errou, era pra abrir o VS Code", "eu pedi pra abrir o VS Code", "não era pra tocar música era pra abrir o VS Code",
    "não era tocar música, e sim abrir o VS Code",
])
def test_jeitos_de_corrigir(feitos, fala):
    diz("bota pra rodar")
    assert "Aprendido" in diz(fala)
    assert cr.regra_para("bota pra rodar")[1] == "abrir o VS Code"


def test_isso_esta_errado_e_depois_o_certo(feitos):
    diz("bota pra rodar")
    assert "era para" in diz("isso está errado")
    assert "Aprendido" in diz("o certo é abrir o VS Code")
    assert feitos[-1]["alvo"] == "vs code" and cn._mesma_frase("bota pra rodar") is None


def test_comando_certo_com_resposta_errada_nao_promete(feitos):
    diz("que horas são")
    diz("isso está errado")
    r = diz("o certo é quinze horas")
    assert "consulto na hora" in r and "Aprendido" not in r and cn._mesma_frase("que horas são") is None


def test_quando_eu_falo(feitos):
    r = diz("quando eu falo 'bota pra rodar' é abrir o VS Code")
    assert "Aprendido" in r and feitos == []                        # so ensinou: nao tinha pedido
    diz("bota pra rodar")
    assert feitos == [{"intent": "abrir", "alvo": "vs code"}]
    assert "Aprendido" in diz("quando eu digo modo cinema é pra abrir a Netflix")


def test_corrigir_a_correcao_a_mais_nova_vence(feitos):
    diz("bota pra rodar")
    diz("era pra abrir o Spotify")
    diz("não, era pra abrir o VS Code")
    assert cr.regra_para("bota pra rodar")[1] == "abrir o VS Code" and len(cr.regras()) == 1


def test_ida_e_volta_nao_vira_laco(feitos):
    cr.guardar("abre o chrome", "abrir o firefox")
    cr.guardar("abre o firefox", "abrir o chrome")
    assert cr.regra_para("abrir o firefox")[1] == "abrir o chrome" and cr.regra_para("abrir o chrome") is None


def test_acao_que_exige_sim_continua_pedindo(feitos, monkeypatch):
    chamada = {"tool_calls": [{"function": {"name": "cancelar_lembrete", "arguments": {"assunto": "todos"}}}]}
    diz("limpa a mesa")
    monkeypatch.setattr(agir, "_turno", lambda *a: chamada)
    from services import lembretes
    lembretes.criar("remédio", time.time() + 9000)
    monkeypatch.setattr(ca, "entender", lambda *a, **k: None)
    r = diz("não era pra conversar, era pra apagar todos os lembretes")
    assert "Aprendido" in r and "Posso cancelar TODOS os lembretes" in r and "remédio" in lembretes.listar()
    assert "Cancelei" in diz("sim")


# ── o que NAO e correcao, e o que nao casa ───────────────────────────────────

@pytest.mark.parametrize("fala", [
    "não era pra chover hoje, era pra fazer sol", "era pra eu ter estudado ontem", "não era pra abrir o Spotify",
    "era pra tocar na festa mas choveu", "o que era pra ser entregue hoje?", "quando eu falo com ela é sempre bom",
    "quando eu falo inglês eu travo", "na verdade eu prefiro café", "o certo é descansar", "não é difícil, é só treinar",
    "quando eu era criança eu gostava de futebol", "não foi fácil, foi um aprendizado", "esquece o que eu falei",
    "o que você aprendeu na faculdade de medicina", "eu queria dizer obrigado", "me explica o que é era glacial",
])
@pytest.mark.parametrize("antes", ["me conta uma curiosidade", "que horas são"])
def test_conversa_comum_nao_e_correcao(feitos, antes, fala):
    diz(antes)
    assert extras.direto(fala, "s") is None and cr.regras() == []


def test_frase_so_parecida_nao_casa(feitos):
    cr.guardar("bota pra rodar", "abrir o VS Code")
    cr.guardar("liga o modo foco", "tocar lo-fi")
    for f in ("não bota pra rodar", "como bota pra rodar", "bota pra rodar o teste", "bota pra tocar", "roda", "bota",
              "desliga o modo foco", "liga o modo sono", "modo foco", "o que é modo foco", "liga o modo foco amanhã", "rodar pra bota"):
        assert cr.regra_para(f) is None, f
    assert cr.regra_para("ligue o modo foco agora") and cr.regra_para("Sexta-Feira, liga modo foco")


@pytest.mark.parametrize("a,b,igual", [
    ("toca a playlist", "toque a playlist", True), ("abre isso", "abrir isso, por favor", True),
    ("liga a luz", "desliga a luz", False), ("aumenta o som", "abaixa o som", False),
    ("lembra de ontem", "me lembra de ontem", False), ("timer de 5", "timer de 50", False),
])
def test_forma(a, b, igual):
    assert (cn.forma(a) == cn.forma(b)) is igual


def test_sem_pedido_antes_nao_inventa(feitos):
    assert extras.direto("era pra abrir o VS Code", "nova") is None


def test_palavra_de_controle_nao_vira_regra(feitos):
    diz("pare")
    r = diz("não era pra tocar música, era pra abrir o VS Code")
    assert "Só desta vez" in r and cr.regras() == [] and feitos[-1]["alvo"] == "vs code"


# ── senha ────────────────────────────────────────────────────────────────────

def test_senha_nunca_e_guardada(feitos):
    r = diz("quando eu falo entrar no wifi é digitar a senha: abc12345")
    assert "abc12345" not in r and cr.regras() == []
    r = extras.direto("quando eu falo abre o cofre é abrir a senha abc12345", "s")
    assert r == (cr.SEM_SENHA,) * 2
    cn.esperar_correcao("s", "qual a senha do wifi")
    assert "Não guardo senhas" in cn.correcao("o certo é abc12345", "s")
    c = caderno._conn()
    assert "abc12345" not in str(c.execute("SELECT * FROM experiencias").fetchall())
    c.close()
    cn.esperar_correcao("s", "o que é um token")
    assert "Aprendido" in cn.correcao("o certo é um pedaço de texto que o modelo lê", "s")


# ── listar, esquecer, desfazer ───────────────────────────────────────────────

def _ensina_dois(feitos):
    diz("bota pra rodar")
    diz("era pra abrir o VS Code")
    cn.esperar_correcao("s", "qual o meu time")
    assert "Aprendido" in diz("o certo é Cruzeiro")


def test_listar(feitos):
    assert "Ainda não aprendi" in diz("o que você aprendeu comigo?")
    _ensina_dois(feitos)
    r = diz("Sexta-Feira, o que você aprendeu comigo?")
    assert "“bota pra rodar” é abrir o VS Code" in r and "“qual o meu time” → Cruzeiro" in r


def test_esquecer_a_ultima_e_desfazer(feitos):
    _ensina_dois(feitos)
    assert "Cruzeiro" in diz("esquece essa correção")
    assert cn._mesma_frase("qual o meu time") is None and cr.regra_para("bota pra rodar")
    assert "voltei" in diz("desfaz")
    assert cn._mesma_frase("qual o meu time")["resposta"] == "Cruzeiro"


def test_esquecer_por_assunto(feitos):
    _ensina_dois(feitos)
    assert "Não encontrei" in diz("esquece o que aprendeu sobre culinária") and "Sobre o quê" in diz("esquece o que você aprendeu")
    assert "VS Code" in diz("esquece o que você aprendeu sobre VS Code")
    assert cr.regra_para("bota pra rodar") is None and cn._mesma_frase("qual o meu time")


def test_desfaz_a_correcao_e_o_pedido_feito_junto(feitos, monkeypatch):
    diz("toca beber água amanhã às 9h")
    diz("não era pra tocar música, era pra criar lembrete")
    from services import lembretes
    assert "beber água" in lembretes.listar()
    assert "não é mais" in diz("desfaz") and "beber água" not in lembretes.listar() and cr.regras() == []


def test_desfaz_resposta_ensinada_volta_a_antiga(feitos):
    cn.aprender("qual o meu time", "Atlético", "usuario")
    cn.esperar_correcao("s", "qual o meu time")
    diz("o certo é Cruzeiro")
    assert "Desfeito" in diz("desfaz") and cn._mesma_frase("qual o meu time")["resposta"] == "Atlético"


def test_desfaz_depois_de_outro_assunto_nao_mexe_na_regra(feitos):
    diz("bota pra rodar")
    diz("era pra abrir o VS Code")
    diz("que horas são")
    diz("desfaz")
    assert cr.regra_para("bota pra rodar")


def test_limite_de_regras(feitos, monkeypatch):
    monkeypatch.setattr(cr, "MAX_REGRAS", 3)
    for i in range(5):
        cr.guardar(f"comando {i}", "abrir o VS Code")
    assert [f for _, f, _, _ in cr.regras()] == ["comando 4", "comando 3", "comando 2"]


def test_rapido_com_500_regras(feitos):
    c = cr._conn()
    c.executemany("INSERT INTO habilidades (ts, gatilho, fala, alvo, origem) VALUES (0, ?, ?, 'x', 'correcao')",
                  [(f"frase numero {i}", f"frase numero {i}") for i in range(500)])
    c.commit()
    c.close()
    cr.traduzir("aquece", "s")
    t0 = time.perf_counter()
    for _ in range(20):
        cr.traduzir("que horas são em Belo Horizonte", "s")
        cr.direto("que horas são em Belo Horizonte", "s")
    assert (time.perf_counter() - t0) / 20 < 0.03                    # ~2 ms aqui; folga para o CI


# ── prova da noite ───────────────────────────────────────────────────────────

@pytest.fixture
def pasta(tmp_path, monkeypatch):
    p = tmp_path / "provas"
    p.mkdir()
    monkeypatch.setattr(pn, "PASTA", p)
    monkeypatch.setattr(pn, "ESTADO", p / "estado.json")

    def nova(quando):
        (p / f"prova-{quando.replace(' ', '-').replace(':', '')}.json").write_text(
            json.dumps({"quando": quando, "acertos": 1, "total": 1, "casos": [{"id": "hora", "cat": "comando", "ok": True}]}))
    return nova


def test_correcao_vira_caso_e_regressao_avisa(feitos, pasta, monkeypatch):
    _ensina_dois(feitos)
    feitos.clear()
    pasta("2026-12-29 02:00:00")
    assert pn.juntar_correcoes(0) == 0
    prova = pn.provas()[-1]
    assert (prova["acertos"], prova["total"]) == (3, 3) and prova["por_categoria"]["correcao"] == "2/2"
    assert pn.avaliar(enviar=lambda t, c: pytest.fail("nao piorou")) is None
    # uma mudanca no codigo faz o pedido deixar de ser entendido
    monkeypatch.setattr(ca, "_r_abrir", lambda f: None)
    pasta("2026-12-30 02:00:00")
    assert pn.juntar_correcoes(0) == 1
    enviados = []
    texto = pn.avaliar(enviar=lambda t, c: enviados.append(c))
    assert enviados == [texto] and "correção “bota pra rodar”" in texto and "2 de 3" in texto
    assert feitos == []                                              # conferir nao executa nada


def test_correcao_nova_que_ja_falha_avisa(feitos, pasta, monkeypatch):
    pasta("2026-12-29 02:00:00")
    cr.guardar("bota pra rodar", "abrir o VS Code")
    monkeypatch.setattr(cn, "forma", lambda t: t)
    monkeypatch.setattr(cr, "forma", lambda t: t)
    pasta("2026-12-30 02:00:00")
    assert pn.juntar_correcoes(0) == 1 and "bota pra rodar" in pn.avaliar(enviar=lambda t, c: None)


def test_comando_que_passa_na_frente_da_resposta_ensinada_falha(feitos, monkeypatch):
    cn.aprender("qual o meu time", "Cruzeiro", "usuario")
    assert cn.conferir()[0]["ok"]
    monkeypatch.setattr(ca, "_r_ajuda", lambda t: {"intent": "ajuda"} if "time" in t else None)
    assert "um comando responde antes" in cn.conferir()[0]["falhas"][0]


def test_sem_prova_nova_nao_mexe_na_antiga(feitos, pasta):
    pasta("2026-12-29 02:00:00")
    cr.guardar("bota pra rodar", "abrir o VS Code")
    assert pn.juntar_correcoes(time.time() + 60) == 0 and pn.provas()[-1]["total"] == 1


def test_sessao_de_prova_nao_aprende_nem_esquece(feitos):
    cr.guardar("bota pra rodar", "abrir o VS Code")
    assert "simulado" in extras.direto("esquece essa correção", "prova-1")[0]
    assert "simulado" in extras.direto("quando eu falo modo x é abrir o Spotify", "prova-1")[0]
    assert len(cr.regras()) == 1 and extras.traduzir("bota pra rodar aí", "prova-1") == "bota pra rodar aí"


def test_resposta_ensinada_vale_sem_embedding(feitos, monkeypatch):
    cn.aprender("qual o meu time", "Cruzeiro", "usuario")
    monkeypatch.setattr(cn, "buscar", lambda p: (_ for _ in ()).throw(ConnectionError()))
    assert cn.responder("Sexta-Feira, qual é o meu time?") is None        # "é" muda a forma: fica para o embedding
    assert cn.responder("Sexta-Feira, qual o meu time?") == "Cruzeiro"


def test_desligado(feitos, monkeypatch):
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "0")
    assert extras.direto("o que você aprendeu comigo", "s") is None and pn.casos_das_correcoes() == []
