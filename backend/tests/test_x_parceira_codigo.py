"""Parceira de código: git só leitura, testes de verdade em projetos de tmp_path, revisão que confere a linha."""
import json
import os
import re
import shutil
import subprocess
import sys
import time

import pytest

import extras
from extras import parceira_codigo as pc
from extras._parceira_codigo import processo, repositorio as rg, revisao, testes
from services import agir, chat_service as cs, command_agent as ca, ferramentas as fx

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="sem git")


def g(pasta, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", *args], cwd=pasta, env=env, check=True, capture_output=True, text=True, encoding="utf-8").stdout


def escreve(pasta, **arqs):
    for nome, texto in arqs.items():
        p = pasta / nome.replace("__", "/")
        p = p.with_name(p.name.replace("_py", ".py").replace("_env", ".env").replace("_js", ".js"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8", newline="\n")


def commit(pasta, msg):
    g(pasta, "add", "-A")
    g(pasta, "commit", "-q", "-m", msg)


@pytest.fixture(autouse=True)
def raiz(monkeypatch, tmp_path):
    casa = tmp_path / "projetos"
    acai = casa / "sistema-acai"
    acai.mkdir(parents=True)
    g(acai, "init", "-q", "-b", "main")
    for k, v in (("user.name", "Dono"), ("user.email", "dono@x.dev"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        g(acai, "config", k, v)
    escreve(acai, soma_py="def soma(a, b):\n    return a + b\n")
    commit(acai, "Adiciona a soma")
    monkeypatch.setenv("JARVIS_PROJETOS", str(casa))
    monkeypatch.setenv("JARVIS_NOTAS", str(tmp_path / "notas"))
    monkeypatch.setenv("JARVIS_BASE_PASTAS", str(tmp_path / "nada"))
    monkeypatch.setenv("JARVIS_BASE_DB", str(tmp_path / "b.db"))
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "extras"))
    monkeypatch.setattr(extras, "_modulos", [pc])
    monkeypatch.setattr(extras, "local", sem_modelo)
    pc._foco.clear(); agir._pendentes.clear(); ca._PENDENTE.clear()
    testes._atual = None
    yield casa
    if (r := testes.parar()):
        r.pronto.wait(10)


def sem_modelo(*a, **k):
    raise ConnectionError("ollama fora")


def diz(q, s="s1"):
    ev = next((e for e in cs.responder(q, s) if e["type"] == "turbo"), None)
    assert ev, f"ninguém respondeu: {q}"
    return ev["response"]


# ── Entender ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("frase,acao,x", [
    ("Sexta-Feira, como está o projeto açaí?", "estado", "acai"), ("status do git", "estado", ""), ("git status", "estado", ""),
    ("o que falta commitar no açaí?", "estado", "acai"), ("tem commits não enviados?", "estado", ""),
    ("o que eu mudei hoje?", "resumo", ""), ("resume meus commits da semana", "resumo", ""), ("lista meus commits de ontem do açaí", "resumo", "acai"),
    ("roda os testes do açaí", "testar", "acai"), ("pode rodar os testes do projeto da clínica?", "testar", "clinica"),
    ("os testes do açaí passaram?", "resultado", "acai"), ("resultado dos testes", "resultado", ""), ("para os testes", "parar", ""),
    ("revisa meu commit", "revisar", ""), ("revisa o que mudei no açaí", "revisar", "acai"),
    ("sugere uma mensagem de commit pro açaí", "mensagem", "acai")])
def test_entende(frase, acao, x):
    i = pc.entender(frase)
    assert i and (i["acao"], i["x"]) == (acao, x)


@pytest.mark.parametrize("frase", [
    "o que falta no projeto açaí?", "como está o tempo?", "roda um teste de velocidade", "roda os testes de internet", "para a música",
    "revisa meu currículo", "o que é git?", "me explica commits", "escreve uma mensagem para a minha mãe", "como você está",
    "o que eu fiz hoje", "faz o commit", "git push", "o que eu mudei hoje na agenda", "como faço testes com pytest?",
    "qual o comando para desfazer o último commit?", "anota no projeto açaí que falta o login", "analisa minhas mudanças de humor",
    "roda os testes do açaí e me lembra às 9h"])
def test_nao_rouba_a_conversa(frase):
    assert not pc.serve(frase, "s")


def test_ganha_dos_comandos_do_pc(raiz):
    assert "branch main" in diz("como está o projeto sistema-acai?")          # "sistema" era lido como uso de CPU
    assert "Não achei testes" in diz("executa os testes do sistema-acai")     # "executa" era lido como abrir um app
    assert "último commit" in diz("revisa meu commit do sistema-acai")
    assert pc.traduzir("executa o spotify", "s") is None and pc.direto("bom dia", "s") is None


# ── Git ──────────────────────────────────────────────────────────────────────

def test_estado_conta_tudo(raiz, tmp_path):
    acai = raiz / "sistema-acai"
    g(tmp_path, "init", "-q", "--bare", "remoto.git")
    g(acai, "remote", "add", "origin", str(tmp_path / "remoto.git"))
    g(acai, "push", "-q", "-u", "origin", "main")
    escreve(acai, sub_py="x = 1\n")
    commit(acai, "Adiciona a subtração")
    escreve(acai, soma_py="def soma(a, b):\n    return b + a\n", nôvo_py="y = 1\n")
    t = diz("como está o projeto açaí?")
    assert "branch main" in t and "2 arquivos" in t and "mudou: soma.py" in t and "novo: nôvo.py" in t
    assert "Não enviados: 1 commit" in t and "Adiciona a subtração" in t and "ainda não rodei" in t
    assert "2 arquivos sem commit, 1 commit para enviar" in diz("status do git", "outra")          # visão geral
    g(acai, "add", "soma.py")
    e = rg.estado(acai)
    assert e.staged == ["soma.py"] and e.novos == ["nôvo.py"] and not e.mudados
    g(acai, "mv", "sub.py", "sub com espaço.py")
    assert "sub com espaço.py" in rg.estado(acai).staged


def test_sem_remoto_sem_git_e_projeto_que_nao_existe(raiz):
    assert "não tem repositório remoto" in diz("como está o projeto açaí?")
    (raiz / "bot").mkdir()
    (raiz / "bot" / "README.md").write_text("# bot", encoding="utf-8")
    assert "não usa git" in diz("como está o projeto bot?")
    assert "Não achei o projeto" in diz("roda os testes do foguete") and "Não achei o projeto" in diz("status do git do foguete")
    assert pc._achar("../../etc") is None and not pc.serve("roda os testes do ../../etc", "s")
    vazio = raiz / "vazio"
    vazio.mkdir()
    g(vazio, "init", "-q")
    assert "nenhum ainda" in pc._de_um({"nome": "vazio", "pasta": str(vazio)})[0] and rg.commits(vazio, pc._periodo("hoje")[0]) == []


def test_git_e_so_leitura_e_nao_roda_nada_do_repositorio(raiz, tmp_path):
    acai = raiz / "sistema-acai"
    antes = g(acai, "rev-parse", "HEAD")
    for args in (("commit", "-m", "x"), ("push",), ("reset", "--hard"), ("checkout", "main"), ("add", "."), ("stash",), ("fetch",),
                 ("remote", "add", "a", "b"), ("config", "user.name", "z"), ("config", "--get-all", "a", "b"), ("branch", "-D", "main")):
        with pytest.raises(rg.ErroGit):
            rg.git(acai, *args)
    marca = tmp_path / "rodou"
    prog = f'"{sys.executable}" -c "open(r\'{marca}\', \'w\')"'.replace("\\", "/")
    g(acai, "config", "core.fsmonitor", prog)
    g(acai, "config", "diff.external", prog)
    g(acai, "config", "core.pager", prog)
    escreve(acai, soma_py="mudou = 1\n")
    marca.unlink(missing_ok=True)
    diz("status do git"); diz("revisa o que mudei"); diz("o que eu mudei hoje?"); diz("sugere uma mensagem de commit")
    assert not marca.exists()
    g(acai, "config", "core.fsmonitor", "false")
    assert g(acai, "rev-parse", "HEAD") == antes and rg.estado(acai).mudados == ["soma.py"] and not rg.estado(acai).staged


def test_git_que_trava_vira_frase(raiz, monkeypatch):
    monkeypatch.setattr(processo, "rodar", lambda *a, **k: processo.Saida(-9, "", "", "tempo"))
    assert "demorou demais" in diz("como está o projeto açaí?")
    monkeypatch.setattr(rg.shutil, "which", lambda x: None)
    assert "não está instalado" in diz("como está o projeto açaí?")


def test_resumo_dos_commits_so_meus(raiz):
    acai = raiz / "sistema-acai"
    escreve(acai, soma_py="def soma(a, b):\n    return a - b\n")
    commit(acai, "Troca o sinal")
    escreve(acai, bot_py="z = 1\n")
    g(acai, "add", "-A")
    g(acai, "-c", "user.name=Bot", "-c", "user.email=bot@x", "commit", "-q", "-m", "Coisa do robô")
    escreve(acai, aberto_py="a = 1\n")
    t = diz("o que eu mudei hoje?")
    assert "sistema-acai: 2 commits, +3 -1 linhas" in t and "Troca o sinal" in t and "Coisa do robô" not in t
    assert "1 commit de outra pessoa" in t and "soma.py (2x)" in t and "Sem commit: aberto.py" in t
    assert "2 commits" in diz("resume meus commits da semana do açaí")
    assert "Não achei mudanças suas ontem" in diz("o que eu mudei ontem?")


# ── Testes ───────────────────────────────────────────────────────────────────

def com_testes(raiz):
    escreve(raiz / "sistema-acai", tests__test_soma_py="from soma import soma\n\n\ndef test_certo():\n    assert soma(1, 1) == 2\n\n\n"
            "def test_errado():\n    x = soma(2, 2)\n    assert x == 5\n", conftest_py="")


def test_roda_o_pytest_e_mostra_a_linha(raiz):
    com_testes(raiz)
    t = diz("roda os testes do açaí")
    assert "1 de 2 testes do sistema-acai falhou" in t and "test_errado (tests/test_soma.py:10)" in t and "assert 4 == 5" in t
    assert "1 de 2 falharam" in diz("como está o projeto açaí?")
    assert "test_errado" in diz("resultado dos testes")
    escreve(raiz / "sistema-acai", tests__test_soma_py="from soma import soma\n\n\ndef test_certo():\n    assert soma(1, 1) == 2\n")
    os.utime(raiz / "sistema-acai" / "tests" / "test_soma.py", (time.time() + 5,) * 2)
    assert "o código mudou depois" in diz("como está o projeto açaí?")
    assert "passaram" in diz("roda os testes")                    # sem nome: o projeto do assunto


def test_erro_de_importacao_e_pasta_sem_testes(raiz):
    assert "Não achei testes" in diz("roda os testes do açaí")
    escreve(raiz / "sistema-acai", test_a_py="import nao_existe_isso\n")
    t = diz("roda os testes do açaí")
    assert "test_a.py" in t and "nao_existe_isso" in t and "falhou" in t


def test_demorado_segue_no_fundo_avisa_e_e_um_por_vez(raiz, monkeypatch):
    escreve(raiz / "sistema-acai", test_lento_py=(
        "import time\nfrom pathlib import Path\n\n\ndef test_a():\n    fim = time.time() + 60\n"
        "    while not Path(__file__).with_name('solta').exists() and time.time() < fim:\n        time.sleep(0.05)\n"))
    avisos = []
    monkeypatch.setattr(extras, "avisar", lambda t: avisos.append(t) or True)
    monkeypatch.setattr(pc, "ESPERA_S", 0.2)
    assert "Aviso quando terminarem" in diz("roda os testes do açaí")
    r = testes.rodando()
    assert "Ainda estou rodando" in diz("roda os testes do açaí") and "ainda estão rodando" in diz("resultado dos testes")
    assert "rodando agora" in diz("como está o projeto açaí?")
    (raiz / "sistema-acai" / "solta").touch()
    assert r.pronto.wait(40)
    for _ in range(50):
        if avisos:
            break
        time.sleep(0.05)
    assert avisos == ["Os testes do sistema-acai passaram, senhor."]


def test_parar_e_tempo_maximo(raiz, monkeypatch):
    escreve(raiz / "sistema-acai", test_preso_py="import time\n\n\ndef test_a():\n    time.sleep(60)\n")
    monkeypatch.setattr(pc, "ESPERA_S", 0.2)
    diz("roda os testes do açaí")
    for _ in range(200):
        if testes.rodando().proc:
            break
        time.sleep(0.05)
    assert "Parei os testes" in diz("para os testes") and not testes.rodando()
    assert testes.ultima() is None                                 # interrompido não é resultado
    monkeypatch.setattr(testes, "tempo_maximo", lambda: 2)
    monkeypatch.setattr(pc, "ESPERA_S", 30)
    assert "eu parei" in diz("roda os testes do açaí") and not testes.ultima()["ok"]


def test_ambiente_sem_as_chaves_da_friday(raiz, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "nao-vaza")
    monkeypatch.setenv("JARVIS_SECRET_KEY", "nao-vaza")
    escreve(raiz / "sistema-acai", test_amb_py="import os\n\n\ndef test_a():\n    assert 'nao-vaza' not in str(os.environ)\n")
    assert "passaram" in diz("roda os testes do açaí")


def test_saida_sem_fim_e_limitada(tmp_path):
    r = processo.rodar([sys.executable, "-c", "print('a' * 5000); print('fim')"], tmp_path, processo.ambiente(), 30, 100, fim=True)
    assert r.ok and len(r.texto) <= 100 and r.texto.endswith("fim\n")
    r = processo.rodar([sys.executable, "-c", "print('a' * 5000)"], tmp_path, processo.ambiente(), 30, 100)
    assert r.estourou == "saida" and r.texto == "a" * 100
    assert processo.rodar([str(tmp_path / "nao-ha")], tmp_path, processo.ambiente(), 5, 10).codigo is None


def test_acha_os_testes_de_cada_parte(raiz, monkeypatch):
    p = raiz / "loja"
    escreve(p, backend__tests__test_a_py="import pytest\n")
    (p / "frontend").mkdir()
    pacote = p / "frontend" / "package.json"
    pacote.write_text(json.dumps({"scripts": {"test": "vitest"}, "devDependencies": {"vitest": "1"}}), encoding="utf-8")
    s = testes.suites(p)
    assert [(x.tipo, x.pasta.name) for x in s] == [("pytest", "backend"), ("js", "frontend")] and "npm install" in s[1].falta
    pacote.write_text(json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}), encoding="utf-8")
    assert [x.tipo for x in testes.suites(p)] == ["pytest"]
    pacote.write_text("{ruim", encoding="utf-8")
    assert [x.tipo for x in testes.suites(p)] == ["pytest"]
    py = p / ".venv" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
    py.parent.mkdir(parents=True)
    py.write_text("", encoding="utf-8")
    assert testes._python(p / "backend", p) == (str(py), True)
    monkeypatch.setattr(testes, "_tem_modulo", lambda *a: False)
    assert ".venv do projeto" in testes.suites(p)[0].falta


