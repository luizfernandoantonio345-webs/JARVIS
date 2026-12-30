"""O verificador ("o que falta configurar?"), o guia da primeira abertura e o scripts/instalar.sh."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import extras
from extras import primeiros_passos as pp
from services import chat_service as cs, session_store

RAIZ = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def nova(monkeypatch, tmp_path):
    """Instalacao nova: sem conta, sem historico, sem Ollama de verdade."""
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "x"))
    monkeypatch.setattr(session_store, "_DB_PATH", tmp_path / "memory.db")
    for v in ("EMAIL_ENDERECO", "EMAIL_SENHA_APP", "ICAL_URL", "CASA_URL", "CASA_TOKEN", "SPOTIFY_CLIENT_ID", "SECRET_KEY"):
        monkeypatch.delenv("JARVIS_" + v, raising=False)
    monkeypatch.setattr(pp, "_modelos", lambda: ["smollm2:135m"])
    monkeypatch.setattr(pp, "_tem_microfone", lambda: False)
    monkeypatch.setattr(pp, "find_spec", lambda n: object())
    monkeypatch.setattr("extras._ver_tela.leitura.modelo_visao", lambda: "")
    monkeypatch.setenv("JARVIS_VOICE_ENABLED", "true")
    monkeypatch.setattr(pp.shutil, "which", lambda c: None)


@pytest.fixture
def web():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


def item(id_):
    return pp.conferir(id_)[0]


def test_lista_todos_com_o_passo():
    lista = pp.conferir()
    assert {"modelo", "voz", "microfone", "ocr", "visao", "email", "agenda", "casa", "celular", "push"} <= {x["id"] for x in lista}
    assert all(x["ligado"] or x["passo"] for x in lista)
    assert item("modelo")["ligado"] and not item("email")["ligado"]


def test_modelo_ausente_e_ollama_parado(monkeypatch):
    monkeypatch.setattr(pp, "_modelos", lambda: ["outro:7b"])
    assert item("modelo")["comando"] == "ollama pull smollm2:135m"
    monkeypatch.setattr(pp, "_modelos", lambda: None)
    assert item("modelo")["comando"] == "./scripts/instalar.sh"
    monkeypatch.setattr(pp.shutil, "which", lambda c: "/usr/bin/" + c)
    assert "não respondeu" in item("modelo")["passo"]


def test_segredo_nunca_aparece(monkeypatch, web):
    monkeypatch.setenv("JARVIS_EMAIL_ENDERECO", "eu@gmail.com")
    monkeypatch.setenv("JARVIS_EMAIL_SENHA_APP", "abcd efgh ijkl mnop")
    monkeypatch.setenv("JARVIS_CASA_URL", "http://casa.local:8123")
    monkeypatch.setenv("JARVIS_CASA_TOKEN", "tok-secreto")
    monkeypatch.setenv("JARVIS_ICAL_URL", "https://exemplo.com/privado.ics")
    assert item("email")["ligado"] and item("casa")["ligado"] and item("agenda")["ligado"]
    texto = web.get("/x/primeiros_passos").text + pp.responder("o que falta configurar?", "s")[0]
    assert not any(s in texto for s in ("eu@gmail", "efgh", "tok-secreto", "privado.ics", "casa.local"))


def test_um_que_quebra_nao_derruba_os_outros(monkeypatch):
    monkeypatch.setattr(pp, "_modelo", lambda: 1 / 0)
    assert "não consegui conferir" in item("modelo")["passo"] and len(pp.conferir()) == len(pp._RECURSOS)


@pytest.mark.parametrize("frase, alvo", [
    ("o que falta configurar?", ""), ("Friday, o que ainda falta configurar em você?", ""), ("falta configurar alguma coisa?", ""),
    ("quais recursos estão ligados?", ""), ("mostra os primeiros passos", ""),
    ("como configuro o e-mail?", "email"), ("como eu ativo a agenda?", "agenda"), ("como faço para configurar a casa inteligente?", "casa"),
])
def test_entende(frase, alvo):
    assert pp._pedido(frase) == alvo


@pytest.mark.parametrize("frase", [
    "o que falta no projeto açaí?", "o que falta configurar no projeto açaí?", "o que falta instalar no servidor?", "o que falta ligar?",
    "como configuro o nginx?", "como configurar CORS no FastAPI?", "como ativo o ambiente virtual do Python?", "liga a luz da sala",
    "falta muito para o fim do ano?", "quais são os primeiros passos para aprender Docker?", "como configuro o e-mail no Outlook?",
    "configura um lembrete para amanhã às 9h",
])
def test_nao_rouba_a_conversa(frase):
    assert not pp.serve(frase, "s")


def test_pela_conversa():
    ev = [e for e in cs.responder("o que falta configurar?", "s1") if e.get("response")][-1]
    assert "JARVIS_EMAIL_ENDERECO" in ev["response"] and "Já ligado: Modelo de linguagem" in ev["response"]
    ev = [e for e in cs.responder("como configuro a casa inteligente?", "s1") if e.get("response")][-1]
    assert "JARVIS_CASA_URL" in ev["response"]


def test_fala_diz_quando_falta_o_essencial(monkeypatch):
    assert "essencial está pronto" in pp.responder("o que falta configurar?", "s")[1]
    monkeypatch.setattr(pp, "_modelos", lambda: None)
    assert "Falta o essencial" in pp.responder("o que falta configurar?", "s")[1]


def test_guia_some_quando_dispensado(web):
    assert web.get("/x/primeiros_passos/guia").json()["guia"]
    assert web.get("/x/primeiros_passos/guia").json()["guia"]
    assert web.post("/x/primeiros_passos/dispensar").json()["ok"]
    assert not web.get("/x/primeiros_passos/guia").json()["guia"]


def test_guia_some_quando_concluido(web, monkeypatch):
    assert web.get("/x/primeiros_passos").json()["guia"]
    session_store.append_message("s1", "user", "oi")
    monkeypatch.setattr(pp, "_modelos", lambda: None)              # conversou, mas falta o essencial
    assert web.get("/x/primeiros_passos").json()["guia"]
    monkeypatch.setattr(pp, "_modelos", lambda: ["smollm2:135m"])
    assert not web.get("/x/primeiros_passos").json()["guia"]
    assert not web.get("/x/primeiros_passos/guia").json()["guia"]


def test_guia_nao_aparece_para_quem_ja_usa(web):
    session_store.append_message("s1", "user", "oi")
    assert not web.get("/x/primeiros_passos/guia").json()["guia"]


def test_prova_nao_conta_como_historico():
    session_store.append_message("prova-1", "user", "oi")
    assert pp.mostrar_guia()


def test_so_deste_pc():
    import asyncio
    import httpx
    import main

    async def de(ip):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(main.app, client=(ip, 5000)), base_url="http://testserver") as c:
            return (await c.get("/x/primeiros_passos")).status_code
    assert asyncio.run(de("192.168.0.9")) == 403 and asyncio.run(de("127.0.0.1")) == 200


# ── scripts/instalar.sh ──────────────────────────────────────────────────────

so_linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="instalador de Linux")
COMUNS = ("bash sh env uname grep sed awk head tail cut tr cat cp chmod mkdir dirname df sha256sum sleep nohup touch rm printf").split()


class Maquina:
    """Um projeto minimo e um PATH so com comandos escolhidos; o que e falso anota em `log`."""

    def __init__(self, base: Path):
        self.raiz, self.bin, self.casa, self.registro = base / "friday", base / "bin", base / "home", base / "log"
        for p in (self.raiz / "scripts", self.raiz / "backend", self.bin, self.casa):
            p.mkdir(parents=True)
        shutil.copy(RAIZ / "scripts/instalar.sh", self.raiz / "scripts/instalar.sh")
        shutil.copy(RAIZ / ".env.example", self.raiz / ".env.example")
        (self.raiz / "backend/requirements.txt").write_text("fastapi\n", encoding="utf-8")
        self.registro.write_text("", encoding="utf-8")
        for c in COMUNS:
            if (onde := shutil.which(c)):
                (self.bin / c).symlink_to(onde)
        self.falso("df", "printf 'x\\nx 1 1 104857600 1 /\\n'")
        for c in ("ffmpeg", "xclip", "tesseract", "apt-get", "sudo"):
            self.falso(c)
        self.falso("ldconfig", "echo libportaudio.so.2")
        self.falso("systemctl", "exit 1")
        # python: responde a versao; "-m venv" cria um .venv que usa este mesmo falso
        self.falso("python3.12", 'case "$*" in *"import torch"*) exit 1;; '
                                 '"-m venv .venv") mkdir -p .venv/bin; cp "$0" .venv/bin/python;; '
                                 '*download_model*) mkdir -p models/whisper/models--Systran--faster-whisper-small;; esac')
        self.falso("curl", 'case "$*" in *11434*) exit 0;; *install.sh*) echo "echo BAIXADO";; *) exit 7;; esac')

    def falso(self, nome, corpo=""):
        p = self.bin / nome
        p.unlink(missing_ok=True)
        p.write_text(f'#!/bin/bash\necho "{nome} $*" >> "{self.registro}"\n{corpo}\n', encoding="utf-8")
        p.chmod(0o755)

    def ollama(self, *modelos):
        linhas = "".join(f"echo '{m} id 1GB'; " for m in modelos)
        self.falso("ollama", f'[ "$1" = list ] && {{ echo NAME; {linhas} }}; exit 0')

    def rodar(self, *args, entrada=""):
        env = {"PATH": str(self.bin), "HOME": str(self.casa)}
        r = subprocess.run([str(self.bin / "bash"), "scripts/instalar.sh", *args], cwd=self.raiz, env=env,
                           input=entrada, capture_output=True, text=True, encoding="utf-8", timeout=60)
        return r.returncode, r.stdout + r.stderr

    def log(self):
        return self.registro.read_text(encoding="utf-8")

    def chamou(self, *trechos):
        """Algum comando rodou comecando por um destes? (o caminho da pasta de teste tem "sudo" no nome)"""
        return any(li.startswith(trechos) for li in self.log().splitlines())

    def env(self):
        return dict(li.split("=", 1) for li in (self.raiz / ".env").read_text(encoding="utf-8").splitlines()
                    if "=" in li and not li.startswith("#"))


@pytest.fixture
def pc(tmp_path, monkeypatch):
    monkeypatch.undo()                       # o which de verdade
    return Maquina(tmp_path)


@so_linux
def test_scripts_sem_erro_de_sintaxe():
    for s in ("start.sh", "scripts/instalar.sh"):
        assert subprocess.run(["bash", "-n", str(RAIZ / s)]).returncode == 0
    assert os.access(RAIZ / "scripts/instalar.sh", os.X_OK)


@so_linux
def test_instala_sem_gpu_e_repete_sem_estragar(pc):
    pc.ollama()
    cod, saida = pc.rodar("--sem-perguntas")
    log = pc.log()
    assert cod == 0, saida
    assert "pip install torch --index-url https://download.pytorch.org/whl/cpu" in log and "pip install -r backend/requirements.txt" in log
    e = pc.env()
    assert e["JARVIS_MODEL"].startswith("qwen2.5:") and e["JARVIS_MODEL"] != "qwen2.5:7b" and e["JARVIS_HOST"] == "127.0.0.1"
    assert (pc.raiz / ".env").stat().st_mode & 0o777 == 0o600 and f"ollama pull {e['JARVIS_MODEL']}" in log
    assert not pc.chamou("sudo")

    (pc.raiz / ".env").write_text("JARVIS_MODEL=meu:1b\n", encoding="utf-8")
    pc.registro.write_text("", encoding="utf-8")
    pc.ollama("meu:1b")
    cod, saida = pc.rodar("--sem-perguntas")
    assert cod == 0 and (pc.raiz / ".env").read_text(encoding="utf-8") == "JARVIS_MODEL=meu:1b\n"
    assert "pip install" not in pc.log() and "pull" not in pc.log()


@so_linux
def test_com_gpu(pc):
    pc.ollama("qwen2.5:7b")
    pc.falso("nvidia-smi", "echo 6141")
    cod, saida = pc.rodar("--sem-perguntas")
    assert cod == 0, saida
    assert "whl/cpu" not in pc.log() and pc.env()["JARVIS_MODEL"] == "qwen2.5:7b" and pc.env()["JARVIS_GPU_GB"] == "6"


@so_linux
def test_so_verificar_nao_muda_nada(pc):
    antes = sorted(p.name for p in pc.raiz.rglob("*"))
    cod, saida = pc.rodar("--so-verificar")
    assert cod == 1 and "Ollama" in saida and ".env" in saida
    assert sorted(p.name for p in pc.raiz.rglob("*")) == antes
    assert not pc.chamou("sudo", "ollama pull", "python3.12 -m", "curl -fsSL")


@so_linux
def test_sudo_e_script_da_internet_so_com_sim(pc):
    (pc.bin / "ffmpeg").unlink()
    cod, saida = pc.rodar("--sem-perguntas")
    assert cod == 1 and "sudo apt-get install -y ffmpeg" in saida and "https://ollama.com/install.sh" in saida
    assert not pc.chamou("sudo", "curl -fsSL")
    pc.registro.write_text("", encoding="utf-8")
    cod, saida = pc.rodar()                  # sem resposta = nao
    assert not pc.chamou("sudo", "curl -fsSL")
    pc.rodar(entrada="s\ns\n")               # sim para o apt e para o Ollama
    assert pc.chamou("sudo apt-get install -y ffmpeg") and pc.chamou("curl -fsSL https://ollama.com/install.sh")


@so_linux
def test_python_velho_e_download_que_falha(pc):
    pc.ollama()
    pc.falso("python3.12", 'case "$*" in *"-m venv"*) mkdir -p .venv/bin; cp "$0" .venv/bin/python;; *"-r backend"*) exit 1;; esac')
    cod, saida = pc.rodar("--sem-perguntas")
    assert cod == 1 and "download falhou" in saida and not (pc.raiz / ".venv/.requisitos-instalados").exists()
    shutil.rmtree(pc.raiz / ".venv")
    pc.falso("python3.12", "exit 1")
    cod, saida = pc.rodar("--sem-perguntas")
    assert cod == 1 and "Python 3.11" in saida and "Resolva isto" in saida


@so_linux
def test_opcao_errada(pc):
    assert pc.rodar("--x")[0] == 2 and pc.rodar("--ajuda")[0] == 0
