"""A mesma conversa no PC, na voz sem janela e no iPhone."""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

import pytest

import extras
from extras import mesma_conversa as mc
from services import agir, chat_service as cs, notificacoes, session_store as ss

RAIZ = Path(__file__).resolve().parents[2]
PC, IPHONE = "ws_pc0000000000001", "ws_iphone00000001"
UA_IPHONE = {"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)"}


@pytest.fixture(autouse=True)
def banco(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "_DB_PATH", tmp_path / "memory.db")
    monkeypatch.setattr(ss, "_feitas", {})
    monkeypatch.setattr(agir, "_pendentes", {})
    monkeypatch.delenv("JARVIS_MESMA_CONVERSA", raising=False)
    # sem modelo: a conversa normal responde "ok: ..."
    monkeypatch.setattr(cs, "call_llm_stream", lambda msgs: iter(["ok: ", msgs[-1]["content"]]))
    monkeypatch.setattr(cs, "save_memory", lambda *a, **k: None)
    monkeypatch.setattr(cs, "get_memory", lambda *a, **k: [("lembranca antiga", "x")])
    monkeypatch.setattr(cs, "_documentos", lambda p: "")
    # "depois" na hora, sem thread
    monkeypatch.setattr(extras, "depois", mc.depois)
    return tmp_path / "memory.db"


@pytest.fixture
def dois():
    assert ss.entrar(PC, "PC") and ss.entrar(IPHONE, "iPhone")


def falar(texto, sessao):
    return cs.coletar(cs.eventos(texto, sessao))["response"]


def textos(sessao=PC):
    return [m["content"] for m in ss.get_history(sessao)]


# ── Uma conversa so ──────────────────────────────────────────────────────────

def test_pc_voz_e_iphone_dividem_e_sobrevive_a_reinicio(dois):
    ss.append_turno(PC, "meu gato chama Tobias", "Anotado.")
    ss.append_turno("voz_local", "ele tem 3 anos", "Certo.")
    assert textos(IPHONE) == textos(PC) == ["meu gato chama Tobias", "Anotado.", "ele tem 3 anos", "Certo."]
    # nada em memoria: cada leitura vem do disco, como depois de reiniciar
    assert [m["content"] for m in cs._historico_recente(IPHONE)][0] == "meu gato chama Tobias"


@pytest.mark.parametrize("s", ["prova-1", "prova-e2e-ui", "rotina", "rotina-manha", "teste", "test_1", "default", "", "a b", "x'; --"])
def test_sessao_tecnica_nao_entra(s):
    assert not ss.entrar(s, "PC")
    ss.append_message(s, "user", "tecnico")
    assert ss.conversa_de(s) == "" and textos("voz_local") == []


