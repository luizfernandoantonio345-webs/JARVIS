"""Freelas: dinheiro exato, datas, nomes parecidos e nada gravado sem ser dito."""
import csv
import time
from datetime import date, datetime

import pytest

import extras
from extras import email_agenda as ea
from extras import freelas as fr
from extras._freelas import banco as b, cadastro as cad, datas as dt, dinheiro as din
from services import agir, chat_service as cs, pilha_desfazer as pilha

HOJE = date(2026, 12, 30)                        # quarta-feira
CADASTRO = "novo freela: site da Ana, 1500 reais, metade agora, entrega dia 20/01"


@pytest.fixture(autouse=True)
def isolado(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "extras"))
    monkeypatch.setenv("JARVIS_NOTAS", str(tmp_path / "notas"))
    monkeypatch.setattr(dt, "agora", lambda: datetime(2026, 12, 30, 10, 0))
    monkeypatch.setattr(ea.correio, "conta", lambda: None)
    monkeypatch.setattr(cs, "call_llm_stream", lambda *a, **k: iter(["conversa"]))
    monkeypatch.setattr(agir, "_turno", lambda *a: {"content": "conversa"})
    for d in (fr._fichas, fr._falta, fr._espera, agir._pendentes):
        d.clear()
    pilha.limpar()


def dia(monkeypatch, *quando):
    monkeypatch.setattr(dt, "agora", lambda: datetime(*quando))


def diz(frase, s="fr"):
    return cs.coletar(cs.responder(frase, s)).get("response") or ""


def cadastra(frase=CADASTRO):
    diz(frase)
    assert "cadastrado" in diz("sim")
    return b.todos()[-1]


# ── Dinheiro ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto,certo", [
    ("r$ 1.500,00", 150000), ("R$1500", 150000), ("1500 reais", 150000), ("1.500", 150000), ("1,5 mil", 150000), ("1.5 mil", 150000),
    ("mil e quinhentos", 150000), ("dois mil e trezentos reais", 230000), ("2 mil", 200000), ("1 mil e 500", 150000), ("2k", 200000),
    ("750,50", 75050), ("750 reais e 50 centavos", 75050), ("mil reais e cinquenta centavos", 100050), ("cento e vinte e cinco reais", 12500),
    ("1.234.567,89", 123456789), ("0,29", 29), ("1,15 mil", 115000), ("quinhentos", 50000),
    ("1,500", None), ("dois tres", None), ("0", None), ("-50", None), ("20/01", None), ("50%", None), ("abc", None)])
def test_valores(texto, certo):
    assert din.centavos(texto) == certo


def test_escreve_dinheiro():
    assert din.brl(123456789) == "R$ 1.234.567,89" and din.brl(5) == "R$ 0,05" and din.falado(75050) == "750 reais e 50 centavos"
    assert all(din.centavos(din.brl(c)) == c for c in (1, 99, 100, 99999, 100000, 150000, 987654321))


@pytest.mark.parametrize("texto", ["loja 24", "dia 20", "3 parcelas", "2 mil e 3 parcelas de nada"])
def test_numero_solto_nao_vira_valor(texto):
    v = din.achar(texto)
    assert v is None or v.centavos == 200000


# ── Datas ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto,certo", [
    ("dia 20/01", date(2027, 1, 20)), ("20/01/2027", date(2027, 1, 20)), ("20/1/27", date(2027, 1, 20)), ("dia 31", date(2026, 12, 31)),
    ("dia 5", date(2027, 1, 5)), ("dia vinte e cinco de janeiro", date(2027, 1, 25)), ("primeiro de fevereiro", date(2027, 2, 1)),
    ("amanha", date(2026, 12, 31)), ("depois de amanha", date(2027, 1, 1)), ("sexta", date(2027, 1, 1)), ("quarta", HOJE),
    ("quarta que vem", date(2027, 1, 6)), ("em 10 dias", date(2027, 1, 9)), ("daqui a duas semanas", date(2027, 1, 13)),
    ("fim do mes que vem", date(2027, 1, 31)), ("29/02", date(2028, 2, 29)), ("em um mes", date(2027, 1, 30))])
def test_datas(texto, certo):
    assert dt.ler(texto, HOJE) == certo


@pytest.mark.parametrize("texto", ["31/02", "20/13", "dia 40", "20/01/2020", "ontem", "em 5 dias uteis"])
def test_datas_ruins(texto):
    with pytest.raises(dt.DataInvalida):
        dt.ler(texto, HOJE)


def test_data_passada():
    assert dt.ler("dia 28", HOJE, passado=True) == date(2026, 12, 28) and dt.ler("20/01", HOJE, passado=True) == date(2026, 1, 20)


