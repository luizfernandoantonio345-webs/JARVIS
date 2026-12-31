"""Ler e livre, alterar avisa, apagar ou enviar pergunta."""
import time

import pytest

import extras
from extras import permissoes as px
from services import agir, chat_service as cs, command_agent as ca, ferramentas as fx, lembretes as lb, permissoes as pm


@pytest.fixture(autouse=True)
def limpo(monkeypatch, tmp_path):
    monkeypatch.setattr(lb, "DB", tmp_path / "l.db")
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "x"))
    extras.modulos()
    for d in (agir._pendentes, ca._PENDENTE, pm._celulares):
        d.clear()
    ca._DESFAZER = None
    yield
    for d in (agir._pendentes, ca._PENDENTE, pm._celulares):
        d.clear()
    ca._DESFAZER = None


@pytest.fixture
def pc(monkeypatch):
    """O PC de mentira: as regras fixas e as ferramentas registram aqui."""
    feitos = []
    monkeypatch.setenv("JARVIS_NO_DESKTOP", "0")
    monkeypatch.setenv("JARVIS_NLU_LLM", "0")
    monkeypatch.setattr(ca, "_x_abrir", lambda i: feitos.append(i["alvo"]) or f"Abrindo {i['alvo']}.")
    monkeypatch.setattr(ca, "_x_tocar", lambda i: feitos.append(i["busca"]) or f"Tocando {i['busca']}.")
    return feitos


def diz(q, sessao="s1"):
    return next((e["response"] for e in cs.responder(q, sessao) if e["type"] == "turbo"), "")


def lembretes(*textos):
    for n, t in enumerate(textos, 1):
        lb.criar(t, time.time() + 3600 * n)


def ativos():
    with lb._conn() as c:
        return [t for t, in c.execute("SELECT texto FROM lembretes WHERE feito=0 ORDER BY quando")]


def nova(nome, funcao, descricao="Faz", **k):
    return fx.Ferramenta(nome, descricao, {"x": {"type": "string"}}, funcao, k.pop("acao", True), "Fazendo", **k)


def sem_volta(x=""):
    return fx.Resultado(True, "feito")


def com_volta(x=""):
    return fx.Resultado(True, "feito", desfazer=lambda: None)


# ── o nivel ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("f,nivel", [
    (nova("ver_x", sem_volta, "Mostra", acao=False), "livre"), (nova("mudar_x", com_volta), "avisa"), (nova("mudar_y", sem_volta), "pergunta"),
    (nova("mudar_z", sem_volta, nivel="avisa"), "avisa"), (nova("mudar_w", com_volta, nivel="livre"), "avisa"),
    (nova("enviar_zap", com_volta, nivel="avisa"), "pergunta"), (nova("limpeza", com_volta, "Apaga arquivos"), "pergunta"),
    (nova("apagar_x", sem_volta, acao=False), "pergunta"), (nova("listar_compras", sem_volta, "Lista", acao=False), "livre"),
    (nova("ver_pagina", sem_volta, "Mostra", acao=False), "livre"), (nova("mudar_v", com_volta, nivel="qualquer"), "avisa"),
    (nova("mudar_c", com_volta, confirma=True, nivel="livre"), "pergunta")])
def test_nivel_deduzido_e_nunca_abaixo_do_certo(f, nivel):
    assert f.nivel == nivel


def test_nivel_do_catalogo():
    niveis = {f.nome: f.nivel for f in fx.CATALOGO.values()}
    certo = {"ver_lembretes": "livre", "ler_arquivo": "livre", "criar_lembretes": "avisa", "cancelar_lembrete": "avisa", "criar_tarefas": "avisa",
             "abrir": "avisa", "controlar_som": "avisa", "guardar_fato": "avisa", "anotar_projeto": "avisa", "preparar_email": "avisa",
             "enviar_email": "pergunta", "apagar_gravacao": "pergunta", "preencher_formulario": "pergunta"}
    assert {k: niveis[k] for k in certo} == certo
    for f in fx.CATALOGO.values():
        assert f.nivel == "pergunta" or (not pm.travada(f) and (not f.acao or f.volta or f.nivel == "avisa")), f.nome


# ── nenhum caminho escapa ────────────────────────────────────────────────────