@pytest.mark.skipif(not (shutil.which("npm") and shutil.which("node")), reason="sem node")
def test_npm_test_de_verdade(raiz, monkeypatch):
    monkeypatch.setattr(pc, "ESPERA_S", 60)      # o Windows do GitHub leva mais de 10 s para abrir o Node
    p = raiz / "painel"
    escreve(p, a_test_js="", **{"package.json": json.dumps({"type": "module", "scripts": {"test": "node --test"}})})
    (p / "a_test.js").unlink()
    (p / "a.test.js").write_text('import test from "node:test";\nimport assert from "node:assert/strict";\n'
                                 'test("soma certa", () => assert.equal(1 + 1, 2));\ntest("soma errada", () => {\n  assert.equal(1 + 1, 3);\n});\n', encoding="utf-8")
    t = diz("roda os testes do painel")
    assert "1 de 2 testes do painel falhou" in t and "soma errada" in t and re.search(r"a\.test\.js:[45]", t)


JEST = """FAIL src/soma.test.js
  Carrinho
    ✓ soma (2 ms)
    ✕ desconto (3 ms)

  ● Carrinho › desconto

    expect(received).toBe(expected) // Object.is equality

    Expected: 9
    Received: 10

      at Object.<anonymous> (src/soma.test.js:12:20)
      at node_modules/jest/x.js:1:1

Tests:       1 failed, 1 passed, 2 total
"""
VITEST = """ FAIL  src/a.test.ts > Carrinho > desconto
AssertionError: expected 10 to be 9 // Object.is equality
 ❯ src/a.test.ts:8:17

 Test Files  1 failed (1)
      Tests  1 failed | 4 passed (5)
"""
GO = "--- FAIL: TestSoma (0.00s)\n    soma_test.go:9: esperava 4, veio 5\nFAIL\nFAIL\tx/soma\t0.002s\nok  \tx/outro\t0.001s\n"
RUST = """test tests::certo ... ok
test tests::errado ... FAILED

failures:

---- tests::errado stdout ----
thread 'tests::errado' panicked at src/lib.rs:12:9:
assertion `left == right` failed

failures:
    tests::errado

test result: FAILED. 1 passed; 1 failed; 0 ignored
"""
UNITTEST = """F.
======================================================================
FAIL: test_x (test_a.T.test_x)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/p/test_a.py", line 7, in test_x
    self.assertEqual(1, 2)
AssertionError: 1 != 2

----------------------------------------------------------------------
Ran 2 tests in 0.001s

FAILED (failures=1)
"""


