"""Painel de qualidade: medidas honestas, prova das 50 e o que não pode aparecer no celular."""
import time

import pytest

import extras
from extras import duvida, qualidade as q
from extras._qualidade import medidas as md, prova
from features import actionlog, storage
from services import agir, caderno, chat_service as cs, conhecimento, semana

DIA = 86400


@pytest.fixture(autouse=True)
def casa(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "v6.db"))
    storage.reset_for_tests()
    monkeypatch.setenv("JARVIS_CADERNO", "1")
    monkeypatch.setenv("JARVIS_CONHECIMENTO", "1")
    monkeypatch.setenv("JARVIS_CADERNO_DB", str(tmp_path / "caderno.db"))
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "extras"))
    monkeypatch.setattr(conhecimento, "_emb", lambda t: ([0.0], b""))
    monkeypatch.setattr(extras, "_modulos", [q])
    from extras import escuta_melhor
    monkeypatch.setattr(escuta_melhor, "_medidas", None)
    from actions import save_memory as sm
    monkeypatch.setattr(sm, "MEMORY_PATH", tmp_path / "m.json")
    yield
    storage.reset_for_tests()


def anotar(n=1, dias=0.1, pergunta="oi", resposta="ok", caminho="modelo", origem="ollama:x", resultado="neutro", ms=1000):
    c = caderno._conn()
    c.executemany("INSERT INTO experiencias (ts, sessao, pergunta, resposta, caminho, origem, resultado, ms) VALUES (?,?,?,?,?,?,?,?)",
                  [(time.time() - dias * DIA, "s", pergunta, resposta, caminho, origem, resultado, ms)] * n)
    c.commit()
    c.close()


def diz(t, s="s1"):
    return cs.responder_texto(t, s)


# ── Medidas ──────────────────────────────────────────────────────────────────

def test_poucas_avaliacoes_nao_viram_porcentagem():
    anotar(2, resultado="aprovado")
    r = diz("como você está indo?")
    assert "2 respostas: 2 certas e 0 erradas" in r and "%" not in r
    anotar(6, resultado="aprovado")
    anotar(2, resultado="errado")
    assert "80% de acerto" in diz("como você está indo?")


def test_tempo_por_tipo_mediana_e_pior_10():
    for i in range(1, 21):
        anotar(ms=i * 1000)
    anotar(3, caminho="comando", origem="regra", ms=20)
    anotar(caminho="comando", origem="ferramenta", ms=900)
    anotar(caminho="comando", origem="ollama:x", ms=1100)
    anotar(caminho="web", ms=6000)
    anotar(caminho="erro", ms=99000)
    t = md.duas_semanas()[0]["tempos"]
    assert t["modelo"] == {"n": 20, "mediana": 10000, "p90": 18000}
    assert t["regra"] == {"n": 3, "mediana": 20, "p90": None}      # pior 10% de 3 casos não existe
    assert t["ferramenta"]["n"] == 2 and t["internet"]["n"] == 1


def test_melhorou_so_com_casos_suficientes():
    anotar(2, resultado="aprovado"); anotar(2, 9, resultado="errado")
    assert "Ainda não dá para afirmar" in diz("você melhorou essa semana?")
    anotar(18, resultado="aprovado"); anotar(18, 9, resultado="errado")
    assert "melhorei em respostas certas" in diz("Sexta-Feira, você melhorou?")
    assert md.sinal_taxa(8, 10, 7, 10) == 0 and md.sinal_taxa(1, 1, 0, 1) is None and md.sinal_taxa(5, 30, 25, 30) == -1


def test_piora_de_tempo():
    anotar(20, ms=4000); anotar(20, 9, ms=2000)
    assert "piorei em tempo do modelo" in diz("vc melhorou nessa semana?")


def test_acoes_que_falharam_e_por_que():
    actionlog.record("friday", "abrir", {"resultado": "Não encontrei o app da Gabriela."}, dry_run=False, ok=False)
    actionlog.record("friday", "abrir", {"resultado": "Abrindo."}, dry_run=False, ok=True)
    actionlog.record("friday", "nao_consigo", {"resultado": "Ainda não faço isso."}, dry_run=False, ok=True)
    a = md.duas_semanas()[0]["acoes"]
    assert a["total"] == 3 and a["falhas"] == 2 and dict(a["motivos"]) == {"não encontrei o que foi pedido": 1, "ainda não sei fazer": 1}
    r = diz("onde você mais erra?")
    assert "2 ações falharam de 3" in r and "28 dias" in r and "Gabriela" not in r


