"""Histórico do que a Sexta-Feira fez: registra tudo uma vez, conta e desfaz só o que dá."""
import time
from datetime import datetime, timedelta

import pytest

import extras
from extras import historico_acoes as h
from features import actionlog, storage
from services import agir, chat_service as cs, command_agent as ca, ferramentas as fx, lembretes as lb, pilha_desfazer as pilha


@pytest.fixture(autouse=True)
def casa(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "v6.db"))
    storage.reset_for_tests()
    monkeypatch.setattr(lb, "DB", tmp_path / "l.db")
    monkeypatch.setattr(lb, "ultimo_id", None)
    from actions import save_memory as sm
    monkeypatch.setattr(sm, "MEMORY_PATH", tmp_path / "m.json")
    monkeypatch.setattr(extras, "_modulos", [h])
    agir._pendentes.clear(); ca._PENDENTE.clear(); ca._DESFAZER = None
    yield
    ca._DESFAZER = None
    storage.reset_for_tests()


@pytest.fixture
def pc(monkeypatch):
    """PC de mentira: volume e tocador que obedecem."""
    monkeypatch.delenv("JARVIS_NO_DESKTOP", raising=False)
    monkeypatch.setattr(ca.shutil, "which", lambda c: "/usr/bin/" + c)
    estado = {"vol": 0.40, "mudo": False, "midia": "Playing"}

    class R:
        returncode, stderr = 0, ""
        def __init__(self, stdout=""):
            self.stdout = stdout

    def run(cmd, timeout=4.0):
        if cmd[:2] == ["wpctl", "get-volume"]:
            return R(f"Volume: {estado['vol']:.2f}" + (" [MUTED]" if estado["mudo"] else ""))
        if cmd[:2] == ["wpctl", "set-volume"]:
            v = cmd[-1]
            estado["vol"] = (estado["vol"] + 0.1 if v == "10%+" else estado["vol"] - 0.1 if v == "10%-"
                             else float(v[:-1]) / 100 if v.endswith("%") else float(v))
        if cmd[:2] == ["wpctl", "set-mute"]:
            estado["mudo"] = cmd[-1] == "1"
        if cmd[-1] == "PlaybackStatus":
            return R(f"(<'{estado['midia']}'>,)")
        return R()

    def mpris(m):
        estado["midia"] = {"Pause": "Paused"}.get(m, "Playing")
        return True
    monkeypatch.setattr(ca, "_run", run)
    monkeypatch.setattr(ca, "_players", lambda: ["org.mpris.MediaPlayer2.x"])
    monkeypatch.setattr(ca, "_mpris", mpris)
    monkeypatch.setattr(ca, "_x_tocar", lambda i: f"Tocando {i['busca']}, no Spotify.")
    monkeypatch.setattr(ca, "_x_abrir", lambda i: f"Abrindo {i['alvo']}, senhor.")
    return estado


def diz(q, s="s1"):
    return cs.responder_texto(q, s)


def acoes():
    return [(r["action"], bool(r["ok"])) for r in reversed(actionlog.recent("friday"))]


def de_pe():
    return sorted(v[0] for v in ca._ativos().values())


def modelo(monkeypatch, *turnos):
    fila = list(turnos)

    def _turno(*a):
        t = fila.pop(0) if fila else ""
        return {"content": t} if isinstance(t, str) else {
            "content": "", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in t]}
    monkeypatch.setattr(agir, "_turno", _turno)


def envelhecer(seg):
    for v in pilha._pilha:
        v.ts -= seg


# ── registrar ────────────────────────────────────────────────────────────────

def test_regras_fixas_vao_para_o_historico(pc):
    for q in ("volume 70", "pausa a música", "abre o firefox", "toca imagine dragons", "me lembra de beber água em 20 minutos",
              "cancela o lembrete de beber água"):
        diz(q)
    assert acoes() == [("volume", True), ("midia", True), ("abrir", True), ("tocar", True), ("lembrete_criar", True),
                       ("lembrete_cancelar", True)]
    d = actionlog.recent("friday")[-1]["detail"]
    assert d["resultado"] == "Volume em 70%." and d["argumentos"] == {"nivel": 70}


def test_pergunta_e_consulta_nao_sao_acao(pc):
    for q in ("que horas são", "quais lembretes eu tenho", "toca uma música", "nada", "o que você sabe fazer"):
        diz(q)
    assert acoes() == []


def test_falha_fica_marcada(pc, monkeypatch):
    monkeypatch.setattr(ca, "_mpris", lambda m: False)
    diz("pausa a música"); diz("cancela o lembrete do dentista")
    assert acoes() == [("midia", False), ("lembrete_cancelar", False)]
    assert "não deu certo" in diz("o que você fez hoje?")


def test_ferramenta_nao_grava_duas_vezes(pc):
    fx.executar("controlar_som", {"acao": "volume", "nivel": 20})
    assert acoes() == [("controlar_som", True)]


