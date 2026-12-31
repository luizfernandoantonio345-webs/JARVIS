"""Tom conforme a hora: noite, pedidos do Senhor, modo silencioso e saudacao."""
import asyncio
import sys
import time
import types
from datetime import datetime

import pytest

import extras
from extras import tom
from services import chat_service as cs, lembretes

DIA, NOITE = datetime(2026, 12, 30, 15, 0), datetime(2026, 12, 30, 23, 0)
PERFIL = {"voice": "pt-BR-FranciscaNeural", "rate": "+4%", "pitch": "+0Hz", "volume": "+0%"}
LONGA = ("O FastAPI é um framework para criar APIs em Python. Ele usa as anotações de tipo da linguagem. "
         "A documentação sai pronta, sem trabalho extra. Muita gente gosta dele por ser simples de começar.")


@pytest.fixture(autouse=True)
def limpo(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path))
    monkeypatch.delenv("JARVIS_NOITE", raising=False)
    monkeypatch.setattr(extras, "_modulos", [tom])
    monkeypatch.setattr(extras, "_falhas", {})
    monkeypatch.setattr(lembretes, "_disparado", {})
    monkeypatch.setattr(tom, "_sempre", {})
    monkeypatch.setattr(tom, "_tem_tela", lambda: True)
    as_(monkeypatch, DIA)
    yield
    assert extras._falhas == {}


def as_(monkeypatch, quando):
    monkeypatch.setattr(tom, "relogio", lambda: quando)


def diz(q, s="tom1"):
    return next(cs.responder(q, s))["response"]


# ── a noite ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("hora,noite", [((21, 59), False), ((22, 0), True), ((0, 0), True), ((6, 59), True), ((7, 0), False)])
def test_fronteiras_do_padrao(monkeypatch, hora, noite):
    as_(monkeypatch, datetime(2026, 12, 30, *hora))
    assert tom.de_noite() is noite
    assert (extras.voz(PERFIL) != PERFIL) is noite


@pytest.mark.parametrize("hora,noite", [((0, 59), False), ((1, 0), True), ((5, 29), True), ((5, 30), False), ((23, 0), False)])
def test_periodo_que_nao_cruza_a_meia_noite(monkeypatch, hora, noite):
    monkeypatch.setenv("JARVIS_NOITE", "1:00-5:30")
    assert tom.de_noite(datetime(2026, 12, 30, *hora)) is noite


@pytest.mark.parametrize("valor,esperado", [("22-7", (1320, 420)), ("23h-6h30", (1380, 390)), ("20-24", (1200, 0)), ("0", None),
                                            ("8-8", None), ("0-24", None), ("banana", (1320, 420)), ("25-7", (1320, 420)), ("22:75-7", (1320, 420))])
def test_configuracao(monkeypatch, valor, esperado):
    monkeypatch.setenv("JARVIS_NOITE", valor)
    assert tom.periodo() == esperado


def test_voz_da_noite_abaixa_e_desacelera_sem_mudar_o_timbre(monkeypatch):
    as_(monkeypatch, NOITE)
    assert extras.voz(PERFIL) == {**PERFIL, "rate": "-4%", "volume": "-30%"}
    ultron = extras.voz({"voice": "x", "rate": "-22%", "pitch": "-32Hz"})
    assert ultron["rate"] == "-30%" and ultron["pitch"] == "-32Hz"
    assert extras.voz({"rate": "+0%"})["volume"] == "-30%"          # perfil sem a chave


# ── fala curta ───────────────────────────────────────────────────────────────

def test_fala_inteira_de_dia_e_de_noite(monkeypatch):
    for hora in (DIA, NOITE):
        as_(monkeypatch, hora)
        assert extras.ao_falar(LONGA) == tom.fala_inteira(LONGA) == LONGA


def test_so_encurta_quando_ele_pede_e_so_avisa_quando_corta():
    assert "só o resumo" in diz("fala só o resumo")
    curta = extras.ao_falar(LONGA)
    assert curta.endswith("tipo da linguagem. " + tom.NA_TELA) and "documentação" not in curta
    assert extras.ao_falar(curta) == curta == tom.fala_inteira(LONGA)
    duas = "Abri o navegador, senhor. A página já carregou."
    assert extras.ao_falar(duas) == duas
    assert extras.ao_falar(duas + " Tudo certo.") == duas + " Tudo certo."       # cortar isso so alongaria


def test_sem_janela_nao_manda_olhar_a_tela(monkeypatch):
    tom._gravar(tamanho="resumo")
    monkeypatch.setattr(tom, "_tem_tela", lambda: False)
    r = extras.ao_falar(LONGA)
    assert r.endswith(tom.SEM_TELA) and "tela" not in r


