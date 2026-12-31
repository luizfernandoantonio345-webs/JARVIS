"""Construtor de sites/apps: entendimento, cores sem IA, ajustes por trechos
e verificacoes. Nada aqui chama o modelo de codigo nem abre navegador."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import command_agent as ca  # noqa: E402
from services import construtor as c      # noqa: E402


@pytest.fixture(autouse=True)
def pasta(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CRIACOES", str(tmp_path / "criacoes"))
    c._atual.update(slug=None, ate=0.0)
    yield tmp_path / "criacoes"


def _i(msg):
    return ca.entender(msg, usar_llm=False)


@pytest.mark.parametrize("msg,tipo,nome", [
    ("Sexta-Feira, cria um site para a barbearia Navalha de Ouro com serviços e preços", "site", "barbearia-navalha-de-ouro"),
    ("faz um app de lista de tarefas", "app", "lista-de-tarefas"),
    ("crie um site para uma pizzaria chamada Forno Bom", "site", "forno-bom"),
    ("quero um jogo da velha", "app", "jogo-da-velha"),
    ("desenvolve uma calculadora de IMC", "app", "calculadora-de-imc"),
])
def test_pedidos_de_construcao(msg, tipo, nome):
    i = _i(msg)
    assert i["intent"] == "construir" and i["tipo"] == tipo and i["nome"] == nome


def test_numero_de_paginas():
    assert _i("crie um site de 3 páginas para uma pizzaria")["paginas"] == 3


@pytest.mark.parametrize("msg,intent", [
    ("quero o jogo do Flamengo", None),
    ("abre o GitHub", "abrir"),
    ("toca Imagine Dragons no Spotify", "tocar"),
    ("o que é Python", None),
])
def test_nao_confunde_com_outros_comandos(msg, intent):
    i = _i(msg)
    assert (i and i["intent"]) == intent


def test_pedido_longo_digitado_ainda_e_construcao():
    msg = "cria um site para a minha loja de roupas " + "com uma seção bonita de produtos " * 12
    assert len(msg) > 200 and _i(msg)["intent"] == "construir"


def test_ajuste_vale_para_o_projeto_em_foco(pasta):
    (pasta / "barbearia").mkdir(parents=True)
    c._focar("barbearia")
    assert _i("muda as cores do site para preto e dourado")["intent"] == "construtor_editar"
    assert _i("adiciona uma seção de depoimentos")["intent"] == "construtor_editar"
    assert _i("volta a versão anterior do site")["intent"] == "construtor_desfazer"
    # com projeto em foco, comandos de musica/volume continuam sendo musica/volume
    assert _i("coloca a lista de rock no Spotify")["intent"] == "tocar"
    assert _i("aumenta o volume")["intent"] == "volume"


# ── Cores sem IA ──────────────────────────────────────────────────────────────

SITE = """<!DOCTYPE html><html><head><style>.hero{background:linear-gradient(135deg,#FF6B6B 0%,#FFCE71 100%)}</style></head>
<body class="text-gray-800">
<header class="bg-white"><a class="text-[#FF6B6B]">Logo</a></header>
<section class="hero py-20"><h1 class="text-white">Oi</h1><a class="bg-[#FF6B6B] text-white">Agende</a></section>
<section class="py-20 bg-gray-100"><div class="bg-white"><b class="text-blue-600">R$ 30</b></div></section>
<button class="bg-blue-500 hover:bg-blue-600">Ok</button>
<script>const cor = "#FF6B6B";</script>
</body></html>"""


def test_preto_e_dourado_aplica_e_confere():
    pd = "muda as cores do site para preto e dourado"
    novo = c.recolorir(SITE, pd)
    assert novo and c.cores_nao_aplicadas(pd, SITE, novo) == []
    assert "bg-amber-500" in novo and "hover:bg-amber-600" in novo   # destaque
    assert "bg-neutral-9" in novo                                     # fundos escuros
    assert "#0a0a0a" in novo                                          # degrade do topo escuro
    assert 'const cor = "#FF6B6B"' in novo                            # <script> intocado


def test_cor_simples_sem_a_palavra_cor():
    novo = c.recolorir(SITE, "deixa o site verde")
    assert novo and "bg-emerald-500" in novo and c.cores_nao_aplicadas("deixa o site verde", SITE, novo) == []


def test_pedido_que_nao_e_de_cor_nao_recolore():
    assert c.recolorir(SITE, "adiciona uma seção de contato") is None


def test_conferencia_pega_cor_nao_aplicada():
    assert c.cores_nao_aplicadas("muda as cores para dourado", SITE, SITE)


# ── Ajustes por trechos ───────────────────────────────────────────────────────

def test_troca_exata_e_com_espacos_diferentes():
    html = '<div>\n  <h1 class="text-blue-500">Oi</h1>\n  <p>x</p>\n</div>'
    resp = ("<<<<<<< BUSCAR\n<h1 class=\"text-blue-500\">Oi</h1>\n=======\n"
            "  <h1 class=\"text-amber-400\">Oi</h1>\n>>>>>>> TROCAR")
    novo, falhas = c.aplicar_trocas(html, resp)
    assert falhas == [] and "text-amber-400" in novo and "<p>x</p>" in novo


def test_troca_inexistente_vira_problema():
    novo, falhas = c.aplicar_trocas("<p>a</p>", "<<<<<<< BUSCAR\n<h2>nada disso</h2>\n=======\n<h2>b</h2>\n>>>>>>> TROCAR")
    assert novo == "<p>a</p>" and falhas


# ── Verificacao ───────────────────────────────────────────────────────────────

def test_itens_pedidos_que_faltaram():
    pedido = "site com horário de funcionamento e botão de WhatsApp"
    faltou = c.itens_faltando(pedido, "<html><body>Oi</body></html>")
    assert any("WhatsApp" in f for f in faltou) and any("horário" in f for f in faltou)
    assert c.itens_faltando(pedido, '<a href="https://wa.me/55">Zap</a> Horário: 9h às 18h') == []


def test_arquivo_cortado_e_reprovado(tmp_path):
    f = tmp_path / "x.html"
    f.write_text("<!DOCTYPE html><html><body><script>let a = 1;")
    probs = c.verificar(f)
    assert any("cortado" in p for p in probs)


def test_desfazer_volta_a_versao(pasta):
    p = pasta / "loja"
    p.mkdir(parents=True)
    (p / "index.html").write_text("v1")
    c._salvar_versao(p)
    (p / "index.html").write_text("v2")
    c.desfazer("loja")
    assert (p / "index.html").read_text() == "v1"


def test_servidor_nao_mostra_arquivos_internos(pasta):
    p = pasta / "loja"
    p.mkdir(parents=True)
    (p / "index.html").write_text("<h1>oi</h1>")
    (p / ".jarvis.json").write_text("{}")
    import functools
    import http.server
    import threading
    import urllib.error
    import urllib.request
    h = functools.partial(c._Handler, directory=str(pasta))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert b"oi" in urllib.request.urlopen(f"{base}/loja/").read()
        for caminho in ("/loja/.jarvis.json", "/", "/loja/.versoes/"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(base + caminho)
    finally:
        srv.shutdown()


def test_pagina_so_cinza_ganha_a_cor_nos_botoes_do_css():
    """App de IMC do teste de 28/11: so cinza nas classes, botao em CSS proprio
    (background-color: #6366f1). 'color: #fff' do texto do botao fica."""
    h = ('<html><head><style>.button{background-color:#6366f1;color:#fff}'
         '.i:focus{border-color:#6366f1}</style></head><body class="bg-gray-100">'
         '<h1 class="text-2xl">IMC</h1><button class="button">Calcular</button></body></html>')
    novo = c.recolorir(h, "muda as cores do app para roxo")
    assert novo and "background-color:#8b5cf6" in novo and "border-color:#8b5cf6" in novo
    assert "color:#fff" in novo
    assert c.cores_nao_aplicadas("muda as cores do app para roxo", h, novo) == []


def test_ajuste_acha_o_projeto_pelo_nome_sem_foco(pasta):
    import json as _j
    for nome in ("calculadora-de-imc", "lista-de-tarefas"):
        (pasta / nome).mkdir(parents=True)
        (pasta / nome / ".jarvis.json").write_text(_j.dumps({"slug": nome}))
    i = _i("muda as cores da calculadora para verde")
    assert i["intent"] == "construtor_editar" and i["nome"] == "calculadora-de-imc"
    i = _i("volta a versão anterior da lista de tarefas")
    assert i["intent"] == "construtor_desfazer" and i["nome"] == "lista-de-tarefas"
