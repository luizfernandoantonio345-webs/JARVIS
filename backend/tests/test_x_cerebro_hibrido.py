"""Cerebro hibrido: so sai com permissao, so sai a pergunta, e com teto."""
from __future__ import annotations

import json
import types

import pytest

from extras import _cerebro as ce, cerebro_hibrido as ch
from services import agir, chat_service as cs, llm_service as ls
from services.session_store import append_message

DIFICIL = "Compare a arquitetura de microsserviços com monolito para um sistema de 1 milhão de usuários"
FATO = "O Senhor mora na Rua das Acácias e deve 300 reais"


class Claude:
    """Cliente falso: guarda o que sairia pela rede."""
    def __init__(self):
        self.pedidos, self.erro = [], None
        self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(create=self.create, stream=self.stream))
        self.usage = types.SimpleNamespace(input_tokens=1200, output_tokens=300)

    def create(self, **k):
        self.pedidos.append(k)
        if self.erro:
            raise self.erro
        return types.SimpleNamespace(stop_reason="end_turn", usage=self.usage,
                                     content=[types.SimpleNamespace(type="text", text="Depende da **escala**. Comece simples.")])

    def stream(self, **k):
        self.pedidos.append(k)
        if self.erro:
            raise self.erro
        fluxo = types.SimpleNamespace(text_stream=iter(["Do ", "Claude."]), get_final_message=lambda: types.SimpleNamespace(usage=self.usage))

        class C:
            __enter__ = lambda s: fluxo
            __exit__ = lambda s, *a: False
        return C()

    @property
    def tudo(self):
        return json.dumps(self.pedidos, ensure_ascii=False)