@pytest.mark.parametrize("fim", [
    "O total ficou em 1.250,50 reais.", "A reunião é às oito e meia.", "Posso apagar os arquivos?", "O voo sai à meia-noite.",
    "Cuidado, esse link parece falso.", "Isso não dá para desfazer.", "O senhor ainda tem um lembrete marcado."])
def test_nunca_corta_o_que_importa(fim):
    tom._gravar(tamanho="resumo")
    r = extras.ao_falar(f"{LONGA} {fim}")
    assert r.endswith(f"{tom.NA_TELA} {fim}") and r.count("tela") == 1


def test_numero_e_abreviacao_nao_viram_fim_de_frase():
    t = "O Dr. Paulo cobrou R$ 3.500,00 na Av. Brasil. Pagou."
    assert [f.strip() for f in tom._frases(t)] == ["O Dr. Paulo cobrou R$ 3.500,00 na Av. Brasil.", "Pagou."]
    assert "".join(tom._frases("a\n\n1. Pão\n2. Leite. Ok.")) == "a\n\n1. Pão\n2. Leite. Ok."


def test_lista_sem_numero_tambem_encurta():
    tom._gravar(tamanho="resumo")
    r = extras.ao_falar("Achei alguns, senhor.\n1. Curso de Python básico\n2. Curso de Java avançado\n3. Curso de redes de computadores")
    assert "básico" in r and "Java" not in r and r.endswith(tom.NA_TELA)
    codigo = "Veja.\n```py\na\nb\nc\nd = um_nome_bem_grande_para_passar_do_aviso\n```"
    assert extras.ao_falar(codigo) == codigo


# ── pedidos ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("q,qual", [
    ("fala mais baixo", "baixo"), ("Sexta-Feira, fala um pouco mais baixo, por favor.", "baixo"), ("abaixa a sua voz", "baixo"),
    ("fala baixo que o neném está dormindo", "baixo"), ("você pode falar mais baixinho?", "baixo"), ("fala mais alto", "alto"),
    ("fala mais devagar", "devagar"), ("Fale bem mais devagar", "devagar"), ("fala mais rápido", "rapido"), ("sussurra", "sussurro"),
    ("fala sussurrando", "sussurro"), ("voz normal", "normal"), ("volta pra voz normal", "normal"), ("volta com a sua voz normal", "normal"),
    ("fala normal", "normal"), ("voz automática", "automatico"), ("modo silencioso", "silencio"), ("ativa o modo silencioso", "silencio"),
    ("entra no modo silencioso", "silencio"), ("fica quieta", "silencio"), ("responde só na tela", "silencio"), ("pode falar", "falar"),
    ("pode voltar a falar, Sexta-Feira", "falar"), ("sai do modo silencioso", "falar"), ("desliga o modo silencioso", "falar"),
    ("fala só o resumo", "resumo"), ("respostas mais curtas, por favor", "resumo"), ("seja mais breve", "resumo"),
    ("fala a resposta completa", "completa"), ("fala até o fim", "completa"), ("para de cortar a fala", "completa"), ("não corta", "completa")])
def test_entende(q, qual):
    assert tom.pedido(q) == qual


@pytest.mark.parametrize("q", [
    "abaixa o volume", "mais baixo", "aumenta o som", "volume em 30", "coloca o celular no modo silencioso", "o que é modo silencioso?",
    "fala mais sobre Python", "fala mais baixo nível de programação", "ele falou mais alto que eu", "como falar mais devagar em público?",
    "fala com a minha mãe", "o preço está mais baixo", "aumentou a voz dele", "traduz fala mais baixo para inglês", "bom dia", "silêncio",
    "pesquisa voz normal de barítono", "pode falar sobre Docker?", "me ensina a falar mais rápido em inglês", "usa a voz do ultron",
    "me dá um resumo", "fala o resumo da notícia", "fala tudo sobre Docker", "não corta o cabelo dele"])
def test_conversa_comum_nao_casa(q):
    assert tom.pedido(q) is None


def test_pode_falar_sem_silencio_e_so_conversa():
    assert tom.direto("pode falar", "s") is None


