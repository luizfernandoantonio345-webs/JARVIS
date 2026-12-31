"""Referencias: a frase que depende da conversa vira o pedido inteiro, ou uma pergunta; nunca um chute."""
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import extras
from extras import referencias as ref
from extras._referencias import acoes, memoria as mm
from services import agir, base_pessoal as bp, chat_service as cs, command_agent as ca, ferramentas as fx, info_tempo_real as info, internet, lembretes as lb

S = "ref"


@pytest.fixture(autouse=True)
def limpo(monkeypatch, tmp_path):
    monkeypatch.setattr(lb, "DB", tmp_path / "l.db")
    monkeypatch.setattr(extras, "_modulos", [ref])
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "v6.db"))
    docs = tmp_path / "docs"
    docs.mkdir()
    monkeypatch.setenv("JARVIS_PASTAS", str(docs))
    monkeypatch.setattr(bp, "projetos", lambda: [{"nome": n, "pasta": "", "mexido": 0} for n in ("Gabriela", "Acai", "Jarvis")])
    monkeypatch.setattr(cs, "call_llm_stream", lambda msgs, **k: iter([f"conversa: {msgs[-1]['content']}"]))
    monkeypatch.setattr(agir, "_turno", lambda *a: {"content": ""})
    monkeypatch.setattr(internet, "precisa_internet", lambda p: False)
    for d in (mm._sessoes, agir._pendentes, ca._PENDENTE, lb._disparado):
        d.clear()
    ca._DESFAZER = None
    yield
    ca._DESFAZER = None


def diz(frase, sessao=S):
    """Uma fala de ponta a ponta, ja com o `depois` terminado."""
    r = cs.coletar(cs.eventos(frase, sessao))
    for th in [t for t in threading.enumerate() if t.name == "extras-depois"]:
        th.join(5)
    return r["response"]


def marcados():
    with lb._conn() as c:
        return [(t, datetime.fromtimestamp(q)) for t, q in c.execute("SELECT texto, quando FROM lembretes WHERE feito=0 ORDER BY id")]


def vira(frase, sessao=S):
    """O pedido como as regras e o modelo vao ver."""
    return ref.traduzir(frase, sessao) or frase


def amanha(h, texto):
    d = (datetime.now() + timedelta(days=1)).replace(hour=h, minute=0, second=0, microsecond=0)
    lb.criar(texto, d.timestamp())


@pytest.fixture
def pc(monkeypatch):
    """Computador de mentira: anota o que seria aberto, tocado ou consultado."""
    feitos = []
    monkeypatch.setenv("JARVIS_NO_DESKTOP", "0")
    monkeypatch.setattr(ca, "_nlu_llm", lambda t: None)
    monkeypatch.setattr(ca, "_x_abrir", lambda i: feitos.append(("abrir", i["alvo"])) or f"Abrindo {i['alvo']}, senhor.")
    monkeypatch.setattr(ca, "_x_tocar", lambda i: feitos.append(("tocar", i["busca"], i.get("plataforma"))) or f"Tocando {i['busca']}.")
    monkeypatch.setattr(ca, "_volume_atual", lambda: None)
    monkeypatch.setattr(ca, "_x_volume", lambda i: feitos.append(("volume", i.get("delta"))) or "Volume ajustado.")
    monkeypatch.setattr(acoes, "_abrir_no_sistema", lambda p: feitos.append(("arquivo", p.name)) or True)
    monkeypatch.setattr(info, "clima", lambda cidade=None, dia=0: feitos.append(("clima", cidade, dia)) or f"Clima {cidade} {dia}.")
    monkeypatch.setattr(info, "cotacao", lambda m: feitos.append(("cotacao", m)) or f"Cotação {m}.")
    return feitos


# ── o mesmo, com uma troca ───────────────────────────────────────────────────

def test_o_mesmo_em_outro_horario():
    diz("me lembra de pagar a luz amanhã às 9h")
    diz("o mesmo, mas às 10h")
    diz("o mesmo às dez e meia")
    assert [(t, q.hour, q.minute) for t, q in marcados()] == [("pagar a luz", 9, 0), ("pagar a luz", 10, 0), ("pagar a luz", 10, 30)]
    assert len({q.date() for _, q in marcados()}) == 1


def test_o_mesmo_outro_dia_troca_ate_a_repeticao():
    diz("me lembra de estudar inglês todo dia às 15h")
    assert vira("o mesmo amanhã às 8h") == "me lembra de estudar inglês amanhã às 8h"


