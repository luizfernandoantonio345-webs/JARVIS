"""Voz do dono: cadastro, limiar, o que cada voz pode pedir e a integracao na escuta."""
from __future__ import annotations

import asyncio
import json
import sys
import time

import numpy as np
import pytest

import _vozes as z
import extras
from extras import cerebro_hibrido, voz_do_dono as vd
from extras._voz_do_dono import vetor as vz
from services import agir, chat_service as cs, ferramentas as fx
from voice_v2 import escuta_local as el

DURACOES = (2.6, 2.4, 2.6, 2.5, 1.4)


@pytest.fixture(autouse=True)
def limpo(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path / "x"))
    for v in ("JARVIS_MODELO_VOZ", "JARVIS_VOZ_DONO"):
        monkeypatch.delenv(v, raising=False)
    for nome in ("_guardado", "_cadastro", "_recusada"):
        monkeypatch.setattr(vd, nome, None)
    monkeypatch.setattr(vz, "_sessao", None)
    monkeypatch.setattr(vd, "LETRAS_S", 1e9)
    monkeypatch.setattr(agir, "_pendentes", {})
    monkeypatch.setattr(cerebro_hibrido, "_pendentes", {})


class _Escuta:
    ativo = True

    class conversa:
        sessao = "janela"


@pytest.fixture
def escuta(monkeypatch):
    monkeypatch.setattr(el, "_instancia", _Escuta())


def _ler(quem=z.DONO, i=0, **k):
    return vd.receber(z.falar(quem, 50 + i, s=DURACOES[i], **k), vd.FRASES[i], time.time() + 1)


@pytest.fixture
def aprendida(escuta):
    vd.direto("aprende a minha voz", "janela")
    msgs = [_ler(i=i) for i in range(5)]
    assert "aprendi a sua voz" in msgs[-1], msgs
    return vd._dados()["ref"]


def _pendente(sessao="voz_local", feito=None):
    fx.CATALOGO["teste_enviar"] = fx.Ferramenta(
        "teste_enviar", "", {}, lambda: (feito.append(1) if feito is not None else None) or fx.Resultado(True, "Enviei."),
        True, "", confirma=True, quando=r"(?!)")
    extras.confirmar(sessao, "teste_enviar", {}, "Posso enviar?")


# ── vetor e limiar ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("ruido", [0.003, 0.02])
def test_separa_vozes_diferentes_mesmo_com_ruido(aprendida, ruido):
    quem = lambda q: [vd.conferir(z.falar(q, 200 + i, s=2.0, ruido=ruido)).quem for i in range(12)]
    dono = quem(z.DONO)
    assert dono.count("dono") >= 11 and "outra" not in dono
    assert set(quem(z.MULHER)) == {"outra"}
    assert "dono" not in quem(z.HOMEM)


def test_limiar_tem_zona_de_duvida_e_limites(aprendida):
    assert aprendida.baixo < aprendida.alto
    menor, maior = vz._FAIXA[True]
    assert menor <= aprendida.alto <= maior
    iguais = [vz.vetor(vz.analisar(z.falar(z.DONO, 1)))] * 5
    assert vz.calibrar(iguais, True).alto == maior          # cinco frases identicas nao exigem o impossivel


def test_duvida_fica_no_meio(aprendida, monkeypatch):
    monkeypatch.setattr(vz, "nota", lambda *a: (aprendida.alto + aprendida.baixo) / 2)
    assert vd.conferir(z.falar(z.DONO, 3)).quem == "duvida"


def test_fala_curta_silencio_e_entrada_ruim(aprendida):
    assert vd.conferir(z.falar(z.MULHER, 1, s=0.35)).quem == "curta"
    assert vd.conferir(np.zeros(16000, np.float32)).quem == "curta"
    assert vd.conferir(np.zeros(0, np.float32)).quem == "curta"
    assert vd.conferir(np.full(16000, np.nan, np.float32)).quem == "curta"


def test_custa_pouco(aprendida):
    x = z.falar(z.DONO, 1, s=19)
    tempos = []
    for _ in range(5):
        t = time.perf_counter()
        vd.conferir(x)
        tempos.append(time.perf_counter() - t)
    assert min(tempos) < 0.05


class _Modelo:
    """Imita um modelo de locutor: 128 numeros a partir das bandas (ou do audio cru)."""
    def __init__(self, forma):
        self.forma, self.recebeu = forma, []

    def get_inputs(self):
        return [type("E", (), {"name": "feats", "shape": self.forma})]

    def run(self, _, ent):
        x = ent["feats"]
        self.recebeu.append(x)
        return [np.concatenate([x[0].std(0).reshape(-1)[:1], np.ones(127)])[None]]