_VALOR = {"string": "abc", "integer": 1, "array": ["abc"], "boolean": True, "object": {}}


def _args(f):
    return {k: _VALOR.get(v.get("type"), "abc") for k, v in f.parametros.items()}


def _pelo_modelo(monkeypatch, nome, args, sessao):
    turnos = iter([{"tool_calls": [{"function": {"name": nome, "arguments": args}}]}])
    monkeypatch.setattr(agir, "_turno", lambda *a: next(turnos, {"content": ""}))
    monkeypatch.setattr(agir, "_so_o_pedido", lambda n, a, *r: (a, ""))
    g = agir.agir("faz isso aí", sessao)
    try:
        while True:
            next(g)
    except StopIteration as e:
        return e.value


def _pelo_plano(nome, args, sessao):
    from extras._planejar import executar, montar
    p = montar.Plano(pedido="x", sessao=sessao, etapas=[montar.Etapa(nome, args)])
    return executar.rodar(p, lambda ev: None)


def test_varre_o_catalogo_inteiro(monkeypatch):
    """Toda ferramenta que pergunta, por todos os caminhos, com o liberado no maximo."""
    pm.ajustar(list(fx.CATALOGO), pm.FAZ)
    monkeypatch.setitem(fx.CATALOGO, "enviar_zap", nova("enviar_zap", sem_volta))
    vistas = []
    for f in list(fx.CATALOGO.values()):
        rodou = []
        monkeypatch.setattr(f, "funcao", lambda _r=rodou, **k: _r.append(k) or fx.Resultado(True, "feito"))
        monkeypatch.setattr(f, "disponivel", lambda: True)
        args = _args(f)
        if f.nivel != "pergunta":
            assert fx.executar(f.nome, args, "s1").ok and rodou, f.nome
            rodou.clear()
            if f.acao:                               # pedido que veio de um texto lido
                assert not fx.executar(f.nome, args, "s1", leu_de_fora=True).ok and not rodou, f.nome
            continue
        vistas.append(f.nome)
        for caminho in (lambda: fx.executar(f.nome, args, "s1"), lambda: agir.uma(f.nome, args, "s1"),
                        lambda: _pelo_modelo(monkeypatch, f.nome, args, "s1"), lambda: _pelo_plano(f.nome, args, "s1"),
                        lambda: agir.uma(f.nome, args, "rotina-1"), lambda: _pelo_modelo(monkeypatch, f.nome, args, "rotina-1"),
                        lambda: agir.uma(f.nome, args, "prova-1"), lambda: _pelo_modelo(monkeypatch, f.nome, args, "prova-1")):
            caminho()
            assert not rodou, f.nome
        agir._pendentes.clear()
        agir.uma(f.nome, args, "s1")
        assert not agir.responder_confirmacao("sim", "s2") and not rodou, f.nome
        assert agir.responder_confirmacao("sim", "s1") and len(rodou) == 1, f.nome
        assert agir.responder_confirmacao("sim", "s1") is None and len(rodou) == 1, f.nome
    assert {"enviar_email", "enviar_zap", "apagar_gravacao", "preencher_formulario"} <= set(vistas)


def test_plano_pergunta_e_faz_com_o_sim(monkeypatch):
    rodou = []
    monkeypatch.setitem(fx.CATALOGO, "enviar_zap", nova("enviar_zap", lambda x: rodou.append(x) or fx.Resultado(True, "foi")))
    card, _ = _pelo_plano("enviar_zap", {"x": "oi"}, "s1")
    assert "Posso enviar zap (x: “oi”) (não dá para desfazer), senhor?" in card and not rodou
    assert diz("sim") == "foi" and rodou == ["oi"]


def test_rotina_deixa_a_pergunta_esperando(monkeypatch):
    monkeypatch.setitem(fx.CATALOGO, "enviar_zap", nova("enviar_zap", sem_volta))
    card, _ = agir.uma("enviar_zap", {"x": "oi"}, "rotina-manha")
    assert "Posso" in card and "rotina-manha" in agir._pendentes      # extras/_rotinas leva a pergunta ate ele