def test_banco_antigo_migra_sem_perder(banco):
    c = sqlite3.connect(banco)
    c.execute("CREATE TABLE session_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL,"
              " content TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    for i in range(40):
        for s in (PC, IPHONE, "voz_local", "outra"):
            c.execute("INSERT INTO session_messages (session_id, role, content) VALUES (?, ?, ?)",
                      (s, "assistant" if i % 2 else "user", f"{s} {i}"))
    c.commit()
    c.close()
    ss.entrar(PC, "PC")
    ss.entrar(IPHONE, "iPhone")
    ss.append_turno(PC, "nova", "ok")
    c = sqlite3.connect(banco)
    assert c.execute("SELECT COUNT(*) FROM session_messages").fetchone()[0] == 162
    assert textos()[-3:] == ["voz_local 39", "nova", "ok"] and len(textos()) == 40
    assert textos("outra")[0] == "outra 0"
    c.close()


def test_desligado_volta_cada_um_com_a_sua(dois, monkeypatch):
    monkeypatch.setenv("JARVIS_MESMA_CONVERSA", "0")
    ss.append_turno(PC, "a", "b")
    assert textos(IPHONE) == [] and textos(PC) == ["a", "b"]


def test_limites_do_dono_e_das_outras(dois, monkeypatch):
    monkeypatch.setattr(ss, "_DONO_CAP", 50)
    for i in range(40):
        ss.append_turno(PC, f"p{i}", f"r{i}")
        ss.append_turno("solta", f"p{i}", f"r{i}")
    with ss._ler() as c:
        n = dict(c.execute("SELECT session_id, COUNT(*) FROM session_messages GROUP BY session_id").fetchall())
    assert n == {PC: 50, "solta": 40}


def test_escrita_ao_mesmo_tempo_nao_perde_nem_mistura(dois):
    def um(s):
        for i in range(15):
            ss.append_turno(s, f"{s}?{i}", f"{s}!{i}")
    ts = [threading.Thread(target=um, args=(s,)) for s in (PC, IPHONE, "voz_local")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    m = ss.mensagens(limite=500)["mensagens"]
    assert len(m) == 90
    assert all(a["content"].replace("?", "!") == b["content"] for a, b in zip(m[::2], m[1::2]))


# ── Telas ────────────────────────────────────────────────────────────────────

def sinc(client, sessao, h=None, **c):
    return client.post("/x/mesma_conversa/sincronizar", json={"sessao": sessao, **c}, headers=h or {}).json()


def test_iphone_abre_com_as_ultimas_e_recupera_por_sequencia(client):
    r = sinc(client, PC, {"host": "localhost"})
    assert r["trocou"] and r["mensagens"] == []
    falar("me fale sobre gatos siameses", PC)
    a = sinc(client, IPHONE, UA_IPHONE)
    assert [(m["papel"], m["minha"], m["de"]) for m in a["mensagens"]] == [("user", False, "PC"), ("assistant", False, "PC")]
    ult = a["mensagens"][-1]["seq"]
    falar("e dos persas?", PC)
    ss.append_turno("voz_local", "voz", "resposta da voz")
    b = sinc(client, IPHONE, UA_IPHONE, conversa=a["conversa"], desde=ult)
    assert not b["trocou"] and [m["texto"] for m in b["mensagens"]][0::2] == ["e dos persas?", "voz"]
    seqs = [m["seq"] for m in b["mensagens"]]
    assert seqs == sorted(seqs) and seqs[0] > ult
    assert sinc(client, IPHONE, conversa=a["conversa"], desde=seqs[-1])["mensagens"] == []
    assert sinc(client, "prova-e2e-ui") == {"fora": True}


def test_resposta_pronta_aparece_nas_telas_mas_nao_vai_ao_modelo(dois):
    falar("que horas são", PC)
    tela = ss.mensagens()["mensagens"]
    assert [m["content"] for m in tela][0] == "que horas são" and len(tela) == 2
    assert textos() == []
    falar("me fale sobre gatos siameses", PC)               # esta o historico ja guarda: uma vez so
    assert len(ss.mensagens()["mensagens"]) == 4 and len(textos()) == 2


def test_senha_e_email_nao_vao_para_as_outras_telas(dois):
    mc.depois("abracadabra", "Modo Dono liberado, senhor. Acesso total por 15 minutos.", PC)
    mc.depois("a senha do wifi é abc12345", "Certo.", PC)
    assert ss.mensagens()["mensagens"] == []
    mc.depois("manda e-mail pra Ana", "Rascunho: segredo do contrato", PC)
    assert "contrato" not in ss.mensagens()["mensagens"][-1]["content"]


def test_socket_avisa_a_outra_tela_e_quem_reconecta(client):
    sinc(client, PC)
    with client.websocket_connect("/ws/v6") as ws:
        ws.send_json({"op": "sub", "topics": ["conversa"]})
        assert ws.receive_json()["type"] == "novidade"      # acabou de conectar: confere o que perdeu
        ss.append_turno(PC, "oi", "olá")
        m = ws.receive_json()
        assert (m["topic"], m["type"], m["data"]) == ("conversa", "novidade", None)   # sem conteudo no aviso


def test_pede_a_mesma_senha_do_app(monkeypatch, tmp_path):
    import main
    from fastapi.testclient import TestClient
    import security.auth_manager as am
    from security.guardian import JarvisGuardian
    monkeypatch.setattr(am, "_DB_PATH", tmp_path / "seg.db")
    if not hasattr(main, "_guardian"):
        pytest.skip("sem guardian")
    g = JarvisGuardian("deadbeef" * 8)
    assert g.check_request("100.64.0.9", "/x/mesma_conversa/sincronizar", "POST")[:2] == (False, 401)
    assert TestClient(main.app).get("/x/mesma_conversa/sincronizar").status_code == 405   # nada de conversa em link


# ── Nova conversa ────────────────────────────────────────────────────────────

def test_nova_conversa_vale_para_todos_e_guarda_a_anterior(dois):
    ss.append_turno(PC, "assunto velho", "ok")
    agir._pendentes[PC] = {"chamadas": [], "ate": time.time() + 60}
    assert "Conversa nova" in falar("nova conversa", IPHONE)
    assert not agir._pendentes
    assert "assunto velho" not in textos(PC) and textos(PC) == textos(IPHONE) != []
    assert not any("antiga" in m["content"] for m in cs._historico_recente(PC))
    r = ss.mensagens("dono-1", 1)
    assert r["trocou"] and r["conversa"] == "dono-2" and len(r["mensagens"]) == 2
    with ss._ler() as c:
        assert c.execute("SELECT COUNT(*) FROM session_messages WHERE content = 'assunto velho'").fetchone()[0] == 1


def test_botao_nova_conversa(client):
    sinc(client, PC)
    assert client.post("/x/mesma_conversa/nova", json={"sessao": PC}).json()["conversa"] == "dono-2"
    assert client.post("/x/mesma_conversa/nova", json={"sessao": "prova-x"}).json() == {"fora": True}


@pytest.mark.parametrize("f", ["nova conversa", "Friday, começa uma nova conversa", "vamos começar uma conversa nova, por favor"])
def test_frases_de_nova(f):
    assert mc._NOVA.fullmatch(mc._norm(f).strip(" .,!?"))


# ── Celular ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("f", ["continua no celular", "Friday, continua no iPhone", "manda essa conversa pro celular",
                               "vou continuar no celular", "quero continuar essa conversa no meu celular", "continua isso pelo telefone"])