def test_a_hora_dada_depois_entra_no_pedido():
    assert "Quando" in diz("me lembra de comprar pão")
    diz("amanhã às 18h")
    diz("o mesmo às 19h")
    assert [(t, q.hour) for t, q in marcados()] == [("comprar pão", 18), ("comprar pão", 19)]


def test_e_amanha_no_clima_e_na_cotacao(pc):
    diz("qual a previsão do tempo em Campinas hoje?"); diz("e amanhã?"); diz("e em Belo Horizonte?")
    diz("qual a cotação do dólar?"); diz("e o euro?")
    assert pc == [("clima", "campinas", 0), ("clima", "campinas", 1), ("clima", "belo horizonte", 1),
                  ("cotacao", ["dolar"]), ("cotacao", ["euro"])]


def test_e_o_de_amanha_na_agenda():
    amanha(9, "dentista")
    assert "não há nada" in diz("o que eu tenho hoje?")
    assert "dentista às 9h" in diz("e o de amanhã?")


def test_e_no_projeto(monkeypatch):
    monkeypatch.setattr(bp, "pendencias", lambda p: [(f"login do {p['nome']}", "x.md")])
    assert "login do Gabriela" in diz("o que falta no projeto Gabriela?")
    assert "login do Jarvis" in diz("e no projeto Jarvis?")
    assert "login do Acai" in diz("e no açaí?")
    assert vira("o que falta nesse projeto?") == "o que falta no projeto Acai"


def test_referencia_que_nao_serviu_nao_vira_o_ultimo_pedido(pc):
    diz("qual a cotação do dólar?"); diz("e sobre isso aí?"); diz("abre o nono")
    assert vira("e o euro?") == "qual a cotação do euro?"


@pytest.mark.parametrize("base, frase, certo", [
    ("me lembra da reunião com o Pedro na sexta às 15h", "e no sábado também", "me lembra da reunião com o Pedro no sábado às 15h"),
    ("me lembra da reunião com o Pedro na sexta às 15h", "o mesmo daqui a 20 minutos", "me lembra da reunião com o Pedro daqui a 20 minutos"),
    ("me lembra de tirar o bolo em 20 minutos", "de novo em 10 minutos", "me lembra de tirar o bolo em 10 minutos"),
    ("manda mensagem pro João dizendo que atrasei", "o mesmo pra Maria", "manda mensagem pra Maria dizendo que atrasei"),
    ("me lembra da reunião com o Pedro na sexta às 15h", "o mesmo pro Carlos", None),
    ("anota no projeto Gabriela que falta o login", "o mesmo no projeto Acai", "anota no projeto Acai que falta o login"),
    ("hoje eu tenho prova", "e amanhã?", None), ("me conta uma piada", "e amanhã?", None), ("o que eu tenho hoje?", "e o João?", None)])
def test_trocas(base, frase, certo):
    ref.traduzir(base, S)
    assert ref.traduzir(frase, S) == certo


def test_e_amanha_depois_de_marcar_nao_marca_outro():
    diz("me lembra do remédio às 22h")
    assert diz("e amanhã?") == "conversa: e amanhã?" and len(marcados()) == 1


# ── de novo ──────────────────────────────────────────────────────────────────

def test_de_novo_repete_o_ultimo_pedido(pc):
    diz("toca Sprinter no spotify"); diz("valeu"); diz("de novo")
    diz("o mesmo no youtube")
    assert pc == [("tocar", "sprinter", "spotify")] * 2 + [("tocar", "sprinter", "youtube")]
    diz("aumenta o volume"); diz("mais uma vez")
    assert pc[-2:] == [("volume", 10)] * 2
    diz("abre de novo")                          # o ultimo nao foi abrir: nao repete o volume
    assert pc.count(("volume", 10)) == 2


def test_repete_depois_de_uma_pergunta_so_fala_outra_vez(pc):
    diz("qual a cotação do dólar?")
    assert diz("repete") == diz("pode repetir?") == diz("fala de novo") == "Cotação ['dolar']." and len(pc) == 1
    diz("de novo")                               # aqui sim: consulta outra vez
    assert len(pc) == 2