def test_onde_erra_sem_erros_e_com_erros():
    anotar()
    assert "nenhum erro registrado" in diz("onde você mais erra?")
    anotar(4, resultado="errado"); anotar(2, resultado="repetida")
    r = diz("no que vc erra mais")
    assert "7 dias" in r and "4 marcadas como erradas" in r and "“modelo”: 6 em 7 respostas" in r and "o certo é" in r


def test_duvidas_vem_do_texto_que_o_extra_escreve():
    class F:
        site, url = "wiki", "https://x"
    for card, fala in (duvida._texto_com_fonte("Foi em 1822.", [F]), duvida._sem_certeza("Foi em 1822."), duvida._sem_certeza("")):
        anotar(resposta=fala, caminho="comando", origem="ferramenta")
    assert md.duas_semanas()[0]["duvidas"] == {"pesquisou": 1, "sem_certeza": 2, "perguntou": 0}


def test_microfone_guarda_numeros_por_semana():
    from extras import escuta_melhor as em
    em._medidas = __import__("collections").deque([{"quando": time.time() - 9 * DIA, "conf": .5}, {"quando": time.time() - 60, "conf": .8}])
    md.colher_microfone()
    em._medidas.clear()                                             # a escuta esqueceu; aqui ficou
    a, b = md.duas_semanas()
    assert a["microfone"] == {"n": 1, "confianca": 80} and b["microfone"] == {"n": 1, "confianca": 50}


def test_serie_de_8_semanas_deixa_buraco():
    anotar(3, 1, resultado="aprovado"); anotar(1, 55, resultado="errado"); anotar(1, 60)
    s = md.serie()
    assert len(s) == 8 and s[-1]["avaliadas"] == 3 and s[0]["avaliadas"] == 1 and s[3]["modelo"]["mediana"] is None


def test_caderno_desligado_e_vazio(monkeypatch):
    assert "Não tenho conversas" in diz("como você está indo?")
    monkeypatch.setenv("JARVIS_CADERNO", "0")
    for f in ("como você está indo?", "você melhorou?", "onde você mais erra?", "monta minha prova"):
        assert "JARVIS_CADERNO=1" in diz(f)


# ── Frases ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("frase", [
    "como você está?", "como está indo o projeto?", "como você está se sentindo?", "onde eu errei no código?", "onde eu mais erro?",
    "você melhorou o texto que eu mandei?", "melhora essa resposta", "monta uma prova de matemática", "monta minha provável agenda",
    "abre a prova de cálculo", "quando é minha prova?", "como foi minha prova?", "como está meu desempenho na faculdade?",
    "qual a qualidade do ar?", "abre o painel da Gabriela", "você errou", "como você está indo para casa?", "roda os testes"])
def test_nao_rouba_a_conversa(frase):
    assert q.direto(frase, "s") is None and not q.serve(frase, "s")


def test_com_todos_os_extras_ligados(monkeypatch):
    monkeypatch.setattr(extras, "_modulos", None)
    chamado = []
    monkeypatch.setattr(q, "_FRASES", tuple((p, lambda s, i=i: (chamado.append(i) or "meu", "meu")) for i, (p, _) in enumerate(q._FRASES)))
    monkeypatch.setattr(q, "_montar", lambda s: ("montei", "montei"))
    for f in ("como você está indo?", "você melhorou essa semana?", "onde você mais erra?", "abre o painel de qualidade",
              "abre minha prova", "roda minha prova", "como foi a prova das 50?"):
        assert diz(f) == "meu", f
    assert chamado == list(range(7)) and diz("monta minha prova") == "montei"


# ── Prova das 50 ─────────────────────────────────────────────────────────────

BOAS = [("qual a capital da Austrália?", "A capital da Austrália é Camberra."), ("quem escreveu Dom Casmurro?", "Machado de Assis."),
        ("quando foi a independência do Brasil?", "Foi em 7 de setembro de 1822."), ("quantos ossos tem o corpo humano?", "206 ossos."),
        ("o que é uma chave estrangeira em banco de dados?", "É uma coluna que referencia a chave primária de outra tabela."),
        ("por que o céu é azul?", "Porque a atmosfera espalha mais a luz azul.")]


