"""Fase 3 da v6: Meu PC (score, limpeza com dry-run, processos, inicializacao, API, voz, stream)."""
from __future__ import annotations

import asyncio
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import config
import features
from features import commands

OLD = time.time() - 3 * 86400


@pytest.fixture
def pc(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "db" / "v6.db"))  # a pasta do banco e protegida
    for name in features.FLAGS:
        monkeypatch.delenv(f"FEATURE_{name.upper()}", raising=False)
        monkeypatch.delenv(f"JARVIS_FEATURE_{name.upper()}", raising=False)
    monkeypatch.setenv("FEATURE_PC_HEALTH", "true")
    monkeypatch.delenv("JARVIS_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_SECRET_KEY", raising=False)
    config._config = None
    import pc_health.api  # noqa: F401  registra voz e ferramentas
    yield
    config._config = None


def _old(path: Path, content: bytes = b"x" * 100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (OLD, OLD))
    return path


# ── health score ─────────────────────────────────────────────────────────────

def _snap(cpu=10, ram=30, disk=50, temp=None, swap=0, bat=None):
    return {"cpu": {"percent": cpu, "temp_c": temp}, "ram": {"percent": ram},
            "swap": {"total": 1 if swap else 0, "percent": swap},
            "disks": [{"mount": "/", "percent": disk, "system": True}], "battery": bat}


def test_score_pc_saudavel(pc):
    from pc_health.score import health
    h = health(_snap())
    assert h == {"score": 100, "grade": "otimo", "issues": []}


def test_score_desconta_e_ordena(pc):
    from pc_health.score import health, speech
    h = health(_snap(cpu=95, ram=85, disk=96, temp=92, swap=60, bat={"percent": 10, "plugged": False}),
               {"temp_bytes": 3 * 1024 ** 3, "startup_enabled": 20})
    assert h["score"] == 0 and h["grade"] == "critico"
    assert [i["area"] for i in h["issues"]][:2] == ["cpu", "disk"]
    assert speech(h, _snap(cpu=95, ram=85)).startswith("Saúde do PC: 0 de 100, crítica")
    assert health(_snap(cpu=60))["score"] == 95 and health(_snap(ram=75))["grade"] == "otimo"


def test_snapshot_real(pc):
    from pc_health import metrics
    metrics.prime()
    s = metrics.snapshot(top=3)
    assert 0 <= s["cpu"]["percent"] <= 100 and s["ram"]["total"] > 0
    assert any(d["system"] for d in s["disks"])
    assert len(s["processes"]["top"]) == 3
    top = metrics.top_processes(10, sort="mem")
    assert [p["rss"] for p in top] == sorted((p["rss"] for p in top), reverse=True)


# ── limpeza ──────────────────────────────────────────────────────────────────

@pytest.fixture
def temp_tree(tmp_path):
    root = tmp_path / "temp"
    outside = _old(tmp_path / "importante" / "nao-apagar.txt")
    old1 = _old(root / "a.tmp", b"1" * 1000)
    old2 = _old(root / "sub" / "deep" / "b.log", b"2" * 500)
    new = root / "novo.tmp"
    new.write_bytes(b"recente")
    (root / "link-para-fora").symlink_to(outside)
    (root / "dir-link").symlink_to(outside.parent, target_is_directory=True)
    return {"root": root, "outside": outside, "old": [old1, old2], "new": new}


@pytest.mark.skipif(sys.platform == "win32", reason="symlink exige privilegio no Windows")
def test_simulacao_nao_apaga_e_so_lista_elegiveis(pc, temp_tree):
    from pc_health import cleanup
    plan = cleanup.plan(24, roots=[temp_tree["root"]])
    assert plan["dry_run"] and plan["count"] == 2 and plan["bytes"] == 1500
    listed = {f["path"] for f in plan["largest"]}
    assert listed == {str(p) for p in temp_tree["old"]}
    assert all(p.exists() for p in temp_tree["old"])          # simulacao nao apaga