def test_continua_no_celular_manda_o_link(dois, monkeypatch, f):
    foi = threading.Event()
    recebeu = []
    monkeypatch.setattr(notificacoes, "aparelhos", lambda: [{"nome": "iPhone"}])
    monkeypatch.setattr(notificacoes, "enviar", lambda *a: (recebeu.append(a), foi.set(), 1)[-1])
    ss.append_turno(PC, "assunto intimo", "ok")
    assert "mandando" in falar(f, PC).lower()
    assert foi.wait(5)
    assert recebeu[0][2] == "/?conversa=1" and "intimo" not in str(recebeu)


def test_celular_sem_aviso_ligado_ou_ja_nele(dois, monkeypatch):
    monkeypatch.setattr(notificacoes, "aparelhos", lambda: [])
    assert "Ativar avisos" in falar("continua no celular", PC)
    assert "já está no celular" in falar("continua no celular", IPHONE)


def test_aviso_que_nao_chegou_e_contado(dois, monkeypatch):
    foi, ditos = threading.Event(), []
    monkeypatch.setattr(notificacoes, "aparelhos", lambda: [{"nome": "iPhone"}])
    monkeypatch.setattr(notificacoes, "enviar", lambda *a: 0)
    monkeypatch.setattr(extras, "avisar", lambda t: (ditos.append(t), foi.set()))
    falar("continua no celular", PC)
    assert foi.wait(5) and "não chegou" in ditos[0]


@pytest.mark.parametrize("f", [
    "continua", "continua a música", "quanto custa um celular", "manda mensagem no celular da Ana", "nova conversa com a Ana no WhatsApp",
    "como começar uma conversa com alguém?", "meu celular não liga", "continua no modo conversa", "abre o computador", "sim", "não",
    "o que é uma conversa nova?", "manda isso pro João", "resume a conversa"])
def test_conversa_comum_passa(dois, f):
    assert mc.direto(f, PC) is None


# ── Confirmacao ──────────────────────────────────────────────────────────────

def _pergunta_no(sessao, feitas, monkeypatch):
    monkeypatch.setattr(agir.fx, "executar", lambda n, a, s, *r, **k: feitas.append(n) or agir.fx.Resultado(True, "Feito, senhor."))
    agir._pendentes[sessao] = {"chamadas": [("abrir", {})], "ate": time.time() + 60}
    ss.append_turno(sessao, "apaga aquilo", "Posso apagar, senhor?")


@pytest.mark.parametrize("onde,outro", [(PC, IPHONE), (IPHONE, PC), (IPHONE, "voz_local")])
def test_sim_so_vale_onde_a_pergunta_foi_feita(dois, monkeypatch, onde, outro):
    feitas = []
    _pergunta_no(onde, feitas, monkeypatch)
    r = falar("sim", outro)
    assert "Ainda não fiz nada" in r and not feitas and onde in agir._pendentes
    assert "Feito" in falar("sim", onde) and feitas == ["abrir"]