# ── Cadastro ─────────────────────────────────────────────────────────────────

def test_cadastro_repete_confirma_e_desfaz():
    r = diz(CADASTRO)
    for x in ("Ana", "site", "R$ 1.500,00", "R$ 750,00 hoje (30/12/2026)", "R$ 750,00 na entrega", "20/01/2027", "Posso cadastrar"):
        assert x in r
    assert not b.todos()
    assert "Freela cadastrado" in diz("sim")
    f, = b.todos()
    assert (f.cliente, f.projeto, f.valor, f.entrega) == ("Ana", "site", 150000, date(2027, 1, 20))
    assert [(p.valor, p.marco) for p in f.parcelas] == [(75000, "data"), (75000, "entrega")]
    assert "Desfeito" in diz("desfaz") and not b.todos()


def test_cadastro_recusado_e_sim_repetido():
    diz(CADASTRO)
    assert "não fiz nada" in diz("não") and not b.todos()
    diz(CADASTRO)
    diz("sim")
    diz("sim")
    assert len(b.todos()) == 1


def test_ajusta_antes_do_sim():
    diz(CADASTRO)
    assert "R$ 1.800,00" in diz("não, o valor é 1800") and "R$ 900,00" in diz("o cliente é Ana Paula")
    assert "25/01/2027" in diz("entrega dia 25/01")
    diz("sim")
    f, = b.todos()
    assert (f.cliente, f.valor, f.entrega) == ("Ana Paula", 180000, date(2027, 1, 25))


def test_mudou_de_assunto_o_sim_nao_vale():
    diz(CADASTRO)
    diz("que horas são?")
    diz("sim")
    assert not b.todos() and not fr._fichas


def test_pergunta_o_que_falta():
    assert "valor" in diz("novo freela: site da Ana")
    assert "R$ 1.500,00" in diz("mil e quinhentos")
    fr._fichas.clear()
    assert "De quem" in diz("novo freela: site, 1500 reais")
    assert "Carlos" in diz("do Carlos")
    fr._fichas.clear()
    assert "Me diga o projeto" in diz("cadastra um freela")


@pytest.mark.parametrize("frase,cliente,projeto,valor,partes", [
    ("novo freela da Ana: loja virtual, R$ 3.000,00, em 3x, entrega em 30 dias", "Ana", "loja virtual", 300000, [100000] * 3),
    ("cadastra um freela: sistema de RH do Restaurante Bom de Garfo, 2 mil, 500 de entrada, prazo dia 15/02", "Restaurante Bom de Garfo", "sistema de RH", 200000, [50000, 150000]),
    ("novo freela: landing page pra João, 1501 reais, metade agora e metade na entrega", "João", "landing page", 150100, [75050, 75050]),
    ("novo freela: logo da ana, 100,01, metade agora, metade na entrega", "Ana", "logo", 10001, [5000, 5001]),
    ("fechei um freela com a Ana: site, 1,5 mil, 30% agora, resto dia 10/02", "Ana", "site", 150000, [45000, 105000]),
    ("novo freela, app da Bia, mil reais, à vista", "Bia", "app", 100000, [100000]),
    ("novo freela: site da Ana 1500 reais", "Ana", "site", 150000, [150000])])
def test_formas_de_cadastrar(frase, cliente, projeto, valor, partes):
    f = cad.novo(frase)
    assert (f.cliente, f.projeto, f.valor) == (cliente, projeto, valor)
    ps = [p.valor for p in cad.parcelas(f)]
    assert ps == partes and sum(ps) == valor


def test_parcelas_mensais_e_soma_errada():
    f = cad.novo("novo freela: site da Ana, 1000 reais, em 3 vezes todo dia 31")
    assert [p.vence for p in cad.parcelas(f)] == [date(2026, 12, 31), date(2027, 1, 31), date(2027, 2, 28)]
    assert sum(p.valor for p in cad.parcelas(f)) == 100000
    f = cad.novo("peguei um freela: sistema da Gabriela, 3 mil em 3x de 1000 todo dia 10")
    assert f.valor == 300000 and not f.escopo and not f.erro
    assert "Posso cadastrar" in diz("novo freela: site da Ana, 3 mil em 3x de 1000") and "total dito" in diz("novo freela: site da Ana, 3 mil em 3x de 900")
    assert "somam mais" in diz("novo freela: site da Ana, valor 1000 reais, 800 agora, 500 na entrega")