@pytest.mark.skipif(sys.platform == "win32", reason="symlink exige privilegio no Windows")
def test_execucao_apaga_so_o_plano(pc, temp_tree):
    from pc_health import cleanup
    plan = cleanup.plan(24, roots=[temp_tree["root"]])
    late = _old(temp_tree["root"] / "depois-da-simulacao.tmp")   # fora do plano
    res = cleanup.execute(plan["plan_id"])
    assert res["deleted"] == 2 and res["freed_bytes"] == 1500
    assert not any(p.exists() for p in temp_tree["old"])
    assert temp_tree["new"].exists() and late.exists()
    assert temp_tree["outside"].exists()                         # link nao foi seguido
    assert (temp_tree["root"] / "link-para-fora").is_symlink()
    assert temp_tree["root"].is_dir() and not (temp_tree["root"] / "sub").exists()  # vazias somem, raiz fica
    with pytest.raises(cleanup.PlanError, match="ja foi executado"):
        cleanup.execute(plan["plan_id"])


def test_arquivo_que_mudou_depois_da_simulacao_fica(pc, tmp_path):
    from pc_health import cleanup
    f = _old(tmp_path / "t" / "x.tmp")
    plan = cleanup.plan(24, roots=[tmp_path / "t"])
    f.write_bytes(b"conteudo novo, maior")
    os.utime(f, (OLD, OLD))
    res = cleanup.execute(plan["plan_id"])
    assert res["deleted"] == 0 and res["skipped"] == 1 and f.exists()


def test_plano_expira_e_id_invalido(pc, tmp_path, monkeypatch):
    from pc_health import cleanup
    _old(tmp_path / "t" / "x.tmp")
    plan = cleanup.plan(24, roots=[tmp_path / "t"])
    monkeypatch.setattr(cleanup, "PLAN_TTL_S", -1)
    with pytest.raises(cleanup.PlanError, match="expirado"):
        cleanup.execute(plan["plan_id"])
    with pytest.raises(cleanup.PlanError):
        cleanup.execute("nao-existe")


def test_pastas_do_jarvis_nunca_entram(pc, tmp_path, monkeypatch):
    from pc_health import cleanup
    rec = tmp_path / "t" / "gravacoes"
    _old(rec / "video.mp4")
    _old(tmp_path / "t" / "lixo.tmp")
    monkeypatch.setenv("JARVIS_RECORDINGS_DIR", str(rec))
    plan = cleanup.plan(24, roots=[tmp_path / "t"])
    assert [f["path"] for f in plan["largest"]] == [str(tmp_path / "t" / "lixo.tmp")]


def test_raizes_sao_pastas_temporarias(pc):
    from pc_health import cleanup
    roots = cleanup.temp_roots()
    assert roots and all(r.is_dir() for r in roots)
    assert Path.home().resolve() not in roots and Path("/").resolve() not in roots
    # CrashDumps so existe no Windows depois que algum programa trava
    assert all(any(x in str(r).lower() for x in ("tmp", "temp", "cache", "crashdumps")) for r in roots)


# ── processos ────────────────────────────────────────────────────────────────

@pytest.fixture
def child():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    time.sleep(0.2)
    yield p
    if p.poll() is None:
        p.kill()
    p.wait()


def test_encerrar_processo_com_token(pc, child):
    from pc_health import processes
    prev = processes.preview(child.pid)
    assert prev["dry_run"] and not prev["protected"] and prev["token"]
    assert child.poll() is None                                   # simulacao nao encerra
    with pytest.raises(processes.ProcessError, match="confirmacao"):
        processes.terminate(child.pid, "token-errado-000")
    res = processes.terminate(child.pid, prev["token"])
    assert res["ok"] and child.wait(timeout=5) is not None


