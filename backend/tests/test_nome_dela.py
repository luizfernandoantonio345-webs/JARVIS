"""O nome Sexta-Feira, que tambem e dia da semana: a mesma regra no Python e na tela."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from core import identidade as nome
from voice_v2 import escuta_local as el

AQUI = Path(__file__).resolve().parent
CASOS = json.loads((AQUI / "nome_casos.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("frase,quer", CASOS)
def test_chama_ou_e_o_dia(frase, quer):
    assert nome.chamado(frase) == quer
    assert nome.chamado(quer) == quer                       # passar duas vezes nao muda


@pytest.mark.skipif(not shutil.which("node"), reason="sem node")
def test_a_tela_decide_igual():
    js = (AQUI.parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
    funcao = re.search(r"const _nomeDela=\(\(\)=>\{.*?\n\}\)\(\);", js, re.S).group()
    programa = funcao + "\nconst c=JSON.parse(require('fs').readFileSync(0,'utf8'));console.log(JSON.stringify(c.map(x=>_nomeDela(x[0]))));"
    r = subprocess.run(["node", "-e", programa], input=json.dumps(CASOS), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [quer for _, quer in CASOS]


@pytest.mark.parametrize("fala,chamou,cmd", [
    ("Sexta-feira, que horas são?", True, "que horas são"),
    ("Ei, sexta-feira, toca Queen", True, "toca Queen"),
    ("Sexta-feira.", True, ""),
    ("Sexta-feira para!", True, "para"),
    ("Sexta-feira eu vou ao mercado", False, ""),
    ("Sexta-feira às 9h tem prova", False, ""),
    ("na sexta-feira a gente vê", False, ""),
])
def test_escuta(fala, chamou, cmd):
    assert el.tem_chamado(fala) == (chamou, cmd)


@pytest.mark.parametrize("fala,uma", [
    ("que horas são? Que horas são? Friday, que horas são", "Friday, que horas são"),     # log real de 30/12
    ("Friday, que horas são? Que horas são?", "Friday, que horas são?"),
    ("Toca Queen. Aumenta o volume.", "Toca Queen. Aumenta o volume."),
    ("não, não, não", "não, não, não"),
])
def test_frase_repetida_vale_uma_vez(fala, uma):
    assert nome.sem_repetir(fala) == uma


def test_hora_repetida_nao_vai_ao_modelo(monkeypatch):
    """"Que horas sao? Que horas sao?" ia ao modelo, que inventou "14:30" as 22h46."""
    from services import chat_service as cs
    monkeypatch.setattr(cs, "call_llm_stream", lambda *a, **k: iter(["São 14:30 horas, Senhor."]))
    r = cs.responder_texto("Sexta-feira, que horas são? Que horas são? Sexta-feira, que horas são?", "t-hora")
    assert re.match(r"São \d+(?:h\d+| horas em ponto)", r) and "14:30" not in r


def test_o_modelo_sabe_que_horas_sao_e_le_o_nome_certo():
    from services import chat_service as cs
    msgs = cs._build_direct_chat_messages("Friday, me conta algo", "t-agora")
    assert any("pelo relógio do computador" in m["content"] for m in msgs)
    assert msgs[-1]["content"] == "Sexta-Feira, me conta algo"


def test_a_pasta_de_notas_muda_de_nome_com_tudo_dentro(tmp_path, monkeypatch):
    from services import base_pessoal
    monkeypatch.delenv("JARVIS_NOTAS", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    velha = tmp_path / "Documentos" / "Notas da Friday"
    velha.mkdir(parents=True)
    (velha / "Ideias.md").write_text("um", encoding="utf-8")
    nova = base_pessoal.pasta_notas()
    assert nova.name == "Notas da Sexta-Feira" and (nova / "Ideias.md").read_text(encoding="utf-8") == "um" and not velha.exists()
    assert base_pessoal.pasta_notas() == nova