def test_ja_pago_escopo_e_data_que_ja_passou():
    r = diz("novo freela: site da Ana, 1500 reais, metade já paga, entrega dia 20/12, com login e agenda")
    assert "Já recebido: R$ 750,00" in r and "20/12/2027" in r and "já passou" in r and "login e agenda" in r
    diz("sim")
    assert b.todos()[0].saldo == 75000
    assert "não existe" in diz("novo freela: site da Bia, 500 reais, entrega dia 31/02")


@pytest.mark.parametrize("frase", [
    "como conseguir um novo freela", "novo freela caiu do céu hoje", "quero pegar mais freelas", "o que é freela", "peguei um freela ontem",
    "tenho um freela pra terminar", "como cobrar um freela", "quanto cobrar por um site", "novo freela, que bom"])
def test_nao_e_cadastro(frase):
    cadastra()
    assert extras.direto(frase, "x") is None


# ── Pagamentos ───────────────────────────────────────────────────────────────

def test_pagou_e_desfaz():
    cadastra()
    r = diz("a Ana pagou 750")
    assert "R$ 750,00 de Ana" in r and "Falta receber R$ 750,00" in r and b.todos()[0].saldo == 75000
    assert "Desfeito" in diz("desfaz") and b.todos()[0].saldo == 150000


@pytest.mark.parametrize("frase,saldo", [
    ("a Ana me pagou R$ 750,00 ontem", 75000), ("Sexta-Feira, a Ana fez um pix de 300 reais", 120000), ("recebi 500 da Ana", 100000),
    ("a Ana pagou tudo", 0), ("a Ana pagou a primeira parcela", 75000), ("a Ana pagou metade", 75000), ("a Anna pagou 750 do site", 75000),
    ("a Ana transferiu mil e duzentos pra mim no pix", 30000), ("a Ana pagou 2 parcelas", 0), ("recebi 100 reais da Ana dia 28", 140000)])
def test_formas_de_pagar(frase, saldo):
    cadastra()
    assert "registrado" in diz(frase)
    assert b.todos()[0].saldo == saldo


@pytest.mark.parametrize("frase", [
    "a Ana pagou o almoço", "a Ana pagou 50 reais no almoço", "a Ana pagou 30 reais de uber", "a Anabela pagou 750", "eu paguei 750 pra Ana",
    "a Ana mandou 3 mensagens", "a Ana não pagou 750", "se a Ana pagou 750 eu compro", "o João pagou 750", "a Ana pagou a conta de luz",
    "recebi 50 mensagens da Ana", "recebi uma mensagem da Ana", "a Ana mandou 200 fotos", "terminei com a Ana", "terminei o namoro da Ana",
    "terminei a Ana", "faz uma proposta de casamento pra Ana Maria", "o que é cobrança?", "quanto a Ana pagou no carro?"])
def test_falso_positivo(frase):
    cadastra()
    assert extras.direto(frase, "x") is None and not b.todos()[0].pagos


def test_nomes_parecidos():
    cadastra()
    cadastra("novo freela: app da Anabela, 900 reais")
    diz("a Ana pagou 100 reais")
    ana, bela = b.todos()
    assert ana.pago == 10000 and bela.pago == 0
    diz("a Anabela pagou 200 reais")
    assert b.todos()[1].pago == 20000 and b.todos()[0].pago == 10000


def test_dois_da_mesma_cliente_pergunta_qual():
    cadastra()
    cadastra("novo freela: logo da Ana, 300 reais")
    assert "Qual deles" in diz("a Ana pagou 100 reais") and not any(f.pago for f in b.todos())
    assert "logo" in diz("o segundo") and b.todos()[1].pago == 10000
    diz("a Ana pagou 200 do site")
    assert b.todos()[0].pago == 20000
    diz("a Ana pagou 50 reais")
    assert "logo" in diz("logo") and b.todos()[1].pago == 15000


def test_pagou_sem_dizer_quanto_a_mais_ou_repetido():
    cadastra()
    assert "Quanto" in diz("a Ana pagou")
    assert "R$ 750,00 de Ana" in diz("750")
    assert "já anotei" in diz("a Ana pagou 750") and b.todos()[0].pago == 75000
    diz("não")
    assert "só devia" in diz("a Ana pagou 2 mil reais") and b.todos()[0].pago == 75000
    diz("sim")
    assert b.todos()[0].pago == 275000 and b.todos()[0].saldo == 0


# ── Perguntas ────────────────────────────────────────────────────────────────