def test_processos_protegidos(pc):
    import psutil

    from pc_health import processes
    assert processes.preview(os.getpid())["protected"]            # a propria Sexta-Feira
    if psutil.pid_exists(1):
        p1 = processes.preview(1)
        assert p1["protected"] and p1["token"] is None
    assert "systemd" in processes.ESSENCIAIS and "explorer.exe" in processes.ESSENCIAIS


# ── inicializacao: Linux (XDG) ───────────────────────────────────────────────

@pytest.fixture
def xdg(tmp_path, monkeypatch):
    user, system = tmp_path / "cfg", tmp_path / "sys"
    (system / "autostart").mkdir(parents=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user))
    monkeypatch.setenv("XDG_CONFIG_DIRS", str(system))
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    (system / "autostart" / "app.desktop").write_text("[Desktop Entry]\nName=Meu App\nExec=meuapp --tray\n")
    (system / "autostart" / "gnome-keyring-ssh.desktop").write_text("[Desktop Entry]\nName=Chaveiro\nExec=x\n")
    (system / "autostart" / "sessao.desktop").write_text(
        "[Desktop Entry]\nName=Sessao\nExec=y\nX-GNOME-AutoRestart=true\n")
    (system / "autostart" / "kde.desktop").write_text("[Desktop Entry]\nName=Kde\nExec=z\nOnlyShowIn=KDE;\n")
    return user / "autostart", system / "autostart"


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="XDG")
def test_xdg_lista_e_protege(pc, xdg):
    from pc_health import startup
    by = {e["id"]: e for e in startup.list_entries()}
    assert by["xdg:app.desktop"]["manageable"] and by["xdg:app.desktop"]["enabled"]
    assert by["xdg:gnome-keyring-ssh.desktop"]["protected"]
    assert by["xdg:sessao.desktop"]["protected"]
    assert not by["xdg:kde.desktop"]["active_here"]
    with pytest.raises(startup.StartupError, match="protegido"):
        startup.apply("xdg:sessao.desktop", False, "x" * 32)


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="XDG")
def test_xdg_desativa_e_reativa_sem_apagar_nada(pc, xdg):
    from pc_health import startup
    user_dir, sys_dir = xdg
    prev = startup.preview("xdg:app.desktop", enable=False)
    assert prev["dry_run"] and prev["token"] and not (user_dir / "app.desktop").exists()
    with pytest.raises(startup.StartupError, match="confirmacao"):
        startup.apply("xdg:app.desktop", False, "0" * 32)
    startup.apply("xdg:app.desktop", False, prev["token"])
    override = (user_dir / "app.desktop").read_text()
    assert "Hidden=true" in override and "X-JARVIS-Override=true" in override and "Exec=meuapp --tray" in override
    assert (sys_dir / "app.desktop").read_text().count("Hidden") == 0     # arquivo do sistema intacto
    assert not {e["id"]: e for e in startup.list_entries()}["xdg:app.desktop"]["enabled"]
    tok = startup.preview("xdg:app.desktop", enable=True)["token"]
    startup.apply("xdg:app.desktop", True, tok)
    assert not (user_dir / "app.desktop").exists()
    assert {e["id"]: e for e in startup.list_entries()}["xdg:app.desktop"]["enabled"]


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="XDG")
def test_xdg_entrada_do_usuario(pc, xdg):
    from pc_health import startup
    user_dir, _ = xdg
    user_dir.mkdir(parents=True)
    f = user_dir / "meu.desktop"
    f.write_text("[Desktop Entry]\nName=Meu\nExec=meu\n\n[Desktop Action x]\nHidden=keep\n")
    startup.apply("xdg:meu.desktop", False, startup.preview("xdg:meu.desktop", False)["token"])
    text = f.read_text()
    assert "Hidden=true" in text and "Hidden=keep" in text                # outra secao preservada
    startup.apply("xdg:meu.desktop", True, startup.preview("xdg:meu.desktop", True)["token"])
    assert "Hidden=false" in f.read_text() and f.exists()


# ── inicializacao: Windows (winreg falso) ────────────────────────────────────

