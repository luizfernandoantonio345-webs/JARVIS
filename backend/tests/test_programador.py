"""Programador (Python/Node testados): entendimento, leitura da resposta do
modelo, verificacao de verdade, isolamento e o laco de correcao com um modelo
falso. Nada aqui chama o modelo de codigo."""
from __future__ import annotations

import json
import re
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import command_agent as ca   # noqa: E402
from services import construtor as c        # noqa: E402
from services import moldes                 # noqa: E402
from services import programador as p       # noqa: E402

tem_uv = pytest.mark.skipif(not shutil.which("uv"), reason="uv ausente")
tem_bwrap = pytest.mark.skipif(not shutil.which("bwrap"), reason="bubblewrap ausente")


@pytest.fixture(autouse=True)
def pasta(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CRIACOES", str(tmp_path / "criacoes"))
    c._atual.update(slug=None, ate=0.0)
    yield tmp_path / "criacoes"


def _i(msg):
    return ca.entender(msg, usar_llm=False)


# ── Entender ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("msg,ling,nome", [
    ("Sexta-Feira, cria um script em Python que renomeia fotos pela data", "python", "script-renomeia-fotos"),
    ("faz uma API de tarefas", "python", "api-de-tarefas"),
    ("cria um programa em Node que converte CSV para JSON", "node", "programa-converte-csv"),
    ("cria um conversor de moedas em python", "python", "conversor-de-moedas"),
    ("cria um script chamado limpador de downloads", "python", "limpador-de-downloads"),
    ("cria uma ferramenta de terminal em javascript que conta palavras", "node", None),
])
def test_pedidos_de_programa(msg, ling, nome):
    i = _i(msg)
    assert i["intent"] == "programar" and i["linguagem"] == ling
    if nome:
        assert i["nome"] == nome


@pytest.mark.parametrize("msg,intent", [
    ("faz um app de lista de tarefas", "construir"),       # app sem linguagem: pagina
    ("cria um site para a pizzaria Forno Bom", "construir"),
    ("quero um jogo da velha", "construir"),
    ("faz um jogo da velha em python", "programar"),
])
def test_nao_rouba_pedidos_de_site(msg, intent):
    assert _i(msg)["intent"] == intent


def _projeto(pasta, slug, tipo):
    d = pasta / slug
    d.mkdir(parents=True)
    (d / ".jarvis.json").write_text(json.dumps({"slug": slug, "tipo": tipo, "pedido": "x"}))
    return d


def test_ajuste_e_testes_de_projeto_de_codigo(pasta):
    _projeto(pasta, "conversor-de-moedas", "python")
    _projeto(pasta, "barbearia", "site")
    assert _i("roda os testes do conversor")["intent"] == "programador_testar"
    i = _i("adiciona a libra esterlina no conversor")
    assert i["intent"] == "programador_editar" and i["nome"] == "conversor-de-moedas"
    # o construtor de sites nao pega projeto de codigo, nem o contrario
    assert _i("muda as cores da barbearia para azul")["intent"] == "construtor_editar"
    c._focar("conversor-de-moedas")
    assert (_i("muda as cores do site para azul") or {}).get("nome") != "conversor-de-moedas"


def test_ajuda_fala_de_programas():
    i = _i("você consegue programar um script?")
    assert i["intent"] == "ajuda"


# ── Resposta do modelo ────────────────────────────────────────────────────────

RESPOSTA = '''DIAGNÓSTICO: o teste estava errado.

### ARQUIVO: app.py
```python
x = 1
```

### ARQUIVO: README.md
```markdown
# T
```bash
python app.py 1
```
fim
```

### ARQUIVO: ../fora.py
```python
import os
```
'''


def test_le_arquivos_e_readme_com_blocos_dentro():
    arqs = p.extrair_arquivos(RESPOSTA)
    assert arqs["app.py"] == "x = 1\n"
    assert arqs["README.md"] == "# T\n```bash\npython app.py 1\n```\nfim\n"
    assert "../fora.py" not in arqs and len(arqs) == 2   # fora da pasta: ignorado


def test_resposta_cortada_descarta_o_ultimo_arquivo():
    t = RESPOSTA + "### ARQUIVO: b.py\n```python\ny = (" + p.CORTADO
    assert "b.py" not in p.extrair_arquivos(t)


def test_modelo_em_laco_nao_enche_a_pasta():
    t = "".join(f"### ARQUIVO: arquivo{n}.txt\n```\nx\n```\n" for n in range(50))
    t += "".join(f"### ARQUIVO: m{n}.py\n```python\nx = {n}\n```\n" for n in range(30))
    arqs = p.extrair_arquivos(t)
    assert len(arqs) == p.MAX_ARQUIVOS and sum(k.endswith(".txt") for k in arqs) <= 3