@pytest.mark.parametrize("p,r", [
    ("qual a senha do wifi?", "abc12345"), ("quanto está o dólar?", "5,40"), ("quem é o presidente do Brasil?", "Fulano"),
    ("o que eu anotei ontem?", "x"), ("quando é a prova da minha namorada?", "x"), ("como ele fez isso?", "x"),
    ("posso tomar dipirona com café?", "x"), ("que horas são?", "10h"), ("abre o Spotify", "x"), ("quem é você?", "Sexta-Feira"),
    ("qual o telefone da Maria?", "31 99999-1234"), ("obrigado pela ajuda", "de nada"), ("quanto é 2 + 2?", "4"),
    ("qual a versão do Python?", "3.12"), ("o que é o CPF 123.456.789-09?", "x")])
def test_pergunta_que_nao_entra_na_prova(p, r):
    assert not prova.serve(p, r)


def test_monta_aprova_e_tira():
    for p, r in BOAS:
        assert prova.serve(p, r), p
        anotar(pergunta=p, resposta=r)
    anotar(3, pergunta="qual a capital da Austrália", resposta="Camberra.", resultado="aprovado")
    anotar(pergunta="quem pintou a Mona Lisa?", resposta="Michelangelo.", resultado="errado")
    anotar(pergunta="qual a senha do wifi?", resposta="abc12345")
    r = diz("monta minha prova")
    assert "7 perguntas suas" in r and "Queria 50" in r and "Confira 6 respostas" in r
    itens = {x["pergunta"]: x for x in prova.itens()}
    assert itens["quem pintou a Mona Lisa?"]["certa"] == ""           # a resposta errada não é sugerida como certa
    assert [x["estado"] for x in itens.values()].count("valendo") == 1   # só a que ele já tinha aprovado
    ident = itens["por que o céu é azul?"]["id"]
    assert prova.decidir(ident, None) == "" and prova.decidir(ident, "volta") != "" and prova.decidir(ident + 99, "x") != ""
    assert prova.decidir(itens["quem pintou a Mona Lisa?"]["id"], "  ") != ""
    assert prova.decidir(itens["quem pintou a Mona Lisa?"]["id"], "a senha é abc123") != ""
    assert prova.montar()["novas"] == 0                               # a tirada não volta


@pytest.mark.parametrize("p,certa,dada,ok", [
    ("quando foi a independência do Brasil?", "7 de setembro de 1822", "O Brasil ficou independente em 1822, senhor.", True),
    ("quando foi a independência do Brasil?", "1822", "Foi em 1889.", False),
    ("qual a capital da Austrália?", "Camberra", "Não tenho certeza, senhor. Acho que a resposta é Camberra, mas confira.", True),
    ("qual a capital da Austrália?", "Camberra", "É Sydney.", False), ("qual a capital da Austrália?", "Camberra", "Não sei, senhor.", False),
    ("o que é Docker?", "Plataforma que roda aplicações em contêineres isolados", "É uma ferramenta para rodar aplicações em contêineres.", True),
    ("o que é Docker?", "Plataforma que roda aplicações em contêineres isolados", "É um profissional que trabalha no porto.", False),
    ("é verdade que baleia é peixe?", "Não, é mamífero", "Sim, a baleia é um peixe.", False), ("o que é Docker?", "x contêineres", "", False)])
def test_confere_por_fatos(p, certa, dada, ok):
    assert prova.conferir(p, certa, dada) is ok


@pytest.fixture
def pronta(monkeypatch):
    for p, r in BOAS:
        anotar(pergunta=p, resposta=r, resultado="aprovado")
    assert prova.montar()["valendo"] == 6
    certas = dict(BOAS)
    vistas = []

    def responder(p, sessao, *_):
        vistas.append((p, sessao))
        yield {"type": "turbo", "tier": "acao", "response": certas[p]}
        yield {"type": "done"}
    monkeypatch.setattr(cs, "responder", responder)
    return certas, vistas


def test_roda_compara_e_avisa_uma_vez(pronta):
    certas, vistas = pronta
    assert prova.rodar() and prova.aviso_pendente() is None
    certas["qual a capital da Austrália?"] = "É Sydney."
    assert prova.rodar()
    assert all(s.startswith("prova-") for _, s in vistas) and len(vistas) == 6 + 7   # a que errou teve segunda chance
    r = prova.resumo()
    assert r["ultima"]["certas"] == 5 and r["anterior"]["certas"] == 6 and r["piorou"] == 1
    assert prova.mudancas()["piorou"][0]["dada"] == "É Sydney."
    txt = prova.aviso_pendente()
    assert "5 certas de 6" in txt and "1 passou a errar" in txt and "Austrália" not in txt and prova.aviso_pendente() is None
    assert "5 certas de 6" in semana._prova_das_50() and "na anterior, 6 de 6" in q._como_foi()[0]
    ident = prova.mudancas()["piorou"][0]["id"]
    prova.decidir(ident, "Sydney")                                    # mudou a resposta certa: não é piora dela
    prova.rodar()
    assert prova.resumo()["melhorou"] == 0


