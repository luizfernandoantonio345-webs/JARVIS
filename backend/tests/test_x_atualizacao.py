"""Atualização: o script de verdade, com git local e systemctl/curl de mentira, e a conversa."""
import asyncio
import json
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

import extras
from extras import atualizacao as at
from services import agir, chat_service as cs

RAIZ = Path(__file__).resolve().parents[2]
so_linux = pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("flock"), reason="script do Linux")

# O serviço de mentira "sobe" lendo o código do repositório: o arquivo SAUDE diz
# se aquela versão abre (ok), não abre (morta) ou abre sem se identificar (muda).
SYSTEMCTL = r"""#!/bin/bash
echo "$*" >> "$F/systemctl.log"
shift
case "$1" in
  cat) [[ ! -e "$F/sem_servico" ]] ;;
  is-active) [[ -e "$F/ligado" ]] ;;
  is-failed) [[ -e "$F/falhou" ]] ;;
  stop) rm -f "$F/ligado" "$F/saudavel" ;;
  show) case "$3" in MainPID) cat "$F/pid" ;; *) echo 0 ;; esac ;;
  restart)
    touch "$F/ligado"; rm -f "$F/saudavel" "$F/falhou"; echo $RANDOM$RANDOM > "$F/pid"
    s="$(cat "$REPO/SAUDE")"
    [[ "$s" == ok || "$s" == muda ]] && touch "$F/saudavel"
    [[ "$s" == ok ]] && git -C "$REPO" rev-parse HEAD > "$REPO/backend/data/extras/atualizacao/no_ar"
    [[ "$s" == falha ]] && touch "$F/falhou"
    true ;;
esac
"""
PYTHON = r"""#!/bin/bash
if [[ "$1 $2" == "-m pip" ]]; then
  shift 2
  case "$1" in
    freeze) cat "$F/pacotes" ;;
    install) echo "$*" >> "$F/pip.log"; arq="${@: -1}"
             cp "$arq" "$F/pacotes"
             if grep -q quebra "$arq"; then echo "ERROR: pacote quebra nao existe"; exit 1; fi ;;
  esac
  exit 0
fi
exec "$PY_REAL" "$@"
"""


def git(pasta, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=pasta, check=True,
                          capture_output=True, text=True).stdout.strip()