def test_senha_nao_fica_em_lugar_nenhum(pc):
    diz("me lembra que a senha do wifi é girassol em 20 minutos")
    fx.executar("criar_lembretes", {"itens": [{"texto": "senha do banco abacate", "quando": "em 20 minutos"}]})
    diz("desfaz")
    crus = str(storage.rows("SELECT detail FROM v6_action_log"))
    assert len(acoes()) >= 2 and "girassol" not in crus and "abacate" not in crus and "(oculto)" in crus


def test_arquivo_tem_limite_e_linha_estragada_nao_derruba(monkeypatch):
    monkeypatch.setattr(actionlog, "MAX_ROWS", 5)
    ids = [actionlog.record("friday", "volume", {"resultado": f"Volume em {n}%."}, dry_run=False) for n in range(9)]
    assert len(actionlog.recent("friday")) == 5 and ids == sorted(ids)
    actionlog.record("friday", "abrir", {"resultado": "x" * 20000}, dry_run=False)
    storage.execute("UPDATE v6_action_log SET detail = '{\"a' WHERE id = ?", (ids[-1],))
    assert len(actionlog.recent("friday")) == 5 and h.contar(*h.periodo("hoje"))


# ── desfazer ─────────────────────────────────────────────────────────────────

def test_desfaz_uma_atras_da_outra(pc):
    diz("volume 60"); diz("volume 90")
    diz("me lembra de beber água em 20 minutos")
    assert "beber água" in diz("desfaz") and de_pe() == []
    assert "60%" in diz("desfaz de novo") and round(pc["vol"], 2) == 0.60
    assert "40%" in diz("desfaz") and "Não há nada" in diz("desfaz")


def test_desfaz_as_duas_ultimas(pc):
    diz("volume 60"); diz("me lembra de a conta em 20 minutos"); diz("me lembra de beber água em 30 minutos")
    r = diz("desfaz as duas últimas")
    assert r.startswith("Desfiz 2") and de_pe() == [] and round(pc["vol"], 2) == 0.60
    assert "Não havia mais nada" in diz("desfaz as três últimas")


def test_desfaz_pelo_assunto(pc):
    diz("me lembra de beber água em 20 minutos"); diz("me lembra de ligar para o banco em 20 minutos"); diz("volume 90")
    assert "beber água" in diz("desfaz o lembrete de beber água") and de_pe() == ["ligar para o banco"]
    r = diz("desfaz a tarefa")
    assert "Não achei nada sobre tarefa" in r and "volume" in r and round(pc["vol"], 2) == 0.90
    assert "banco" in diz("desfaz o lembrete") and de_pe() == []


def test_numero_no_assunto_nao_e_quantidade():
    for n in range(3):
        ca.try_command(f"me lembra de item {n} em 20 minutos")
    diz("desfaz o lembrete das 10")
    assert len(de_pe()) == 3


def test_cancelar_lembrete_tambem_volta():
    diz("me lembra de beber água em 20 minutos"); diz("cancela o lembrete de beber água")
    assert de_pe() == [] and "de volta" in diz("desfaz") and de_pe() == ["beber água"]


def test_acao_antiga_so_se_ele_insistir(pc):
    diz("me lembra de beber água em 50 minutos"); diz("volume 90")
    envelhecer(pilha.VALE_S + 60)
    r = diz("desfaz o lembrete")
    assert "mais de meia hora" in r and de_pe() == ["beber água"]
    assert "beber água" in diz("desfaz mesmo assim") and de_pe() == [] and round(pc["vol"], 2) == 0.90
    assert "Desfazer o quê" in diz("desfaz mesmo assim") and round(pc["vol"], 2) == 0.90


def test_estado_mudou_depois_nao_desfaz(pc):
    diz("volume 90")
    pc["vol"] = 0.25
    assert "mudou depois" in diz("desfaz") and pc["vol"] == 0.25
    diz("pausa a música"); pc["midia"] = "Playing"
    assert "já voltou a tocar" in diz("desfaz")
    diz("me lembra de beber água em 20 minutos")
    with lb._conn() as c:
        c.execute("UPDATE lembretes SET quando = quando + 600")
    assert "alterado depois" in diz("desfaz") and de_pe() == ["beber água"]
    assert acoes()[-1] == ("desfazer", False)


def test_pedido_por_ferramentas_uma_volta_so(pc, monkeypatch):
    modelo(monkeypatch, [("controlar_som", {"acao": "volume", "nivel": 80}),
                         ("criar_lembretes", {"itens": [{"texto": "remédio", "quando": "em 20 minutos"}]})], "")
    for _ in agir.agir("bota o volume em 80 e me lembra do remédio em 20 minutos", "s1"):
        pass
    assert len(pilha._pilha) == 1 and all(pilha._pilha[0].registros)
    som, remedio = [r["id"] for r in reversed(actionlog.recent("friday"))]
    ok, txt = ca.desfazer_registro(som)                       # só o volume; o lembrete fica
    assert ok and round(pc["vol"], 2) == 0.40 and de_pe() == ["remédio"]
    assert "remédio" in diz("desfaz") and de_pe() == [] and "Não há nada" in diz("desfaz")
    assert not ca.desfazer_registro(remedio)[0]