@pytest.mark.parametrize("tipo,texto,passou,nome,onde,erro", [
    ("js", JEST, 1, "Carrinho › desconto", "src/soma.test.js:12", "expect(received)"),
    ("js", VITEST, 4, "src/a.test.ts > Carrinho > desconto", "src/a.test.ts:8", "expected 10 to be 9"),
    ("go", GO, 1, "TestSoma", "soma_test.go:9", "esperava 4"), ("rust", RUST, 1, "tests::errado", "src/lib.rs:12", "left == right"),
    ("unittest", UNITTEST, 1, "test_x", "test_a.py:7", "1 != 2")])
def test_le_a_saida_dos_outros(tipo, texto, passou, nome, onde, erro):
    from pathlib import Path
    r = testes.ler(tipo, processo.Saida(1, texto), Path("/p"), 60)
    assert (r.passaram, r.falharam, len(r.falhas)) == (passou, 1, 1)
    f = r.falhas[0]
    assert f.nome == nome and f.onde == onde and erro in f.erro and not r.motivo


# ── Revisão ──────────────────────────────────────────────────────────────────

RUIM = ('CHAVE = "ghp_' + "a1B2c3D4" * 5 + '"\nsenha = "girassol-do-campo"\nlivre = os.getenv("SENHA")\n<<<<<<< HEAD\n'
        "def f(x):\n    print(x)\n    # TODO: tirar daqui\n    total = 10 / x\n    return total\n>>>>>>> outra\ntodo = 1\n")


