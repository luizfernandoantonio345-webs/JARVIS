"""Fase 2 da v6: produtividade (store, agendador, copiados, gravacao, rotinas, voz, API)."""
from __future__ import annotations

import os
import stat
import sys
import textwrap
import time
from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import config
import features
from features import commands


@pytest.fixture
def prod(monkeypatch, tmp_path):
    """Banco temporario, FEATURE_PRODUCTIVITY ligada e notificacao nativa desligada."""
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "v6.db"))
    from services import lembretes
    monkeypatch.setattr(lembretes, "DB", tmp_path / "lembretes.db")   # sistema unico de lembretes
    for name in features.FLAGS:
        monkeypatch.delenv(f"FEATURE_{name.upper()}", raising=False)
        monkeypatch.delenv(f"JARVIS_FEATURE_{name.upper()}", raising=False)
    monkeypatch.setenv("FEATURE_PRODUCTIVITY", "true")
    config._config = None
    from productivity import api, notify, store
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(notify, "native", lambda t, b: sent.append((t, b)) or True)
    store.notified = sent  # type: ignore[attr-defined]
    yield store
    config._config = None
    _ = api  # import registra ferramentas e comandos


@pytest.fixture
def client(prod):
    from productivity.api import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ── tarefas, lembretes, recorrencia ──────────────────────────────────────────

def test_tarefas(prod):
    a = prod.todo_add("comprar pao")
    prod.todo_add("revisar contrato", "2026-12-31")
    assert prod.todo_set_done(a["id"], True)
    pend = prod.todo_list(include_done=False)
    assert [t["title"] for t in pend] == ["revisar contrato"]
    assert prod.todo_delete(a["id"]) and not prod.todo_delete(a["id"])


@pytest.mark.parametrize("rec,start,now,expected", [
    ("daily", datetime(2026, 1, 1, 8), datetime(2026, 1, 1, 8, 0, 1), datetime(2026, 1, 2, 8)),
    ("daily", datetime(2026, 1, 1, 8), datetime(2026, 1, 5, 9), datetime(2026, 1, 6, 8)),  # PC desligado
    ("weekdays", datetime(2026, 1, 2, 8), datetime(2026, 1, 2, 8, 0, 1), datetime(2026, 1, 5, 8)),  # sexta -> segunda
    ("weekly", datetime(2026, 1, 1, 8), datetime(2026, 1, 1, 9), datetime(2026, 1, 8, 8)),
    ("monthly", datetime(2026, 1, 31, 8), datetime(2026, 1, 31, 9), datetime(2026, 2, 28, 8)),
    ("monthly", datetime(2028, 1, 31, 8), datetime(2028, 1, 31, 9), datetime(2028, 2, 29, 8)),  # bissexto
])
def test_proxima_ocorrencia(prod, rec, start, now, expected):
    assert prod.next_occurrence(start.timestamp(), rec, now.timestamp()) == expected.timestamp()


def test_lembrete_unico_dispara_uma_vez_pelo_sistema_unico(prod):
    from productivity import scheduler
    from services import lembretes
    now = time.time()
    r = prod.reminder_add("beber agua", now + 1)
    assert scheduler.tick(now + 5)["reminders"] == []          # a v6 nao dispara mais (duplicava)
    assert [t for _, t, _ in lembretes.vencidos(now + 5)] == ["beber agua"]
    assert lembretes.vencidos(now + 65) == []
    assert prod.reminder_list(active_only=True) == []
    assert prod.reminder_list()[0]["id"] == r["id"]


def test_lembrete_recorrente_reagenda(prod):
    from services import lembretes
    now = time.time()
    r = prod.reminder_add("remedio", now + 1, "daily")
    assert r["recurrence"] == "daily"
    lembretes.vencidos(now + 5)
    (again,) = prod.reminder_list(active_only=True)
    assert again["id"] == r["id"] and again["due_at"] == pytest.approx(r["due_at"] + 86400, abs=3700)


def test_recorrencias_da_pagina_ida_e_volta(prod):
    from datetime import datetime as dt
    quarta = dt(2030, 1, 2, 9, 0).timestamp()
    for rec in ("none", "daily", "weekdays", "weekly", "monthly"):
        r = prod.reminder_add(f"x {rec}", quarta, rec)
        assert r["recurrence"] == rec, rec
    from services import lembretes
    with lembretes._conn() as c:
        assert dict(c.execute("SELECT texto, dias FROM lembretes"))["x weekly"] == "2"