def test_pedido_vale_ate_mudar_e_vence_a_hora(monkeypatch):
    assert diz("fala mais baixo") == "Certo, senhor. Falo mais baixo."
    assert extras.voz(PERFIL) == {**PERFIL, "volume": "-25%"}
    as_(monkeypatch, NOITE)
    assert extras.voz(PERFIL) == {**PERFIL, "volume": "-25%", "rate": "-4%"}      # so o volume foi pedido
    diz("sussurra")
    assert extras.voz(PERFIL) == {**PERFIL, "volume": "-55%", "rate": "-8%"}
    as_(monkeypatch, DIA)
    assert extras.voz(PERFIL)["volume"] == "-55%"
    assert diz("voz normal") == "Voz normal, senhor."
    assert extras.voz(PERFIL) == PERFIL
    as_(monkeypatch, NOITE)
    assert extras.voz(PERFIL)["volume"] == "-30%"                                 # de dia, so desfez o pedido


def test_voz_normal_de_noite_vence_ate_voltar_ao_automatico(monkeypatch):
    as_(monkeypatch, NOITE)
    assert "voz automática" in diz("voz normal")
    assert extras.voz(PERFIL) == PERFIL and extras.ao_falar(LONGA) == LONGA
    diz("voz automática")
    assert extras.voz(PERFIL)["volume"] == "-30%"


def test_limites(monkeypatch):
    as_(monkeypatch, NOITE)
    respostas = [diz("fala mais baixo") for _ in range(4)]
    assert "não me ouviria" in respostas[-1] and extras.voz(PERFIL)["volume"] == "-60%"
    respostas = [diz("fala mais devagar") for _ in range(4)]
    assert "difícil de entender" in respostas[-1] and extras.voz(PERFIL)["rate"] == "-20%"
    respostas = [diz("fala mais rápido") for _ in range(6)]
    assert "difícil de entender" in respostas[-1] and extras.voz(PERFIL)["rate"] == "+28%"
    respostas = [diz("fala mais alto") for _ in range(5)]
    assert "aumenta o volume" in respostas[-1] and extras.voz(PERFIL)["volume"] == "+0%"


def test_prova_nao_muda_nada():
    assert tom.direto("modo silencioso", "prova-1") is None and tom._ler() == {}


# ── modo silencioso ──────────────────────────────────────────────────────────

def test_silencio_ate_pode_falar(monkeypatch):
    r = diz("modo silencioso")
    assert "até as 22h" in r and "pode falar" in r
    assert tom.ao_falar("Abri o navegador, senhor.") == ""
    assert diz("pode falar") == "Voltei a falar, senhor."
    assert tom.ao_falar("Abri o navegador, senhor.") == "Abri o navegador, senhor."


def test_silencio_acaba_com_o_periodo(monkeypatch):
    as_(monkeypatch, NOITE)
    assert "até as 7h" in diz("modo silencioso")
    as_(monkeypatch, datetime(2026, 12, 31, 6, 59))
    assert tom.ao_falar("Oi, senhor.") == ""
    as_(monkeypatch, datetime(2026, 12, 31, 7, 0))
    assert tom.ao_falar("Oi, senhor.") == "Oi, senhor."


def test_lembrete_e_alarme_falam_no_silencio_e_inteiros(monkeypatch):
    as_(monkeypatch, NOITE)
    diz("modo silencioso")
    agora = time.time()
    lembretes.marcar_disparo("ligar pro Dr. João às 8h")
    aviso = lembretes.mensagem_de_disparo("ligar pro Dr. João às 8h", agora)
    for pedaco in (aviso, "Senhor, lembrete: ligar pro Dr.", "João às 8h.", "Senhor, o tempo do timer acabou."):
        assert tom.ao_falar(pedaco) == pedaco
    assert tom.ao_falar("Tomar remédio") == ""
    tom.sempre_falar("Tomar remédio")
    assert tom.ao_falar("Tomar remédio") == "Tomar remédio"
    assert tom.ao_falar("Ok.") == ""


def test_lembrete_antigo_nao_abre_a_voz():
    diz("modo silencioso")
    lembretes.marcar_disparo("estudar redes", time.time() - tom.LEMBRETE_S - 5)
    tom._sempre["tomar remedio"] = time.time() - tom.LEMBRETE_S - 5
    assert tom.ao_falar("Estudar redes.") == "" and tom.ao_falar("tomar remédio") == ""


# ── saudacao ─────────────────────────────────────────────────────────────────

def test_cumprimenta_uma_vez_por_periodo(monkeypatch):
    from routes.intro import saudacao

    def abre(*quando):
        as_(monkeypatch, datetime(2026, 12, *quando))
        return extras.ao_falar(saudacao(tom.relogio()))
    assert abre(30, 8).startswith("Bom dia, ")
    assert abre(30, 9).startswith("Todos os sistemas online, ")
    assert abre(30, 13).startswith("Boa tarde, ")
    assert abre(30, 21).startswith("Boa noite, ")
    assert abre(31, 1).startswith("Todos os sistemas online, ")          # a mesma noite
    assert abre(31, 8).startswith("Bom dia, ")
    assert extras.ao_falar("Bom dia, senhor. São 8 horas.") == "Bom dia, senhor. São 8 horas."     # resposta a ele