def test_testes_de_mentira():
    v = ("import x\n\n\ndef test_a():\n    assert f() == 1\n\ndef test_b():\n    pass\n\n"
         "class T:\n    def test_c(self):\n        assert True\n\n"
         "async def test_d(x) -> None:\n    with pytest.raises(ValueError):\n        f()\n")
    assert p.testes_de_mentira({"test_a.py": v}, "python") == ["test_b", "test_c"]


def test_requirements_sem_biblioteca_padrao_e_so_pacotes_conhecidos(tmp_path):
    (tmp_path / "requirements.txt").write_text("argparse\nrequests>=2\njson\npacote-inventado-xyz\npytest\n")
    ok, recusados = p.pacotes_py(tmp_path)
    assert ok == ["requests"] and recusados == ["pacote-inventado-xyz"]
    assert "argparse" not in (tmp_path / "requirements.txt").read_text()


def test_node_nativo_sai_das_dependencias(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"name": "x", "dependencies": {"fs": "*", "express": "^4"}}))
    ok, recusados = p.pacotes_node(tmp_path)
    assert ok == ["express"] and recusados == []
    assert "fs" not in json.loads((tmp_path / "package.json").read_text())["dependencies"]


def test_erros_comuns_de_node_e_python():
    node = {"package.json": '{"type": "module"}',
            "index.js": "const a = require('x');\nconst d = __dirname;\nexport function main() {}\n"}
    probs = " ".join(p.erros_comuns(node, "node"))
    assert "__dirname" in probs and "require()" in probs and "nunca chama" in probs
    assert p.erros_comuns({"app.py": "def main():\n    pass\n"}, "python")
    assert not p.erros_comuns({"app.py": 'def main():\n    pass\n\nif __name__ == "__main__":\n    main()\n'}, "python")


def test_dicas_para_erros_repetidos():
    d = " ".join(p.dicas("E   assert 18.867924528301888 == 18.87 ± 1.9e-05\nNo module named 'conversor'"))
    assert "arredondamento" in d and "conversor" in d


def test_ajuste_de_arredondamento_so_na_linha_que_falhou(tmp_path):
    (tmp_path / "test_x.py").write_text(
        "import pytest\nfrom x import f\n\ndef test_a():\n    assert f(100) == pytest.approx(18.0, abs=0.01)\n\n"
        "def test_b():\n    assert f(1) == pytest.approx(50.0, abs=0.01)\n")
    saida = ("test_x.py:5: in test_a\n    assert f(100) == pytest.approx(18.0, abs=0.01)\n"
             "E   assert 17.98561151079137 == 18.0 ± 1.0e-02\n"
             "test_x.py:8: in test_b\n    assert f(1) == pytest.approx(50.0, abs=0.01)\n"
             "E   assert 0.17 == 50.0 ± 1.0e-02\n")
    feitos = p.ajustar_arredondamento(tmp_path, saida)
    texto = (tmp_path / "test_x.py").read_text()
    assert len(feitos) == 1 and "approx(17.9856" in texto
    assert "approx(50.0" in texto          # diferenca grande: erro de verdade, fica


# ── Verificacao de verdade (roda pytest / node --test) ────────────────────────

@tem_uv
@tem_bwrap
@pytest.mark.parametrize("nome", moldes.disponiveis())
def test_todos_os_moldes_passam_na_verificacao(nome, tmp_path):
    d = tmp_path / nome
    shutil.copytree(moldes.PASTA / nome, d)
    probs, resumo = p.verificar(d, "node" if nome.startswith("node") else "python")
    assert probs == [] and resumo["passaram"] >= 4


def test_escolha_do_molde():
    assert moldes.escolher("cria um script em python que renomeia fotos", "python") == "python-cli"
    assert moldes.escolher("faz uma api de tarefas", "python") == "python-api"
    assert moldes.escolher("cria um servidor de notas em node", "node") == "node-api"
    assert moldes.escolher("cria um bot do telegram", "python") is None


@tem_uv
@tem_bwrap
def test_exemplo_do_readme_que_nao_funciona_e_pego(tmp_path):
    d = tmp_path / "x"
    shutil.copytree(moldes.PASTA / "python-cli", d)
    (d / "README.md").write_text("```bash\npython app.py --ajuda\n```\n")
    probs, _ = p.verificar(d, "python")
    assert any("--ajuda" in x for x in probs)