def test_nao_vale_de_qualquer_aparelho(dois, monkeypatch):
    feitas = []
    _pergunta_no(PC, feitas, monkeypatch)
    assert "cancelei" in falar("não", IPHONE)
    falar("sim", PC)
    assert not feitas


def test_sim_a_outra_pergunta_segue_a_conversa(dois, monkeypatch):
    feitas = []
    _pergunta_no(PC, feitas, monkeypatch)
    ss.append_turno(IPHONE, "me fala de gatos", "Quer que eu continue?")
    assert mc.direto("sim", IPHONE) is None and not feitas


# ── A tela, no node ──────────────────────────────────────────────────────────

_SIMULA = r"""
globalThis.window=globalThis;const nada=()=>{};
const no=()=>({append:nada,addEventListener:nada,classList:{remove:nada},textContent:''});
globalThis.document={readyState:'loading',hidden:false,createElement:no,getElementById:no,addEventListener:nada};
globalThis.addEventListener=nada;globalThis.location={hostname:'pc.ts.net',href:'https://pc.ts.net/'};
const convHistory=[],avisos=[],falas=[];let _sessionId='eu',currentStream=null;
const renderConvPanel=nada,addEvent=nada,showToast=t=>avisos.push(t);
globalThis.JarvisTTS={enfileirar:t=>falas.push(t)};
let banco=[],conversa='dono-1',quedas=0;
const grava=(papel,texto,de)=>banco.push({seq:banco.length+1,papel,texto,ts:1,minha:de==='eu',de});
globalThis.fetch=async(u,o)=>{if(quedas-->0)throw new Error('caiu');const c=JSON.parse(o.body),t=c.conversa!==conversa;
  return{ok:true,json:async()=>({conversa,trocou:t,mais:false,mensagens:banco.filter(m=>t||m.seq>c.desde)})}};
//BLOCO
const J=window.JarvisConversa,ver=()=>convHistory.map(e=>e.text).join('|');
(async()=>{
  const s={};
  grava('user','antiga','PC');grava('assistant','resp','PC');
  await J.sincronizar();s.abriu=ver();
  J.enviei('oi');convHistory.push({text:'oi'},{text:'ola'});grava('user','oi','eu');grava('assistant','ola','eu');
  await J.sincronizar();s.sem_repetir=ver();
  grava('user','do pc','PC');quedas=1;await J.sincronizar();
  grava('assistant','resp pc','PC');await J.sincronizar();await J.sincronizar();s.recuperou=ver();
  J.enviei('faz igual');convHistory.push({text:'faz igual'},{text:'feito'});grava('user','toca X','eu');grava('assistant','feito','eu');
  await J.sincronizar();s.reescrito=ver();
  grava('user','outra aba','eu');grava('assistant','r','eu');await J.sincronizar();s.outra_aba=ver();
  banco=[{seq:99,papel:'user',texto:'nova',ts:1,minha:false,de:'PC'}];conversa='dono-2';await J.sincronizar();s.nova=ver();
  s.avisos=avisos.length;s.falas=falas.length;console.log(JSON.stringify(s));
})();
"""


@pytest.mark.skipif(not shutil.which("node"), reason="sem node")
def test_tela_nao_repete_nao_perde_e_nao_fala(tmp_path):
    js = (RAIZ / "frontend/extras/mesma_conversa.js").read_text(encoding="utf-8")
    js = js[:js.index("  import('/static/v6/events.js')")] + "})();"
    arq = tmp_path / "t.js"
    arq.write_text(_SIMULA.replace("//BLOCO", js), encoding="utf-8")
    p = subprocess.run(["node", str(arq)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert p.returncode == 0, p.stderr
    r = json.loads(p.stdout)
    base = "antiga|resp|oi|ola"
    assert r["abriu"] == "antiga|resp" and r["sem_repetir"] == base
    assert r["recuperou"] == base + "|do pc|resp pc"
    assert r["reescrito"] == base + "|do pc|resp pc|faz igual|feito"
    assert r["outra_aba"].endswith("|outra aba|r") and r["nova"] == "nova"
    assert r["avisos"] == 1 and r["falas"] == 0


def test_cada_aparelho_nasce_com_a_sua_sessao():
    js = (RAIZ / "frontend/app.js").read_text(encoding="utf-8")
    assert "getRandomValues" in js[:js.index("TOKEN DE AUTENTICAÇÃO")]
    assert "window.JarvisConversa?.enviei(msg)" in js
