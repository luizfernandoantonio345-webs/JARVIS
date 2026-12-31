"""Iniciativa: sugere antes de o Senhor pedir, com educacao. Relogio sempre injetado."""
from __future__ import annotations

import os
from datetime import date, datetime

import pytest

import extras
from extras import iniciativa as ini
from extras._iniciativa import regras
from pc_health import metrics
from services import agir, base_pessoal as bp, chat_service as cs, command_agent as ca, ferramentas as fx, lembretes as lb, revisao

BASE = datetime(2027, 1, 12, 14, 0).timestamp()          # terca, 14h
H = 3600.0


class Mundo:
    def __init__(self):
        self.agora, self.falas, self.feitas = BASE, [], []

    def passo(self, horas=0.0):
        self.agora += horas * H
        return ini.passo()

    def diz(self, texto, sessao="s"):
        return cs.coletar(cs.eventos(texto, sessao))

    def lembrete(self, texto, daqui_h, dias=""):
        with lb._conn() as c:
            c.execute("INSERT INTO lembretes (texto, quando, criado, dias) VALUES (?,?,?,?)", (texto, self.agora + daqui_h * H, 0, dias))

    def nota(self, projeto, *linhas, dias_atras=0.0):
        p = bp._nota_de(projeto)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {projeto}\n" + "\n".join(linhas) + "\n", encoding="utf-8")
        os.utime(p, (self.agora - dias_atras * 86400,) * 2)
        bp.indexar()