# ── o "sim" ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("q", ["cancela todos os lembretes", "Sexta-Feira, cancela todos os meus lembretes", "apaga todos os lembretes"])
def test_cancelar_varios_pela_regra_fixa_pergunta(q):
    lembretes("dentista", "remédio")
    r = diz(q)
    assert "Dá para desfazer depois. Posso cancelar TODOS os lembretes" in r and "“dentista”, “remédio”" in r and len(ativos()) == 2
    r = diz("sim")
    assert "Cancelei 2 lembretes" in r and "desfaz" in r and not ativos()
    diz("desfaz")
    assert len(ativos()) == 2


def test_cancelar_varios_do_mesmo_assunto_so_mostra_os_dele():
    lembretes("dentista", "remédio um", "remédio dois")
    assert "Posso cancelar 2 lembretes: “remédio um”, “remédio dois”" in diz("cancela todos os lembretes do remédio")
    diz("sim")
    assert ativos() == ["dentista"]


def test_cancelar_um_so_nao_pergunta():
    lembretes("dentista", "remédio")
    assert "Cancelei o lembrete de dentista" in diz("cancela o lembrete do dentista") and ativos() == ["remédio"]


def test_sim_so_vale_para_o_que_foi_mostrado():
    lembretes("a1", "b1")
    diz("cancela todos os lembretes")
    lembretes("novo")
    r = diz("sim")
    assert "A lista mudou" in r and "“novo”" in r and len(ativos()) == 3
    diz("sim")
    assert not ativos()


def test_sim_vence_em_dois_minutos_e_nao_vale_depois_de_outro_assunto():
    lembretes("a1", "b1")
    diz("cancela todos os lembretes")
    assert 110 < agir._pendentes["s1"]["ate"] - time.time() <= 120
    agir._pendentes["s1"]["ate"] = 0
    assert agir.responder_confirmacao("sim", "s1") is None and len(ativos()) == 2


def test_acao_reversivel_diz_que_da_para_desfazer():
    card, fala = agir.uma("criar_lembretes", {"itens": [{"texto": "pão", "quando": "em 20 minutos"}]}, "s1")
    assert card.endswith("Dá para desfazer: diga “desfaz”.") and "desfaz" not in fala


def test_texto_longo_nao_some_calado(monkeypatch):
    monkeypatch.setitem(fx.CATALOGO, "enviar_zap", nova("enviar_zap", sem_volta))
    assert "e mais 100 letras" in agir.uma("enviar_zap", {"x": "a" * 700}, "s1")[0]


# ── o ajuste ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("q", ["sempre pergunta antes de abrir programas", "Sexta-Feira, quero que você me pergunte antes de abrir qualquer site",
                               "não abre nada sem me perguntar", "peça minha permissão antes de abrir aplicativos", "nunca abra programas sem pedir permissão"])
def test_pede_pergunta_para_abrir(pc, q):
    assert "Abrindo" in diz("abre o spotify")
    assert "Vou perguntar sempre antes de abrir" in diz(q)
    assert diz("abre o spotify") == "Posso abrir “spotify”, senhor?" and pc == ["spotify"]
    assert "Abrindo" in diz("sim") and pc == ["spotify"] * 2
    diz("abre o spotify")
    assert "não fiz nada" in diz("não") and len(pc) == 2
    assert "Abrindo" in (diz("não precisa mais perguntar antes de abrir programas"), diz("abre o spotify"))[1]


def test_ajuste_vale_para_o_modelo_e_para_musica(pc, monkeypatch):
    diz("sempre pergunta antes de tocar música")
    assert "Posso tocar" in diz("toca queen") and not pc
    diz("não")
    s = _pelo_modelo(monkeypatch, "tocar_musica", {"busca": "queen"}, "s1")
    assert "Posso tocar “queen”" in s.card and not s.feitas and not pc


def test_nao_precisa_perguntar_para_cancelar_lembrete():
    lembretes("dentista", "remédio")
    pm.ajustar(["cancelar_lembrete"], pm.PERGUNTA)
    assert "Posso cancelar" in diz("cancela o lembrete do dentista")
    diz("não")
    assert "Não pergunto mais para cancelar lembrete" in diz("não precisa perguntar para cancelar lembrete")
    assert "Cancelei" in diz("cancela o lembrete do dentista")
    lembretes("outro")
    assert "Posso" in diz("cancela todos os lembretes") and len(ativos()) == 2