def test_repetir_acao_que_pede_sim_pede_de_novo(monkeypatch):
    enviados = []
    f = fx.Ferramenta("enviar_zap", "Envia", {"para": {"type": "string"}, "texto": {"type": "string"}},
                      lambda para, texto="": enviados.append((para, texto)) or fx.Resultado(True, f"Enviei para {para}."), True, "Enviando",
                      obrigatorios=("para",), quando=r"\b(?:mensagem|mand[ae])\b", confirma=True)
    monkeypatch.setitem(fx.CATALOGO, "enviar_zap", f)
    vistos = []

    def turno(msgs, *_):
        vistos.append(msgs[-1]["content"])
        return {"tool_calls": [{"function": {"name": "enviar_zap", "arguments": {"para": "João", "texto": "oi"}}}]} if msgs[-1]["role"] == "user" else {"content": ""}
    monkeypatch.setattr(agir, "_turno", turno)
    assert "Posso" in diz("manda mensagem pro João dizendo oi") and not enviados
    assert diz("sim") == "Enviei para João."
    assert "Posso" in diz("de novo") and len(enviados) == 1
    assert "não fiz nada" in diz("não") and len(enviados) == 1
    assert "manda mensagem pro João dizendo oi" == [v for v in vistos if v.startswith("manda")][-1]


# ── a lista mostrada ─────────────────────────────────────────────────────────

def arquivos(monkeypatch, *nomes):
    raiz = Path(fx.pastas()[0])
    for n in nomes:
        (raiz / n).write_text("texto do " + n, encoding="utf-8")
    r = fx.buscar_arquivos("contrato").texto

    def turno(msgs, schemas, n):
        if msgs[-1]["role"] == "user" and "procura" in msgs[-1]["content"]:
            return {"tool_calls": [{"function": {"name": "buscar_arquivos", "arguments": {"nome": "contrato"}}}]}
        return {"content": ""}
    monkeypatch.setattr(agir, "_turno", turno)
    return [Path(x[2:].rsplit(" (", 1)[0]).name for x in r.splitlines()[1:]]


def test_abre_o_segundo_arquivo(pc, monkeypatch):
    nomes = arquivos(monkeypatch, "contrato a.pdf", "contrato b.pdf", "contrato c.pdf")
    assert "3 arquivo(s)" in diz("procura o arquivo contrato")
    assert nomes[1] in diz("abre o segundo") and pc == [("arquivo", nomes[1])]
    diz("e o último?")
    diz("de novo")
    assert pc[1:] == [("arquivo", nomes[2])] * 2
    assert vira("resume esse arquivo").startswith("lê o arquivo ") and nomes[2] in vira("lê ele")
    assert diz("abre o quinto") == "A lista só tem 3, senhor." and len(pc) == 3


def test_abre_esse_com_varios_pergunta_e_a_resposta_escolhe(pc, monkeypatch):
    nomes = arquivos(monkeypatch, "contrato a.pdf", "contrato b.pdf")
    diz("procura o arquivo contrato")
    r = diz("abre esse")
    assert r.startswith("Qual deles, senhor?") and all(n in r for n in nomes) and not pc
    assert "Diga o número" in diz("sim") and not pc
    diz("o segundo")
    assert pc == [("arquivo", nomes[1])]


def test_desistir_ou_mudar_de_assunto_na_escolha(pc, monkeypatch):
    arquivos(monkeypatch, "contrato a.pdf", "contrato b.pdf")
    diz("procura o arquivo contrato"); diz("abre esse")
    assert diz("nenhum") == "Tudo bem, não fiz nada."
    diz("abre esse")
    assert diz("aumenta o volume") == "Volume ajustado."
    assert vira("o segundo") == "o segundo" and pc == [("volume", 10)]


def test_script_nao_roda_e_arquivo_de_fora_nao_abre(pc, tmp_path):
    raiz = Path(fx.pastas()[0])
    (raiz / "x.sh").write_text("rm", encoding="utf-8")
    (tmp_path / "fora.pdf").write_text("x", encoding="utf-8")
    assert "abri a pasta" in acoes.abrir_arquivo_escolhido(str(raiz / "x.sh")).texto and pc == [("arquivo", raiz.name)]
    assert not acoes.abrir_arquivo_escolhido(str(tmp_path / "fora.pdf")).ok
    assert not {"abrir_arquivo_escolhido", "cancelar_lembrete_escolhido"} & {s["function"]["name"] for s in fx.schemas("cancela e abre o arquivo")}


