"""Ela fala a resposta ate o fim: na janela (frontend/app.js) e sem janela (services/fala_longa.py)."""
import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from services import fala_longa as fl

APP = (Path(__file__).resolve().parents[2] / "frontend" / "app.js").read_text(encoding="utf-8")
MEDIA = " ".join(f"Esta é a frase número {i} da explicação, com um detalhe útil." for i in range(1, 11))          # ~600 letras
LONGA = " ".join(f"Esta é a frase número {i} da explicação, com um detalhe útil." for i in range(1, 41))          # ~2.400 letras


def _tela(passos: list) -> list:
    """Roda a fala da tela no node. Cada passo: ["resposta"|"tokens"|"resumo", texto], ["diz", frase] ou ["para", quantas ja falou]."""
    a, b = APP.index("function _ttsMudo()"), APP.index("// Avisos do TTS: sem isso")
    nome = re.search(r"const _nomeDela=\(\(\)=>\{.*?\n\}\)\(\);", APP, re.S).group()
    js = """
const window=globalThis;let currentStream=null;const _conv={turno:'abrir',falou:false};
let fila=[];const pedidos=[];
window.JarvisTTS={enfileirar:t=>{fila.push(t)},calar:()=>{fila=[]},restante:()=>fila};
const addConvEntry=()=>{},addEvent=()=>{};
""" + nome + APP[a:b] + """
const saida=[];
for(const[tipo,x]of JSON.parse(require('fs').readFileSync(0,'utf8'))){
  if(tipo==='resposta')_falarResposta(x);
  else if(tipo==='tokens'||tipo==='resumo'){fila=[];_ttsStream.reset();_ttsStream.resumo=tipo==='resumo';for(const c of x.match(/[\\s\\S]{1,7}/g))_ttsStream.token(c);_ttsStream.fim();}
  else if(tipo==='para'){fila=fila.slice(x);_pararFala();}
  else if(!_continuarFala(x)){saida.push(null);continue;}
  saida.push([...fila]);
}
console.log(JSON.stringify(saida));
"""
    r = subprocess.run(["node", "-e", js], input=json.dumps(passos), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


com_node = pytest.mark.skipif(not shutil.which("node"), reason="sem node")


@com_node
def test_tela_fala_ate_o_fim_e_nunca_manda_ver_os_detalhes():
    for tipo in ("resposta", "tokens"):
        (falou,) = _tela([[tipo, MEDIA]])
        assert " ".join(falou) == MEDIA
    assert "nos detalhes" not in APP and "Os detalhes estão na tela" not in APP


@com_node
def test_tela_muito_longa_pergunta_e_o_sim_continua_sem_perder_nada():
    partes = _tela([["tokens", LONGA], ["diz", "sim"], ["diz", "continua, Sexta-Feira"], ["diz", "sim"]])
    assert partes[0][-1] == partes[1][-1] == fl.PERGUNTA and partes[2][-1] != fl.PERGUNTA and partes[3] is None
    assert " ".join(f for p in partes[:3] for f in p if f != fl.PERGUNTA) == LONGA
    assert all(len(" ".join(p)) < fl.MAX_CHARS + fl.FOLGA + 100 for p in partes[:3])


@com_node
def test_tela_recusa_ou_outro_pedido():
    assert _tela([["tokens", LONGA], ["diz", "não precisa"], ["diz", "continua"]])[1:] == [["Certo, senhor."], None]
    assert _tela([["tokens", LONGA], ["diz", "que horas são?"]])[1] is None
    assert _tela([["tokens", MEDIA], ["diz", "sim"], ["diz", "continua"]])[1:] == [None, None]      # nada parado: e a musica


@com_node
def test_tela_interrompida_segue_da_frase_em_que_parou():
    _, _, sim, resto = _tela([["resposta", MEDIA], ["para", 4], ["diz", "sim"], ["diz", "continua de onde parou"]])
    assert sim is None and " ".join(resto) == MEDIA[MEDIA.index("Esta é a frase número 5"):]


@com_node
def test_tela_pergunta_no_fim_sai_inteira():
    """"Posso enviar?" so depois de ouvir tudo: o "sim" nunca confirma o que ele nao ouviu."""
    (falou,) = _tela([["resposta", LONGA + " Posso enviar, senhor?"]])
    assert falou[-1] == "Posso enviar, senhor?" and fl.PERGUNTA not in falou


@com_node
def test_tela_so_resumo_e_frase_enorme():
    falou, segue = _tela([["resumo", MEDIA], ["diz", "continua"]])
    assert len(falou) == 2 and " ".join(falou + segue) == MEDIA
    enorme = ", ".join(["um trecho sem ponto"] * 50) + "."
    (partes,) = _tela([["resposta", enorme]])
    assert max(map(len, partes)) <= 420 and " ".join(partes) == enorme


# ── sem janela ───────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _nada_parado():
    fl._parada = None
    yield
    fl._parada = None


def test_sem_janela_mesma_regra():
    assert " ".join(fl.dividir(fl.pedacos(MEDIA))) == MEDIA and fl.continuar("continua") is None
    um = fl.dividir(fl.pedacos(LONGA))
    dois, tres = fl.continuar("sim"), fl.continuar("pode continuar")
    assert um[-1] == dois[-1] == fl.PERGUNTA
    assert " ".join(f for f in [*um, *dois, *tres] if f != fl.PERGUNTA) == LONGA
    fl.dividir(fl.pedacos(LONGA))
    assert fl.continuar("que horas são") is None and fl.continuar("sim") is None
    assert fl.pedacos("Veja:\n```py\nx = 1\n```\n- **um** item") == ["Veja:", "O código está na conversa.", "um item"]


def test_sem_janela_para_e_continua(monkeypatch):
    import main
    from routes import jarvis_tts
    from services import chat_service as cs
    from voice_v2 import escuta_local as el
    ditas: list[str] = []

    async def ninguem(msg):
        return False

    async def sintetiza(t):
        return t.encode()

    def toca(dados):
        ditas.append(dados.decode())
        __import__("time").sleep(0.02)
    monkeypatch.setattr(main.manager, "enviar_locais", ninguem)
    monkeypatch.setattr(jarvis_tts, "sintetizar_wav", sintetiza)
    monkeypatch.setattr(el, "tocar_wav", toca)
    monkeypatch.setattr(cs, "eventos", lambda q, s: iter([{"type": "token", "content": MEDIA}]))

    async def roda():
        await main._executar_comando_voz("explica")
        while len(ditas) < 3:
            await asyncio.sleep(0.005)
        await main._executar_comando_voz("para")
        await asyncio.sleep(0.1)
        parou = len(ditas)
        assert parou < 10
        await main._executar_comando_voz("continua")
        await main._fala_local["tarefa"]
        return parou
    n = asyncio.run(roda())
    assert ditas[n:] == fl.pedacos(MEDIA)[n - 1:]            # repete a frase cortada e vai ate o fim


@com_node
def test_pergunta_nunca_e_desviada_para_painel_mudo():
    """A tela tinha listas de palavras que mandavam a frase para um painel sem voz."""
    nome = re.search(r"const _nomeDela=\(\(\)=>\{.*?\n\}\)\(\);", APP, re.S).group()
    alvo = re.search(r"function extractOsintTarget\(msg\)\{.*?\n\}", APP, re.S).group()
    v7 = APP[APP.index("// ── PAINEIS QUE NAO PASSAM"):APP.index("  return _origRunCmdV7(cmd);\n};")] + "  return _origRunCmdV7(cmd);\n};"
    v8 = APP[APP.index("// ── #26: DIAGRAMA"):APP.index("// ── BOOT v8.0")]
    frases = {
        "explica o que é injeção de dependência": "conversa", "resume o arquivo": "conversa", "resumo de ontem": "conversa",
        "qual é o erro nessa tela?": "conversa", "o que está errado no arquivo main.py": "conversa", "como criar um app em React": "conversa",
        "quero desenvolver uma API": "conversa", "gera uma senha": "conversa", "testes para fazer em casa": "conversa",
        "como localizar um arquivo no Linux": "conversa", "o que é hackear": "conversa", "arquitetura para multi-tenant": "conversa",
        "investiga por que a API está lenta": "conversa", "investiga o domínio exemplo.com.br": "osint", "diagrama do login com JWT": "diagrama"}
    js = f"""const window=globalThis;let foi='',_hasInteracted;const showAll=()=>{{}};
{nome}{alvo}
window.runCmd=()=>{{foi='conversa'}};const runOsintInvestigation=()=>{{foi='osint'}},runGenerateDiagram=()=>{{foi='diagrama'}};
{v7}
{v8}
console.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0,'utf8')).map(f=>{{foi='';window.runCmd(f);return foi}})));"""
    r = subprocess.run(["node", "-e", js], input=json.dumps(list(frases)), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    assert dict(zip(frases, json.loads(r.stdout))) == frases


_VOZ = """
import {readFileSync} from 'node:fs';
const w=globalThis;w.window=w;w.document={addEventListener(){}};w.CustomEvent=class{constructor(t,o){this.detail=o.detail}};
const ditas=[];let aoMesmoTempo=0,maximo=0;
w.dispatchEvent=e=>{if(e.detail.estado==='tocando')ditas.push(e.detail.info)};
w.Audio=class{constructor(){this.f={};this.paused=true}addEventListener(k,f){this.f[k]=f}removeEventListener(k){delete this.f[k]}
  pause(){this.paused=true;clearTimeout(this.t)}play(){this.paused=false;this.t=setTimeout(()=>this.f.ended?.(),30);return Promise.resolve()}};
w.fetch=async()=>{maximo=Math.max(maximo,++aoMesmoTempo);await new Promise(r=>setTimeout(r,5));aoMesmoTempo--;return{ok:true,headers:{get:()=>null},blob:async()=>new Blob(['x'])}};
await import('data:text/javascript,'+encodeURIComponent(readFileSync(process.argv[2],'utf8')));
const T=w.JarvisTTS,espera=ms=>new Promise(r=>setTimeout(r,ms));
"""


def _voz(tmp_path, js: str):
    arq = tmp_path / "voz.mjs"
    arq.write_text(_VOZ + js, encoding="utf-8")
    fonte = Path(__file__).resolve().parents[2] / "frontend" / "tts-voice.js"
    r = subprocess.run(["node", str(arq), str(fonte)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@com_node
def test_pergunta_por_cima_nao_perde_a_primeira_frase(tmp_path):
    ditas = _voz(tmp_path, """
T.enfileirar('velha 1');T.enfileirar('velha 2');await espera(15);
T.calar();for(const f of ['nova 1','nova 2','nova 3'])T.enfileirar(f);
await espera(600);console.log(JSON.stringify(ditas));""")
    assert ditas == ["velha 1", "nova 1", "nova 2", "nova 3"]


@com_node
def test_resposta_longa_sintetiza_aos_poucos_e_diz_o_que_falta(tmp_path):
    maximo, falta, ditas = _voz(tmp_path, """
for(let i=1;i<=12;i++)T.enfileirar('frase '+i);
await espera(120);const falta=T.restante();T.calar();const n=ditas.length;
await espera(200);console.log(JSON.stringify([maximo,falta,ditas.slice(0,n+5)]));""")
    assert maximo <= 3 and ditas and falta == [f"frase {i}" for i in range(len(ditas), 13)]
