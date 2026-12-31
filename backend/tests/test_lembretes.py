"""Lembretes, timers e rotina de bom dia."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime

import pytest

from services import command_agent as ca
from services import lembretes as lb

AGORA = datetime(2026, 11, 28, 14, 0)


@pytest.fixture(autouse=True)
def _limpo():
    with lb._conn() as c:
        c.execute("DELETE FROM lembretes")
    ca._PENDENTE.clear()
    yield
    ca._PENDENTE.clear()


def _quando(frase):
    i = lb.entender(ca._norm(frase), AGORA)
    return i, datetime.fromtimestamp(i["quando"]).strftime("%d/%m %H:%M") if i and "quando" in i else None


@pytest.mark.parametrize("frase,hora,texto", [
    ("me lembra em 20 minutos de tirar o bolo", "28/11 14:20", "tirar o bolo"),
    ("Sexta-Feira, me lembra às 15h30 de ligar para o João", "28/11 15:30", "ligar para o joao"),
    ("me lembra amanhã às 9 da reunião", "29/11 09:00", "reuniao"),
    ("me avisa daqui a uma hora e meia pra buscar as crianças", "28/11 15:30", "buscar as criancas"),
    ("me lembra em meia hora de beber água", "28/11 14:30", "beber agua"),
    ("lembrete às 3 da tarde de pagar o boleto", "28/11 15:00", "pagar o boleto"),
    ("me lembra às 8 da noite de tomar o remédio", "28/11 20:00", "tomar o remedio"),
    ("me lembra em 1 hora e 15 minutos de sair", "28/11 15:15", "sair"),
])
def test_lembrete(frase, hora, texto):
    i, h = _quando(frase)
    assert (i["intent"], h, i["texto"]) == ("lembrete_criar", hora, texto)


@pytest.mark.parametrize("frase,hora,texto", [            # AGORA = sabado, 28/11, 14h
    ("me lembra de pagar a conta na sexta-feira às 9h", "04/12 09:00", "pagar a conta"),
    ("Sexta-feira, me lembra de pagar a conta na sexta-feira às 9h", "04/12 09:00", "pagar a conta"),
    ("me lembra na quarta às 9h de pagar a conta", "02/12 09:00", "pagar a conta"),
    ("me lembra de ligar pro João segunda que vem às 10h", "30/11 10:00", "ligar pro joao"),
    ("me lembra de estudar SQL na próxima terça às 19h", "01/12 19:00", "estudar sql"),
    ("me lembra sábado às 16h de lavar o carro", "28/11 16:00", "lavar o carro"),
    ("me lembra sábado às 9h de lavar o carro", "05/12 09:00", "lavar o carro"),
    ("me lembra dia 5 às 9h de pagar o aluguel", "05/12 09:00", "pagar o aluguel"),
    ("me lembra dia 10/01 às 9h de renovar o seguro", "10/01 09:00", "renovar o seguro"),
    ("me lembra dia 3 de fevereiro às 9h de renovar o seguro", "03/02 09:00", "renovar o seguro"),
    ("me lembra depois de amanhã às 8h de tomar vacina", "30/11 08:00", "tomar vacina"),
    ("me lembra amanhã às 9h da prova de sexta", "29/11 09:00", "prova de sexta"),
    ("me lembra às 18h da segunda parcela", "28/11 18:00", "segunda parcela"),
    ("me lembra às 18h de comprar pão na feira", "28/11 18:00", "comprar pao na feira"),
])
def test_o_dia_dito_vale(frase, hora, texto):
    """No PC, em 31/12, "na sexta-feira as 9h" foi marcado para o mesmo dia, sem avisar."""
    i, h = _quando(frase)
    assert (i["intent"], h, i["texto"]) == ("lembrete_criar", hora, texto)


def test_dia_sem_hora_pergunta_e_guarda_o_dia(monkeypatch):
    i = lb.entender(ca._norm("me lembra de pagar a conta na quarta"), AGORA)
    assert i["intent"] == "perguntar_quando" and i["data"] == "2026-12-02" and i["texto"] == "pagar a conta"
    assert datetime.fromtimestamp(lb.quando_de("as 9", AGORA, i["data"])) == datetime(2026, 12, 2, 9)
    assert datetime.fromtimestamp(lb.quando_de("quinta as 9h", AGORA, i["data"])) == datetime(2026, 12, 3, 9)
    ca._perguntar("t-dia", {"intent": "lembrete_criar", "texto": "pagar a conta", "timer": False, "amanha": False, "dias": "",
                            "data": "2099-12-02"}, "?")
    r = ca.entender("às 9h", "t-dia")
    assert datetime.fromtimestamp(r["quando"]) == datetime(2099, 12, 2, 9) and "data" not in r


def test_dia_que_ja_passou_pergunta():
    assert lb.entender(ca._norm("me lembra dia 28 às 9h de pagar a conta"), AGORA)["intent"] == "perguntar_quando"


def test_diz_o_dia_da_semana():
    base = AGORA.timestamp()
    assert lb._falar_quando(datetime(2026, 12, 2, 9).timestamp(), base) == "quarta, dia 2, às 9h"
    assert lb._falar_quando(datetime(2027, 1, 10, 9).timestamp(), base) == "dia 10/01 às 9h"


def test_timer():
    i, h = _quando("timer de 5 minutos")
    assert h == "28/11 14:05" and i["timer"] is True


def test_pergunta_sobre_lembrete_nao_e_pedido():
    assert lb.entender("o que e um lembrete", AGORA) is None


@pytest.mark.parametrize("resposta,hora", [
    ("daqui a 2 horas", "28/11 16:00"), ("às 18h", "28/11 18:00"), ("18 horas", "28/11 18:00"),
    ("20 minutos", "28/11 14:20"), ("amanhã às 7", "29/11 07:00"), ("sexta às 9h", "04/12 09:00"), ("dia 5 às 10", "05/12 10:00"), ("às 7 da noite", "28/11 19:00"),
])
def test_resposta_ao_quando(resposta, hora):
    assert datetime.fromtimestamp(lb.quando_de(ca._norm(resposta), AGORA)).strftime("%d/%m %H:%M") == hora


def test_sem_horario_pergunta_quando_e_entende_a_resposta():
    p = ca.entender("me lembra de comprar pão", "s", usar_llm=False)
    assert p == {"intent": "perguntar", "texto": "Quando devo lembrar o senhor de comprar pão?"}
    i = ca.entender("daqui a 2 horas", "s", usar_llm=False)
    assert i["intent"] == "lembrete_criar" and i["texto"] == "comprar pão"


def test_criar_listar_cancelar():
    agora = time.time()
    assert "tirar o bolo" in lb.criar("tirar o bolo", agora + 1200)
    lb.criar("ligar para o joao", agora + 7200)
    lista = lb.listar()
    assert lista.startswith("O senhor tem 2 lembretes") and "tirar o bolo" in lista
    assert lb.cancelar("bolo") == "Cancelei o lembrete de tirar o bolo."
    assert lb.listar().startswith("O senhor tem 1 lembrete:")
    assert lb.cancelar(None, todos=True) == "Cancelei o lembrete de ligar para o joao."
    assert lb.listar() == "O senhor não tem lembretes marcados."


def test_disparo_na_hora_e_atrasado():
    falado = []

    async def falar(m):
        falado.append(m)

    agora = time.time()
    lb.criar("tirar o bolo", agora - 1)            # venceu agora
    lb.criar("reuniao", agora - 3600)              # venceu com o PC desligado
    lb.criar("futuro", agora + 3600)

    async def uma_volta():
        t = asyncio.create_task(lb.laco(falar))
        await asyncio.sleep(0.2)
        t.cancel()
    asyncio.run(uma_volta())
    assert any(m == "Senhor, lembrete: tirar o bolo." for m in falado)
    assert any("atrasado" in m and "reuniao" in m for m in falado)
    assert not any("futuro" in m for m in falado)
    assert lb.vencidos() == []                     # nao repete


def test_rotina_bom_dia(monkeypatch):
    from services import info_tempo_real as info
    monkeypatch.setattr(info, "clima", lambda c, dia=0: "Em Ibirité, agora faz 22 graus, céu limpo.")
    monkeypatch.setattr(info, "manchetes", lambda tema="", n=3: ("", [{"titulo": "Notícia X.", "link": ""}]))
    lb.criar("reuniao", time.time() + 60)
    assert ca.entender("bom dia jarvis", "r", usar_llm=False) == {"intent": "rotina", "tipo": "manha"}
    r = ca.executar({"intent": "rotina", "tipo": "manha"})
    assert r.startswith("Bom dia, senhor") and "22 graus" in r and "reuniao" in r and "Notícia X" in r
    assert r.endswith("Quer uma música para começar o dia?")


def test_bom_dia_sim_toca_playlist():
    ca.entender("bom dia", "m", usar_llm=False)
    assert ca.entender("sim, pode", "m", usar_llm=False) == {
        "intent": "tocar", "busca": "bom dia", "plataforma": None, "tipo": "playlist"}


def test_bom_dia_nao():
    ca.entender("bom dia", "n", usar_llm=False)
    assert ca.entender("não, obrigado", "n", usar_llm=False) == {"intent": "cancelado"}


def test_texto_do_lembrete_guarda_acento():
    i = ca.entender("me lembra às 20h de comprar pão", "ac", usar_llm=False)
    assert i["texto"] == "comprar pão"
    p = ca.entender("me lembra de ligar pra Lúcia", "ac2", usar_llm=False)
    assert p["texto"] == "Quando devo lembrar o senhor de ligar pra lúcia?"
    lb.criar("comprar pão", time.time() + 600)
    assert lb.cancelar("pao") == "Cancelei o lembrete de comprar pão."


# ── Rotina: lembretes que repetem ─────────────────────────────────────────────
# AGORA = sabado 28/11/2026 14:00

@pytest.mark.parametrize("frase,texto,dias", [
    ("me lembra de estudar inglês todo dia às 15h", "estudar ingles", "0123456"),
    ("me lembra de ir pra academia de segunda a sexta às 19h", "ir pra academia", "01234"),
    ("me lembra de estudar engenharia de software toda segunda, quarta e sexta às 9h",
     "estudar engenharia de software", "024"),
    ("me lembra de treinar perna toda terça e quinta às 7", "treinar perna", "13"),
    ("me lembra de descansar nos fins de semana às 10", "descansar", "56"),
    ("me lembra de revisar os cards nos dias úteis às 8h", "revisar os cards", "01234"),
    ("me lembra de pagar o boleto às 15h", "pagar o boleto", ""),
    ("me lembra de sempre trancar a porta às 22h", "sempre trancar a porta", ""),
])
def test_repeticao_entendida(frase, texto, dias):
    i = lb.entender(ca._norm(frase), AGORA)
    assert (i["intent"], i["texto"], i["dias"]) == ("lembrete_criar", texto, dias)


def test_repeticao_usa_a_hora_dita():
    # "as 7" num lembrete que repete e 7h, nao 19h por ja ter passado hoje
    i = lb.entender(ca._norm("me lembra de correr todo dia às 7"), AGORA)
    assert datetime.fromtimestamp(i["quando"]).hour == 7


def test_repeticao_sem_hora_pergunta_e_guarda_os_dias():
    p = ca.entender("me lembra todo dia de beber água", "rep", usar_llm=False)
    assert p["texto"] == "Quando devo lembrar o senhor de beber água?"
    i = ca.entender("às 10h", "rep", usar_llm=False)
    assert i["intent"] == "lembrete_criar" and i["dias"] == "0123456"


def test_criar_repetido_cai_no_proximo_dia_certo_e_reagenda():
    sab = datetime(2026, 11, 28, 19, 0).timestamp()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(lb.time, "time", lambda: datetime(2026, 11, 28, 14, 0).timestamp())
        r = lb.criar("academia", sab, dias="01234")
    assert r == "Certo. Vou lembrar o senhor de academia de segunda a sexta às 19h."
    seg = datetime(2026, 11, 30, 19, 0)
    with lb._conn() as c:
        assert c.execute("SELECT quando FROM lembretes").fetchone()[0] == seg.timestamp()
    # dispara na segunda e vai para a terca, sem sair da lista
    assert [t for _, t, _ in lb.vencidos(seg.timestamp() + 2)] == ["academia"]
    with lb._conn() as c:
        q, feito = c.execute("SELECT quando, feito FROM lembretes").fetchone()
    assert (datetime.fromtimestamp(q), feito) == (datetime(2026, 12, 1, 19, 0), 0)
    assert lb.vencidos(seg.timestamp() + 60) == []


def test_repetido_vencido_com_pc_desligado_nao_avisa_atrasado():
    seg = datetime(2026, 11, 30, 19, 0).timestamp()
    with lb._conn() as c:
        c.execute("INSERT INTO lembretes (texto, quando, criado, dias) VALUES ('academia', ?, 0, '01234')", (seg,))
    assert lb.vencidos(seg + 5 * 3600) == []          # religou meia-noite: pula
    with lb._conn() as c:
        q = c.execute("SELECT quando FROM lembretes").fetchone()[0]
    assert datetime.fromtimestamp(q) == datetime(2026, 12, 1, 19, 0)


def test_listar_e_cancelar_repetido():
    lb.criar("estudar inglês", time.time() + 3600, dias="0123456")
    assert "estudar inglês todo dia às" in lb.listar()
    assert lb.cancelar("ingles") == "Cancelei o lembrete de estudar inglês."
    assert lb.listar() == "O senhor não tem lembretes marcados."


def test_rotina_de_hoje():
    seg = datetime(2026, 11, 30, 16, 0)                # segunda, 16h
    with lb._conn() as c:
        c.executemany("INSERT INTO lembretes (texto, quando, criado, feito, dias) VALUES (?, ?, 0, ?, ?)", [
            ("academia", datetime(2026, 11, 30, 19, 0).timestamp(), 0, "01234"),
            ("inglês", datetime(2026, 12, 1, 15, 0).timestamp(), 0, "0123456"),   # ja disparou hoje
            ("engenharia", datetime(2026, 12, 1, 9, 0).timestamp(), 0, "13"),     # nao e dia
            ("dentista", datetime(2026, 11, 30, 10, 30).timestamp(), 1, ""),
            ("amanhã", datetime(2026, 12, 1, 8, 0).timestamp(), 0, ""),
        ])
    assert lb.rotina_de_hoje(seg) == ("Hoje o senhor tem: dentista às 10h30 (já passou); "
                                      "inglês às 15h (já passou); academia às 19h.")
    with lb._conn() as c:
        c.execute("DELETE FROM lembretes")
    assert lb.rotina_de_hoje(seg).startswith("Hoje não há nada marcado")


@pytest.mark.parametrize("frase,esperado", [
    ("qual a minha rotina hoje", {}), ("o que eu tenho hoje", {}), ("minha agenda", {}),
    ("jarvis, como está minha rotina?", {}), ("agenda de hoje", {}),
    # do log: caiu no modelo, que inventou uma rotina ("acordar as 6:00 AM...")
    ("Javis, qual que é a minha rotina de segunda à sexta?", {"dia": "semana", "dias": "01234"}),
    ("qual minha rotina da semana", {"dia": "semana", "dias": "0123456"}),
    ("o que eu tenho amanhã", {"dia": "amanha"}),
    ("como é minha agenda de terça", {"dia": "1"}),
    ("o que eu tenho na quarta", {"dia": "2"}),
    # caia no modelo, que respondia "preciso saber o que voce tem..."
    ("o que eu vou estudar amanhã", {"dia": "amanha"}),
    ("o que eu tenho que estudar hoje", {}),
    ("qual o meu estudo de amanhã", {"dia": "amanha"}),
])
def test_pergunta_da_rotina(frase, esperado):
    assert ca.entender(frase, "rh", usar_llm=False) == {"intent": "lembrete_hoje", **esperado}


@pytest.mark.parametrize("frase", ["cria uma rotina de estudos pra mim", "minha rotina está boa? sugere melhorias",
                                   "monta minha agenda da semana", "o que eu tenho que fazer pra aprender inglês",
                                   "cria um plano do que eu vou estudar"])
def test_pedido_de_criar_rotina_nao_e_pergunta(frase):
    assert lb.pergunta_da_rotina(ca._norm(frase)) is None


def _semana():
    seg9 = datetime(2026, 11, 30, 9, 0).timestamp()
    for d, tema in enumerate(["SQL", "APIs", "Docker"]):
        lb.criar(f"estudar engenharia: {tema}", seg9, dias=str(d))
    lb.criar("aula de inglês", datetime(2026, 11, 30, 15, 0).timestamp(), dias="01234")
    lb.criar("academia", datetime(2026, 11, 30, 19, 0).timestamp(), dias="01234")
    lb.criar("revisão da semana", datetime(2026, 11, 30, 10, 0).timestamp(), dias="5")
    lb.criar("dentista", time.time() + 3600)               # de uma vez so: nao entra na semana


def test_rotina_da_semana():
    _semana()
    assert lb.rotina_da_semana("01234") == (
        "Às 9h, estudar engenharia: segunda, SQL; terça, APIs; quarta, Docker. "
        "De segunda a sexta: aula de inglês às 15h; academia às 19h.")
    assert lb.rotina_da_semana().endswith("Todo sábado: revisão da semana às 10h.")


def test_rotina_de_um_dia_e_da_semana_pelo_comando(monkeypatch):
    class Sexta(datetime):                            # "hoje" fixo: sexta 27/11/2026 12h
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 27, 12, 0)
    monkeypatch.setattr(ca, "datetime", Sexta)
    monkeypatch.setattr(lb, "datetime", Sexta)
    _semana()
    r = ca.executar({"intent": "lembrete_hoje", "dia": "1"})
    assert r == "Na terça o senhor tem: estudar engenharia: APIs às 9h; aula de inglês às 15h; academia às 19h."
    assert ca.executar({"intent": "lembrete_hoje", "dia": "semana", "dias": "56"}) == (
        "Todo sábado: revisão da semana às 10h.")
    assert ca.executar({"intent": "lembrete_hoje", "dia": "6"}).startswith("No domingo não há nada marcado")


def test_banco_antigo_ganha_a_coluna_dias(tmp_path, monkeypatch):
    import sqlite3
    db = tmp_path / "velho.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE lembretes (id INTEGER PRIMARY KEY AUTOINCREMENT, texto TEXT NOT NULL, "
              "quando REAL NOT NULL, criado REAL NOT NULL, feito INTEGER NOT NULL DEFAULT 0)")
    c.execute("INSERT INTO lembretes (texto, quando, criado) VALUES ('velho', 1, 0)")
    c.commit()
    c.close()
    monkeypatch.setattr(lb, "DB", db)
    assert [t for _, t, _ in lb.vencidos(10)] == ["velho"]


@pytest.mark.parametrize("dias,fala", [("0123456", "todo dia"), ("01234", "de segunda a sexta"),
                                       ("56", "nos fins de semana"), ("5", "todo sábado"), ("6", "todo domingo"),
                                       ("13", "toda terça e quinta"), ("024", "toda segunda, quarta e sexta")])
def test_fala_dos_dias(dias, fala):
    assert lb._falar_dias(dias) == fala


def test_depois_de_amanha_com_lembrete_tocando_nao_e_adiar():
    lb.marcar_disparo("beber água")
    try:
        assert lb.resposta_ao_disparo("depois de amanha as 16h me lembra de renovar o dominio") is None
        assert lb.resposta_ao_disparo("depois")["intent"] == "lembrete_adiar"
    finally:
        lb._disparado.clear()


def test_mensal_diz_o_dia():
    assert lb._falar_quando(datetime(2027, 1, 5, 9).timestamp(), dias=lb.MENSAL) == "todo dia 5 às 9h"