@pytest.mark.parametrize("forma,dims", [(["B", "T", 80], 3), (["B", "N"], 2)])
def test_modelo_onnx_recebe_o_formato_dele(monkeypatch, tmp_path, forma, dims):
    arq = tmp_path / "voz.onnx"
    arq.write_bytes(b"x")
    monkeypatch.setenv("JARVIS_MODELO_VOZ", str(arq))
    m = _Modelo(forma)
    monkeypatch.setattr(vz, "_sessao", (arq, m))
    v = vz.vetor(vz.analisar(z.falar(z.DONO, 1)))
    assert m.recebeu[0].ndim == dims and m.recebeu[0].dtype == np.float32
    assert vz.tipo() == "modelo:voz.onnx" and abs(np.linalg.norm(v) - 1) < 1e-6


def test_modelo_quebrado_cai_no_jeito_simples(monkeypatch, tmp_path):
    arq = tmp_path / "ruim.onnx"
    arq.write_bytes(b"isto nao e um modelo")
    monkeypatch.setenv("JARVIS_MODELO_VOZ", str(arq))
    assert vz.tipo() == vz.NUMPY


def test_modelo_trocado_pede_novo_cadastro(aprendida, monkeypatch):
    monkeypatch.setattr(vz, "tipo", lambda: "modelo:novo.onnx")
    assert vd.conferir(z.falar(z.MULHER, 1)) is None
    assert "não vale mais" in vd.direto("você reconhece a minha voz?", "janela")[0]


# ── cadastro ─────────────────────────────────────────────────────────────────

def test_cadastro_guarda_so_numeros(aprendida):
    arqs = list(extras.pasta_dados().iterdir())
    assert [a.name for a in arqs] == ["voz_do_dono.json"]
    d = json.loads(arqs[0].read_text(encoding="utf-8"))
    assert set(d) == {"tipo", "vetor", "escala", "alto", "baixo", "em"} and len(d["vetor"]) == 28
    if sys.platform != "win32":
        assert arqs[0].stat().st_mode & 0o777 == 0o600


def test_frases_ruins_sao_pedidas_de_novo(escuta):
    vd.direto("aprende a minha voz", "janela")
    q = vd.FRASES[0]
    diz = lambda x: vd.receber(x, q, time.time() + 1)
    assert "curta" in diz(z.falar(z.DONO, 1, s=0.3))
    assert "barulho" in diz(z.falar(z.DONO, 1, ruido=0.12))
    assert "estourou" in diz(np.clip(z.falar(z.DONO, 1) * 8, -1, 1))
    assert "Não ouvi" in vd.receber(z.falar(z.DONO, 1), "e agora as notícias do esporte", time.time() + 1)
    assert vd.receber(z.falar(z.DONO, 1), "o jogo de ontem terminou empatado", time.time() + 1) is None   # nao insiste
    assert vd._cadastro.vetores == {} and "Segunda" in _ler(i=0)


def test_frase_de_outra_pessoa_e_refeita(escuta):
    vd.direto("aprende a minha voz", "janela")
    msgs = [_ler(z.MULHER if i == 2 else z.DONO, i) for i in range(5)]
    assert "diferente das outras" in msgs[-1] and vd._cadastro.qual == 2 and not vd.cadastrado()
    assert "aprendi a sua voz" in _ler(i=2) and vd.cadastrado()


def test_vozes_misturadas_nao_viram_cadastro(escuta):
    vd.direto("aprende a minha voz", "janela")
    msg = [_ler(q, i) for i, q in enumerate((z.DONO, z.MULHER, z.HOMEM, z.MULHER, z.DONO))][-1]
    assert "não guardei nada" in msg and not vd.cadastrado() and not vd.cadastrando()


def test_cadastro_cancela_expira_e_ignora_a_voz_dela(escuta, monkeypatch):
    vd.direto("aprende a minha voz", "janela")
    assert vd.receber(z.falar(z.DONO, 1), vd.FRASES[0], time.time() - 5) is None      # comecou enquanto ela pedia
    assert "Cancelei" in vd.receber(z.falar(z.DONO, 1), "cancela", time.time() + 1)
    vd.direto("aprende a minha voz", "janela")
    vd._cadastro.ate = time.time() - 1
    assert not vd.cadastrando()


def test_sem_escuta_ou_do_celular_explica(monkeypatch):
    monkeypatch.setattr(el, "_instancia", None)
    assert "desligada" in vd.direto("aprende a minha voz", "janela")[0]
    monkeypatch.setattr(el, "_instancia", _Escuta())
    assert "microfone do PC" in vd.direto("aprende a minha voz", "iphone")[0]
    assert vd._cadastro is None