class FakeWinreg:
    HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE = "HKCU", "HKLM"
    KEY_READ, KEY_SET_VALUE, REG_BINARY = 1, 2, 3

    def __init__(self):
        self.keys: dict[tuple[str, str], dict[str, object]] = {}

    def OpenKey(self, root, path, _r, _a):
        if (root, path) not in self.keys:
            raise OSError("nao existe")
        return (root, path)

    def CreateKeyEx(self, root, path, _r, _a):
        self.keys.setdefault((root, path), {})
        return (root, path)

    def CloseKey(self, _k):
        pass

    def EnumValue(self, key, i):
        items = list(self.keys[key].items())
        if i >= len(items):
            raise OSError("fim")
        return (*items[i], 1)

    def QueryValueEx(self, key, name):
        if name not in self.keys[key]:
            raise OSError("sem valor")
        return self.keys[key][name], 3

    def SetValueEx(self, key, name, _r, _t, data):
        self.keys[key][name] = data


def test_windows_startupapproved(pc, monkeypatch, tmp_path):
    from pc_health import startup
    w = FakeWinreg()
    w.keys[("HKCU", startup._RUN)] = {"Spotify": r"C:\Spotify.exe /min", "SecurityHealth": "x"}
    w.keys[("HKLM", startup._RUN)] = {"Driver": r"C:\drv.exe"}
    monkeypatch.setattr(startup, "_winreg", w)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.delenv("PROGRAMDATA", raising=False)
    monkeypatch.setattr(startup.sys, "platform", "win32")
    by = {e["id"]: e for e in startup.list_entries()}
    assert by["win:hkcu:Spotify"]["manageable"] and by["win:hkcu:Spotify"]["enabled"]
    assert not by["win:hklm:Driver"]["manageable"]                       # exige admin
    assert by["win:hkcu:SecurityHealth"]["protected"]
    tok = startup.preview("win:hkcu:Spotify", False)["token"]
    startup.apply("win:hkcu:Spotify", False, tok)
    data = w.keys[("HKCU", startup._APPROVED + "\\Run")]["Spotify"]
    assert len(data) == 12 and struct.unpack("<I", data[:4])[0] == 3
    assert w.keys[("HKCU", startup._RUN)]["Spotify"] == r"C:\Spotify.exe /min"  # valor original intacto
    assert not {e["id"]: e for e in startup.list_entries()}["win:hkcu:Spotify"]["enabled"]
    startup.apply("win:hkcu:Spotify", True, startup.preview("win:hkcu:Spotify", True)["token"])
    assert w.keys[("HKCU", startup._APPROVED + "\\Run")]["Spotify"][:1] == b"\x02"


# ── API e portao de seguranca ────────────────────────────────────────────────

@pytest.fixture
def client(pc):
    from pc_health.api import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_api_leitura(client):
    s = client.get("/api/pc/snapshot").json()
    assert 0 <= s["health"]["score"] <= 100
    procs = client.get("/api/pc/processes?sort=mem&limit=5").json()
    assert len(procs) == 5 and all("protected" in p for p in procs)
    assert client.get("/api/pc/processes/999999999").status_code == 404
    assert client.get("/api/pc/processes?limit=999").status_code == 422


