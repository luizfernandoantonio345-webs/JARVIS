"""Memória editável: ver, corrigir e apagar de verdade (o texto some dos arquivos)."""
import inspect
import json
import logging
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import extras
from actions import save_memory as sm
from extras import memoria_editavel as me
from extras._memoria_editavel import bancos, fontes
from features import actionlog, storage
from services import agir, base_pessoal as bp, caderno, chat_service as cs, command_agent as ca, conhecimento, ferramentas as fx
from services import habilidades, memory_service as ms, session_store as ss

S = "x-memoria"


@pytest.fixture(autouse=True)
def casa(monkeypatch, tmp_path):
    """Todos os bancos e arquivos em tmp_path."""
    for k, v in {"JARVIS_V6_DB": "v6.db", "JARVIS_CADERNO_DB": "caderno.db", "JARVIS_BASE_DB": "base.db", "JARVIS_NOTAS": "Notas",
                 "JARVIS_BASE_PASTAS": "docs", "JARVIS_PROJETOS": "proj", "JARVIS_EXTRAS_DIR": "extras", "JARVIS_LOG_DIR": "logs"}.items():
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "1")
    for d in ("docs", "logs", "Notas"):
        (tmp_path / d).mkdir()
    storage.reset_for_tests()
    monkeypatch.setattr(sm, "MEMORY_PATH", tmp_path / "m.json")
    monkeypatch.setattr(ms, "DB_PATH", tmp_path / "memory.db")
    monkeypatch.setattr(ss, "_DB_PATH", tmp_path / "memory.db")
    conn = ms._get_conn()
    monkeypatch.setattr(ms, "_conn", conn)
    monkeypatch.setattr(ms, "_privadas", {})
    monkeypatch.setattr(ms, "_embed", ms._embed_fallback)
    from memory import persistent_memory
    from services import prova_noturna
    from training import exportar
    from voice_v2 import stt_precise
    monkeypatch.setattr(persistent_memory, "DB_PATH", tmp_path / "antigo.db")
    monkeypatch.setattr(prova_noturna, "PASTA", tmp_path / "provas")
    monkeypatch.setattr(exportar, "PASTA", tmp_path / "treino")
    monkeypatch.setattr(stt_precise, "CLIPES_DIR", tmp_path / "clipes")
    monkeypatch.setattr(bp, "_reindexar", lambda: None)
    monkeypatch.setattr(extras, "_modulos", [me])
    monkeypatch.setattr(extras, "depois", lambda p, r, s: me.depois(p, r, s))      # sem thread: o teste ve o fim
    agir._pendentes.clear(); ca._PENDENTE.clear(); ca._DESFAZER = None
    fontes._voltas.clear(); me._planos.clear(); me._a_apagar.clear(); ss._so_em_memoria.clear()
    yield
    ca._DESFAZER = None
    agir._pendentes.clear(); ss._so_em_memoria.clear()
    conn.close()
    storage.reset_for_tests()


@pytest.fixture
def modelo(monkeypatch):
    monkeypatch.setattr(cs, "call_llm_stream", lambda msgs, **k: iter(["Que bom, senhor."]))
    monkeypatch.setattr(agir, "_turno", lambda *a, **k: {"content": ""})


def fala(x: str, sessao: str = S) -> str:
    return cs.responder_texto(x, sessao)


def onde_esta(tmp_path: Path, texto: str) -> list[str]:
    alvos = {texto.encode(), texto.lower().encode()}
    return [str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file() and any(a in p.read_bytes() for a in alvos)]


def conversar(pergunta: str, resposta: str, sessao: str = S) -> None:
    cs._persist_response(sessao, pergunta, resposta, "chat")
    caderno.registrar(sessao, pergunta, resposta, "modelo")


# ── Fatos ────────────────────────────────────────────────────────────────────

def test_valor_novo_troca_o_antigo_e_volta():
    a = sm.guardar("meu tênis é 42")
    b = sm.guardar("O número do meu tênis é 43")
    assert b.trocou == ["meu tênis é 42"] and [f["valor"] for f in sm.fatos()] == ["O número do meu tênis é 43"]
    b.voltar()
    f, = sm.fatos()
    assert f["valor"] == "meu tênis é 42" and f["id"] == a.id and f["data"] and f["origem"] == "conversa"
    assert sm.guardar("Meu tenis é 42").trocou and len(sm.fatos()) == 1            # repetido nao duplica


@pytest.mark.parametrize("a,b", [
    ("minha prima é a Gabriela", "minha prima é alta"), ("gosto de café", "gosto de chá"), ("meu irmão é o Yury", "meu irmão é engenheiro"),
    ("gosto de café", "não gosto de café"), ("meu tênis é 42", "minha camisa é 42")])