# ── conversa ─────────────────────────────────────────────────────────────────

def test_conversa_inteira(aprendida):
    r = cs.coletar(cs.eventos("você reconhece a minha voz?", "janela"))
    assert "Reconheço a sua voz" in r["response"] and "senha" in r["response"] and "vozes parecidas" in r["response"]
    assert "Apago" in cs.coletar(cs.eventos("esquece a minha voz", "janela"))["response"] and vd.cadastrado()
    assert "não fiz nada" in cs.coletar(cs.eventos("não", "janela"))["response"] and vd.cadastrado()
    cs.coletar(cs.eventos("esquece a minha voz", "janela"))
    assert "Esqueci" in cs.coletar(cs.eventos("sim", "janela"))["response"] and not vd.cadastrado()
    assert "Ainda não" in cs.coletar(cs.eventos("Sexta-Feira, você reconhece minha voz?", "janela"))["response"]
    assert "cinco frases" in cs.coletar(cs.eventos("Sexta-Feira, aprende a minha voz", "janela"))["fala"]


@pytest.mark.parametrize("frase", [
    "grava a minha voz", "minha voz está rouca hoje", "aprende a cantar", "esquece isso", "aumenta a sua voz",
    "o que é reconhecimento de voz?", "apaga a luz", "como reconhecer a voz de um cantor?", "muda a voz para feminina",
    "você reconhece essa música?", "escreve um texto sobre a minha voz", "voz normal"])
def test_nao_rouba_a_conversa(aprendida, frase):
    assert vd.direto(frase, "janela") is None and vd.traduzir(frase, "janela") is None


# ── o que cada voz pode ──────────────────────────────────────────────────────

@pytest.mark.parametrize("frase", ["manda um e-mail para o Miguel", "Sexta-Feira, apaga a gravação", "apaga todos os arquivos",
                                   "esquece a minha voz", "aprende a minha voz", "autorizo", "sim, eu confirmo"])
def test_e_sensivel(frase):
    assert vd.sensivel(frase)


@pytest.mark.parametrize("frase", ["que horas são", "toca Coldplay", "sim", "lê meus e-mails", "manda ver no som", "para",
                                   "me lembra de mandar o e-mail às 9h", "o que é um arquivo?", "abre a pasta de downloads",
                                   "como confirmo minha matrícula?", "apaga a luz da sala", "aumenta o volume"])
def test_e_comum(frase):
    assert vd.sensivel(frase) == ""


def test_sim_so_e_sensivel_com_algo_esperando():
    _pendente()
    assert vd.sensivel("sim") == "sim" and vd.sensivel("pode mandar") == "sim" and vd.sensivel("que horas são") == ""


def test_decidir():
    assert vd.decidir("sim, eu confirmo", "sim", vd.Voz("dono", 1)) == ("confirmo", "")
    assert vd.decidir("pode mandar", "sim", None) == ("sim", "")
    assert "sim, eu confirmo" in vd.decidir("sim", "sim", vd.Voz("curta"))[1]
    assert "Não tenho certeza" in vd.decidir("sim", "sim", vd.Voz("duvida"))[1]
    assert "na tela" in vd.decidir("apaga tudo", "pedido", vd.Voz("outra"))[1]
    assert agir._SIM.match("confirmo")


def test_sim_digitado_libera_o_pedido_recusado_uma_vez():
    vd.decidir("esquece a minha voz", "pedido", vd.Voz("outra"))
    assert vd.traduzir("Sim.", "janela") == "esquece a minha voz" and vd.traduzir("sim", "janela") is None
    vd.decidir("esquece a minha voz", "pedido", vd.Voz("outra"))
    assert vd.traduzir("que horas são", "janela") is None and vd.traduzir("sim", "janela") is None


def test_sim_digitado_vale_para_o_que_a_voz_deixou_esperando():
    feito = []
    _pendente("voz_local", feito)
    assert vd.decidir("sim", "sim", vd.Voz("outra"))[1] and not feito
    assert "Enviei" in cs.coletar(cs.eventos("sim", "janela"))["response"] and feito == [1]


def _wav(x):
    return el._wav(x)