@tem_uv
@tem_bwrap
def test_codigo_gerado_roda_isolado(tmp_path):
    """Sem internet e sem enxergar a pasta pessoal (o .env da Sexta-Feira fica la)."""
    d = tmp_path / "x"
    shutil.copytree(moldes.PASTA / "python-cli", d)
    repo = Path(__file__).resolve().parents[2]
    (d / "test_isolamento.py").write_text(
        "import socket\nfrom pathlib import Path\nimport pytest\n\n"
        f"def test_nao_ve_a_casa():\n    assert not Path({str(repo / '.env')!r}).exists()\n"
        f"    assert not Path({str(repo / 'backend' / 'main.py')!r}).exists()\n"
        f"    assert not Path({str(Path.home() / '.ssh')!r}).exists()\n\n"
        "def test_sem_internet():\n    with pytest.raises(OSError):\n"
        "        socket.create_connection(('1.1.1.1', 53), timeout=3)\n")
    probs, resumo = p.verificar(d, "python")
    assert probs == [] and resumo["passaram"] == 7


# ── O laco, com um modelo falso ───────────────────────────────────────────────

def _resposta(arquivos: dict[str, str]) -> str:
    return "\n\n".join(f"### ARQUIVO: {k}\n```\n{v}\n```" for k, v in arquivos.items())


@tem_uv
@tem_bwrap
def test_laco_corrige_com_o_erro_de_verdade(tmp_path):
    base = moldes.arquivos("python-cli")
    quebrado = {**base, "app.py": base["app.py"].replace("return texto.upper()", "return texto.lower()")}
    respostas = [_resposta(quebrado), _resposta({"app.py": base["app.py"]})]
    pedidos = []

    def gerar(mensagens, **kw):
        pedidos.append(mensagens[-1]["content"])
        return respostas.pop(0)

    d = tmp_path / "proj"
    d.mkdir()
    probs, resumo, rodadas = p.laco({"linguagem": "python", "pedido": "maiusculas"}, d,
                                    [{"role": "user", "content": "x"}], gerar=gerar)
    assert probs == [] and rodadas == 1 and resumo["passaram"] == 5
    assert "OLÁ MUNDO" in pedidos[1] or "assert" in pedidos[1]     # o erro real voltou para o modelo
    assert list((d / ".jarvis-rodadas").iterdir())                   # cada rodada fica registrada


@tem_uv
@tem_bwrap
def test_apagar_testes_nao_conta_como_passar(tmp_path):
    base = moldes.arquivos("python-cli")
    so_um = {"test_app.py": "from app import processar\n\n\ndef test_um():\n    assert processar('a') == 'A'\n"}
    respostas = [_resposta(base), _resposta(so_um)]
    d = tmp_path / "proj"
    d.mkdir()
    # 1a resposta passa; editar com a 2a (apaga 4 testes) tem que reprovar
    p.laco({"linguagem": "python", "pedido": "x"}, d, [{"role": "user", "content": "x"}],
           gerar=lambda m, **k: respostas.pop(0), rodadas=0)
    probs, _, _ = p.laco({"linguagem": "python", "pedido": "x"}, d, [{"role": "user", "content": "x"}],
                         gerar=lambda m, **k: _resposta(so_um), rodadas=0)
    assert any("apague" in x or "pelo menos" in x for x in probs)


def test_versao_guarda_subpastas_e_codigo(pasta):
    d = _projeto(pasta, "api", "python")
    (d / "app").mkdir()
    (d / "app" / "rotas.py").write_text("v1")
    (d / "main.py").write_text("v1")
    c._salvar_versao(d)
    (d / "app" / "rotas.py").write_text("v2")
    (d / "main.py").write_text("v2")
    c.desfazer("api")
    assert (d / "app" / "rotas.py").read_text() == "v1" and (d / "main.py").read_text() == "v1"


# ── Item 3: documentacao offline e contexto do codigo ─────────────────────────

def test_fichas_certas_para_o_pedido():
    from services import documentacao as doc
    t = doc.contexto("faz um bot do telegram que avisa a cotação", "python")
    assert "Application.builder()" in t and "NÃO existe mais: Updater" in t
    assert "requests.get" in t                       # cotacao: requisicao HTTP
    assert "fetch é global" in doc.contexto("conta palavras", "node")
    assert doc.contexto("soma dois números", "python") == ""
    # num ajuste, o import do projeto tambem ativa a ficha
    assert "model_dump" in doc.contexto("adiciona um campo", "python", "from fastapi import FastAPI\n")