def test_regras_apontam_a_linha_e_nao_mostram_o_segredo(raiz):
    acai = raiz / "sistema-acai"
    escreve(acai, ruim_py=RUIM, _env="SENHA=abc12345678\n")
    t = diz("revisa o que mudei")
    assert "ruim.py:1: parece uma senha" in t and "ruim.py:2: parece uma senha" in t and "ruim.py:3" not in t
    assert "ruim.py:4: conflito" in t and "ruim.py:6: print esquecido?" in t and "ruim.py:7: ficou um TODO" in t
    assert ".env: arquivo de senha" in t and "nenhum teste mudou" in t and "não respondeu" in t
    assert "girassol" not in t and "ghp_" not in t and "abc12345678" not in t
    antes = t.index("Resolver antes")
    assert antes < t.index("Olhar")


def test_modelo_so_vale_com_linha_que_existe(raiz, monkeypatch):
    acai = raiz / "sistema-acai"
    escreve(acai, conta_py="def f(x):\n    total = 10 / x\n    token = 'ghp_" + "a1B2c3D4" * 5 + "'\n    return total\n")
    commit(acai, "Adiciona a conta")
    vistos = []

    def falso(msgs, **k):
        vistos.append(msgs[1]["content"])
        return json.dumps({"achados": [
            {"linha": 99, "codigo": "    total = 10 / x", "problema": "divide por zero quando x é 0"},
            {"linha": 2, "codigo": "os.system(x)", "problema": "executa comando que não existe no diff"},
            {"linha": 4, "codigo": "return total", "problema": "considere adicionar um comentário aqui"}]})
    monkeypatch.setattr(extras, "local", falso)
    t = diz("revisa meu commit")
    assert "último commit (Adiciona a conta)" in t and "conta.py:2: divide por zero" in t
    assert "executa comando" not in t and "comentário" not in t and "ghp_" not in vistos[0] and "segredo" in vistos[0]
    monkeypatch.setattr(extras, "local", lambda *a, **k: "não sou json")
    assert "conta.py:3: parece uma senha" in diz("revisa meu último commit")