@pytest.mark.parametrize("q", ["não precisa perguntar para enviar e-mail", "pode mandar e-mail sem me perguntar", "para de perguntar antes de comprar",
                               "não precisa perguntar para apagar arquivos", "não precisa perguntar para cancelar todos os lembretes",
                               "pode apagar gravação sem perguntar"])
def test_o_que_nao_tem_volta_nunca_baixa(q):
    assert diz(q) == px._NAO_TIRO and pm.ajustes() == {}


def test_nada_libera_so_o_que_pode():
    assert "continuo perguntando" in diz("não precisa perguntar mais nada")
    assert pm.decidir(fx.CATALOGO["enviar_email"], {}) == pm.PERGUNTA
    assert pm.decidir(fx.CATALOGO["abrir"], {"alvo": "x"}, pm.Contexto(leu_de_fora=True)) == pm.PERGUNTA


def test_liberado_vale_neste_pc_e_nao_no_celular(monkeypatch):
    f = nova("mudar_y", sem_volta)
    monkeypatch.setitem(fx.CATALOGO, "mudar_y", f)
    pm.ajustar(["mudar_y"], pm.FAZ)
    pm.marcar_origem("cel", False)
    assert pm.decidir(f, {}, pm.contexto("s1")) == pm.FAZ and pm.decidir(f, {}, pm.contexto("cel")) == pm.PERGUNTA
    assert "só libero pelo computador" in diz("não precisa perguntar para abrir programas", "cel")
    pm.marcar_origem("cel", True)
    assert pm.decidir(f, {}, pm.contexto("cel")) == pm.FAZ


def test_quais_e_padrao():
    diz("sempre pergunta antes de abrir programas")
    r = diz("quais são as permissões?")
    so_sim = r.split("Faço e aviso")[0]
    assert "Abre um aplicativo" in so_sim and "o senhor pediu" in so_sim and "Lista os lembretes" in r.split("Leio à vontade")[1]
    assert "voltaram ao padrão" in diz("volta as permissões ao padrão") and pm.ajustes() == {}


def test_tarefas_ela_diz_que_nao_garante():
    assert "Ainda não consigo garantir" in diz("sempre pergunta antes de criar tarefas") and pm.ajustes() == {}


def test_arquivo_estragado_e_disco_sem_gravar(monkeypatch):
    pm._arquivo().write_text("{estragado", encoding="utf-8")
    assert pm.ajustes() == {} and pm.decidir(fx.CATALOGO["enviar_email"], {}) == pm.PERGUNTA
    from pathlib import Path

    def cheio(*a, **k):
        raise OSError("disco cheio")
    monkeypatch.setattr(Path, "write_text", cheio)
    assert "Não consegui gravar" in px.direto("sempre pergunta antes de abrir programas", "s1")[0]


@pytest.mark.parametrize("q", [
    "bom dia", "pergunta pro João se ele vem", "o que é permissão no linux?", "quais são as permissões do arquivo no linux?", "abre o spotify",
    "não precisa", "não precisa me explicar isso", "me lembra de perguntar o preço antes de comprar", "manda um e-mail pro João sem perguntar",
    "posso sair sem pedir permissão?", "quais são os meus lembretes?", "pergunta antes de responder", "não consigo dormir sem perguntar isso",
    "para de falar", "cancela o lembrete do dentista"])
def test_conversa_comum_nao_e_roubada(q):
    assert px.direto(q, "s1") is None and pm.ajustes() == {}


def test_direto_e_rapido():
    pm.ajustar(["abrir"], pm.PERGUNTA)
    t = time.perf_counter()
    for _ in range(50):
        px.direto("me explica como funciona o protocolo http por favor", "s1")
    assert (time.perf_counter() - t) / 50 < 0.02


def test_prova_nao_mexe_nem_ajusta():
    lembretes("a1", "b1")
    assert px.direto("sempre pergunta antes de abrir programas", "prova-1") is None and pm.ajustes() == {}
    assert fx.executar("cancelar_lembrete", {"assunto": "a1"}, "prova-1").texto.startswith("(simulado)") and len(ativos()) == 2