def test_projeto_pequeno_vai_inteiro_e_grande_so_o_que_importa():
    from services import contexto_codigo as cc
    pequeno = {"a.py": "x = 1\n", "test_a.py": "def test(): pass\n"}
    assert cc.selecionar(pequeno, "x") == (pequeno, {})
    grande = {f"mod{n}.py": f"def funcao_{n}(valor):\n    return valor\n" + "# preenchimento\n" * 300 for n in range(8)}
    grande["pagamentos.py"] = "def cobrar_cartao(valor):\n    return valor\n" + "# x\n" * 300
    grande["test_pagamentos.py"] = "from pagamentos import cobrar_cartao\n\ndef test_c():\n    assert cobrar_cartao(1) == 1\n"
    inteiros, resto = cc.selecionar(grande, "muda a cobrança no cartão", "test_pagamentos.py:4: AssertionError",
                                    limite=6000, embed=lambda textos: None)
    assert "pagamentos.py" in inteiros and "test_pagamentos.py" in inteiros
    assert resto and all(v.startswith("def funcao_") for v in resto.values())   # dos outros, so a assinatura


def test_interface_python_e_js():
    from services import contexto_codigo as cc
    assert cc.interface("a.py", "TAXA = 5\n\ndef f(a, b=2):\n    pass\n\nclass C:\n    def m(self): pass\n") == \
        "TAXA = ...\ndef f(a, b=2)\nclass C: m"
    assert "export function soma(a, b)" in cc.interface("a.js", "export function soma(a, b) {}\nfunction x() {}\n")


# ── Item 5: licoes dos erros passados ─────────────────────────────────────────