def test_perguntas(monkeypatch):
    assert "Nenhum freela cadastrado" in diz("quanto tenho a receber?")
    cadastra()
    cadastra("novo freela: app do Beto, 900 reais, entrega amanhã")
    diz("a Ana pagou 250 reais")
    assert "R$ 2.150,00" in diz("quanto tenho a receber?")
    assert "R$ 250,00" in diz("quanto recebi esse mês?") and "Nenhum pagamento" in diz("quanto recebi mês passado?")
    assert "Nenhum freela com a entrega atrasada" in diz("quais freelas estão atrasados?")
    dia(monkeypatch, 2027, 1, 2, 10)
    r = diz("quais freelas estão atrasados?")
    assert "app de Beto" in r and "há 2 dias" in r and "Ana" not in r
    r = diz("quem está me devendo?")
    atrasados, prazo = r.split("Ainda no prazo")
    assert "Ana: R$ 500,00" in atrasados and "Beto: R$ 900,00" in atrasados and "Ana: R$ 750,00" in prazo
    assert "R$ 250,00" in diz("quanto recebi em dezembro?") and "Nenhum pagamento" in diz("quanto recebi esse mês?")
    assert "R$ 1.250,00" in diz("quanto a Ana me deve?") and "site" in diz("quais são meus freelas?")


@pytest.mark.parametrize("frase", ["quem está me devendo uma visita?", "quanto tenho a receber de férias?", "quanto ganhei esse mês?",
                                   "quem descobriu o Brasil?", "quanto o Brasil deve?", "como está o tempo hoje?", "qual o prazo do imposto de renda?"])
def test_pergunta_que_nao_e_daqui(frase):
    cadastra()
    assert extras.direto(frase, "x") is None


# ── Mudancas ─────────────────────────────────────────────────────────────────

def test_muda_entrega_termina_e_desfaz():
    cadastra()
    assert "25/01/2027" in diz("muda a entrega da Ana pro dia 25")
    assert "R$ 750,00 vencem" not in diz("adia a entrega da Ana em uma semana") and b.todos()[0].entrega == date(2027, 2, 1)
    diz("desfaz")
    diz("desfaz")
    assert b.todos()[0].entrega == date(2027, 1, 20)
    assert "Não mudei" in diz("muda a entrega da Ana pro dia 31/02")
    assert "Terminado" in diz("terminei o freela da Ana") and b.todos()[0].estado == "terminado"
    assert "já estava terminado" in diz("terminei o site da Ana")
    assert "Desfeito" in diz("desfaz") and b.todos()[0].estado == "aberto"


def test_cancelar_so_com_sim():
    cadastra()
    assert "Cancelo" in diz("cancela o freela da Ana") and b.todos()
    diz("não")
    assert b.todos()
    diz("cancela o freela da Ana")
    diz("sim")
    assert not b.todos()
    diz("desfaz")
    assert b.todos()


def test_freela_que_nao_existe():
    cadastra()
    assert "Não achei esse freela" in diz("terminei o freela do Carlos")
    assert extras.direto("muda a entrega do Carlos pro dia 25", "x") is None


def test_desfazer_cadastro_com_pagamento_posterior():
    cadastra()
    i = b.todos()[0].id
    diz("a Ana pagou 100 reais")
    with pytest.raises(RuntimeError):
        b.descriar(i, 0)


# ── Avisos ───────────────────────────────────────────────────────────────────

def test_avisa_uma_vez_em_cada_marco(monkeypatch):
    ditos, ouvem = [], [False]
    monkeypatch.setattr(extras, "avisar", lambda t: ouvem[0] and not ditos.append(t))
    cadastra()
    assert fr.verificar() == 0                   # a parcela de hoje acabou de ser dita
    diz("a Ana pagou 750")
    dia(monkeypatch, 2027, 1, 17, 7)
    ouvem[0] = True
    assert fr.verificar() == 0                   # cedo demais
    dia(monkeypatch, 2027, 1, 17, 9)
    ouvem[0] = False
    assert fr.verificar() == 0                   # ninguem ouviu: tenta de novo
    ouvem[0] = True
    assert fr.verificar() == 2 and "em 3 dias" in ditos[-1] and "750 reais" in ditos[-1]
    assert fr.verificar() == 0
    dia(monkeypatch, 2027, 1, 18, 9)
    assert fr.verificar() == 0
    dia(monkeypatch, 2027, 1, 19, 9)
    assert fr.verificar() == 2 and "amanhã" in ditos[-1]
    dia(monkeypatch, 2027, 1, 20, 9)
    assert fr.verificar() == 2 and "hoje" in ditos[-1] and fr.verificar() == 0
    dia(monkeypatch, 2027, 1, 21, 9)
    assert fr.verificar() == 0