def test_api_acao_exige_cabecalho_e_origem_local(client, pc, tmp_path, monkeypatch):
    from pc_health import cleanup
    _old(tmp_path / "t" / "x.tmp")
    monkeypatch.setattr(cleanup, "temp_roots", lambda: [tmp_path / "t"])
    plan = client.post("/api/pc/cleanup/plan", json={"min_age_hours": 24}).json()
    body = {"plan_id": plan["plan_id"], "confirm": True}
    assert client.post("/api/pc/cleanup/execute", json=body).status_code == 403            # sem cabecalho
    r = client.post("/api/pc/cleanup/execute", json=body, headers={"X-Jarvis-Confirm": "1"})
    assert r.status_code == 403 and "deste PC" in r.json()["detail"]                       # testclient nao e local
    assert client.post("/api/pc/cleanup/execute", json={"plan_id": plan["plan_id"]},
                       headers={"X-Jarvis-Confirm": "1"}).status_code in (403, 422)
    monkeypatch.setenv("JARVIS_API_KEY", "chave")                                          # autenticacao configurada
    assert client.post("/api/pc/cleanup/execute", json={"plan_id": plan["plan_id"]},
                       headers={"X-Jarvis-Confirm": "1"}).status_code == 422               # confirm obrigatorio
    r = client.post("/api/pc/cleanup/execute", json=body, headers={"X-Jarvis-Confirm": "1"})
    assert r.status_code == 200 and r.json()["deleted"] == 1
    log = client.get("/api/pc/log").json()
    assert [x["action"] for x in log][:2] == ["cleanup.execute", "cleanup.plan"]


def test_api_local_sem_autenticacao(pc, child):
    from pc_health.api import router
    app = FastAPI()
    app.include_router(router)

    async def from_loopback(scope, receive, send):  # requisicao vinda do proprio PC
        scope["client"] = ("127.0.0.1", 50000)
        await app(scope, receive, send)

    local = TestClient(from_loopback)
    prev = local.get(f"/api/pc/processes/{child.pid}").json()
    r = local.post(f"/api/pc/processes/{child.pid}/terminate", headers={"X-Jarvis-Confirm": "1"},
                   json={"token": prev["token"], "confirm": True})
    assert r.status_code == 200 and r.json()["ok"]


# ── voz, ferramentas, stream ─────────────────────────────────────────────────

@pytest.mark.parametrize("frase,nome", [
    ("Sexta-Feira, como está meu PC?", "pc_status"), ("saúde do computador", "pc_status"),
    ("o pc está lento", "pc_status"), ("o que está pesando o PC?", "pc_top"),
    ("quais programas estão consumindo mais memória", "pc_top"),
    ("limpar arquivos temporários", "pc_limpar"), ("limpa o PC", "pc_limpar"),
])
def test_voz(pc, monkeypatch, tmp_path, frase, nome):
    from pc_health import cleanup
    monkeypatch.setattr(cleanup, "temp_roots", lambda: [tmp_path])
    r = commands.interceptar(frase)
    assert r is not None and r.comando == nome, frase


def test_voz_limpeza_so_simula(pc, monkeypatch, tmp_path):
    from pc_health import cleanup
    f = _old(tmp_path / "t" / "x.tmp")
    monkeypatch.setattr(cleanup, "temp_roots", lambda: [tmp_path / "t"])
    r = commands.interceptar("limpar arquivos temporários")
    assert "Nada foi apagado" in r.texto and r.ui["cleanup_plan"] and f.exists()


def test_frases_da_v5_seguem(pc):
    for frase in ("status do sistema", "monitor do sistema", "mostrar dados", "analise o codigo do pc"):
        assert commands.interceptar(frase) is None, frase


def test_ferramentas_so_leem(pc):
    from core.tool_registry import get_tool
    for name in ("pc_health", "pc_top_processes", "pc_cleanup_preview", "pc_startup_apps"):
        t = get_tool(name)
        assert t is not None and t.read_only, name
    assert '"score"' in get_tool("pc_health").handler()


def test_stream_so_com_assinante(pc, monkeypatch):
    from pc_health import api
    sent = []

    async def fake_publish(topic, type_, data=None):
        sent.append((topic, type_))
        return 1

    monkeypatch.setattr(api.hub, "publish", fake_publish)
    monkeypatch.setattr(api, "STREAM_S", 0.05)

    async def run():
        api._on_topic("pc", 1)
        assert api._stream is not None
        await asyncio.sleep(0.6)
        api._on_topic("pc", 0)
        assert api._stream is None
        n = len(sent)
        await asyncio.sleep(0.3)
        return n

    n = asyncio.run(run())
    assert n >= 1 and len(sent) == n and sent[0] == ("pc", "pc.snapshot")