@pytest.fixture
def m(tmp_path, monkeypatch):
    w = Mundo()
    for k, v in {"JARVIS_EXTRAS_DIR": "x", "JARVIS_NOTAS": "notas", "JARVIS_BASE_PASTAS": "docs", "JARVIS_PROJETOS": "proj",
                 "JARVIS_PASTAS": "docs", "JARVIS_BASE_DB": "base.db", "JARVIS_CADERNO_DB": "caderno.db"}.items():
        monkeypatch.setenv(k, str(tmp_path / v))
    for d in ("docs", "proj"):
        (tmp_path / d).mkdir()
    monkeypatch.setattr(lb, "DB", tmp_path / "lembretes.db")
    for k in ("JARVIS_INICIATIVA", "JARVIS_INICIATIVA_MAX", "JARVIS_INICIATIVA_SILENCIO"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(extras, "_modulos", [ini])
    monkeypatch.setattr(extras, "_falhas", {})
    monkeypatch.setattr(extras, "avisar", lambda t: w.falas.append(t) or True)
    monkeypatch.setattr(ini, "_agora", lambda: w.agora)
    monkeypatch.setattr(ini, "_estado", {"conversa": 0.0, "lentas": 0.0})
    monkeypatch.setattr(extras, "depois", lambda *a: None)             # em thread: o relogio injetado correria com ela
    monkeypatch.setattr(metrics, "_battery", lambda: None)
    monkeypatch.setattr(metrics, "disks", lambda: [])
    monkeypatch.setattr(bp, "_reindexar", lambda: None)
    monkeypatch.setattr(cs, "_persist_response", lambda *a, **k: None)      # a memoria vetorial buscaria o modelo na rede
    monkeypatch.setattr(cs, "call_llm_stream", lambda msgs, **k: iter(["Conversa normal."]))
    monkeypatch.setattr(agir, "_turno", lambda *a: {"content": "Conversa normal."})
    for d in (ini._oferta, ini._assunto, lb._disparado, revisao._sessoes, agir._pendentes, ca._PENDENTE):
        d.clear()
    yield w
    for d in (ini._oferta, ini._assunto, lb._disparado, revisao._sessoes):
        d.clear()
    assert extras._falhas == {}


# ── compromisso chegando ─────────────────────────────────────────────────────

def test_entrevista_oferece_o_tema_da_nota_e_o_sim_comeca_a_revisao(m):
    m.nota("Acme", "- vaga na Acme: vão perguntar de JWT e mensageria")
    m.lembrete("entrevista na Acme", 2)
    assert m.passo() is None                                            # faltam 2 h: cedo
    assert m.passo(1) == "Senhor, entrevista na Acme em 1 hora. Quer revisar JWT?"
    r = m.diz("Sexta-Feira, sim!")["response"]
    assert "Revisão de APIs REST e autenticação com JWT" in r
    assert m.falas == ["Senhor, entrevista na Acme em 1 hora. Quer revisar JWT?"]


def test_entrevista_sem_tema_oferece_o_curriculo_que_existe(m, tmp_path):
    (tmp_path / "docs" / "Currículo Luiz.md").write_text("experiência", encoding="utf-8")
    bp.indexar()
    m.lembrete("entrevista com a Beta", 1)
    assert m.passo().endswith("Quer que eu localize seu currículo?")
    assert "Currículo Luiz.md" in m.diz("quero")["response"]


def test_reuniao_oferece_a_anotacao_sobre_ela(m, monkeypatch):
    m.nota("Gabriela", "- a Gabriela quer lembrete por WhatsApp")
    m.lembrete("reunião com a Gabriela", 1)
    assert m.passo() == "Senhor, reunião com a Gabriela em 1 hora. Quer ver o que o senhor anotou sobre gabriela?"
    vistos = []
    monkeypatch.setattr(bp, "responder", lambda p: vistos.append(p) or ("Ela quer WhatsApp.", "Ela quer WhatsApp."))
    assert m.diz("sim, por favor")["response"] == "Ela quer WhatsApp."
    assert vistos == ["o que eu anotei sobre gabriela?"]


def test_sem_nada_ligado_oferece_lembrar_15_minutos_antes(m, monkeypatch):
    m.lembrete("consulta no dentista", 1)
    assert m.passo().endswith("Quer que eu lembre de novo às 14h45?")
    monkeypatch.setattr(fx, "executar", lambda n, a, s="", simular=False: m.feitas.append((n, a)) or fx.Resultado(True, "Marcado."))
    assert m.diz("pode ser")["response"] == "Marcado."
    assert m.feitas == [("criar_lembretes", {"itens": [{"texto": "consulta no dentista", "quando": "às 14h45"}]})]


@pytest.mark.parametrize("texto,dias", [("estudar para a prova", ""), ("marcar consulta no dentista", ""), ("tirar o bolo", ""),
                                        ("consultar o saldo", ""), ("reunião do time", "01234")])
def test_tarefa_e_rotina_nao_sao_compromisso(m, texto, dias):
    m.lembrete(texto, 1, dias)
    assert m.passo() is None


# ── prazo, projeto, estudo, este PC ──────────────────────────────────────────

@pytest.mark.parametrize("linha,esperado", [
    ("- [ ] entregar o login até 15/01", date(2027, 1, 15)), ("prazo: 5/2/27", date(2027, 2, 5)),
    ("- 30/12/2026: o prazo é até 15/01", date(2027, 1, 15)), ("- 10/01/2026: entrega até 15/01", date(2026, 1, 15)),
    ("vence em 20 de janeiro", date(2027, 1, 20)), ("até 31/02", None), ("reunião foi 15/01", None), ("até 15 clientes", None),
    ("até 99/99", None)])
def test_prazo_escrito(linha, esperado):
    assert regras.prazo_de(linha, date(2027, 1, 12)) == esperado


def test_prazo_avisa_a_3_dias_e_a_1_dia(m):
    m.nota("Açaí", "- [ ] entregar o cardápio até 15/01", "- [x] entregar o logo até 14/01")
    assert m.passo() == "Senhor, o prazo do projeto Açaí é em 3 dias: entregar o cardápio até 15/01. Quer ver o que falta?"
    assert "entregar o cardápio" in m.diz("quero ver")["response"]
    assert m.passo(24) is None                                          # 2 dias: ja avisou desta faixa
    assert "é amanhã" in m.passo(24)


def test_projeto_parado_so_com_pendencia_e_um_por_semana(m):
    m.nota("Velho", "- [ ] publicar", dias_atras=10)
    m.nota("Pronto", "- [x] publicar", dias_atras=9)
    assert m.passo() == "Senhor, o projeto Velho está parado há 10 dias, com 1 pendência. Quer ver o que falta?"
    assert m.passo(24) is None
    assert m.passo(24 * 6 + 1) is not None


def test_estudo_atrasado(m):
    m.lembrete("estudar: SQL", -1, "0123456")
    assert m.passo() is None                                            # nunca registrou estudo: nao acusa
    lb._registrar("estudar: SQL", "feito", m.agora - 4 * 86400)
    assert m.passo(1) == "Senhor, o último estudo registrado foi há 4 dias. Quer fazer algumas perguntas agora?"
    assert m.diz("bora")["response"].startswith("Revisão de")


def test_revisoes_vencidas(m):
    with revisao._conn() as c:
        c.executemany("INSERT INTO revisao (id, proxima) VALUES (?,?)", [(f"x{i}", m.agora - 3 * 86400) for i in range(3)])
    assert "3 perguntas de revisão atrasadas" in m.passo()


def test_bateria_e_disco(m, monkeypatch):
    monkeypatch.setattr(metrics, "_battery", lambda: {"percent": 12.0, "plugged": False})
    monkeypatch.setattr(metrics, "disks", lambda: [{"system": True, "percent": 95.0, "free": 5 * 1024 ** 3}])
    assert m.passo() == "Senhor, a bateria está em 12%. Convém ligar o carregador."
    assert m.diz("sim")["response"] == "Conversa normal."                # nao havia oferta
    assert "o disco está 95% cheio, com 5,0 GB livres" in m.passo(2)


def test_fonte_quebrada_nao_cala_as_outras(m, monkeypatch):
    monkeypatch.setattr(bp, "projetos", lambda: 1 / 0)
    monkeypatch.setattr(metrics, "_battery", lambda: {"percent": 12.0, "plugged": False})
    assert "bateria" in m.passo()


# ── educacao ─────────────────────────────────────────────────────────────────

def test_silencio_a_noite_configuravel(m, monkeypatch):
    m.agora = datetime(2027, 1, 12, 22, 30).timestamp()
    m.lembrete("consulta", 1)
    assert m.passo() is None
    monkeypatch.setenv("JARVIS_INICIATIVA_SILENCIO", "0-6")
    assert m.passo() is not None
    monkeypatch.setenv("JARVIS_INICIATIVA_SILENCIO", "qualquer")
    assert ini._silencio(datetime(2027, 1, 12, 7, 59).timestamp()) and not ini._silencio(datetime(2027, 1, 12, 8).timestamp())


def test_nunca_durante_a_conversa_nem_na_revisao_nem_apos_lembrete(m):
    m.lembrete("consulta", 1)
    m.diz("obrigado por tudo, viu")
    assert m.passo(1 / 60) is None
    revisao._sessoes["s"] = {"ts": m.agora}
    assert m.passo(5 / 60) is None
    revisao._sessoes.clear()
    lb.marcar_disparo("beber água", m.agora)
    assert m.passo(1 / 60) is None
    assert m.passo(5 / 60) is not None


def test_no_maximo_tres_por_dia_e_a_ultima_e_para_compromisso(m, monkeypatch):
    monkeypatch.setattr(metrics, "_battery", lambda: {"percent": 12.0, "plugged": False})
    monkeypatch.setattr(metrics, "disks", lambda: [{"system": True, "percent": 95.0, "free": 1}])
    m.nota("Velho", "- [ ] publicar", dias_atras=10)
    assert m.passo() and m.passo(0.2) is None                           # uma hora entre elas
    assert m.passo(1) and m.passo(1.1) is None                          # duas comuns, e chega
    m.lembrete("consulta", 1)
    m.lembrete("reunião no banco", 1.4)
    assert "consulta" in m.passo()
    assert m.passo(0.5) is None                                         # a quarta do dia
    assert len(m.falas) == 3


def test_nao_repete_em_24_horas_nem_conta_se_ninguem_ouviu(m, monkeypatch):
    monkeypatch.setattr(metrics, "_battery", lambda: {"percent": 12.0, "plugged": False})
    monkeypatch.setattr(extras, "avisar", lambda t: False)
    assert m.passo() is None
    monkeypatch.setattr(extras, "avisar", lambda t: True)
    assert m.passo() and m.passo(2) is None and m.passo(20) is None and m.passo(2.1)


def test_agora_nao_adia_duas_horas(m, monkeypatch):
    monkeypatch.setattr(metrics, "_battery", lambda: {"percent": 12.0, "plugged": False})
    m.passo()
    assert "2 horas" in m.diz("agora não")["response"]
    assert m.passo(1.9) is None
    assert "bateria" in m.passo(0.2)


def test_nao_me_avisa_mais_disso_cala_so_aquele_tipo_e_da_para_voltar(m, monkeypatch):
    monkeypatch.setattr(metrics, "_battery", lambda: {"percent": 12.0, "plugged": False})
    m.passo()
    assert "Não dou mais sugestões de bateria" in m.diz("não me avisa mais disso")["response"]
    assert m.passo(24) is None
    m.lembrete("consulta", 1)
    assert "consulta" in m.passo()
    assert "ligadas" in m.diz("liga as sugestões de bateria")["response"]
    assert "bateria" in m.passo(1.1)


def test_tres_recusas_silenciam_e_aceitar_zera(m, monkeypatch):
    monkeypatch.setattr(metrics, "_battery", lambda: {"percent": 12.0, "plugged": False})
    respostas = []
    for _ in range(3):
        assert m.passo(24)
        respostas.append(m.diz("não, obrigado")["response"])
    assert respostas[:2] == ["Tudo bem, senhor."] * 2 and "Não dou mais sugestões de bateria" in respostas[2]
    assert m.passo(24) is None
    ini._marcar_tipo("projeto", 2, False)
    m.nota("Velho", "- [ ] publicar", dias_atras=10)
    assert m.passo(1) and "publicar" in m.diz("sim")["response"]
    with ini._banco() as c:
        assert c.execute("SELECT recusas FROM tipos WHERE tipo='projeto'").fetchone() == (0,)


# ── a resposta vale pouco e so para ela ──────────────────────────────────────

def test_o_sim_vence_e_mudar_de_assunto_cancela(m):
    m.nota("Velho", "- [ ] publicar", dias_atras=10)
    assert m.passo()
    m.agora += 301
    assert m.diz("sim")["response"] == "Conversa normal."
    assert m.passo(24 * 8)
    m.diz("me conta uma curiosidade sobre o mar")
    assert m.diz("sim")["response"] == "Conversa normal."


def test_lembrete_que_tocou_depois_fica_com_a_resposta(m):
    m.nota("Velho", "- [ ] publicar", dias_atras=10)
    m.passo()
    lb.marcar_disparo("beber água", m.agora + 5)
    assert ini.direto("depois", "s") is None and ini.traduzir("sim", "s") is None


def test_a_prova_nunca_responde_nem_conta_como_conversa(m):
    m.nota("Velho", "- [ ] publicar", dias_atras=10)
    m.passo()
    assert ini.traduzir("sim", "prova-1") is None and ini.direto("desliga as sugestões", "prova-1") is None
    assert ini._oferta["aberta"] and ini._estado["conversa"] == 0.0


# ── perguntar e desligar ─────────────────────────────────────────────────────

def test_perguntar_mostra_ate_de_noite_e_o_sim_vale(m):
    m.agora = datetime(2027, 1, 12, 23, 0).timestamp()
    assert m.diz("tem algo que eu deveria saber?")["response"] == "Nada que precise da sua atenção agora, senhor."
    m.nota("Velho", "- [ ] publicar", dias_atras=10)
    m.lembrete("consulta no dentista", 16)
    r = m.diz("Sexta-Feira, o que você sugere?")
    assert "- Consulta no dentista amanhã às 15h." in r["response"] and "- O projeto Velho está parado há 10 dias" in r["response"]
    assert r["fala"].startswith("2 coisas, senhor.") and r["fala"].endswith("?")
    assert m.diz("não")["response"] == "Tudo bem, senhor."
    m.agora += 15 * H                                                    # ver ontem nao dispensa o aviso de 1 h antes
    assert "consulta no dentista em 1 hora" in m.passo()


def test_o_que_voce_sugere_no_meio_de_um_assunto_e_conversa(m):
    m.diz("estou em dúvida entre dois bancos de dados")
    assert m.diz("o que você sugere?")["response"] == "Conversa normal."
    assert "atenção" in m.diz("o que você sugere pra hoje?")["response"]


def test_desligar_persiste_e_ainda_responde_quando_perguntam(m, monkeypatch):
    monkeypatch.setattr(metrics, "_battery", lambda: {"percent": 12.0, "plugged": False})
    assert "desligadas" in m.diz("desliga as sugestões")["response"]
    assert m.passo(1) is None
    assert "bateria" in m.diz("tem algo que eu deveria saber?")["response"]
    assert "ligadas" in m.diz("liga as sugestões, por favor")["response"]
    assert "bateria" in m.passo(25)


def test_variavel_desliga_tudo(m, monkeypatch):
    monkeypatch.setenv("JARVIS_INICIATIVA", "0")
    assert not ini.ligado() and extras.direto("tem algo que eu deveria saber?", "s") is None


@pytest.mark.parametrize("frase", [
    "o que você sugere para o banco de dados do meu projeto?", "tem algo que eu deveria saber sobre Docker?", "sim", "não", "agora não",
    "não me avisa mais disso", "desliga a luz", "liga as sugestões do VS Code", "me lembra da entrevista às 15h", "depois eu vejo isso",
    "quais são minhas sugestões de nome para o app?", "para de me avisar da reunião", "o que eu preciso saber para passar na prova?",
    "desliga o alarme", "tenho uma reunião amanhã"])
def test_frases_comuns_nao_sao_roubadas(m, frase):
    assert ini.traduzir(frase, "s") is None and ini.direto(frase, "s") is None


def test_e_rapido_e_nao_le_disco_em_mensagem_comum(m, monkeypatch):
    monkeypatch.setattr(extras, "banco", lambda *a: 1 / 0)
    monkeypatch.setattr(regras, "coletar", lambda *a, **k: 1 / 0)
    assert ini.traduzir("abre o spotify", "s") is None and ini.direto("abre o spotify", "s") is None