def test_revisa_stage_primeiro_commit_e_nada(raiz):
    acai = raiz / "sistema-acai"
    assert "+2 -0 linhas" in diz("revisa meu commit")               # commit sem pai
    assert "revisei o último commit" in diz("revisa o que mudei")
    escreve(acai, soma_py="breakpoint()\n", b_py="b = 1\n")
    g(acai, "add", "soma.py")
    arqs, _ = rg.mudancas(acai, "staged")
    assert [a.nome for a in arqs] == ["soma.py"]
    assert "soma.py:1: ponto de parada" in diz("revisa o que está no stage")


def test_ler_diff_nao_confunde_conteudo_com_cabecalho():
    d = ("diff --git a/x.md b/x.md\nindex 1..2 100644\n--- a/x.md\n+++ b/x.md\n@@ -3,2 +3,3 @@ titulo\n igual\n--- velho\n+++ b/falso.py\n+novo\n"
         "\\ No newline at end of file\ndiff --git a/f.png b/f.png\nnew file mode 100644\nBinary files /dev/null and b/f.png differ\n")
    a, b = rg.ler_diff(d)
    assert a.nome == "x.md" and a.linhas == [(3, " ", "igual"), (4, "+", "++ b/falso.py"), (5, "+", "novo")] and a.tiradas == 1
    assert b.binario and b.novo