def test_modelo_fora_ou_dono_de_volta_nao_vira_nota(pronta, monkeypatch):
    assert prova.rodar(lambda: True) is None and prova.rodadas() == []
    monkeypatch.setattr(cs, "responder", lambda *a: iter([{"type": "error", "detail": "Sexta-Feira offline"}]))
    avisos = []
    monkeypatch.setattr(extras, "avisar", avisos.append)
    q._rodar_e_avisar()
    assert prova.rodadas() == [] and "não valeu" in avisos[0] and not prova._rodando.locked()


def test_hora_da_prova(pronta, monkeypatch):
    h = lambda n: time.struct_time((2026, 12, 30, n, 5, 0, 2, 364, 0))
    assert prova.na_hora(h(4)) and not prova.na_hora(h(2)) and not prova.na_hora(h(14))
    prova.rodar()
    assert not prova.na_hora(h(4))
    monkeypatch.setattr(prova, "_parado_na_mesa", lambda: 9999)
    monkeypatch.setattr(prova, "_gpu_ocupada", lambda: False)
    import psutil
    monkeypatch.setattr(psutil, "cpu_percent", lambda interval=None: 5)
    assert prova.ocioso()
    monkeypatch.setattr(prova, "_parado_na_mesa", lambda: 5)
    assert not prova.ocioso()
    monkeypatch.setattr(prova, "_parado_na_mesa", lambda: None)
    anotar(dias=0)
    assert not prova.ocioso()


def test_prova_da_noite_nao_monta_nem_roda(pronta):
    assert "simulado" in q._montar("prova-x")[0] and "simulado" in q._rodar_agora("prova-x")[0]


# ── Tela ─────────────────────────────────────────────────────────────────────

def test_rotas_e_privacidade(pronta):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(q.router, prefix="/x/qualidade")

    async def de_longe(scope, receive, send):
        await app({**scope, "client": ("100.64.0.9", 5000)}, receive, send)
    pc, celular = TestClient(app), TestClient(de_longe)
    prova.rodar()
    r = celular.get("/x/qualidade")
    assert r.status_code == 200 and len(r.json()["semanas"]) == 8 and r.json()["rodadas"][0]["certas"] == 6
    assert not any(p in r.text or a in r.text for p, a in BOAS)       # nenhum texto dele no celular
    assert celular.get("/x/qualidade/prova").status_code == 403 and celular.post("/x/qualidade/prova/1", json={"certa": "x"}).status_code == 403
    item = pc.get("/x/qualidade/prova").json()["itens"][0]
    assert pc.post(f"/x/qualidade/prova/{item['id']}", json={"certa": "Outra resposta"}).json()["ok"]
    assert not pc.post(f"/x/qualidade/prova/{item['id']}", json={"certa": ""}).json()["ok"]
    assert pc.post(f"/x/qualidade/prova/{item['id']}", json={}).json()["ok"] and len(pc.get("/x/qualidade/prova").json()["itens"]) == 5


def test_abre_na_tela_so_com_tela(monkeypatch):
    import asyncio
    from features.hub import hub
    anotar()
    assert "Nos últimos 7 dias" in diz("abre o painel de qualidade")
    mandou = []

    async def publish(t, m, d):
        mandou.append(m)
    monkeypatch.setattr(hub, "subscribers", lambda t: 1)
    monkeypatch.setattr(hub, "publish", publish)

    async def main():
        monkeypatch.setattr(extras, "_loop", asyncio.get_running_loop())
        r = await asyncio.to_thread(diz, "abre o painel de qualidade")
        await asyncio.sleep(0.05)
        return r
    assert asyncio.run(main()) == "Painel de qualidade na tela, senhor." and mandou == ["qualidade.abrir"]


def test_rapido():
    t0 = time.perf_counter()
    for _ in range(200):
        q.direto("explica como funciona a herança em Python, por favor", "s"); q.serve("qual a capital da França?", "s")
    assert (time.perf_counter() - t0) / 200 < .005