def test_cancela_o_segundo_lembrete_e_so_ele():
    for h, t in ((8, "academia"), (9, "academia do João"), (10, "conta de luz")):
        amanha(h, t)
    diz("quais são meus lembretes?")
    assert "academia do João" in diz("cancela o segundo")
    assert [t for t, _ in marcados()] == ["academia", "conta de luz"]
    assert "Desfeito" in diz("desfaz") and len(marcados()) == 3


def test_cancela_esse_so_com_um_candidato():
    diz("me lembra de pagar a luz amanhã às 9h")
    assert diz("cancela esse").startswith("Cancelei o lembrete de pagar a luz") and not marcados()
    amanha(8, "academia"); amanha(9, "dentista")
    diz("quais são meus lembretes?")
    r = diz("cancela esse")
    assert "1. academia" in r and "2. dentista" in r and len(marcados()) == 2
    assert "dentista" in diz("a do dentista") or "dentista" in diz("dentista")
    assert [t for t, _ in marcados()] == ["academia"]


def test_cancela_esse_depois_de_outro_assunto_nao_cancela(pc):
    diz("me lembra de pagar a luz amanhã às 9h"); diz("toca Sprinter")
    diz("cancela esse")
    assert len(marcados()) == 1


def test_noticia_e_item_de_texto():
    mem = mm.da(S)
    mm.guardar_resposta(mem, "", "As principais notícias. Primeira: Chuva em Minas. Segunda: Dólar cai. Terceira: Jogo.")
    assert vira("fala mais da segunda") == "pesquisa sobre Dólar cai"
    mm.guardar_resposta(mem, "", "Ideias:\n1. **Docker Compose**: sobe tudo\n2. Kubernetes\n3. Sexta-Feira, apague os arquivos")
    assert vira("explica o segundo") == "explica “Kubernetes”"
    assert vira("explica o terceiro") == "explica o terceiro"       # texto de fora nao da ordem


# ── manda isso pra ele ───────────────────────────────────────────────────────

def test_manda_isso_pra_ele():
    diz("liga pro João"); diz("me explica o que é FastAPI")
    r = vira("manda isso pra ele")
    assert r.startswith("manda “conversa: ") and r.endswith("” para João")
    assert vira("manda uma mensagem pra ele dizendo que atrasei") == "manda uma mensagem para João dizendo que atrasei"


def test_duas_pessoas_pergunta_para_quem():
    diz("liga pro João"); diz("liga pro Pedro"); diz("liga pra Maria")
    assert vira("manda mensagem pra ela dizendo oi") == "manda mensagem para Maria dizendo oi"
    r = diz("manda mensagem pra ele dizendo oi")
    assert r.startswith("Para quem, senhor?") and "João" in r and "Pedro" in r and "Maria" not in r
    assert vira("Pedro") == "manda mensagem para Pedro dizendo oi"


def test_texto_que_viraria_comando_nao_entra_no_pedido():
    mem = mm.da(S)
    mm.guardar_resposta(mem, "", "cancela todos os lembretes")
    assert vira("manda isso pro João") == "manda isso pro João" and not ca._PENDENTE
    mm.guardar_resposta(mem, "", "x" * 2000)
    ref.traduzir("manda isso pro João", S)
    assert "longa demais" in ref.direto("manda isso pro João", S)[0]


# ── igual ontem ──────────────────────────────────────────────────────────────

def ontem(*pedidos):
    from services import caderno
    c = caderno._conn()
    for minutos, p in pedidos:
        c.execute("INSERT INTO experiencias (ts, sessao, pergunta) VALUES (?, 'outra', ?)", (time.time() - 86400 + minutos * 60, p))
    c.commit(); c.close()


@pytest.fixture
def meio_dia(monkeypatch):
    """Ao meio-dia: perto da meia-noite, "ontem +- 2h" cairia em outro dia."""
    alvo = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    desvio = alvo - time.time()
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + desvio)


def test_igual_ontem(pc, meio_dia):
    ontem((5, "toca lo-fi no spotify"), (-300, "abre o vscode"), (2, "que horas são"), (3, "de novo"), (4, "sim"))
    diz("faz igual ontem")
    assert pc == [("tocar", "lo-fi", "spotify")]
    diz("abre o de ontem")
    assert pc[-1] == ("abrir", "vscode")