def test_gravacao_da_janela(aprendida, monkeypatch):
    ditos = []
    monkeypatch.setattr(extras, "avisar", ditos.append)
    _pendente("janela")
    ok = {"accepted": True, "text": "sim, eu confirmo", "confidence": 0.9}
    assert vd.conferir_gravacao(_wav(z.falar(z.DONO, 9, s=1.5)), ok)["text"] == "confirmo"
    r = vd.conferir_gravacao(_wav(z.falar(z.MULHER, 9, s=1.5)), ok)
    assert not r["accepted"] and r["reason"] == "voz_desconhecida" and len(ditos) == 1
    comum = {**ok, "text": "que horas são"}
    assert vd.conferir_gravacao(_wav(z.falar(z.MULHER, 9)), comum) is comum
    assert vd.conferir_gravacao(b"webm...", ok) is ok


# ── na escuta ────────────────────────────────────────────────────────────────

def _escutar(monkeypatch, falas, conversa=False, esperar=0.15, adiante=0):
    """falas: [(voz, texto)]. Devolve (comandos entregues, o que ela disse)."""
    textos = iter(t for _, t in falas)
    monkeypatch.setattr(el.EscutaLocal, "_captura", lambda self: None)
    monkeypatch.setattr("voice_v2.stt_precise.transcrever",
                        lambda *a, **k: {"accepted": True, "text": next(textos), "confidence": 0.9})
    feitos, ditos = [], []

    async def entregar(cmd):
        feitos.append(cmd)

    async def dizer(self, texto):
        ditos.append(texto)
    monkeypatch.setattr(el.EscutaLocal, "_dizer", dizer)

    async def cenario():
        e = el.EscutaLocal(asyncio.get_running_loop(), entregar)
        if conversa:
            monkeypatch.setattr(e, "_em_conversa", lambda inicio: True)
        tarefa = asyncio.create_task(e.rodar())
        for i, (quem, _) in enumerate(falas):
            e.fila.put_nowait((z.falar(quem, 300 + i, s=2.0), time.time() + adiante))
            await asyncio.sleep(esperar)
        e.parar()
        tarefa.cancel()
    asyncio.run(cenario())
    return feitos, ditos


def test_escuta_conversa_sem_o_nome_ignora_outra_voz(aprendida, monkeypatch):
    falas = [(z.MULHER, "que horas são?"), (z.DONO, "qual é a capital da França?")]
    assert _escutar(monkeypatch, falas, conversa=True) == (["qual é a capital da França"], [])


def test_escuta_outra_voz_com_o_nome_pede_o_comum(aprendida, monkeypatch):
    feitos, ditos = _escutar(monkeypatch, [(z.MULHER, "Sexta-Feira, que horas são?"), (z.MULHER, "Sexta-Feira, apaga a gravação")])
    assert feitos == ["que horas são"] and len(ditos) == 1 and "na tela" in ditos[0]


def test_escuta_sim_so_com_a_voz_dele(aprendida, monkeypatch):
    _pendente()
    feitos, ditos = _escutar(monkeypatch, [(z.MULHER, "Sexta-Feira, sim"), (z.DONO, "Sexta-Feira, sim, eu confirmo")])
    assert feitos == ["confirmo"] and len(ditos) == 1
    assert "voz_local" in agir._pendentes                    # recusar nao perde o pedido


def test_escuta_sem_cadastro_e_com_erro_fica_como_antes(escuta, monkeypatch):
    falas = [(z.MULHER, "Sexta-Feira, apaga a gravação")]
    assert _escutar(monkeypatch, falas) == (["apaga a gravação"], [])
    vd.direto("aprende a minha voz", "janela")
    [_ler(i=i) for i in range(5)]
    assert vd.cadastrado()

    def quebra(*a):
        raise RuntimeError("defeito")
    with monkeypatch.context() as m:
        m.setattr(vz, "analisar", quebra)
        assert _escutar(m, falas) == (["apaga a gravação"], [])
    monkeypatch.setenv("JARVIS_VOZ_DONO", "0")
    assert _escutar(monkeypatch, falas) == (["apaga a gravação"], [])


def test_escuta_faz_o_cadastro_sem_executar_as_frases(escuta, monkeypatch):
    vd.direto("aprende a minha voz", "janela")
    feitos, ditos = _escutar(monkeypatch, [(z.DONO, f) for f in vd.FRASES], adiante=10)
    assert feitos == [] and len(ditos) == 5 and "aprendi a sua voz" in ditos[-1] and vd.cadastrado()


def test_dizer_usa_a_janela(monkeypatch):
    import main
    enviados = []

    async def para_locais(msg):
        enviados.append(msg)
        return 1
    monkeypatch.setattr(main.manager, "enviar_locais", para_locais)
    asyncio.run(el.EscutaLocal(None, None)._dizer("oi, senhor"))
    assert len(enviados) == 1 and "oi, senhor" in str(enviados[0])