def test_fatos_diferentes_convivem(a, b):
    sm.guardar(a)
    assert not sm.guardar(b).trocou and len(sm.fatos()) == 2


def test_escrita_simultanea_nao_perde_nada():
    ts = [threading.Thread(target=lambda i=i: [sm.save_memory({"category": "t", "key": f"k{i}_{j}", "value": f"v {i} {j}"}) for j in range(5)])
          for i in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(sm._load_memory()["t"]) == 40 and not list(sm.MEMORY_PATH.parent.glob(".memoria-*"))


def test_arquivo_corrompido_ganha_copia():
    sm.MEMORY_PATH.write_text('{"notes": {"a": ', encoding="utf-8")
    assert sm.save_memory({"key": "k", "value": "novo"}) == "ok"
    assert '"a"' in sm.MEMORY_PATH.with_name("m.json.corrompido").read_text(encoding="utf-8") and sm._load_memory()["notes"]["k"]["value"] == "novo"


# ── Por fala ─────────────────────────────────────────────────────────────────

def test_esquece_um_fato_some_de_tudo_e_o_desfaz_devolve(tmp_path):
    fx.executar("guardar_fato", {"fato": "meu tênis é 42"})
    conversar("guarda que meu tênis é 42", "Guardado: meu tênis é 42")
    conversar("meu primo faz 42 anos", "Que bom.")
    r = fala("Sexta-Feira, esquece que meu tênis é 42")
    assert "Esquecido" in r and not sm.fatos()
    assert onde_esta(tmp_path, "tênis é 42") == [] and ms.get_memory(S) == [("meu primo faz 42 anos", "Que bom.")]
    assert "Desfeito" in fala("desfaz")
    assert sm.fatos()[0]["valor"] == "meu tênis é 42" and len(ms.get_memory(S)) == 2


def test_desfazer_vence(monkeypatch):
    sm.guardar("meu tênis é 42")
    fala("esquece que meu tênis é 42")
    monkeypatch.setattr(fontes, "DESFAZ_S", -1)
    assert "10 minutos" in fala("desfaz") and not sm.fatos()


def test_corrige_troca_e_diz():
    sm.guardar("meu tênis é 42")
    r = fala("corrige: meu tênis é 43")
    assert "42" in r and "43" in r and [f["valor"] for f in sm.fatos()] == ["meu tênis é 43"]
    fala("desfaz")
    assert [f["valor"] for f in sm.fatos()] == ["meu tênis é 42"]
    assert "Guardei agora" in fala("corrige: meu carro é um Civic")
    assert "Não guardo senhas" in fala("corrige: minha senha é abc123")


def test_esquece_com_valor_errado_pergunta():
    sm.guardar("meu tênis é 43")
    assert "meu tênis é 43" in fala("esquece que meu tênis é 42") and sm.fatos()
    assert "Esquecido" in fala("sim") and not sm.fatos()


def tudo_sobre_ana(tmp_path):
    sm.guardar("minha amiga Ana mora em Contagem"); sm.guardar("minha prima é a Mariana")
    conversar("a Ana gosta de girassol", "Anotado: Ana, girassol."); conversar("que horas são", "Dez horas.")
    bp.anotar("comprar girassol para a Ana", "Festa", "falta"); bp.anotar("alugar mesas", "Festa", "falta")
    (tmp_path / "docs" / "lista.md").write_text("Convidados: Ana e seu girassol raro", encoding="utf-8")
    bp.indexar()
    habilidades.ensinar("liga pra Ana", "abre o girassol")
    conhecimento.aprender("qual a flor da Ana", "girassol", "usuario"); conhecimento.desativar("qual a flor da Ana")
    with extras.banco("contatos", "CREATE TABLE IF NOT EXISTS contatos (chave TEXT PRIMARY KEY, nome TEXT, email TEXT)") as c:
        c.execute("INSERT INTO contatos VALUES ('ana', 'Ana', 'girassol@x.com')")
    fx.executar("guardar_fato", {"fato": "Ana faz aniversário em maio com girassol"})
    (tmp_path / "logs" / "jarvis.log").write_text("2026-12-30 10:00:00 [CMD] 'liga pra Ana girassol'\n2026 outra linha\n", encoding="utf-8")


def test_esquece_tudo_sobre_um_assunto(tmp_path):
    tudo_sobre_ana(tmp_path)
    r = fala("esquece tudo sobre a Ana")
    assert "Não tem volta" in r and "jarvis-backups" in r and "2 fatos" in r and "contato" in r and "arquivo no índice" in r
    assert len(sm.fatos()) == 3                                     # ainda nao apagou
    r = fala("sim")
    assert "Apagado de verdade" in r and "Ana" not in r
    assert onde_esta(tmp_path, "girassol") == [str(Path("docs") / "lista.md")]     # o arquivo dele fica
    assert [f["valor"] for f in sm.fatos()] == ["minha prima é a Mariana"]
    assert "alugar mesas" in (tmp_path / "Notas" / "Festa.md").read_text(encoding="utf-8")
    assert not bp.buscar("girassol Ana") and ms.get_memory(S)[0][0] == "que horas são"
    assert "outra linha" in (tmp_path / "logs" / "jarvis.log").read_text(encoding="utf-8")
    assert "Não tenho nada" in fala("esquece tudo sobre a Ana")


def test_recusa_do_senhor_nao_apaga():
    sm.guardar("minha amiga Ana mora em Contagem")
    fala("esquece tudo sobre a Ana")
    assert "não fiz nada" in fala("não") and len(sm.fatos()) == 1
    assert "apagaria tudo" in fala("esquece tudo sobre mim") and len(sm.fatos()) == 1


def test_esquece_a_ultima_conversa(tmp_path):
    conversar("pergunta antiga zebrado", "resposta antiga")
    ms._conn.execute("UPDATE memory SET created_at='2026-01-01 10:00:00'")
    ms._conn.execute("UPDATE session_messages SET created_at='2026-01-01 10:00:00'"); ms._conn.commit()
    with bancos.abrir(tmp_path / "caderno.db") as c:
        c.execute("UPDATE experiencias SET ts=ts-900000")
    conversar("segredo do abacaxi", "certo, abacaxi")
    actionlog.record("friday", "tocar", {"resultado": "Tocando abacaxi"}, dry_run=False)
    assert "Não tem volta" in fala("esquece a última conversa")
    assert "Conversa apagada" in fala("sim")
    assert onde_esta(tmp_path, "abacaxi") == [] and onde_esta(tmp_path, "zebrado")
    assert [m["content"] for m in ss.get_history(S)] == ["pergunta antiga zebrado", "resposta antiga"]


def test_conversa_privada(tmp_path, modelo):
    fala("conversa de antes normalzinha")
    ms._conn.execute("UPDATE memory SET created_at='2026-01-01 10:00:00'")
    ms._conn.execute("UPDATE session_messages SET created_at='2026-01-01 10:00:00'"); ms._conn.commit()
    assert "não guardo" in fala("não guarda essa conversa")
    ms._privadas = dict(ms._conn.execute("SELECT session_id, desde FROM conversa_privada").fetchall())    # reiniciou
    assert ms.privada(S)
    fala("hoje eu comi jabuticaba")
    assert onde_esta(tmp_path, "jabuticaba") == []
    assert "privada" in fala("guarda que eu gosto de jabuticaba") and not sm.fatos()
    fala("outra sessão com pitanga", "x-outra")
    assert onde_esta(tmp_path, "pitanga")
    assert "Voltei a guardar" in fala("pode guardar")
    assert not any("jabuticaba" in m["content"] for m in ss.get_history(S))
    assert onde_esta(tmp_path, "jabuticaba") == [] and onde_esta(tmp_path, "normalzinha")
    fala("agora comi carambola")
    assert onde_esta(tmp_path, "carambola")


def test_log_calado_no_modo_privado(caplog):
    log = logging.getLogger("jarvis.commands")
    with caplog.at_level(logging.INFO, "jarvis.commands"):
        ms.mudar_privada(S, True); log.info("[CMD] oculta"); ms.mudar_privada(S, False); log.info("[CMD] visivel")
    assert "visivel" in caplog.text and "oculta" not in caplog.text


@pytest.mark.parametrize("x", [
    "esquece", "esquece isso", "não esquece de comprar pão", "esquece que eu falei isso", "corrige: nois vai na praia", "corrige esse texto para mim",
    "corrige a casa é amarelo", "quanto de memória o PC está usando?", "abre a memória do computador no gerenciador", "apaga tudo da lixeira",
    "pode guardar o carro na garagem", "conversa comigo", "o que você sabe sobre mim?", "tenho boa memória para nomes", "apaga a luz da sala",
    "esquece o lembrete do dentista", "pode guardar", "me fala sobre a memória do elefante", "guarda que meu tênis é 42"])
def test_frases_que_nao_sao_dela(x):
    sm.guardar("minha prima é a Mariana")
    assert me.direto(x, S) is None and len(sm.fatos()) == 1


def test_portao_rapido_e_prova_nao_mexe():
    sm.guardar("meu tênis é 42")
    t0 = time.perf_counter()
    for _ in range(200):
        me.direto("toca uma música animada no spotify por favor", S)
    assert (time.perf_counter() - t0) / 200 < 0.005
    assert "simulado" in me.direto("esquece que meu tênis é 42", "prova-1")[0] and sm.fatos()


def test_abre_na_tela(monkeypatch):
    assert "nenhuma tela" in fala("abre a memória")


# ── Tela ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def web():
    app = FastAPI()
    app.include_router(me.router, prefix="/x/memoria_editavel")
    return TestClient(app)


def test_rotas_listam_editam_apagam_e_desfazem(web, tmp_path):
    u = "/x/memoria_editavel"
    tudo_sobre_ana(tmp_path)
    cats = web.get(u).json()["categorias"]
    cheias = [c for c in cats if web.get(u, params={"categoria": c}).json()["total"]]
    assert set(cheias) == {"fatos", "notas", "ensinado", "conversas", "contatos", "arquivos"}
    x, = web.get(u, params={"busca": "mariana"}).json()["itens"]
    assert web.post(u + "/editar", json={"id": x["id"], "texto": "minha prima é a Beatriz"}).status_code == 200
    assert onde_esta(tmp_path, "Mariana") == []
    assert web.post(u + "/editar", json={"id": x["id"], "texto": "a senha é abc123"}).status_code == 409
    r = web.post(u + "/apagar", json={"id": x["id"]}).json()
    assert "Beatriz" not in str(sm.fatos())
    assert web.post(f"{u}/desfazer/{r['desfazer']}").status_code == 200 and "Beatriz" in str(sm.fatos())
    assert web.post(f"{u}/desfazer/{r['desfazer']}").status_code == 409
    n = web.get(u, params={"categoria": "notas", "busca": "mesas"}).json()["itens"][0]
    web.post(u + "/editar", json={"id": n["id"], "texto": "alugar cadeiras"})
    assert "- [ ] alugar cadeiras" in (tmp_path / "Notas" / "Festa.md").read_text(encoding="utf-8")
    c = web.get(u, params={"categoria": "conversas", "busca": "que horas"}).json()["itens"]
    assert len(c) == 1                                              # tres copias, um item
    web.post(u + "/apagar", json={"id": c[0]["id"]})
    assert onde_esta(tmp_path, "Dez horas") == []
    h = next(i for i in web.get(u, params={"categoria": "ensinado"}).json()["itens"] if "habilidades" in i["id"])
    web.post(u + "/editar", json={"id": h["id"], "texto": "abre o WhatsApp"})
    assert habilidades.traduzir("liga pra Ana") == "abre o WhatsApp"
    assert web.post(u + "/apagar", json={"id": "linha:sqlite_master:1"}).status_code == 409
    d = web.get(u + "/exportar")
    assert "attachment" in d.headers["content-disposition"] and set(json.loads(d.content)) == {"exportado_em", *cats}


def test_rota_do_assunto_so_apaga_com_o_plano(web, tmp_path):
    u = "/x/memoria_editavel/assunto"
    tudo_sobre_ana(tmp_path)
    r = web.post(u, json={"texto": "Ana"}).json()
    assert r["total"] and r["grupos"] and len(sm.fatos()) == 3
    assert web.post(f"{u}/inventado").status_code == 409 and len(sm.fatos()) == 3
    assert web.post(f"{u}/{r['plano']}").status_code == 200 and len(sm.fatos()) == 1
    assert web.post(u, json={"texto": "Ana"}).json()["plano"] == ""


def test_celular_nao_entra():
    app = FastAPI()
    app.include_router(me.router, prefix="/x/memoria_editavel")

    async def do_celular(scope, receive, send):
        await app({**scope, "client": ("100.64.0.7", 5000)}, receive, send)
    c = TestClient(do_celular)
    assert {c.get("/x/memoria_editavel").status_code, c.get("/x/memoria_editavel/exportar").status_code,
            c.post("/x/memoria_editavel/apagar", json={"id": "fato:1"}).status_code} == {403}


@pytest.mark.skipif("sm.guardar(" not in inspect.getsource(fx.guardar_fato), reason="depende da mudança em services/ferramentas.py")
def test_ferramenta_diz_que_trocou():
    fx.executar("guardar_fato", {"fato": "meu tênis é 42"})
    r = fx.executar("guardar_fato", {"fato": "meu tênis é 43"})
    assert "42" in r.texto and len(sm.fatos()) == 1
    r.desfazer()
    assert sm.fatos()[0]["valor"] == "meu tênis é 42"