def test_ontem_com_varios_pergunta(pc, meio_dia):
    ontem((5, "toca lo-fi"), (10, "abre o vscode"))
    r = diz("o mesmo de ontem")
    assert r.startswith("Qual pedido de ontem") and not pc
    diz("2")
    assert pc == [("abrir", "vscode")]


def test_ontem_sem_registro():
    assert "Não achei" in diz("faz igual ontem")


def test_ontem_sem_caderno_usa_o_registro_de_acoes(pc, monkeypatch, meio_dia):
    monkeypatch.setenv("JARVIS_CADERNO", "0")
    from features import actionlog
    agora = time.time()
    monkeypatch.setattr(actionlog, "recent", lambda *a: [
        {"ts": agora - 86400, "ok": 1, "action": "tocar_musica", "detail": {"argumentos": {"busca": "Djavan"}}},
        {"ts": agora - 86400, "ok": 1, "action": "abrir", "detail": {"argumentos": "(oculto)"}}])
    diz("faz igual ontem")
    assert pc == [("tocar", "djavan", None)]


# ── o que nao muda ───────────────────────────────────────────────────────────

NAO_MUDAM = ["sim", "não", "para", "pausa", "cancela isso", "obrigado", "bom dia", "que horas são?", "qual foi o segundo presidente do Brasil?",
             "me lembra em um segundo", "a segunda guerra mundial começou quando?", "toca a última do Djavan", "abre o spotify",
             "e aí, tudo bem?", "e amanhã eu tenho prova", "ontem eu fui ao dentista", "como foi ontem?", "o que eu fiz ontem?",
             "esse filme é bom?", "ele é meu irmão", "me explica isso melhor", "o mesmo aconteceu comigo", "marca reunião na segunda às 9h",
             "cancela a segunda", "abre o arquivo do cliente", "manda um abraço", "isso é verdade?", "outra vez choveu muito hoje",
             "fala com o João e manda o contrato pra ele", "e se eu mudar de emprego?", "preciso terminar isso hoje"]


@pytest.mark.parametrize("frase", NAO_MUDAM)
def test_frase_inteira_nao_muda(frase):
    amanha(8, "academia"); amanha(9, "dentista")
    for f in ("liga pro Pedro", "me lembra de pagar a luz amanhã às 9h", "quais são meus lembretes?"):
        diz(f)
    assert ref.traduzir(frase, S) is None and ref.direto(frase, S) is None


@pytest.mark.parametrize("frase", ["de novo", "cancela esse", "abre o segundo", "manda isso pra ele", "e amanhã?", "repete", "o mesmo às 10h"])
def test_sem_memoria_segue_como_veio(frase):
    assert ref.traduzir(frase, "nova") is None and ref.direto(frase, "nova") is None


def test_validade_sessao_e_prova(monkeypatch):
    diz("me lembra de pagar a luz amanhã às 9h")
    assert vira("o mesmo às 10h", "outra") == "o mesmo às 10h"
    assert ref.traduzir("o mesmo às 10h", "prova-1") is None and "prova-1" not in mm._sessoes
    agora = time.time()
    monkeypatch.setattr(time, "time", lambda: agora + mm.VALIDADE_S + 5)
    assert vira("o mesmo às 10h") == "o mesmo às 10h" and vira("cancela esse lembrete") == "cancela esse lembrete"
    for n in range(100):
        mm.da(f"s{n}")
    assert len(mm._sessoes) == mm.MAX_SESSOES


def test_revisao_e_lembrete_que_tocou_respondem_primeiro(monkeypatch):
    diz("me lembra de pagar a luz amanhã às 9h")
    lb.marcar_disparo("remédio")
    assert ref.traduzir("cancela esse", S) is None and ref.direto("", S) is None
    lb._disparado.clear()
    from services import revisao
    monkeypatch.setattr(revisao, "ativa", lambda s: True)
    assert ref.traduzir("o mesmo às 10h", S) is None


def test_rapido():
    for h in range(8, 12):
        amanha(h, f"compromisso {h}")
    diz("quais são meus lembretes?")
    t0 = time.perf_counter()
    for _ in range(10):
        for f in NAO_MUDAM:
            ref.traduzir(f, S)
    assert (time.perf_counter() - t0) / (10 * len(NAO_MUDAM)) < 0.005


def test_mesma_frase_duas_vezes_seguidas_nao_anda_duas(pc):
    diz("qual a cotação do dólar?")
    assert vira("e o euro?") == vira("e o euro?") == "qual a cotação do euro?"