def test_mensal_cai_no_mesmo_dia(prod):
    from datetime import datetime as dt
    from services import lembretes
    q = dt(2030, 1, 31, 9, 0).timestamp()
    assert dt.fromtimestamp(lembretes._proxima(q, "M", q)) == dt(2030, 2, 28, 9, 0)


def test_lembretes_ditos_por_voz_aparecem_na_pagina(prod):
    from services import lembretes
    lembretes.criar("academia", time.time() + 3600, dias="01234")
    (r,) = prod.reminder_list()
    assert r["text"] == "academia" and r["recurrence"] == "weekdays"
    assert prod.reminder_delete(r["id"]) and prod.reminder_list() == []


def test_lembretes_antigos_da_v6_migram(prod):
    prod.db.execute("INSERT INTO prod_reminders(text, due_at, recurrence, created_at) VALUES(?, ?, ?, ?)",
                    ("antigo", time.time() + 600, "daily", time.time()))
    prod._migrado = False
    assert [r["text"] for r in prod.reminder_list()] == ["antigo"]
    assert prod.db.rows("SELECT * FROM prod_reminders") == []


def test_recorrencia_invalida(prod):
    with pytest.raises(ValueError):
        prod.reminder_add("x", time.time(), "hourly")


# ── habitos ──────────────────────────────────────────────────────────────────

def test_habito_sequencia_e_meta(prod):
    h = prod.habit_add("Leitura", weekly_goal=3)
    hoje = date(2026, 12, 10)  # quinta
    for d in (0, 1, 2, 4):
        prod.habit_check(h["id"], hoje - timedelta(days=d))
    s = prod.habit_get(h["id"], today=hoje)
    assert s["streak"] == 3 and s["done_today"]
    assert s["week_count"] == 3 and s["goal_met"]  # semana de seg 7 a qui 10: dias 8, 9 e 10 (o 6 e da anterior)
    assert s["last7"] == [False, False, True, False, True, True, True]


def test_habito_sequencia_conta_ate_ontem_se_hoje_nao_marcado(prod):
    h = prod.habit_add("Academia")
    hoje = date(2026, 12, 10)
    prod.habit_check(h["id"], hoje - timedelta(days=1))
    prod.habit_check(h["id"], hoje - timedelta(days=2))
    s = prod.habit_get(h["id"], today=hoje)
    assert s["streak"] == 2 and not s["done_today"]
    prod.habit_check(h["id"], hoje - timedelta(days=1), checked=False)
    assert prod.habit_get(h["id"], today=hoje)["streak"] == 0


# ── timers e pomodoro ────────────────────────────────────────────────────────

def test_timer_pausa_e_retoma(prod):
    t = prod.timer_start(60, "cha")
    assert prod.timer_pause(t["id"])
    left = prod.timer_get(t["id"])["seconds_left"]
    time.sleep(0.2)
    assert prod.timer_get(t["id"])["seconds_left"] == left  # pausado nao anda
    assert prod.timer_resume(t["id"])
    assert prod.timer_get(t["id"])["status"] == "running"
    assert not prod.timer_resume(t["id"])


def test_pomodoro_dispara_pausa(prod):
    from productivity import scheduler
    t = prod.timer_start(0.01, "Pomodoro", kind="pomodoro")
    fired = scheduler.tick(time.time() + 1)
    assert fired["timers"] == [t["id"]]
    (brk,) = prod.timer_list()
    assert brk["kind"] == "pomodoro_break" and brk["duration"] == 300
    assert prod.notified[0][0] == "Pomodoro"


def test_timer_pausado_nao_dispara(prod):
    from productivity import scheduler
    t = prod.timer_start(1, "x")
    prod.timer_pause(t["id"])
    assert scheduler.tick(time.time() + 10)["timers"] == []
    assert prod.timer_cancel() == 1 and prod.timer_list() == []


# ── copiados ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "-----BEGIN RSA PRIVATE KEY-----\nabc", "AKIAIOSFODNN7EXAMPLE", "ghp_" + "a1B2" * 9,
    "sk-ant-api03-" + "x" * 30, "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJl",
    "senha: hunter2", "Tr0ub4dor&3", "kP9xQ2mZ7vL4nR8sT1wY6bC3dF5gH0jJ",
])
def test_segredos_nao_sao_guardados(prod, text):
    from productivity import clipboard
    assert clipboard.looks_secret(text)
    assert clipboard.capture(text) is None