class Casa:
    def __init__(self, tmp: Path):
        self.f, self.repo, self.github = tmp / "falsos", tmp / "JARVIS", tmp / "github"
        (self.f / "bin").mkdir(parents=True)
        (tmp / "home").mkdir()
        self.arquivo(self.f / "bin/systemctl", SYSTEMCTL)
        self.arquivo(self.f / "bin/curl", '#!/bin/bash\n[[ -e "$F/saudavel" ]]\n')
        self.arquivo(self.f / "bin/journalctl", "#!/bin/bash\necho 'Traceback: quebrou aqui'\n")
        for nome in ("ligado", "saudavel"):
            (self.f / nome).touch()
        (self.f / "pid").write_text("1")
        (self.f / "pacotes").write_text("fastapi==1\n")

        (self.github / "scripts").mkdir(parents=True)
        (self.github / "backend/extras").mkdir(parents=True)
        shutil.copy(RAIZ / "scripts/atualizar.sh", self.github / "scripts/atualizar.sh")
        (self.github / "backend/extras/atualizacao.py").write_text("#\n")
        (self.github / "backend/requirements.txt").write_text("fastapi==1\n")
        (self.github / ".gitignore").write_text(".venv/\ndata/\n*.db\n.env\n")
        (self.github / "app.py").write_text("um\n")
        (self.github / "SAUDE").write_text("ok\n")
        git(self.github, "init", "-q", "-b", "main")
        self.publicar("Primeira versao")
        git(tmp, "clone", "-q", str(self.github), str(self.repo))
        # o origin dele pode estar quebrado: o script nao depende dele
        git(self.repo, "remote", "set-url", "origin", "https://nao.existe.invalid/x.git")
        self.arquivo(self.repo / ".venv/bin/python", PYTHON)
        with sqlite3.connect(self.repo / "memory.db") as c:
            c.execute("CREATE TABLE t (x)")
            c.execute("INSERT INTO t VALUES ('lembranca')")
        c.close()
        self.antes = self.versao()
        self.env = {"PATH": f"{self.f}/bin:/usr/bin:/bin", "HOME": str(tmp / "home"), "LANG": "C.UTF-8", "F": str(self.f),
                    "REPO": str(self.repo), "PY_REAL": sys.executable, "GIT_CONFIG_NOSYSTEM": "1",
                    "JARVIS_ATUALIZAR_URL": str(self.github), "JARVIS_ATUALIZAR_ESPERA": "2", "JARVIS_ATUALIZAR_ESPACO_MB": "1"}

    @staticmethod
    def arquivo(p: Path, texto: str):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8")
        p.chmod(0o755)

    def publicar(self, titulo, **arquivos):
        for nome, texto in arquivos.items():
            (self.github / {"req": "backend/requirements.txt", "app": "app.py", "saude": "SAUDE", "novo": "novo.txt"}[nome]).write_text(texto)
        git(self.github, "add", "-A")
        git(self.github, "commit", "-q", "-m", titulo)
        return git(self.github, "rev-parse", "HEAD")

    def versao(self):
        return git(self.repo, "rev-parse", "HEAD")

    def ramos(self):
        return git(self.repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/copia-*").split()

    def abrir(self, *args, **env):
        return subprocess.Popen(["bash", str(self.repo / "scripts/atualizar.sh"), *args], env={**self.env, **env}, text=True,
                                encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

    def rodar(self, *args, **env):
        p = self.abrir(*args, **env)
        saida, _ = p.communicate(timeout=60)
        return p.returncode, saida

    def resultado(self):
        return json.loads((self.repo / "backend/data/extras/atualizacao/resultado.json").read_text(encoding="utf-8"))

    def reinicios(self):
        log = self.f / "systemctl.log"
        return log.read_text().count("--user restart") if log.exists() else 0


@pytest.fixture
def casa(tmp_path):
    return Casa(tmp_path)


# ── O script ─────────────────────────────────────────────────────────────────

@so_linux
def test_atualiza_e_depois_volta(casa):
    nova = casa.publicar("Voz mais rapida", app="dois\n")
    (casa.repo / "meu.txt").write_text("nao rastreado")
    cod, saida = casa.rodar()
    assert cod == 0, saida
    assert casa.versao() == nova and (casa.repo / "app.py").read_text() == "dois\n"
    assert (casa.repo / "meu.txt").read_text() == "nao rastreado"
    assert not (casa.f / "pip.log").exists() and "dependências iguais" in saida
    assert casa.resultado()["ok"] and "1 novidade" in casa.resultado()["mensagem"] and not casa.resultado()["avisar"]
    copia = next((casa.repo / "backend/data/extras/atualizacao/bancos").glob("*/memory.db"))
    assert copia.stat().st_mode & 0o077 == 0
    c = sqlite3.connect(copia)
    assert c.execute("SELECT x FROM t").fetchone() == ("lembranca",)
    c.close()

    cod, saida = casa.rodar()                          # de novo: nada a fazer, sem reiniciar
    assert cod == 0 and "Já está na versão mais nova" in saida and casa.reinicios() == 1

    cod, saida = casa.rodar("--voltar", JARVIS_ATUALIZAR_URL="/nao/existe")
    assert cod == 0, saida
    assert casa.versao() == casa.antes and (casa.repo / "app.py").read_text() == "um\n"


@so_linux
@pytest.mark.parametrize("saude", ["morta", "falha", "muda"])
def test_versao_que_nao_sobe_volta_inteira(casa, saude):
    casa.publicar("Quebrada", app="dois\n", saude=saude + "\n", req="fastapi==2\n")
    (casa.repo / "app.py").write_text("minha mudanca\n")
    cod, saida = casa.rodar("--avisar")
    assert cod == 1, saida
    assert casa.versao() == casa.antes and git(casa.repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert (casa.repo / "app.py").read_text() == "minha mudanca\n"      # volta exatamente como estava
    assert (casa.f / "pacotes").read_text() == "fastapi==1\n" and (casa.f / "saudavel").exists()
    assert "Traceback: quebrou aqui" in saida and casa.reinicios() == 2
    r = casa.resultado()
    assert not r["ok"] and r["avisar"] and "Voltei para a versão anterior" in r["mensagem"]


@so_linux
def test_dependencias_so_quando_mudam_e_falha_nao_troca_o_codigo(casa):
    casa.publicar("Pacote novo", req="fastapi==2\n")
    assert casa.rodar()[0] == 0
    assert (casa.f / "pacotes").read_text() == "fastapi==2\n"
    boa = casa.versao()
    casa.publicar("Pacote que nao existe", req="quebra==9\n", app="tres\n")
    cod, saida = casa.rodar()
    assert cod == 1 and "pacote quebra nao existe" in saida
    assert casa.versao() == boa and (casa.f / "pacotes").read_text() == "fastapi==2\n" and casa.reinicios() == 1


@so_linux
def test_mudanca_local_vai_para_um_ramo(casa):
    casa.publicar("Outra", app="dois\n")
    (casa.repo / "app.py").write_text("minha\n")
    (casa.repo / "extra.py").write_text("preparado\n")
    git(casa.repo, "add", "extra.py")
    cod, saida = casa.rodar()
    assert cod == 0, saida
    [ramo] = casa.ramos()
    assert ramo in saida and (casa.repo / "app.py").read_text() == "dois\n"
    assert git(casa.repo, "show", f"{ramo}:app.py") == "minha" and git(casa.repo, "show", f"{ramo}:extra.py") == "preparado"


@so_linux
def test_divergencia_para_guarda_e_so_troca_se_mandar(casa):
    nova = casa.publicar("Do GitHub", app="dois\n")
    (casa.repo / "app.py").write_text("commit local\n")
    git(casa.repo, "commit", "-qam", "Meu")
    meu = casa.versao()
    cod, saida = casa.rodar()
    assert cod == 3 and "--trocar" in saida and casa.versao() == meu and casa.reinicios() == 0
    casa.rodar()
    [ramo] = casa.ramos()                              # rodar de novo nao cria outro ramo
    assert git(casa.repo, "rev-parse", ramo) == meu
    cod, saida = casa.rodar("--trocar")
    assert cod == 0 and casa.versao() == nova and git(casa.repo, "rev-parse", ramo) == meu, saida


@so_linux
def test_em_outro_ramo_volta_para_ele_se_falhar(casa):
    git(casa.repo, "checkout", "-q", "-b", "melhorias")
    casa.publicar("Quebrada", saude="morta\n")
    assert casa.rodar()[0] == 1
    assert git(casa.repo, "symbolic-ref", "--short", "HEAD") == "melhorias"
    assert casa.versao() == casa.antes == git(casa.repo, "rev-parse", "main")


@so_linux
def test_sem_conseguir_guardar_os_commits_nao_troca(casa):
    casa.publicar("Do GitHub", app="dois\n")
    (casa.repo / "app.py").write_text("commit local\n")
    git(casa.repo, "commit", "-qam", "Meu")
    meu = casa.versao()
    casa.arquivo(casa.f / "bin/git", '#!/bin/bash\n[[ " $* " == *" branch copia-"* ]] && exit 128\nexec /usr/bin/git "$@"\n')
    assert casa.rodar("--trocar")[0] != 0
    assert casa.versao() == meu and casa.reinicios() == 0


@so_linux
def test_sem_internet_ou_ramo_errado_nao_mexe_em_nada(casa):
    (casa.repo / "app.py").write_text("minha\n")
    cod, saida = casa.rodar(JARVIS_ATUALIZAR_URL="https://127.0.0.1:9/x.git")
    assert cod == 1 and "confira a internet" in saida
    cod, saida = casa.rodar("nao-existe")
    assert cod == 1 and "não existe no GitHub" in saida
    assert (casa.repo / "app.py").read_text() == "minha\n" and not casa.ramos() and casa.reinicios() == 0


@so_linux
def test_arquivo_seu_no_lugar_de_um_novo_nao_e_sobrescrito(casa):
    casa.publicar("Traz novo.txt", novo="do github")
    (casa.repo / "novo.txt").write_text("meu")
    cod, saida = casa.rodar()
    assert cod == 1 and "novo.txt" in saida
    assert (casa.repo / "novo.txt").read_text() == "meu" and casa.versao() == casa.antes


@so_linux
def test_recusas_antes_de_comecar(casa):
    casa.publicar("Outra", app="dois\n")
    cod, saida = casa.rodar(JARVIS_ATUALIZAR_ESPACO_MB="999999999")
    assert cod == 1 and "pouco espaço" in saida
    (casa.f / "sem_servico").touch()
    cod, saida = casa.rodar()
    assert cod == 1 and "instalar_servico.sh" in saida
    assert casa.rodar("--voltar")[0] == 1 and casa.rodar("--inventada")[0] == 1
    assert casa.versao() == casa.antes and casa.reinicios() == 0


@so_linux
def test_ver_so_mostra(casa):
    casa.publicar("Voz mais rapida", app="dois\n", req="fastapi==2\n")
    cod, saida = casa.rodar("--ver")
    assert cod == 0 and saida.startswith("Há 1 novidade em main") and "  - Voz mais rapida" in saida and "dependências" in saida
    assert casa.versao() == casa.antes and not (casa.f / "systemctl.log").exists()


@so_linux
def test_desligada_continua_desligada(casa):
    (casa.f / "ligado").unlink()
    nova = casa.publicar("Outra", app="dois\n")
    assert casa.rodar()[0] == 0
    assert casa.versao() == nova and not (casa.f / "ligado").exists()


def _ate_reiniciar(casa, p):
    for _ in range(200):
        if casa.reinicios():
            return
        assert p.poll() is None, p.communicate()[0]
        time.sleep(0.05)
    p.kill()
    pytest.fail("nao chegou a reiniciar")


@so_linux
@pytest.mark.parametrize("sinal", [signal.SIGINT, signal.SIGTERM])
def test_interrompida_volta_e_duas_ao_mesmo_tempo_nao(casa, sinal):
    casa.publicar("Lenta", app="dois\n", saude="morta\n")
    p = casa.abrir(JARVIS_ATUALIZAR_ESPERA="50")
    _ate_reiniciar(casa, p)
    cod, saida = casa.rodar()
    assert cod == 1 and "em andamento" in saida
    p.send_signal(sinal)
    saida, _ = p.communicate(timeout=30)
    assert p.returncode == 128 + sinal and "interrompida" in saida
    assert casa.versao() == casa.antes and (casa.repo / "app.py").read_text() == "um\n" and (casa.f / "saudavel").exists()


@so_linux
def test_sintaxe():
    script = str(RAIZ / "scripts/atualizar.sh")
    assert subprocess.run(["bash", "-n", script]).returncode == 0
    if shutil.which("shellcheck"):
        r = subprocess.run(["shellcheck", "-S", "warning", script], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout


# ── A conversa ───────────────────────────────────────────────────────────────

class R:
    def __init__(self, saida="", cod=0, erro=""):
        self.stdout, self.returncode, self.stderr = saida, cod, erro


@pytest.fixture
def conversa(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "x"))
    monkeypatch.setattr(extras, "_modulos", [at])
    monkeypatch.setattr(at, "_impede", lambda: "")
    monkeypatch.setattr(at.shutil, "which", lambda c: f"/usr/bin/{c}")
    agir._pendentes.clear()
    chamadas = []
    fila = [R()]

    def run(cmd, **k):
        chamadas.append(cmd)
        return fila[0]
    monkeypatch.setattr(at, "subprocess", type("S", (), {"run": staticmethod(run), "DEVNULL": -3, "TimeoutExpired": subprocess.TimeoutExpired}))
    yield chamadas, fila
    agir._pendentes.clear()


VER = "Há 12 novidades em main (aaa → bbb):\n" + "".join(f"  - Melhoria {i}\n" for i in range(12))


def test_tem_atualizacao_e_sim(conversa):
    chamadas, fila = conversa
    fila[0] = R(VER)
    r = cs.coletar(cs.responder("Sexta-Feira, tem atualização?", "s-at"))
    assert "Há 12 novidades" in r["fala"] and "Melhoria 9" in r["response"] and "e mais 2" in r["response"] and "Melhoria 11" not in r["response"]
    assert chamadas[-1][-1] == "--ver"
    fila[0] = R()
    assert "Comecei a atualização" in cs.responder_texto("sim", "s-at")
    assert chamadas[-1][0] == "systemd-run" and "--unit=friday-atualizar" in chamadas[-1] and chamadas[-1][-1] == "--avisar"


def test_sem_novidade_sem_rede_e_divergente(conversa):
    chamadas, fila = conversa
    fila[0] = R("Já está na versão mais nova de main (aaa).\n")
    assert "versão mais nova" in cs.responder_texto("tem alguma atualização nova?", "s-at")
    fila[0] = R(cod=1, erro="  ✘ não consegui falar com o GitHub; confira a internet\n")
    assert "confira a internet" in cs.responder_texto("você está atualizada?", "s-at")
    fila[0] = R(VER + "  ! Sua cópia tem 2 commit(s) que não estão no GitHub: use --trocar.\n")
    assert "--trocar" in cs.responder_texto("saiu versão nova?", "s-at")
    assert not agir._pendentes


def test_se_atualiza_pede_sim_e_recusa(conversa):
    chamadas, _ = conversa
    assert "Posso?" in cs.responder_texto("se atualiza", "s-at") and not chamadas
    assert "não fiz nada" in cs.responder_texto("não", "s-at") and not chamadas
    assert "simulado" in at.direto("se atualiza", "prova-1")[0] and not agir._pendentes


def test_nao_consegue_comecar(conversa, monkeypatch):
    _, fila = conversa
    fila[0] = R(cod=1, erro="Unit friday-atualizar.service was already loaded")
    assert "em andamento" in at.atualizar_friday().texto
    fila[0] = R(cod=1, erro="Failed to connect to bus")
    assert not at.atualizar_friday().ok and at.COMANDO in at.atualizar_friday().texto
    monkeypatch.setattr(at.shutil, "which", lambda c: None)
    assert at.COMANDO in at.atualizar_friday().texto
    monkeypatch.setattr(at, "_impede", lambda: "Só no Linux.")
    assert at.direto("se atualiza", "s")[0] == "Só no Linux." == at.responder("tem atualização?", "s")[0]


@pytest.mark.parametrize("frase", ["Sexta-Feira, se atualiza", "pode se atualizar?", "atualiza a Sexta-Feira por favor", "atualize-se", "instala a sua atualização"])
def test_frases_que_pedem(frase):
    assert at._SE.fullmatch(at._limpo(frase))


@pytest.mark.parametrize("frase", [
    "atualiza a planilha de gastos", "tem atualização do Windows?", "se atualiza sobre as notícias de hoje", "atualiza minhas anotações",
    "tem atualização sobre o caso do João?", "me atualiza sobre o projeto", "atualiza o Ubuntu", "tem novidade?", "o que é uma atualização?",
    "como eu atualizo o Python?", "instala a atualização do driver", "o sistema se atualizou sozinho ontem", "qual a versão do Python?"])
def test_frases_comuns_nao_sao_dela(frase):
    assert at.direto(frase, "s") is None and not at.serve(frase, "s") and at.responder(frase, "s") is None


def test_conta_o_resultado_uma_vez(conversa, monkeypatch):
    ditas = []
    monkeypatch.setattr(extras, "avisar", lambda t: ditas.append(t) or True)
    assert "Ainda não me atualizei" in cs.responder_texto("deu certo a atualização?", "s-at")
    r = {"quando": time.time(), "ok": True, "avisar": True, "mensagem": "Atualização concluída, com 3 novidades."}
    arq = at._pasta() / "resultado.json"
    arq.write_text(json.dumps(r), encoding="utf-8")
    assert at._contar(at._novidade()) and at._novidade() is None
    assert ditas == ["Senhor, atualização concluída, com 3 novidades."]
    assert "3 novidades" in cs.responder_texto("deu certo a atualização?", "s-at")
    for muda in ({"avisar": False, "quando": 5.0 + time.time()}, {"quando": time.time() - 3 * 86400}):
        arq.write_text(json.dumps({**r, **muda}), encoding="utf-8")
        assert at._novidade() is None
    arq.write_text("{quebrado", encoding="utf-8")
    assert at._novidade() is None


def test_diz_a_versao_ao_subir(conversa, monkeypatch):
    conversa[1][0] = R("abc123\n")

    async def um_giro():
        t = asyncio.create_task(at.laco())
        for _ in range(100):
            await asyncio.sleep(0.02)
            if (at._pasta() / "no_ar").exists():
                break
        t.cancel()
    asyncio.run(um_giro())
    assert (at._pasta() / "no_ar").read_text(encoding="utf-8").strip() == "abc123"