@pytest.mark.parametrize("linha,sim", [
    ('api_key: str = "f8a7s6d5f4a3s2"', True), ("url = 'postgres://dono:umaSenha9@db/x'", True), ("url = 'postgres://postgres:postgres@db/x'", False), ('password = "changeme123"', False),
    ('token = get_token("usuario")', False), ('label = "Senha"', False), ('senha = os.environ["DB_SENHA"]', False), ('"password": "${DB_PASSWORD}"', False)])
def test_segredo(linha, sim):
    assert revisao.tem_segredo("a.py", linha) is sim


def test_sugere_mensagem_sem_commitar(raiz, monkeypatch):
    acai = raiz / "sistema-acai"
    assert "Não há nada para commitar" in diz("sugere uma mensagem de commit pro açaí")
    escreve(acai, desconto_py="def desconto(v):\n    return v * 0.9\n")
    antes = g(acai, "rev-parse", "HEAD")
    assert "Adiciona desconto.py" in diz("sugere uma mensagem de commit")                       # sem modelo: a regra
    for resposta, espera in (('"Adiciona o desconto de 10%"\n\nExplicação', "Adiciona o desconto de 10%"),
                             ("Desculpe, não consigo ver o diff", "Adiciona desconto.py"), ("x" * 200, "Adiciona desconto.py")):
        monkeypatch.setattr(extras, "local", lambda *a, r=resposta, **k: r)
        t = diz("sugere uma mensagem de commit")
        assert espera in t and "Não fiz o commit" in t
    assert g(acai, "rev-parse", "HEAD") == antes and not rg.estado(acai).staged


# ── Ferramentas ──────────────────────────────────────────────────────────────

def test_ferramentas_e_prova(raiz):
    nomes = lambda q: [f.nome for f in fx.especiais(q)]
    assert "ver_projeto" in nomes("vê o git do açaí e me lembra às 9h") and "rodar_testes" in nomes("roda os testes do açaí e me lembra")
    assert not {"ver_projeto", "rodar_testes"} & set(nomes("toca uma música"))
    assert "branch main" in pc.ver_projeto("açaí").texto and not pc.ver_projeto("foguete").ok and not pc.rodar_testes("../x").ok
    com_testes(raiz)
    assert "não rodo testes" in pc.responder("roda os testes do açaí", "prova-1")[0] and testes.ultima() is None