def test_licoes_guardam_o_tipo_do_erro_e_voltam_no_proximo_pedido(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_LICOES", str(tmp_path / "licoes.json"))
    from services import licoes
    historico = ["Pedido: x\n\nAo rodar as ferramentas, deu isto:\n"
                 "- o verificador (ruff) achou erros:\ntest_app.py:4:46: F821 Undefined name `pytest`\n"
                 "- index.js usa __dirname/__filename, que não existem em ES modules: use caminhos\n"
                 "- os testes falharam:\nFFF\n"
                 "- DICA: 18.86 e 18.87 só diferem no arredondamento: compare com pytest.approx\n\nPrimeiro escreva"]
    licoes.registrar({"linguagem": "python"}, tmp_path, historico, ok=True)
    licoes.registrar({"linguagem": "python"}, tmp_path, historico, ok=False)
    dados = licoes.carregar()
    assert {d["erro"] for d in dados.values()} == {
        "ruff F821: Undefined name (pytest)",
        "<arquivo> usa __dirname/__filename, que não existem em ES modules: use caminhos",
        "N e N só diferem no arredondamento: compare com pytest.approx"}
    assert all(d["vezes"] == 2 and d["resolvido"] == 1 for d in dados.values())
    t = licoes.contexto("qualquer", "python")
    assert "F821" in t and "arredondamento" in t
    assert licoes.contexto("qualquer", "node") == ""


# ── Item 4: plano e geracao por partes ────────────────────────────────────────

def test_plano_invalido_ou_perigoso_e_descartado():
    assert p.planejar({"linguagem": "python", "pedido": "x"}, gerar=lambda m, **k: "isso não é json") is None
    plano = p.planejar({"linguagem": "python", "pedido": "x"}, gerar=lambda m, **k: json.dumps(
        {"resumo": "r", "arquivos": [{"caminho": "../../etc/x.py", "papel": "mal"}, {"caminho": "a.py", "papel": "ok"}]}))
    assert [a["caminho"] for a in plano["arquivos"]] == ["a.py"]


def test_projeto_maior_sai_um_arquivo_por_vez(tmp_path):
    plano = {"resumo": "loja", "arquivos": [{"caminho": f"{n}.py", "papel": n,
                                            "funcoes": [{"assinatura": f"def {n}()", "faz": "x"}]}
                                           for n in ("estoque", "carrinho", "pagamento")]}
    vistos = []

    def gerar(mensagens, **kw):
        alvo = re.search(r"escreva SÓ (\w+)\.py", mensagens[-1]["content"]).group(1)
        vistos.append(mensagens[-1]["content"])
        return f"### ARQUIVO: {alvo}.py\n```python\ndef {alvo}():\n    return 1\n```\n"

    texto = p.por_partes({"linguagem": "python", "pedido": "loja"}, tmp_path, plano,
                         [{"role": "system", "content": "s"}, {"role": "user", "content": "loja"}], gerar=gerar)
    assert set(p.extrair_arquivos(texto)) == {"estoque.py", "carrinho.py", "pagamento.py"}
    assert "def estoque()" in vistos[2] and "def carrinho()" in vistos[2]   # a 3a parte ve as anteriores
    assert "README.md" in vistos[2] and "README.md" not in vistos[0]


def test_restaurar_tira_o_que_a_rodada_pior_acrescentou(tmp_path):
    (tmp_path / "app.py").write_text("v2")
    (tmp_path / "test_novo_quebrado.py").write_text("def test_x():\n    assert 0\n")
    p.restaurar(tmp_path, {"app.py": "v1"})
    assert (tmp_path / "app.py").read_text() == "v1" and not (tmp_path / "test_novo_quebrado.py").exists()


@tem_uv
@tem_bwrap
def test_exemplo_e_testes_nao_alteram_o_projeto(tmp_path):
    """Testado: um organizador de arquivos rodando o proprio exemplo moveu o
    codigo dele. Agora roda numa copia descartavel."""
    d = tmp_path / "x"
    shutil.copytree(moldes.PASTA / "python-cli", d)
    (d / "app.py").write_text((d / "app.py").read_text().replace(
        "def main(argv: list[str] | None = None) -> int:",
        "def main(argv: list[str] | None = None) -> int:\n    import pathlib\n"
        "    for f in pathlib.Path('.').glob('*.md'):\n        f.unlink()"))
    (d / "test_apaga.py").write_text("from pathlib import Path\n\ndef test_apaga():\n"
                                     "    Path('requirements.txt').unlink()\n    assert True is not False\n")
    p.verificar(d, "python")
    assert (d / "README.md").exists() and (d / "requirements.txt").exists()


def test_corrige_import_que_falta(tmp_path):
    (tmp_path / "gastos.py").write_text('"""doc"""\nimport json\n\ndef main(argv=None):\n    return sys.argv\n')
    (tmp_path / "test_gastos.py").write_text("def test_m():\n    assert main([]) is not None\n")
    saida = ("gastos.py:5:12: F821 Undefined name `sys`\n"
             "test_gastos.py:2:12: F821 Undefined name `main`\n")
    feitos = p.corrigir_imports(tmp_path, saida)
    assert len(feitos) == 2
    assert (tmp_path / "gastos.py").read_text().startswith('"""doc"""\nimport json\nimport sys\n')
    assert (tmp_path / "test_gastos.py").read_text().startswith("from gastos import main\n")


def test_dicas_que_sabem_onde_esta_cada_coisa():
    arqs = {"index.js": "export function main(argv) {}\n", "lib.js": "export function f() {}\n",
            "app.test.js": "import { main } from './lib.js'\n"}
    d = p.dicas("SyntaxError: The requested module './lib.js' does not provide an export named 'main'", arqs)
    assert d == ["lib.js não exporta 'main': 'main' está em index.js, importe de './index.js'"]
    d = p.dicas("E   AssertionError: assert 'feito' in {'titulo': 'x', 'feita': False, 'id': 1}")
    assert "'feita'" in d[0]


def test_exemplo_com_arquivo_que_nao_existe_e_pulado(tmp_path):
    (tmp_path / "index.js").write_text("x")
    (tmp_path / "README.md").write_text("```bash\nnode index.js caminho/para/o/arquivo.txt\nnode index.js --ajuda\n```\n")
    assert p.comandos_do_readme(tmp_path, "node") == [["node", "index.js", "--ajuda"]]
    assert p.tem_exemplo_no_readme(tmp_path, "node")


def test_codigo_fecha_na_primeira_cerca_e_readme_na_ultima():
    t = ("### ARQUIVO: test_app.py\n```python\ndef test_a():\n    assert 1\n```\n\nExplicação:\n```\nnada\n```\n\n"
         "### ARQUIVO: README.md\n```markdown\n# X\n```bash\npython app.py\n```\n```\n")
    arqs = p.extrair_arquivos(t)
    assert arqs["test_app.py"] == "def test_a():\n    assert 1\n"
    assert arqs["README.md"] == "# X\n```bash\npython app.py\n```\n"


def test_sem_isolamento_nao_roda_codigo_e_explica(monkeypatch, tmp_path):
    monkeypatch.setattr(p, "_sonda", {"ok": False, "erro": "setting up uid map: Permission denied", "quando": 1e12})
    r = p.executar({"intent": "programar", "nome": "x", "linguagem": "python", "coisa": "script"})
    assert "isolamento_bwrap.sh" in r
    with pytest.raises(p.SemIsolamento):
        p._isolado(tmp_path, ["true"], 5)