def test_pc_desligado_no_terceiro_dia_e_terminado_nao_avisa(monkeypatch):
    ditos = []
    monkeypatch.setattr(extras, "avisar", lambda t: not ditos.append(t))
    cadastra("novo freela: site da Ana, 1500 reais, entrega dia 20/01")
    dia(monkeypatch, 2027, 1, 18, 9)
    fr.verificar()
    assert "em 2 dias" in ditos[0]
    diz("a Ana pagou tudo")
    diz("terminei o freela da Ana")
    dia(monkeypatch, 2027, 1, 19, 9)
    assert fr.verificar() == 0


# ── Proposta, cobranca, planilha ─────────────────────────────────────────────

def test_proposta_so_com_o_informado(tmp_path):
    cadastra()
    assert "Proposta gravada" in diz("faz a proposta pro site da Ana")
    p, = (tmp_path / "notas" / "Propostas").glob("*.md")
    t = p.read_text(encoding="utf-8")
    assert "R$ 1.500,00" in t and "20/01/2027" in t and "R$ 750,00 na entrega" in t
    assert "[preencher: o que está incluído]" in t and "[preencher: quantas]" in t
    diz("o escopo da Ana é login, agenda e relatórios")
    diz("faz a proposta pro site da Ana")
    assert len(list(p.parent.glob("*.md"))) == 2 and p.read_text(encoding="utf-8") == t
    nova = next(x for x in p.parent.glob("*.md") if x != p)
    assert "- Relatórios" in nova.read_text(encoding="utf-8")
    diz("desfaz")
    assert not nova.exists() and p.exists()
    assert "Cadastre primeiro" in diz("faz a proposta pro site do Carlos")


def test_cobranca_em_dois_tons(monkeypatch):
    cadastra()
    diz("a Ana pagou 250 reais")
    dia(monkeypatch, 2027, 1, 9, 10)
    r = diz("escreve a cobrança da Ana")
    assert "Tom gentil" in r and "Tom firme" in r and r.count("R$ 500,00") == 2 and "30/12/2026" in r and "há 10 dias" in r and "Não enviei nada" in r
    diz("a Ana pagou tudo")
    assert "Não há o que cobrar" in diz("escreve a cobrança da Ana")


@pytest.mark.parametrize("frase", ["manda a cobrança da Ana", "manda a cobrança da Ana por e-mail"])
def test_cobranca_por_email_so_com_o_sim(monkeypatch, frase):
    enviados = []
    monkeypatch.setattr(ea.correio, "conta", lambda: type("C", (), {"endereco": "eu@x.com"})())
    monkeypatch.setattr(ea.correio, "enviar", lambda *a: enviados.append(a) or "x")
    ea.guardar_contato("Ana", "ana@x.com")
    cadastra()
    assert "manda a cobrança de Ana" in diz("escreve a cobrança da Ana")
    r = diz(frase)
    assert "ana@x.com" in r and "R$ 750,00" in r and "Posso enviar" in r and not enviados
    diz("sim")
    assert len(enviados) == 1 and enviados[0][0] == "ana@x.com"


def test_exporta_csv(tmp_path):
    cadastra()
    b.criar("=cmd()", "x", 100, None, "", [b.Parcela(100, "indefinido")])
    assert "2 freelas em" in diz("exporta meus freelas em csv")
    p, = (tmp_path / "notas").glob("*.csv")
    linhas = list(csv.reader(p.read_text(encoding="utf-8-sig").splitlines(), delimiter=";"))
    assert linhas[1][:4] == ["Ana", "site", "aberto", "1500,00"] and linhas[2][0] == "'=cmd()"


# ── Limites ──────────────────────────────────────────────────────────────────

def test_prova_nao_mexe_e_modelo_nao_ve_as_ferramentas():
    from services import ferramentas as fx
    assert extras.direto(CADASTRO, "prova-1") is None and not fr._fichas
    assert not [f.nome for f in fx.especiais("novo freela, a Ana pagou 750, cobrança e proposta") if f.nome.startswith("freela")]


def test_rapido():
    cadastra()
    frases = [CADASTRO + " " + "e mais coisas, " * 40, "um dois tres quatro cinco " * 30 + "pagou", "a " * 400 + "pagou", "recebi " + "da ana " * 40,
              "1 " * 450 + "freela", "novo freela: " + "mil e cem " * 90]
    for f in frases:
        t0 = time.perf_counter()
        extras._chamar(fr, fr.direto, f, "rapido")
        assert time.perf_counter() - t0 < 0.25, f[:40]
    t0 = time.perf_counter()
    for _ in range(200):
        fr.direto("me explica como funciona a memória do computador", "rapido")
    assert (time.perf_counter() - t0) / 200 < 0.005