@pytest.fixture
def claude(monkeypatch, tmp_path):
    c = Claude()
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "0")
    for v in ("JARVIS_CEREBRO", "JARVIS_CEREBRO_LIMITE", "JARVIS_CEREBRO_PRECO"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(ls, "_ANTHROPIC_KEY", "chave-de-teste")
    monkeypatch.setattr(ls, "_OPENAI_KEY", "")
    monkeypatch.setattr(ls, "_claude_cliente", c)
    monkeypatch.setattr(ch, "_pendentes", {})
    monkeypatch.setattr(ch, "_decididas", {})
    local = types.SimpleNamespace(model="qwen", stream=lambda m, compactar=True: iter(["Do modelo ", "local."]))
    monkeypatch.setattr(ls, "get_ai_client", lambda: local)
    from actions import save_memory
    monkeypatch.setattr(save_memory, "load_user_memory", lambda: FATO)
    monkeypatch.setattr(cs, "_documentos", lambda p: "")
    monkeypatch.setattr(cs, "save_memory", lambda *a, **k: None)
    return c


@pytest.fixture
def sessao(request):
    return "ch-" + request.node.name


def fala(q, s):
    return cs.coletar(cs.responder(q, s))["response"]


# ── perguntar (padrao) ───────────────────────────────────────────────────────

def test_dificil_pergunta_antes_e_so_manda_com_o_sim(claude, sessao):
    append_message(sessao, "user", "minha conta do banco está negativa")
    append_message(sessao, "assistant", "Entendido, senhor.")
    assert fala(DIFICIL, sessao) == "Essa é difícil para o modelo local. Posso mandar só a pergunta para o Claude, senhor?"
    assert not claude.pedidos and ce.usadas_hoje() == 0
    r = fala("sim, pode", sessao)
    assert "Depende da **escala**" in r and "Fonte: Claude (1 de 20" in r
    # o que saiu: a instrucao fixa e a pergunta, mais nada
    p, = claude.pedidos
    assert p["system"] == ce.INSTRUCAO and p["messages"] == [{"role": "user", "content": DIFICIL}]
    assert "banco" not in claude.tudo and "Acácias" not in claude.tudo and "Status: SISTEMA" not in claude.tudo


def test_nao_responde_com_o_local(claude, sessao):
    fala(DIFICIL, sessao)
    assert fala("não", sessao) == "Do modelo local."
    assert not claude.pedidos
    assert cs.get_history(sessao)[-2]["content"] == DIFICIL      # no historico fica a pergunta, nao o "nao"


def test_mudou_de_assunto_o_sim_de_depois_nao_vale(claude, sessao):
    fala(DIFICIL, sessao)
    fala("me conta uma piada", sessao)
    fala("sim", sessao)
    assert not claude.pedidos


def test_sim_atrasado_ou_de_outra_conversa_nao_vale(claude, sessao, monkeypatch):
    fala(DIFICIL, sessao)
    fala("sim", sessao + "-outra")
    ch._pendentes[sessao] = (DIFICIL, 0)
    fala("sim", sessao)
    assert not claude.pedidos


@pytest.mark.parametrize("q", [
    "bom dia, tudo bem?", "qual a capital da França?", "me conta uma piada", "o que é FastAPI?", "compare maçã com banana",
    "como faço um bolo de cenoura passo a passo", "quem foi Santos Dumont e o que ele fez pela aviação?",
    "o que é o Claude?", "usar o Claude vale a pena?", "use o Claude Code no projeto", "pergunta pro João se ele vem",
    "quanto gastei com mercado", "quero um modelo grande de contrato", "o Claude é melhor que o GPT?",
    "compare a arquitetura do meu sistema distribuído com microsserviços",                 # coisa do Senhor
    "isso escala em um sistema distribuído? compare com a arquitetura de monolito",        # depende da conversa
    "compare a arquitetura destes sistemas distribuídos: ```print(1)```",                   # codigo colado
    "me lembra amanhã às 9h de comparar a arquitetura dos microsserviços",
])
def test_nao_se_mete_no_dia_a_dia(claude, sessao, q):
    assert ch.traduzir(q, sessao) is None and ch.direto(q, sessao) is None and not ch.serve(q, sessao)


def test_prova_noturna_nunca_sai(claude):
    assert not ch.serve(DIFICIL, "prova-1") and not ch.serve("pergunta pro Claude o que é CRDT", "prova-1")


def test_outro_extra_que_sabe_responder_vem_antes(claude, sessao, monkeypatch):
    import extras
    m = types.ModuleType("extras.zz")
    m.serve, m.responder = lambda p, s: True, lambda p, s: ("eu sei", "eu sei")
    monkeypatch.setattr(extras, "_modulos", [ch, m])
    assert fala(DIFICIL, sessao) == "eu sei"


# ── pedido explicito ─────────────────────────────────────────────────────────

def test_pedido_explicito_ja_e_a_permissao(claude, sessao):
    evs = list(cs.responder("Friday, pergunta pro Claude o que é um CRDT", sessao))
    assert evs[0]["type"] == "step" and evs[0]["texto"] == "Perguntando ao Claude"
    assert claude.pedidos[0]["messages"][0]["content"] == "o que é um CRDT"
    turbo = next(e for e in evs if e["type"] == "turbo")
    assert turbo["fala"] == "Depende da escala. Comece simples."
    assert ls.ultima_origem().startswith("claude:")              # fica fora do treino do modelo proprio


def test_usa_o_modelo_grande_vale_para_a_pergunta_anterior(claude, sessao):
    assert fala("usa o modelo grande", sessao) == "Qual é a pergunta, senhor?"
    append_message(sessao, "user", "o que é um CRDT")
    append_message(sessao, "assistant", "Não sei.")
    fala("usa o modelo grande", sessao)
    assert [p["messages"][0]["content"] for p in claude.pedidos] == ["o que é um CRDT"]


def test_dado_pessoal_dentro_da_pergunta_sai_mascarado(claude, sessao):
    fala("pergunta pro Claude: o cpf 123.456.789-09 é válido? meu e-mail é a.b@x.com e a chave sk-abcdefghijklmnop1234", sessao)
    enviado = claude.pedidos[0]["messages"][0]["content"]
    assert "[documento removido]" in enviado and "[e-mail removido]" in enviado and "[chave removida]" in enviado
    assert not any(x in claude.tudo for x in ("123.456", "a.b@", "sk-abc"))


def test_memoria_e_arquivo_prefixados_nao_saem():
    e = ce.Envio("[MEMORIA DO USUARIO]\nmora em BH\n\ncodigo secreto" + cs.MARCA_PEDIDO + "o que é um mutex?")
    assert e.pergunta == "o que é um mutex?" and "BH" not in json.dumps(e.mensagens)


# ── sem chave, local, falha ──────────────────────────────────────────────────

def test_sem_chave_so_local_e_explica(claude, sessao, monkeypatch):
    monkeypatch.setattr(ls, "_ANTHROPIC_KEY", "")
    assert fala(DIFICIL, sessao) == "Do modelo local."
    r = fala("pergunta pro Claude o que é um CRDT", sessao)
    assert "Não tenho a chave" in r and "JARVIS_ANTHROPIC_API_KEY" in r and not claude.pedidos


def test_pediu_chatgpt_e_so_tem_claude(claude, sessao):
    assert "Não tenho a chave do ChatGPT" in fala("pergunta pro ChatGPT o que é um CRDT", sessao)
    assert not claude.pedidos


def test_modo_local_nunca_manda(claude, sessao, monkeypatch):
    monkeypatch.setenv("JARVIS_CEREBRO", "local")
    assert fala(DIFICIL, sessao) == "Do modelo local."
    assert "JARVIS_CEREBRO=local" in fala("pergunta pro Claude o que é um CRDT", sessao)
    with pytest.raises(ce.SemGrande):
        ls.perguntar_ao_grande("o que é um CRDT")
    assert not claude.pedidos


def test_claude_fora_avisa_e_nao_passa_a_pergunta_para_a_openai(claude, sessao, monkeypatch):
    claude.erro = RuntimeError("529")
    monkeypatch.setattr(ls, "_OPENAI_KEY", "outra")
    monkeypatch.setattr(ls, "_call_openai", lambda e: pytest.fail("a permissao era so para o Claude"))
    r = fala("pergunta pro Claude o que é um CRDT", sessao)
    assert r == "O Claude não respondeu agora, senhor. Resposta do modelo local:\n\nDo modelo local."
    assert ls.ultima_origem().startswith("ollama:")


# ── teto e gasto ─────────────────────────────────────────────────────────────

def test_teto_diario(claude, sessao, monkeypatch):
    monkeypatch.setenv("JARVIS_CEREBRO_LIMITE", "1")
    fala("pergunta pro Claude o que é um CRDT", sessao)
    assert "limite de 1 chamada " in fala("pergunta pro Claude o que é um mutex", sessao)
    assert fala(DIFICIL, sessao) == "Do modelo local."           # nem oferece
    with pytest.raises(ce.SemGrande):                            # a propria chamada confere
        ls._call_claude(ce.Envio("o que é um mutex"))
    assert len(claude.pedidos) == 1


def test_quanto_gastei(claude, sessao, monkeypatch):
    assert "Nenhuma chamada" in fala("quanto gastei com o modelo grande?", sessao)
    fala("pergunta pro Claude o que é um CRDT", sessao)
    r = fala("quanto gastei com o modelo grande?", sessao)
    assert "hoje: 1 chamada de 20, 1.200 tokens enviados e 300 recebidos" in r and "JARVIS_CEREBRO_PRECO" in r
    monkeypatch.setenv("JARVIS_CEREBRO_PRECO", "1000,1000")
    assert "US$ 1,50" in fala("quanto gastei com o modelo grande?", sessao)


def test_registro_nao_guarda_a_pergunta(claude, sessao, tmp_path):
    fala("pergunta pro Claude o que é um CRDT", sessao)
    assert b"CRDT" not in (tmp_path / "cerebro.db").read_bytes()


@pytest.mark.parametrize("valor,esperado", [("", 20), ("abc", 20), ("-3", 0), ("5", 5)])
def test_limite_mal_escrito(monkeypatch, valor, esperado):
    monkeypatch.setenv("JARVIS_CEREBRO_LIMITE", valor)
    assert ce.limite() == esperado


def test_modo_mal_escrito_pergunta(monkeypatch):
    monkeypatch.setenv("JARVIS_CEREBRO", "sempre")
    assert ce.modo() == "perguntar"


# ── auto e quem chama o llm_service por conta propria ────────────────────────

def test_auto_manda_so_a_pergunta_e_em_tempo_real(claude, sessao, monkeypatch):
    monkeypatch.setenv("JARVIS_CEREBRO", "auto")
    append_message(sessao, "user", "minha conta do banco está negativa")
    append_message(sessao, "assistant", "Entendido, senhor.")
    assert fala(DIFICIL, sessao) == "Do Claude."
    p, = claude.pedidos
    assert p["messages"] == [{"role": "user", "content": DIFICIL}] and p["system"] == ce.INSTRUCAO
    assert "banco" not in claude.tudo and "Acácias" not in claude.tudo
    assert "1.200 tokens" in ce.resumo()[0]
    assert fala("me conta uma piada", sessao) == "Do modelo local." and len(claude.pedidos) == 1


def test_auto_cai_no_local_quando_falha_ou_estoura(claude, sessao, monkeypatch):
    monkeypatch.setenv("JARVIS_CEREBRO", "auto")
    claude.erro = RuntimeError("fora")
    assert fala(DIFICIL, sessao) == "Do modelo local."
    claude.erro = None
    monkeypatch.setenv("JARVIS_CEREBRO_LIMITE", "1")
    assert fala(DIFICIL, sessao) == "Do modelo local." and len(claude.pedidos) == 1


@pytest.mark.parametrize("modo", ["perguntar", "local", "auto"])
def test_agente_documento_e_chamada_interna_ficam_no_pc(claude, monkeypatch, modo):
    monkeypatch.setenv("JARVIS_CEREBRO", modo)
    monkeypatch.setattr(ls, "is_ollama_available", lambda: True)
    monkeypatch.setattr(ls, "_call_ollama", lambda m, timeout=None, compactar=True: "local")
    tarefa = [{"role": "system", "content": "Analise o documento"}, {"role": "user", "content": DIFICIL + "\nCONTRATO: fulano"}]
    assert ls.call_llm(tarefa, force_api=True) == "local"
    assert ls.call_llm([{"role": "user", "content": DIFICIL}], force_api=True, interno=True) == "local"
    assert "".join(ls.call_llm_stream(tarefa, force_api=True)) == "Do modelo local."
    assert not claude.pedidos


@pytest.mark.parametrize("modo", ["perguntar", "auto"])
def test_agente_que_chama_o_provedor_direto_e_barrado(claude, monkeypatch, modo):
    monkeypatch.setenv("JARVIS_CEREBRO", modo)
    monkeypatch.setenv("JARVIS_ANTHROPIC_API_KEY", "x")
    from core.tools_web import ask_stronger_model
    assert ask_stronger_model("trecho do arquivo: senha 123").startswith("ERRO")
    assert not claude.pedidos and ce.usadas_hoje() == 0


def test_resposta_com_pesquisa_da_internet_fica_no_local(claude, monkeypatch):
    monkeypatch.setenv("JARVIS_CEREBRO", "auto")
    msgs = [{"role": "system", "content": cs.SYSTEM_PROMPT}, {"role": "system", "content": "RESULTADOS DA INTERNET ..."},
            {"role": "user", "content": DIFICIL}]
    assert "".join(ls.call_llm_stream(msgs)) == "Do modelo local." and not claude.pedidos
    assert "".join(ls.call_llm_stream([msgs[0], msgs[2]])) == "Do Claude."      # sem a pesquisa, iria


def test_openai_so_a_pergunta_e_conta_tokens(claude, monkeypatch):
    monkeypatch.setattr(ls, "_ANTHROPIC_KEY", "")
    monkeypatch.setattr(ls, "_OPENAI_KEY", "chave-de-teste")
    enviados = []

    def post(url, headers, json, timeout):
        enviados.append(json)
        return types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
            "choices": [{"message": {"content": "Resposta."}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    monkeypatch.setattr(ls.httpx, "post", post)
    assert ls.perguntar_ao_grande("o que é um CRDT") == "Resposta."
    assert enviados[0]["messages"] == [{"role": "system", "content": ce.INSTRUCAO}, {"role": "user", "content": "o que é um CRDT"}]
    assert "10 tokens enviados e 5 recebidos" in ce.resumo()[0]


def test_filtros_rapidos(claude, sessao):
    import time
    longa = "compare " + "palavra " * 700
    for q in (DIFICIL, longa, "bom dia"):
        t0 = time.perf_counter()
        for _ in range(20):
            ch.traduzir(q, sessao), ch.direto(q, sessao), ch.serve(q, sessao)
        assert (time.perf_counter() - t0) / 20 < 0.03            # folga para o CI; aqui da ~1 ms


def test_sim_do_agir_continua_valendo():
    assert agir._SIM.match("sim") and ch._sim_ou_nao("manda um e-mail pro João") is None