@pytest.mark.parametrize("text", [
    "comprar pao e leite", "https://example.com/a?b=1", "Report_2024.pdf", "v1.2.3",
    "R$150,00", "joao@example.com", "def main():\n    pass", "12345678",
])
def test_texto_comum_e_guardado(prod, text):
    from productivity import clipboard
    assert not clipboard.looks_secret(text)
    assert clipboard.capture(text) is not None


def test_copiados_limite_e_fixados(prod, monkeypatch):
    monkeypatch.setattr(prod, "CLIPBOARD_LIMIT", 5)
    first = prod.clip_add("primeiro", "h0")
    prod.clip_pin(first["id"], True)
    for i in range(1, 10):
        prod.clip_add(f"item {i}", f"h{i}")
    items = prod.clip_list()
    assert len(items) == 5 and items[0]["content"] == "primeiro"  # fixado fica e vem primeiro
    assert prod.clip_add("item 9", "h9") is None                    # repetido seguido nao duplica
    assert [i["content"] for i in prod.clip_list("item 9")] == ["item 9"]
    assert prod.clip_list("100%") == []                              # curinga do LIKE escapado
    assert prod.clip_clear(keep_pinned=True) == 4
    assert [i["content"] for i in prod.clip_list()] == ["primeiro"]


# ── gravacao de tela (ffmpeg falso) ──────────────────────────────────────────

