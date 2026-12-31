"""Sexta-Feira: nome, voz e os comandos com o nome novo e o antigo."""
import asyncio
import time

import numpy as np
import pytest

from core.identidade import chamado
from voice_v2 import escuta_local as el
from voice_v2 import stt_precise

NOMES = ["Sexta-Feira", "Friday", "JARVIS"]


@pytest.mark.parametrize("fala,chamou,cmd", [
    ("Sexta-Feira, volume 30.", True, "volume 30"),
    ("Ei, Fraidei, que horas são?", True, "que horas são"),
    ("JARVIS, pausa", True, "pausa"),
    ("Javas, que horas são?", True, "que horas são"),       # log real de 30/12
    ("Sexta-feira eu vou ao mercado", False, ""),
])
def test_palavra_de_ativacao(fala, chamou, cmd):
    assert el.tem_chamado(fala) == (chamou, cmd)


@pytest.mark.parametrize("nome", NOMES)
def test_regras_valem_para_os_dois_nomes(nome):
    from features.commands import normalizar
    from services import chat_service, construtor, habilidades, lembretes
    from services.command_agent import entender
    assert entender(f"{nome}, volume 30") == {"intent": "volume", "nivel": 30}
    assert entender(f"que horas são {nome}?") == {"intent": "hora"}
    assert (entender(f"bom dia {nome}") or {}).get("intent") == "rotina"
    assert normalizar(f"{nome}, modo foco!") == "modo foco"
    assert chat_service._expressao_matematica(f"{nome}, quanto é 2 + 2") == "2 + 2"
    assert construtor._RE_ABRIR.match(chamado(f"{nome}, abre o site da loja").lower().replace(",", ""))
    assert lembretes._FEITO.fullmatch(chamado(f"feito {nome}").lower())
    assert habilidades


async def test_voz_feminina_mesmo_com_o_env_antigo(monkeypatch):
    from routes.jarvis_tts import _perfil_de_voz
    from voice_v2 import voice_profiles as vp

    async def vozes(force=False):
        return set()
    monkeypatch.setattr(vp, "listar_vozes", vozes)
    monkeypatch.setenv("JARVIS_TTS_PROFILE", "jarvis")
    import config
    monkeypatch.setattr(config, "_config", None)
    assert (await _perfil_de_voz(None))["voice"] == "pt-BR-FranciscaNeural"
    config._config = None


def test_persona_no_feminino():
    from ai.client import JarvisAIClient
    from core.jarvis_persona import _build_main_prompt
    longa = _build_main_prompt()
    curta = JarvisAIClient._compress_for_local([{"role": "system", "content": longa}, {"role": "user", "content": "oi"}])
    assert "Sexta-Feira" in longa and curta[0]["content"].startswith("Você é a Sexta-Feira")


def test_tela_sem_mistura_de_versoes(client):
    html = client.get("/").text
    assert "<title>SEXTA-FEIRA</title>" in html and "JARVIS" not in html
    assert "/static/app.js?v=" in html
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"


# ── escuta ───────────────────────────────────────────────────────────────────

def _escuta(monkeypatch, texto, trecho, antes=None):
    monkeypatch.setattr(stt_precise, "transcrever",
                        lambda *a, **k: {"accepted": True, "text": texto, "confidence": 0.62})
    monkeypatch.setattr(el.EscutaLocal, "_captura", lambda self: None)
    feitos = []

    async def entregar(cmd):
        feitos.append(cmd)

    async def rodar():
        e = el.EscutaLocal(asyncio.get_running_loop(), entregar)
        if antes:
            antes(e)
        t = asyncio.create_task(e.rodar())
        e.fila.put_nowait(trecho)
        await asyncio.sleep(0.3)
        t.cancel()
    asyncio.run(rodar())
    return feitos


def _t(**k):
    return el.Trecho(np.zeros(16000, dtype="float32"), time.time(), 0.5, **k)


def test_nome_ouvido_na_previa_vale_na_frase_inteira(monkeypatch):
    chamou = lambda e: setattr(e, "_chamado_em", 4)
    assert _escuta(monkeypatch, "O que é Python?", _t(pausa_id=5, inicio_id=4), chamou) == ["O que é Python"]
    assert _escuta(monkeypatch, "O que é Python?", _t(pausa_id=7, inicio_id=6), chamou) == []   # outra fala


@pytest.mark.parametrize("dizendo,ouvido,feito", [
    ("São 16h31, senhor.", "Sexta-Feira, o que é Python?", ["o que é Python"]),
    ("Para confirmar, diga: Sexta-Feira, autorizo.", "Sexta-Feira, autorizo.", []),
    ("Eu sou a Sexta-Feira, sua assistente pessoal.", "Sexta-Feira, sua assistente pessoal.", []),
    ("", "Sexta-Feira, o que é Python?", []),                    # nao sabe o que dizia: nao arrisca
])
def test_pergunta_por_cima_da_fala(monkeypatch, dizendo, ouvido, feito):
    def falando(e):
        e.voz("tocando", dizendo)
        e.voz_desde -= 5
    assert _escuta(monkeypatch, ouvido, _t(), falando) == feito


async def test_clique_duplo_no_icone_deixa_uma_janela():
    """No PC, em 31/12, o icone abriu duas janelas com 0,4 s de diferenca e as duas ficaram."""
    import main

    class Janela:
        headers = {"origin": "http://localhost:8000"}

        def __init__(self):
            self.recebeu = []

        async def accept(self):
            pass

        async def send_json(self, m):
            self.recebeu.append(m["type"])
    g, velha, a, b, solta = main.ConnectionManager(), Janela(), Janela(), Janela(), Janela()
    await g.connect(velha)
    g.unica_ate = time.time() + 15                         # os dois cliques
    assert await g.fechar_locais() == 1
    await g.connect(a)
    await g.connect(b)
    assert g.janelas_locais() == [b] and g.principal is b
    assert "substituida" in velha.recebeu and "substituida" in a.recebeu and "substituida" not in b.recebeu
    g.unica_ate = 0                                        # fora disso, duas janelas podem conviver
    await g.connect(solta)
    assert len(g.janelas_locais()) == 2
