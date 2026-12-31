"""Rotinas criadas falando: entender, separar de lembrete, rodar uma vez, sim, falhas."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta

import pytest

import extras
from extras import rotinas as rt
from extras._rotinas import fala, fazer, guarda
from services import agir, chat_service as cs, command_agent as ca, ferramentas as fx, lembretes as lb

SEG8 = datetime(2027, 1, 4, 8, 0)            # segunda-feira


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """Sexta-Feira inteira, com o PC trocado por uma lista e o relogio na mao."""
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "x"))
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "1")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    monkeypatch.setattr(lb, "DB", tmp_path / "lembretes.db")
    monkeypatch.setattr(extras, "_modulos", [rt])
    monkeypatch.setattr(extras, "_falhas", {})
    monkeypatch.setattr(ca, "_DESFAZER", None)
    ca._PENDENTE.clear()
    agir._pendentes.clear()
    rt._esperando.clear()

    class PC:
        feitos: list = []
        avisos: list = []
        quebrado = False
        hora = (SEG8 - timedelta(days=3)).timestamp()

        def em(self, quando: datetime):
            self.hora = quando.timestamp()
            rt._rodar_e_contar(rt.conferir_hora())
    p = PC()
    p.feitos, p.avisos = [], []
    monkeypatch.setattr(guarda, "relogio", lambda: p.hora)
    monkeypatch.setattr(extras, "avisar", lambda t: p.avisos.append(t) or True)
    real = ca.executar

    def executar(i):
        if i["intent"] in ("abrir", "tocar", "midia", "volume"):
            if p.quebrado:
                return "Não consegui fazer isso, senhor."
            p.feitos.append(i.get("alvo") or i.get("busca") or i["intent"])
            return f"Abrindo {p.feitos[-1]}, senhor."
        return real(i)
    monkeypatch.setattr(ca, "executar", executar)
    monkeypatch.setattr(cs, "call_llm_stream", lambda m, **k: iter(["Conversa normal."]))
    monkeypatch.setattr(agir, "_turno", lambda *a: {"content": "Conversa normal."})
    yield p
    assert extras._falhas == {}


def diz(texto, sessao="s"):
    return cs.coletar(cs.eventos(texto, sessao))["response"]


def cria(texto):
    assert "Posso salvar a rotina" in diz(texto)
    assert "Rotina salva" in diz("sim")
    return guarda.todas()[-1]


# ── entender ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("frase, hora, dias, pedidos", [
    ("todo dia útil às 8h, abre o VS Code e me diz a agenda", "08:00", "01234", ["abre o VS Code", "me diz a agenda"]),
    ("Sexta-Feira, todo dia às 8h abre o VS Code.", "08:00", "0123456", ["abre o VS Code"]),
    ("abre o VS Code todo dia às 8h", "08:00", "0123456", ["abre o VS Code"]),
    ("às 7h30 de segunda a sexta me fala a previsão e as notícias", "07:30", "01234", ["me fala a previsão", "me fala as notícias"]),
    ("toda terça e quinta às 8 da noite toca Jorge e Mateus", "20:00", "13", ["toca Jorge e Mateus"]),
    ("toda noite às 10 pausa a música", "22:00", "0123456", ["pausa a música"]),
    ("todos os dias menos domingo às oito e meia abre o Spotify e toca lo-fi", "08:30", "012345", ["abre o Spotify e toca lo-fi"]),
    ("quero que todo dia às 9 horas da noite você abra o YouTube", "21:00", "0123456", ["abre o YouTube"]),
    ("você pode abrir o VS Code e o Spotify todo dia às 8h?", "08:00", "0123456", ["abre o VS Code", "abre o Spotify"]),
    ("abre o VS Code todo dia às 8h e me diz a agenda", "08:00", "0123456", ["abre o VS Code", "me diz a agenda"]),
    ("todo dia às 8h me lembra de beber água e abre o VS Code", "08:00", "0123456", ["me lembra de beber água", "abre o VS Code"]),
    ("cria uma rotina chamada estudo: todo dia às 19h, abre o VS Code", "19:00", "0123456", ["abre o VS Code"]),
    ("Sexta-Feira, cria uma rotina da manhã às 7h de segunda a sexta: abre o VS Code e toca lo-fi", "07:00", "01234", ["abre o VS Code", "toca lo-fi"]),
    ("todo dia às 8h, quais são as minhas tarefas?", "08:00", "0123456", ["quais são as minhas tarefas"]),
    ("cria uma rotina para abrir o VS Code e me dizer o clima de segunda a sexta às 8h", "08:00", "01234", ["abre o VS Code", "me diz o clima"]),
])
def test_entende(pc, frase, hora, dias, pedidos):
    r = fala.ler(frase)
    assert r and not r.erro and (r.hora, r.dias, r.pedidos) == (hora, dias, pedidos)


@pytest.mark.parametrize("frase", [
    "me lembra de abrir o VS Code às 8h", "me lembra de abrir o VS Code todo dia às 8h", "todo dia às 8h me lembra de abrir o VS Code",
    "me lembra todo dia às 8h de abrir o VS Code", "me lembra de abrir o VS Code e tocar música todo dia às 8h",
    "me avisa todo dia às 8h que é hora de abrir o VS Code", "todo dia às 8h me avisa de tomar o remédio",
    "coloca um alarme todo dia às 7h", "cria um lembrete de segunda a sexta às 19h da academia", "não me deixa esquecer de abrir o cofre todo dia às 8h",
    "me lembra que o VS Code abre todo dia às 8h", "me lembra de estudar inglês todo dia às 15h",
])
def test_lembrete_nao_vira_rotina(pc, frase):
    assert fala.ler(frase) is None and fala.atalho(frase) is None
    assert "Posso salvar a rotina" not in diz(frase)


@pytest.mark.parametrize("frase", [
    "todo dia às 8h eu abro o VS Code", "a padaria abre todo dia às 8h", "todo dia às 8h abre a padaria aqui da rua", "todo dia às 8h passa o ônibus aqui",
    "abre o VS Code", "abre o VS Code às 8h", "o que acontece quando eu ligar o PC?", "como faço para abrir o VS Code todo dia às 8h?",
    "todo dia às 7h toca o sino da igreja", "não abre o VS Code todo dia às 8h", "qual a minha rotina hoje", "cria uma rotina de estudos pra mim",
    "monta uma rotina de treino de segunda a sexta", "minha rotina de sono está ruim", "eu trabalho de segunda a sexta às 8h e estudo à noite",
    "quando eu ligo o PC ele trava", "marca academia toda segunda às 19h", "todo dia é a mesma coisa", "muda a rotina de treino para algo mais leve",
    "por que todo dia às 8h abre uma janela estranha?", "todo dia às 8h abre a loja?", "para a música", "me conta uma história de todo dia",
])
def test_conversa_nao_vira_rotina(pc, frase):
    assert rt.direto(frase, "s") is None and rt.traduzir(frase, "s") is None and not guarda.todas()


def test_rapido_em_toda_mensagem(pc):
    longa = "todo dia às 8h eu " + "abro o arquivo e leio, " * 20
    t = time.perf_counter()
    for f in ("bom dia, tudo bem?", "todo dia é difícil acordar cedo", longa[:480]) * 20:
        rt.traduzir(f, "s"), rt.direto(f, "s")
    assert (time.perf_counter() - t) / 60 < 0.02


# ── criar ────────────────────────────────────────────────────────────────────

def test_so_salva_com_sim(pc):
    q = diz("todo dia útil às 8h, abre o VS Code e me diz a agenda")
    assert "de segunda a sexta às 8h" in q and "1) abre o VS Code; 2) me diz a agenda" in q and not guarda.todas()
    assert "não fiz nada" in diz("não") and not guarda.todas()
    cria("todo dia útil às 8h, abre o VS Code e me diz a agenda")
    assert "já existe" in diz("todo dia útil às 8h, abre o VS Code e me diz a agenda")
    diz("desfaz")
    assert not guarda.todas() and not pc.feitos


@pytest.mark.parametrize("frase, parte", [
    ("todo dia às 25h abre o VS Code", "não existe"), ("todo mês às 8h abre o site do banco", "dia da semana"),
    ("a cada 2 horas abre o Spotify", "dia da semana"), ("cria uma rotina: abre o VS Code", "Em quais dias"),
    ("cria uma rotina: todo dia abre o VS Code", "A que horas"), ("todo dia às 8h toca uma música", "qual música"),
    ("todo dia às 8h apaga a rotina das 9h", "outra rotina"), ("todo dia às 8h cria uma rotina para abrir o VS Code", "outra rotina"),
    ("todo dia às 8h escreve a senha abc123 no site", "senha"),
])
def test_recusa_com_motivo(pc, frase, parte):
    assert parte in diz(frase)
    diz("sim")
    assert not guarda.todas() and not pc.feitos


def test_limite_de_trinta(pc):
    for n in range(guarda.MAX_ROTINAS):
        guarda.criar(f"r{n}", "hora", "08:00", "0", [f"abre o app{n}"])
    assert "limite" in diz("todo dia às 8h abre o VS Code")


def test_prova_nao_salva_nem_mexe(pc):
    r = cria("todo dia às 8h abre o VS Code")
    diz("todo dia às 9h abre o Spotify", "prova-1")
    diz("sim", "prova-1")
    diz("pausa a rotina das 8h", "prova-1")
    diz("roda a rotina das 8h", "prova-1")
    assert [(x.id, x.ativa) for x in guarda.todas()] == [(r.id, True)] and not pc.feitos


def test_frase_vira_atalho(pc):
    for f in ("toda vez que eu falar modo foco, abre o VS Code", "quando eu falar modo foco abre o VS Code", "abre o VS Code quando eu falar modo foco"):
        assert "modo foco" in diz(f) and "Quando o senhor disser" in diz(f)
    diz("modo foco")
    assert pc.feitos == ["vs code"] and not guarda.todas()


# ── rodar na hora ────────────────────────────────────────────────────────────

def test_roda_uma_vez_e_conta(pc):
    lb.criar("reunião", (datetime.now() + timedelta(seconds=30)).timestamp())
    r = cria("todo dia útil às 8h, abre o VS Code e me diz a agenda")
    pc.em(SEG8 - timedelta(seconds=5))
    assert not pc.feitos
    for s in (4, 14, 300):
        pc.em(SEG8 + timedelta(seconds=s))
    assert pc.feitos == ["vs code"] and len(pc.avisos) == 1
    assert pc.avisos[0].startswith("Rotina das 8h, senhor. Abrindo vs code") and "reunião" in pc.avisos[0]
    assert guarda.ultima(r.id)[1] == "ok"
    pc.em(SEG8 + timedelta(days=1))
    assert len(pc.feitos) == 2
    pc.em(SEG8 + timedelta(days=5))                        # sabado
    assert len(pc.feitos) == 2


def test_relogio_que_volta_nao_repete(pc):
    cria("todo dia às 1h30 abre o VS Code")
    alvo = SEG8.replace(hour=1, minute=30)
    pc.em(alvo)
    pc.em(alvo - timedelta(minutes=50))                    # fim do horario de verao / relogio acertado
    pc.em(alvo)
    pc.em(alvo + timedelta(minutes=5))
    assert pc.feitos == ["vs code"]


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="fuso so muda em Unix")
def test_horario_de_verao_de_verdade(pc, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        pc.hora = datetime(2027, 1, 1).timestamp()
        cria("todo dia às 1h30 abre o app um")
        cria("todo dia às 2h30 abre o app dois")
        for ini in (datetime(2027, 11, 7, 0, 0), datetime(2027, 3, 14, 0, 0)):       # 1h30 duas vezes; 2h30 nao existe
            pc.feitos.clear()
            base = ini.timestamp()
            for m in range(0, 360, 5):
                pc.hora = base + m * 60
                rt._rodar_e_contar(rt.conferir_hora())
            assert sorted(pc.feitos) == ["dois", "um"]
    finally:
        monkeypatch.undo()
        time.tzset()


def test_pc_desligado_nao_atrasa_e_conta_uma_vez(pc):
    cria("todo dia às 8h abre o VS Code")
    pc.em(SEG8 + timedelta(minutes=11))
    pc.em(SEG8 + timedelta(minutes=12))
    assert not pc.feitos and len(pc.avisos) == 1 and "perdi" in pc.avisos[0] and "das 8h" in pc.avisos[0]
    pc.em(SEG8 + timedelta(days=1, minutes=9))
    assert pc.feitos == ["vs code"]


def test_criada_depois_da_hora_nao_conta_como_perdida(pc):
    pc.hora = (SEG8 + timedelta(minutes=5)).timestamp()
    cria("todo dia às 8h abre o VS Code")
    pc.em(SEG8 + timedelta(minutes=6))
    pc.em(SEG8 + timedelta(hours=2))
    assert not pc.feitos and not pc.avisos


def test_virada_do_dia(pc):
    cria("todo domingo às 23h55 abre o VS Code")
    pc.em(datetime(2027, 1, 4, 0, 2))
    pc.em(datetime(2027, 1, 4, 0, 4))
    assert pc.feitos == ["vs code"]


def test_ao_ligar_o_pc_uma_vez_por_dia(pc):
    cria("quando eu ligar o PC, abre o Spotify e me diz as horas")

    def liga(boot, agora):
        rt._rodar_e_contar(guarda.ao_ligar(boot.timestamp(), agora.timestamp()))
    liga(SEG8 - timedelta(days=9), SEG8)                   # criada depois de ligar: espera a proxima
    assert not pc.feitos
    pc.hora = SEG8.timestamp()
    liga(SEG8, SEG8 + timedelta(minutes=1))
    liga(SEG8, SEG8 + timedelta(hours=3))                  # so o servico reiniciou
    liga(SEG8 + timedelta(hours=5), SEG8 + timedelta(hours=5))
    liga(SEG8, SEG8 + timedelta(days=1))                   # PC ligado desde ontem
    assert pc.feitos == ["spotify"] and "de ligar o PC" in pc.avisos[0]


def test_desligada_no_meio_nao_recomeca(pc):
    cria("todo dia às 8h abre o VS Code")
    pc.hora = SEG8.timestamp()
    assert len(rt.conferir_hora()) == 1                    # reservou e "caiu"
    assert len(guarda.interrompidas()) == 1 and not guarda.interrompidas()
    pc.em(SEG8 + timedelta(minutes=2))
    assert not pc.feitos


def test_laco_liga_e_roda(pc, monkeypatch):
    cria("quando eu ligar o PC, abre o Spotify")
    cria("todo dia às 8h abre o VS Code")
    pc.hora = SEG8.timestamp()
    monkeypatch.setattr(rt, "PASSO_S", 0.01)
    monkeypatch.setattr(rt, "sessao_grafica", lambda: True)
    monkeypatch.setattr(rt, "ligado_em", lambda: pc.hora)

    async def um_pouco():
        t = asyncio.create_task(rt.laco())
        for _ in range(300):
            await asyncio.sleep(0.02)
            if len(pc.avisos) >= 2:
                break
        t.cancel()
    asyncio.run(um_pouco())
    assert sorted(pc.feitos) == ["spotify", "vs code"] and len(pc.avisos) == 2


# ── "sim", falhas ────────────────────────────────────────────────────────────

@pytest.fixture
def carta():
    enviados = []
    fx.CATALOGO["mandar_teste"] = fx.Ferramenta("mandar_teste", "Manda.", {"para": {"type": "string"}},
                                                lambda para: enviados.append(para) or fx.Resultado(True, f"Enviado para {para}."),
                                                True, "Mandando", quando="manda mensagem", confirma=True)
    yield enviados
    del fx.CATALOGO["mandar_teste"]


def test_o_que_exige_sim_pergunta_na_hora(pc, carta, monkeypatch):
    monkeypatch.setattr(agir, "_turno", lambda *a: {"tool_calls": [{"function": {"name": "mandar_teste", "arguments": {"para": "João"}}}]})
    q = diz("todo dia às 8h abre o VS Code e manda mensagem pro João")
    assert "não faço sozinha" in q and "manda mensagem pro João" in q
    diz("sim")
    pc.em(SEG8)
    assert pc.feitos == ["vs code"] and not carta and pc.avisos[-1].endswith("senhor?")
    assert "Enviado para João" in diz("sim", "outra-janela") and carta == ["João"]
    diz("sim", "outra-janela")
    pc.em(SEG8 + timedelta(days=1))
    assert "não fiz nada" in diz("não")
    pc.em(SEG8 + timedelta(days=2))
    diz("que horas são?")                                  # mudou de assunto: o "sim" de depois nao vale
    diz("sim")
    assert carta == ["João"]


def test_apagar_lembretes_espera_o_sim(pc):
    lb.criar("reunião", time.time() + 9999)
    assert "não faço sozinha" in diz("toda segunda às 8h cancela todos os lembretes")
    diz("sim")
    pc.em(SEG8)
    assert "Posso fazer agora" in pc.avisos[-1] and "reunião" in lb.listar()
    diz("sim")
    assert "não tem lembretes" in lb.listar()


def test_tres_falhas_pausam(pc):
    r = cria("todo dia às 8h abre o VS Code")
    pc.quebrado = True
    for d in range(4):
        pc.em(SEG8 + timedelta(days=d))
    assert len(pc.avisos) == 2 and "não deu" in pc.avisos[0] and "3 falhas seguidas" in pc.avisos[1]
    assert not guarda.uma(r.id).ativa and guarda.ultima(r.id)[1] == "falha"
    pc.quebrado = False
    assert "Retomei" in diz("retoma a rotina das 8h")
    pc.em(SEG8 + timedelta(days=5))
    assert pc.feitos == ["vs code"] and guarda.uma(r.id).falhas == 0


def test_lembrete_dentro_da_rotina_e_falado(pc):
    cria("todo dia às 8h me lembra de beber água e abre o VS Code")
    pc.em(SEG8)
    assert "Lembrete: beber água." in pc.avisos[0] and "não tem lembretes" in lb.listar()


# ── cuidar ───────────────────────────────────────────────────────────────────

def test_listar_pausar_mudar_apagar(pc):
    assert "ainda não tem rotinas" in diz("quais são as minhas rotinas?")
    a = cria("todo dia às 8h abre o VS Code")
    b = cria("cria uma rotina chamada estudo: toda segunda às 20h, toca lo-fi")
    lista = diz("quais são as minhas rotinas?")
    assert "2 rotinas" in lista and "todo dia às 8h: abre o VS Code" in lista and "estudo" in lista
    assert "Pausei a rotina das 8h" in diz("pausa a rotina das 8h")
    pc.em(SEG8)
    assert not pc.feitos and "pausada" in diz("lista as minhas rotinas")
    diz("desfaz")
    assert guarda.uma(a.id).ativa
    assert "todo dia às 9h" in diz("muda a rotina das 8h para 9h") and guarda.uma(a.id).hora == "09:00"
    diz("desfaz")
    assert guarda.uma(a.id).hora == "08:00"
    diz("muda a rotina de estudo para as 21h nos dias úteis")
    assert (guarda.uma(b.id).hora, guarda.uma(b.id).dias) == ("21:00", "01234")
    assert "Não achei" in diz("pausa a rotina das 15h") and "Qual delas" in diz("apaga a rotina")
    assert "Posso apagar" in diz("apaga a rotina do VS Code") and len(guarda.todas()) == 2
    diz("sim")
    assert [r.id for r in guarda.todas()] == [b.id]
    diz("desfaz")
    assert len(guarda.todas()) == 2


def test_mudar_uma_perdida_vale_ainda_hoje(pc):
    cria("todo dia às 8h abre o VS Code")
    pc.em(SEG8 + timedelta(hours=1))
    diz("muda a rotina das 8h para 14h")
    pc.em(SEG8.replace(hour=14))
    assert pc.feitos == ["vs code"]


def test_rodar_agora(pc):
    cria("todo dia às 8h abre o VS Code")
    r = diz("roda a rotina da manhã agora")
    assert "Rotina das 8h" in r and "Abrindo vs code" in r
    pc.em(SEG8)                                            # rodar na mao nao gasta a do horario
    assert len(pc.feitos) == 2
    assert "Não achei" in diz("roda a rotina da noite")


def test_rotina_nao_mexe_em_rotina_nem_por_atalho(pc):
    a = cria("todo dia às 8h abre o VS Code")
    diz("quando eu disser descanso, pausa a rotina das 8h")
    guarda.criar("x", "hora", "09:00", "0123456", ["descanso"])
    pc.em(SEG8.replace(hour=9))
    assert guarda.uma(a.id).ativa and "não mexe em outra rotina" in " ".join(pc.avisos)


def test_com_todos_os_extras(pc, monkeypatch):
    monkeypatch.setattr(extras, "_modulos", None)
    cria("todo dia útil às 8h, abre o VS Code e me diz a agenda")
    assert "Abrindo vs code" in diz("roda a rotina das 8h")
    assert "Mudei" in diz("muda a rotina das 8h para 9h")