def test_variavel_antiga_continua_valendo():
    feito = []
    ca._DESFAZER = {"tipo": "ferramentas", "dados": [lambda: feito.append(1)]}
    ca._DESFAZER = {"tipo": "ferramentas", "dados": [lambda: feito.append(2)]}
    assert ca._DESFAZER["tipo"] == "ferramentas"
    diz("desfaz"); diz("desfaz")
    assert feito == [2, 1] and ca._DESFAZER is None
    for _ in range(30):
        ca._DESFAZER = {"tipo": "tocar", "dados": None}
    assert len(pilha._pilha) == 20
    ca._DESFAZER = None
    assert not pilha._pilha


def test_desfazer_com_como_e_pergunta():
    assert ca.entender("desfazer um commit no git, como faz?", usar_llm=False) != {"intent": "desfazer"}


# ── contar ───────────────────────────────────────────────────────────────────

def test_o_que_voce_fez_hoje(pc):
    for q in ("aumenta o volume", "aumenta o volume", "abre o firefox", "toca imagine dragons", "me lembra de beber água em 20 minutos"):
        diz(q)
    diz("desfaz")
    r = diz("o que você fez hoje?")
    assert "fiz 6 ações" in r and "(2 vezes)" in r and "Abrindo firefox" in r and "(desfeito depois)" in r
    assert "Desfeito" in diz("qual foi a última coisa que você fez?")


def test_ontem_a_tarde_e_dia_vazio():
    assert "nenhuma ação registrada ontem à tarde" in diz("o que você fez ontem à tarde?")
    rid = actionlog.record("friday", "abrir", {"resultado": "Abrindo spotify, senhor."}, dry_run=False)
    ontem = (datetime.now() - timedelta(days=1)).replace(hour=15, minute=7).timestamp()
    storage.execute("UPDATE v6_action_log SET ts = ? WHERE id = ?", (ontem, rid))
    actionlog.record("pc", "cleanup.plan", {"count": 3}, dry_run=True)       # simulação não é ação
    assert "15h07" in diz("o que você fez ontem à tarde?") and "nenhuma" in diz("o que você fez hoje?")


@pytest.mark.parametrize("q", ["o que eu fiz hoje", "o que você faz", "o que você fez com o arquivo", "abre o histórico do chrome",
                               "você fez o lembrete?", "o que fazer hoje", "por que você fez isso", "qual a última coisa que o Lula fez",
                               "abre o firefox", "me conta a história do Brasil"])
def test_nao_rouba_a_conversa(q):
    assert h.direto(q, "s1") is None


def test_abre_o_painel_so_se_houver_tela(monkeypatch):
    import asyncio
    from features.hub import hub
    assert "registrada hoje" in diz("abre o histórico")
    mandou = []

    async def publish(*a):
        mandou.append(a[:2])
    monkeypatch.setattr(hub, "subscribers", lambda t: 1)
    monkeypatch.setattr(hub, "publish", publish)

    async def com_tela():
        monkeypatch.setattr(extras, "_loop", asyncio.get_running_loop())
        r = await asyncio.to_thread(h.direto, "abre o histórico", "s1")
        prova = await asyncio.to_thread(h.direto, "abre o histórico", "prova-1")
        await asyncio.sleep(0.05)
        return r[0], prova[0]
    r, prova = asyncio.run(com_tela())
    assert r == "Histórico na tela, senhor." and "registrada" in prova and mandou == [("ui", "historico_acoes.abrir")]


# ── rotas ────────────────────────────────────────────────────────────────────

def test_rotas():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI(); extras.montar(app)
    c = TestClient(app)
    diz("me lembra de beber água em 20 minutos")
    item = c.get("/x/historico_acoes").json()["itens"][0]
    assert item["titulo"] == "Lembrete" and item["ok"] and item["pode_desfazer"] and abs(item["ts"] - time.time()) < 60
    assert c.post(f"/x/historico_acoes/desfazer/{item['id']}").json()["ok"] and de_pe() == []
    assert not c.post(f"/x/historico_acoes/desfazer/{item['id']}").json()["ok"]
    antes = next(x for x in c.get("/x/historico_acoes?dia=semana").json()["itens"] if x["id"] == item["id"])
    assert antes["desfeita"] and not antes["pode_desfazer"]
    assert c.get("/x/historico_acoes?dia=../etc&limite=-4").json()["dia"] == "hoje"