def test_rapido():
    t = time.perf_counter()
    for _ in range(100):
        tom.direto("me explica como funciona o protocolo de rede do meu computador, por favor", "s")
    assert (time.perf_counter() - t) / 100 < 0.005


# ── ligado na voz e na conversa ──────────────────────────────────────────────

@pytest.fixture
def edge(monkeypatch):
    import routes.jarvis_tts as m
    pedidas = []

    class Falso:
        def __init__(self, texto, voz=None, **k):
            pedidas.append((texto, k))

        async def stream(self):
            yield {"type": "audio", "data": b"\xff" * 4000}

    async def vozes():
        return []
    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=Falso, list_voices=vozes))
    monkeypatch.setattr(m, "_edge_falhou_em", 0.0)
    m._cache.clear()
    yield pedidas
    m._cache.clear()


def test_o_volume_chega_na_voz_e_no_cache(client, edge, monkeypatch):
    def fala(quando):
        as_(monkeypatch, quando)
        assert client.get("/tts-iron/tts", params={"text": "Volume em 30%."}).status_code == 200
    for quando in (DIA, NOITE, DIA, NOITE):
        fala(quando)
    assert [k["volume"] for _, k in edge] == ["+0%", "-30%"]             # uma vez cada: o cache separa


def test_silencio_na_rota_e_sem_janela(client, edge):
    from routes import jarvis_tts as m
    diz("modo silencioso")
    r = client.get("/tts-iron/tts", params={"text": "Abri o navegador, senhor.", "stream": 1})
    assert r.headers["x-jarvis-tts"] == "silencio" and not any(r.content[44:])
    assert asyncio.run(m.sintetizar_wav("Abri o navegador, senhor.")) is None and not edge
    assert client.get("/tts-iron/tts", params={"text": "Senhor, o tempo do timer acabou."}).headers["x-jarvis-tts"] == "ok"


def test_lembrete_da_aba_de_produtividade_fala_no_silencio(client, edge, monkeypatch):
    from productivity import notify
    monkeypatch.setattr(notify, "native", lambda *a: True)
    diz("modo silencioso")
    notify.notify("Lembrete", "Tomar remédio")
    assert client.get("/tts-iron/tts", params={"text": "Tomar remédio"}).headers["x-jarvis-tts"] == "ok"


def test_modo_resumo_fala_curto_e_mostra_tudo(monkeypatch):
    monkeypatch.setattr(tom, "direto", lambda p, s: (LONGA, LONGA) if "fastapi" in p else None)
    ev = lambda s: next(e for e in cs.eventos("fala do fastapi", s) if e["type"] == "turbo")
    assert "fala" not in ev("tom2")
    tom._gravar(tamanho="resumo")
    assert next(cs.eventos("fala do fastapi", "tom2")) == {"type": "fala", "modo": "resumo"}
    e = ev("tom2")
    assert e["response"] == LONGA and e["fala"].endswith(tom.NA_TELA)
    assert "fala" not in ev("prova-tom")


def test_ao_subir_cumprimenta_pela_hora_e_em_portugues(monkeypatch):
    import main
    from routes.intro import saudacao
    from voice_v2 import output
    ditas = []

    async def fala(t):
        ditas.append(t)

    async def ja(s):
        pass
    monkeypatch.setattr(output, "speak", fala)
    monkeypatch.setattr(main.asyncio, "sleep", ja)
    asyncio.run(main._speak_boot())
    assert ditas == [saudacao()]


def test_comando_de_voz_sem_janela_no_resumo(monkeypatch):
    import main
    from routes import jarvis_tts as m
    ditas = []

    async def ninguem(msg):
        return False

    async def fala(t):
        ditas.append(t)
    monkeypatch.setattr(main.manager, "enviar_locais", ninguem)
    monkeypatch.setattr(m, "sintetizar_wav", fala)
    monkeypatch.setattr(tom, "_tem_tela", lambda: False)
    monkeypatch.setattr(cs, "eventos", lambda q, s: iter([{"type": "token", "content": LONGA}]))
    tom._gravar(tamanho="resumo")
    asyncio.run(main._executar_comando_voz("fala do fastapi"))
    assert len(ditas) == 3 and ditas[-1] == tom.SEM_TELA