@pytest.fixture
def fake_ffmpeg(tmp_path, monkeypatch):
    exe = tmp_path / "ffmpeg"
    exe.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import sys, pathlib
        pathlib.Path(sys.argv[-1]).write_bytes(b"video")
        sys.stdin.read(1)  # espera o 'q'
    """))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("JARVIS_FFMPEG", str(exe))
    monkeypatch.setenv("JARVIS_RECORDINGS_DIR", str(tmp_path / "rec"))
    monkeypatch.setenv("DISPLAY", os.getenv("DISPLAY", ":0"))
    return exe


@pytest.mark.skipif(sys.platform == "win32", reason="ffmpeg falso e um script com shebang")
def test_gravacao_inicia_e_para(prod, fake_ffmpeg):
    from productivity import recorder
    st = recorder.start()
    assert st["recording"] and st["file"].endswith(".mp4")
    with pytest.raises(RuntimeError):
        recorder.start()
    out = recorder.stop()
    assert out["stopped"] and out["size"] == 5 and not out["recording"]
    assert [f["name"] for f in recorder.list_recordings()] == [os.path.basename(out["file"])]
    assert recorder.stop()["stopped"] is False


def test_gravacao_sem_ffmpeg(prod, monkeypatch, tmp_path):
    from productivity import recorder
    monkeypatch.setenv("JARVIS_FFMPEG", str(tmp_path / "nao-existe"))
    with pytest.raises(RuntimeError, match="ffmpeg"):
        recorder.start()


# ── rotinas ──────────────────────────────────────────────────────────────────

def test_validacao_de_passos(prod):
    from productivity.routines import RoutineError, validate_steps
    ok = validate_steps([{"type": "open_url", "url": "https://music.example/p"},
                         {"type": "timer", "minutes": 25, "label": "Foco"},
                         {"type": "open_app", "app": "Visual Studio Code"}])
    assert ok[1] == {"type": "timer", "minutes": 25.0, "label": "Foco"}
    for bad in ([], [{"type": "shell", "cmd": "rm -rf /"}],
                [{"type": "open_url", "url": "file:///etc/passwd"}],
                [{"type": "open_url", "url": "javascript:alert(1)"}],
                [{"type": "open_app", "app": "calc & del C:\\*"}],
                [{"type": "wait", "seconds": 3600}]):
        with pytest.raises(RoutineError):
            validate_steps(bad)


def test_gatilho_nao_colide_com_a_v5(prod):
    from productivity.routines import RoutineError, validate_triggers
    assert validate_triggers(["Sexta-Feira, Modo Foco!", "modo foco"]) == ["modo foco"]
    for bad in ("mostrar codigo agora", "modo alerta", "fechar tudo"):
        with pytest.raises(RoutineError):
            validate_triggers([bad])


def test_rotina_executa_em_ordem_e_continua_apos_falha(prod, monkeypatch):
    from productivity import routines
    opened = []
    monkeypatch.setattr(routines, "_open_url", lambda u: opened.append(u) or "aberto")
    monkeypatch.setattr(routines, "_open_app", lambda a: (_ for _ in ()).throw(OSError("nao achei")))
    r = prod.routine_save("modo foco", ["modo foco"], routines.validate_steps([
        {"type": "open_app", "app": "spotify"},
        {"type": "play", "url": "https://open.spotify.com/playlist/x"},
        {"type": "timer", "minutes": 25, "label": "Foco"},
        {"type": "say", "text": "Bom trabalho, senhor."}]))
    res = routines.run(r)
    assert (res["ok"], res["total"]) == (3, 4) and not res["results"][0]["ok"]
    assert opened == ["https://open.spotify.com/playlist/x"]
    assert res["speech"] == "Bom trabalho, senhor."
    assert prod.timer_list()[0]["label"] == "Foco"
    assert prod.routine_get(r["id"])["last_run"]


def test_rotina_recursiva_tem_limite(prod):
    from productivity import routines
    prod.routine_save("a", [], [{"type": "routine", "name": "a"}])
    res = routines.run(prod.routine_find("a"))
    assert res["ok"] == 1  # para na profundidade maxima em vez de estourar a pilha


# ── voz ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("frase,nome", [
    ("Sexta-Feira, iniciar timer de 5 minutos", "timer_iniciar"),
    ("timer de dez minutos para o cafe", "timer_iniciar"),
    ("começar pomodoro", "pomodoro"),
    ("cancelar timer", "timer_cancelar"),
    ("me lembra de beber água em 30 minutos", "lembrete_em"),
    ("me lembre de treinar amanhã às 7:30", "lembrete_as"),
    ("adicionar tarefa comprar pão", "tarefa_add"),
    ("quais são minhas tarefas?", "tarefa_listar"),
    ("gravar a tela", "gravar_iniciar"),
])
def test_comandos_de_voz(prod, monkeypatch, frase, nome):
    from productivity import recorder
    monkeypatch.setattr(recorder, "start", lambda: {"recording": True})
    r = commands.interceptar(frase)
    assert r is not None and r.comando == nome, frase


def test_voz_cria_os_itens(prod):
    commands.interceptar("iniciar timer de 5 minutos")
    commands.interceptar("me lembra de beber agua em 30 minutos")
    commands.interceptar("adicionar tarefa comprar pao")
    assert prod.timer_list()[0]["duration"] == 300
    (rem,) = prod.reminder_list()
    assert rem["text"] == "beber agua" and rem["due_at"] == pytest.approx(time.time() + 1800, abs=5)
    assert prod.todo_list()[0]["title"] == "Comprar pao"


def test_frases_da_v5_e_conversa_seguem_para_o_llm(prod):
    for frase in ("mostrar codigo", "modo alerta", "qual o timer ideal para estudar?",
                  "me fale sobre lembretes em python", "o que e um habito?"):
        assert commands.interceptar(frase) is None, frase


def test_gatilho_de_rotina_por_voz(prod):
    prod.routine_save("bom dia", ["bom dia jarvis"], [{"type": "say", "text": "Bom dia, senhor."}])
    r = commands.interceptar("Bom dia, Sexta-Feira!")
    assert r is not None and r.comando == "rotina:bom dia" and r.texto == "Bom dia, senhor."


def test_sem_flag_voz_nao_intercepta(prod, monkeypatch):
    monkeypatch.delenv("FEATURE_PRODUCTIVITY")
    config._config = None
    assert commands.interceptar("iniciar timer de 5 minutos") is None


def test_exemplos_nao_colidem_com_a_v5(prod):
    for c in commands.registrados():
        for ex in c.exemplos:
            assert commands.colide_com_v5(ex) is None, (c.nome, ex)


# ── ferramentas dos agentes ──────────────────────────────────────────────────

def test_ferramentas_registradas(prod):
    from core.tool_registry import get_tool
    for name in ("todo_add", "todo_list", "todo_complete", "reminder_add", "reminder_list",
                 "habit_check", "habit_list", "timer_start", "timer_list", "clipboard_search",
                 "routine_list", "routine_run", "screen_record"):
        assert get_tool(name) is not None, name
    assert get_tool("todo_list").read_only and not get_tool("todo_add").read_only
    assert '"title": "x"' in get_tool("todo_add").handler(title="x")
    assert "ERRO" in get_tool("reminder_add").handler(text="x")
    assert "ERRO" in get_tool("timer_start").handler(minutes=99999)


# ── API ──────────────────────────────────────────────────────────────────────

def test_api_crud(client):
    t = client.post("/api/productivity/todos", json={"title": "ler"}).json()
    assert client.patch(f"/api/productivity/todos/{t['id']}", json={"done": True}).status_code == 200
    assert client.delete("/api/productivity/todos/999").status_code == 404
    assert client.post("/api/productivity/todos", json={"title": ""}).status_code == 422

    assert client.post("/api/productivity/reminders",
                       json={"text": "x", "due_at": time.time() + 60, "recurrence": "yearly"}).status_code == 422
    h = client.post("/api/productivity/habits", json={"name": "Agua"}).json()
    assert client.post("/api/productivity/habits", json={"name": "agua"}).status_code == 409
    assert client.post(f"/api/productivity/habits/{h['id']}/check", json={}).json()["done_today"]

    tm = client.post("/api/productivity/timers", json={"seconds": 1, "kind": "pomodoro"}).json()
    assert tm["duration"] == 1500
    assert client.post(f"/api/productivity/timers/{tm['id']}", json={"action": "pause"}).json()["status"] == "paused"
    assert client.post(f"/api/productivity/timers/{tm['id']}", json={"action": "resume"}).json()["status"] == "running"
    assert client.post(f"/api/productivity/timers/{tm['id']}", json={"action": "resume"}).status_code == 404
    cancel = client.post(f"/api/productivity/timers/{tm['id']}", json={"action": "cancel"})
    assert cancel.json()["status"] == "cancelled"
    assert client.get("/api/productivity/timers").json() == []
    assert client.post("/api/productivity/timers", json={"seconds": 0}).status_code == 422


def test_api_rotinas_validam(client):
    base = {"name": "foco", "triggers": ["modo foco"], "steps": [{"type": "say", "text": "ok"}]}
    assert client.post("/api/productivity/routines", json=base).status_code == 201
    assert client.post("/api/productivity/routines", json={**base, "name": "outra"}).status_code == 409
    assert client.post("/api/productivity/routines",
                       json={**base, "name": "x", "triggers": ["modo alerta"]}).status_code == 422
    assert client.post("/api/productivity/routines",
                       json={**base, "name": "y", "triggers": [],
                             "steps": [{"type": "open_url", "url": "file:///etc"}]}).status_code == 422
    rid = client.get("/api/productivity/routines").json()["routines"][0]["id"]
    assert client.post(f"/api/productivity/routines/{rid}/run").json()["speech"] == "ok"


def test_api_copiados_pausa(client, prod):
    assert client.post("/api/productivity/clipboard/pause", json={"paused": True}).json() == {"paused": True}
    body = client.get("/api/productivity/clipboard").json()
    assert body["paused"] and body["items"] == []


def test_rotas_so_com_flag(prod, monkeypatch):
    from features import mount
    monkeypatch.delenv("FEATURE_PRODUCTIVITY")
    config._config = None
    app = FastAPI()
    mount.mount(app)
    assert not any(r.path.startswith("/api/productivity") for r in app.routes)
    monkeypatch.setenv("FEATURE_PRODUCTIVITY", "1")
    config._config = None
    app = FastAPI()
    mount.mount(app)
    assert any(r.path == "/api/productivity/todos" for r in app.routes)


def test_voz_preserva_acentos_e_maiusculas(prod):
    commands.interceptar("Sexta-Feira, adicionar tarefa ligar pra Conceição")
    commands.interceptar("me lembra de comprar pão em 10 minutos")
    commands.interceptar("timer de 5 minutos para o café")
    assert prod.todo_list()[0]["title"] == "Ligar pra Conceição"
    assert prod.reminder_list()[0]["text"] == "comprar pão"
    assert prod.timer_list()[0]["label"] == "O café"


def test_habito_e_rotina_achados_sem_acento(prod):
    prod.habit_add("Meditação")
    r = commands.interceptar("marcar hábito meditacao")
    assert r is not None and r.texto.startswith("Meditação marcado")
    prod.routine_save("Manhã", [], [{"type": "say", "text": "ok"}])
    assert prod.routine_find("manha")["name"] == "Manhã"


@pytest.mark.parametrize("texto", ["Sexta-Feira, Adicionar tarefa comprar Pão!", "  Ei Sexta-Feira: às 15h.  ",
                                   "timer de 1,5 minutos", "İstanbul ﬁ", ""])
def test_normalizacao_mantem_original_alinhado(texto):
    frase, orig = commands.normalizar_par(texto)
    assert len(frase) == len(orig)
    assert frase == commands.normalizar(texto)
