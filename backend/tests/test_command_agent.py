"""Comandos no estilo Alexa: entender (sem efeitos) e executar (efeitos interceptados).

Inclui frases reais que o Whisper entregou com erro (log de 28/11).
"""
from __future__ import annotations

import pytest

from services import command_agent as ca


@pytest.fixture(autouse=True)
def _limpo():
    ca._PENDENTE.clear()
    yield
    ca._PENDENTE.clear()


def _e(msg, sessao="t"):
    return ca.entender(msg, sessao, usar_llm=False)


# ── Entender: tocar ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("msg,busca,plat", [
    ("toca Coldplay", "coldplay", None),
    ("Sexta-Feira, toca Imagine Dragons no Spotify", "imagine dragons", "spotify"),
    ("Alexa soltar musica Ruja o Leão", "ruja o leão", None),
    ("solta aí Ruja o Leão pra mim", "ruja o leão", None),
    ("coloca um som do Matuê", "matuê", None),
    ("coloca aí aquela do Coldplay", "coldplay", None),
    ("quero ouvir Djavan", "djavan", None),
    ("quero escutar um sertanejo no spotify", "sertanejo", "spotify"),
    ("Jair, manda ver um rock aí", "rock", None),
    ("toca Coldplay no YouTube", "coldplay", "youtube"),
    ("toca Uma Noite e Meia", "uma noite e meia", None),
    ("música no Spotify Sprinted.", "sprinted", "spotify"),          # real (Whisper)
    ("solta Sprinter de Central Cee no spotify", "sprinter de central cee", "spotify"),
])
def test_tocar(msg, busca, plat):
    i = _e(msg)
    assert i["intent"] == "tocar" and i["busca"] == busca and i["plataforma"] == plat


def test_playlist():
    i = _e("bota a playlist de rock no spotify")
    assert (i["busca"], i["plataforma"], i["tipo"]) == ("rock", "spotify", "playlist")


@pytest.mark.parametrize("msg", [
    "Sexta-Feira, solta a música do Spotify",
    "Solta a música do Spotify.",        # real
    "Já soltamos o Spotify.",            # real: "Sexta-Feira, solta musica no Spotify"
    "Sexta-Feira solta mostro de Spotify.",   # real: "musica" ouvida como "mostro"
    "toca o spotify",
])
def test_sem_nome_pergunta_qual_musica_no_spotify(msg):
    i = _e(msg)
    assert i == {"intent": "perguntar", "texto": "Qual música no Spotify, senhor?"}


def test_resposta_a_pergunta_vira_a_musica():
    assert _e("Solta a música do Spotify.", "s1")["intent"] == "perguntar"
    i = _e("Espreita", "s1")                     # resposta real
    assert (i["intent"], i["busca"], i["plataforma"]) == ("tocar", "espreita", "spotify")
    assert _e("Espreita", "s1") is None          # pergunta consumida


def test_resposta_pode_trocar_a_plataforma():
    _e("toca uma música", "s2")
    i = _e("Ruja o leão no youtube", "s2")
    assert (i["busca"], i["plataforma"]) == ("ruja o leão", "youtube")


def test_resposta_cancelar():
    _e("toca uma música", "s3")
    assert _e("esquece", "s3") == {"intent": "cancelado"}


def test_outro_comando_no_lugar_da_resposta():
    _e("toca uma música", "s4")
    assert _e("pausa", "s4") == {"intent": "midia", "acao": "pausar"}
    assert "s4" not in ca._PENDENTE


def test_pergunta_e_por_sessao():
    _e("toca uma música", "a")
    assert _e("Coldplay", "b") is None


# ── Entender: o resto ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("msg,esperado", [
    ("pausa", {"intent": "midia", "acao": "pausar"}),
    ("para a música", {"intent": "midia", "acao": "pausar"}),
    ("próxima", {"intent": "midia", "acao": "proxima"}),
    ("pula essa", {"intent": "midia", "acao": "proxima"}),
    ("volta a tocar", {"intent": "midia", "acao": "continuar"}),
    ("volume 30", {"intent": "volume", "nivel": 30}),
    ("aumenta o volume pra 80", {"intent": "volume", "nivel": 80}),
    ("aumenta o volume", {"intent": "volume", "delta": 10}),
    ("abaixa um pouquinho o som", {"intent": "volume", "delta": -10}),
    ("silencia", {"intent": "volume", "mudo": True}),
    ("abre o terminal", {"intent": "abrir", "alvo": "terminal"}),
    ("abre o spotify", {"intent": "abrir", "alvo": "spotify"}),
    ("liga o terminal", {"intent": "abrir", "alvo": "terminal"}),
    ("Sexta-Feira, que horas são?", {"intent": "hora"}),
    ("que dia é hoje", {"intent": "data"}),
])
def test_comandos(msg, esperado):
    assert _e(msg) == esperado


@pytest.mark.parametrize("msg", [
    "o que é Python?", "me explica o que é Docker", "quem foi Santos Dumont",
    "o que é uma playlist?", "Já acabou o jogo?",
])
def test_pergunta_normal_nao_e_comando(msg):
    assert _e(msg) is None


# ── Executar (efeitos interceptados) ──────────────────────────────────────────

class TestExecutar:
    @pytest.fixture(autouse=True)
    def _fx(self, monkeypatch):
        monkeypatch.delenv("JARVIS_NO_DESKTOP", raising=False)
        self.urls, self.runs, self.spawned = [], [], []
        monkeypatch.setattr(ca, "_abrir_url", lambda u: self.urls.append(u) or True)
        monkeypatch.setattr(ca, "_run", lambda cmd, timeout=4.0: self.runs.append(cmd) or None)
        monkeypatch.setattr(ca, "_spawn", lambda cmd: self.spawned.append(cmd) or True)
        monkeypatch.setattr(ca, "_primeiro_video_youtube", lambda q: ("abcdefghijk", "Coldplay - Yellow"))
        from services import spotify_control as sp
        self.sp = sp
        monkeypatch.setattr(sp, "configurado", lambda: False)
        monkeypatch.setattr(sp, "instalado", lambda: False)

    def test_youtube_sem_spotify(self):
        r = ca.executar({"intent": "tocar", "busca": "coldplay", "plataforma": None})
        assert r == "Tocando Coldplay - Yellow, no YouTube."
        assert self.urls == ["https://www.youtube.com/watch?v=abcdefghijk&autoplay=1"]

    def test_spotify_com_api(self, monkeypatch):
        monkeypatch.setattr(self.sp, "configurado", lambda: True)
        monkeypatch.setattr(self.sp, "instalado", lambda: True)
        monkeypatch.setattr(self.sp, "buscar", lambda q, t: {"uri": "spotify:track:abc", "nome": "Sprinter", "artista": "Dave, Central Cee"})
        tocadas = []
        monkeypatch.setattr(self.sp, "tocar_uri", lambda u: tocadas.append(u) or True)
        r = ca.executar({"intent": "tocar", "busca": "sprinted", "plataforma": None})
        assert r == "Tocando Sprinter, de Dave, Central Cee, no Spotify." and tocadas == ["spotify:track:abc"]

    def test_spotify_sem_api_abre_busca_no_app(self, monkeypatch):
        monkeypatch.setattr(self.sp, "instalado", lambda: True)
        buscas = []
        monkeypatch.setattr(self.sp, "abrir_busca", lambda q: buscas.append(q) or True)
        r = ca.executar({"intent": "tocar", "busca": "espreita", "plataforma": "spotify"})
        assert buscas == ["espreita"] and "API do Spotify" in r

    def test_volume(self, monkeypatch):
        # o CI nao tem PipeWire: sem isso o teste so passava no PC do dono
        monkeypatch.setattr(ca.shutil, "which", lambda nome, *a, **k: "/usr/bin/wpctl" if nome == "wpctl" else None)
        assert ca.executar({"intent": "volume", "nivel": 30}) == "Volume em 30%."
        assert ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "30%"] in self.runs

    def test_pausar_sem_player(self, monkeypatch):
        monkeypatch.setattr(ca, "_players", lambda: [])
        assert "Não há nenhum player" in ca.executar({"intent": "midia", "acao": "pausar"})

    def test_abrir_site(self):
        assert ca.executar({"intent": "abrir", "alvo": "youtube"}) == "Abrindo youtube, senhor."

    def test_try_command_pergunta_e_depois_toca(self):
        assert ca.try_command("Sexta-Feira, solta a música do Spotify", "z") == "Qual música no Spotify, senhor?"
        r = ca.try_command("Coldplay", "z")
        assert r == "Tocando Coldplay - Yellow, no YouTube."


def test_testes_nunca_mexem_no_desktop():
    # conftest liga JARVIS_NO_DESKTOP: entender funciona, executar nao age
    assert ca.try_command("toca Coldplay", "nd") is None
    assert ca.try_command("que horas são", "nd").startswith("São ")


def test_websocket_usa_o_mesmo_entendimento(client):
    """Antes o WS mandava 'que horas sao' ao agente antigo; agora responde na hora."""
    with client.websocket_connect("/ws/jarvis") as ws:
        ws.receive_json()  # idle
        ws.send_text("Sexta-Feira, que horas são?")
        for _ in range(6):
            m = ws.receive_json()
            if m.get("type") == "done":
                assert m["action"] == "turbo" and m["full_response"].startswith("São ")
                return
    raise AssertionError("sem resposta de comando pelo WS")


def test_open_app_legado_no_linux_usa_desktop(monkeypatch):
    import actions.open_app as oa
    monkeypatch.setattr(oa.platform, "system", lambda: "Linux")
    abertos = []
    monkeypatch.setattr(ca, "_x_abrir", lambda i: abertos.append(i["alvo"]) or "Abrindo calculadora, senhor.")
    assert oa.open_app({"app_name": "calculator"}) == "Abrindo calculadora"
    assert abertos == ["calculadora"]


class TestSpotifyAppArmor:
    """Spotify em snap recusa MPRIS de processos confinados (ex.: terminal do VS Code)."""

    @pytest.fixture(autouse=True)
    def _fx(self, monkeypatch):
        monkeypatch.delenv("JARVIS_NO_DESKTOP", raising=False)
        from services import spotify_control as sp
        self.sp = sp
        monkeypatch.setattr(sp, "configurado", lambda: True)
        monkeypatch.setattr(sp, "instalado", lambda: True)
        monkeypatch.setattr(sp, "buscar", lambda q, t: {"uri": "spotify:track:abc", "nome": "Sprinter", "artista": "Dave"})
        monkeypatch.setattr(sp, "tocar_uri", lambda u: False)

    def test_bloqueio_do_apparmor_abre_a_musica_no_app(self, monkeypatch):
        monkeypatch.setattr(self.sp, "bloqueado_pelo_apparmor", lambda: True)
        abertas = []
        monkeypatch.setattr(self.sp, "abrir_uri_no_app", lambda u: abertas.append(u) or True)
        r = ca.executar({"intent": "tocar", "busca": "sprinter", "plataforma": "spotify"})
        assert abertas == ["spotify:track:abc"] and "aperte o play" in r and "fora do VS Code" in r

    def test_detecta_access_denied_do_gdbus(self, monkeypatch):
        import subprocess
        class _R:
            returncode = 1
            stderr = "GDBus.Error:org.freedesktop.DBus.Error.AccessDenied: An AppArmor policy prevents this"
            stdout = ""
        monkeypatch.setattr(self.sp, "_bloqueado_apparmor", False)
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: _R())
        self.sp._gdbus("--dest", "x")
        assert self.sp.bloqueado_pelo_apparmor() is True


def test_escolhe_pelo_ranking_e_pela_parecenca():
    from services.spotify_control import _escolher
    itens = [{"name": "Sprinter", "artists": [{"name": "Dave"}], "uri": "a"},
             {"name": "BAND4BAND", "artists": [{"name": "Central Cee"}], "uri": "b"},
             {"name": "Sprinted for the Sun", "artists": [{"name": "RubyHoo"}], "uri": "c"}]
    assert _escolher("sprinted", itens, "track")["uri"] == "a"   # Whisper ouviu "sprinted"


@pytest.mark.parametrize("busca,genero", [("rock", True), ("música pra estudar", True), ("sertanejo", True),
                                          ("Coldplay", False), ("Uma Noite e Meia", False)])
def test_genero_vira_playlist(busca, genero):
    assert ca._eh_genero(busca) is genero


def test_nome_falado_curto():
    assert ca._nome_falado("SERTANEJO 2026 🍺 ATUALIZADO | MAIS TOCADAS | TOP") == "SERTANEJO 2026 ATUALIZADO"
    assert ca._nome_falado("Ruja o Leão - Ao Vivo") == "Ruja o Leão"


@pytest.mark.parametrize("msg,busca,plat", [
    ("Sexta-Feira, abre o Spotify e toca Sprinter", "sprinter", "spotify"),
    ("abre o spotify e coloca um rock", "rock", "spotify"),
    ("Sexta-Feira abre o YouTube e toca Coldplay", "coldplay", "youtube"),
    ("abre o Spotify e solta Ruja o Leão", "ruja o leão", "spotify"),
])
def test_abrir_e_tocar(msg, busca, plat):
    i = _e(msg)
    assert (i["intent"], i["busca"], i["plataforma"]) == ("tocar", busca, plat)


def test_abrir_spotify_e_tocar_musica_sem_nome_pergunta():
    assert _e("abrir Spotify e tocar música") == {"intent": "perguntar", "texto": "Qual música no Spotify, senhor?"}


# ── Rodada de testes com a voz real (28/11) ──────────────────────────────────

@pytest.mark.parametrize("msg,alvo", [
    ("Sexta-Feira, Abram, GitHub.", "github"),          # Whisper: "Abram"
    ("abra o Visual Studio", "visual studio"),
    ("abre a pasta de downloads", "pasta de downloads"),
    ("abre as configurações de wifi", "configuracoes de wifi"),
])
def test_abrir_variacoes_reais(msg, alvo):
    assert _e(msg) == {"intent": "abrir", "alvo": alvo}


class TestAbrirQualquerCoisa:
    @pytest.fixture(autouse=True)
    def _fx(self, monkeypatch):
        monkeypatch.delenv("JARVIS_NO_DESKTOP", raising=False)
        self.urls, self.spawned = [], []
        monkeypatch.setattr(ca, "_abrir_url", lambda u: self.urls.append(u) or True)
        monkeypatch.setattr(ca, "_spawn", lambda c: self.spawned.append(c) or True)
        monkeypatch.setattr(ca.shutil, "which", lambda c: "/usr/bin/" + c if c in ("gtk-launch", "gnome-control-center") else None)
        monkeypatch.setattr(ca, "_apps_instalados", lambda: [
            ("com.microsoft.VSCode", "visual studio code", "editor"),
            ("org.gnome.Terminal", "terminal", "shell")])

    def test_nome_parcial_acha_o_app(self):
        assert ca.executar({"intent": "abrir", "alvo": "visual studio"}) == "Abrindo visual studio, senhor."
        assert self.spawned == [["gtk-launch", "com.microsoft.VSCode"]]

    def test_site_conhecido(self):
        ca.executar({"intent": "abrir", "alvo": "github"})
        assert self.urls == ["https://github.com"]

    def test_desconhecido_nunca_recusa_pesquisa_no_navegador(self):
        r = ca.executar({"intent": "abrir", "alvo": "canva"})
        assert self.urls == ["https://www.google.com/search?q=canva"] and "pesquisa" in r

    def test_configuracoes(self):
        ca.executar({"intent": "abrir", "alvo": "configuracoes de wifi"})
        assert self.spawned == [["gnome-control-center", "wifi"]]


def test_volume_abreviado():
    assert _e("Sexta-Feira, Vol. 30.") == {"intent": "volume", "nivel": 30}


def test_proxima_musica():
    assert _e("Sexta-Feira, próxima música") == {"intent": "midia", "acao": "proxima"}


def test_nome_da_musica_errado_e_corrigido(monkeypatch):
    monkeypatch.delenv("JARVIS_NO_DESKTOP", raising=False)
    from services import spotify_control as sp
    monkeypatch.setattr(sp, "configurado", lambda: True)
    monkeypatch.setattr(sp, "instalado", lambda: True)
    catalogo = {"imagem de dragos": {"uri": "spotify:track:x", "nome": "Generalíssima", "artista": "Irmã Kelly"},
                "Imagine Dragons": {"uri": "spotify:track:y", "nome": "Believer", "artista": "Imagine Dragons"}}
    monkeypatch.setattr(sp, "buscar", lambda q, t: catalogo.get(q))
    tocadas = []
    monkeypatch.setattr(sp, "tocar_uri", lambda u: tocadas.append(u) or True)
    monkeypatch.setattr(ca, "_corrigir_nome_musica", lambda b: "Imagine Dragons")
    r = ca.executar({"intent": "tocar", "busca": "imagem de dragos", "plataforma": "spotify"})
    assert tocadas == ["spotify:track:y"] and "Believer" in r


@pytest.mark.parametrize("msg,intent", [
    ("Sexta-Feira, vai chover amanhã?", {"intent": "clima", "cidade": None, "dia": 1}),
    ("como está o tempo em Campinas", {"intent": "clima", "cidade": "campinas", "dia": 0}),
    ("quanto está o dólar hoje?", {"intent": "cotacao", "moedas": ["dolar"]}),
    ("cotação do euro e do bitcoin", {"intent": "cotacao", "moedas": ["euro", "bitcoin"]}),
    ("manda as manchetes", {"intent": "noticias", "tema": ""}),
    ("notícias de tecnologia", {"intent": "noticias", "tema": "tecnologia"}),
])
def test_info_tempo_real(msg, intent):
    assert _e(msg) == intent


@pytest.mark.parametrize("msg", ["toca Tempo Perdido", "quanto tempo falta pro natal", "o que é tempo real"])
def test_tempo_nao_vira_clima(msg):
    i = _e(msg)
    assert i is None or i["intent"] != "clima"


def test_clima_formata_para_voz(monkeypatch):
    from services import info_tempo_real as info
    def falso(url, ttl, **p):
        if "geocoding" in url:
            return {"results": [{"name": "Campinas", "latitude": -22.9, "longitude": -47.0}]}
        return {"current": {"temperature_2m": 25.4, "weather_code": 95},
                "daily": {"temperature_2m_max": [28.2, 27], "temperature_2m_min": [19.6, 18],
                          "precipitation_probability_max": [100, 40], "weather_code": [95, 3]}}
    monkeypatch.setattr(info, "_get", falso)
    assert info.clima("Campinas") == ("Em Campinas, agora faz 25 graus, trovoadas. "
                                      "Hoje a máxima é 28 e a mínima 20, com 100% de chance de chuva.")


# ── Desfazer ──────────────────────────────────────────────────────────────────

class TestDesfazer:
    @pytest.fixture(autouse=True)
    def _fx(self, monkeypatch):
        monkeypatch.delenv("JARVIS_NO_DESKTOP", raising=False)
        monkeypatch.setattr(ca, "_DESFAZER", None)
        self.runs, self.mpris = [], []
        monkeypatch.setattr(ca.shutil, "which", lambda c: "/usr/bin/" + c)

        class _R:
            stdout = "Volume: 0.40"
            returncode = 0
        monkeypatch.setattr(ca, "_run", lambda cmd, timeout=4.0: self.runs.append(cmd) or _R())
        monkeypatch.setattr(ca, "_mpris", lambda m: self.mpris.append(m) or True)

    def test_entende(self):
        assert _e("Sexta-Feira, desfaz") == {"intent": "desfazer"}
        assert _e("volta como estava") == {"intent": "desfazer"}

    def test_desfaz_volume(self):
        ca.executar({"intent": "volume", "nivel": 80})
        assert ca.executar({"intent": "desfazer"}) == "Desfeito: volume de volta a 40%."
        assert ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "0.40"] in self.runs

    def test_desfaz_pausa(self):
        ca.executar({"intent": "midia", "acao": "pausar"})
        ca.executar({"intent": "desfazer"})
        assert self.mpris == ["Pause", "Play"]

    def test_desfaz_lembrete(self):
        import time
        ca.executar({"intent": "lembrete_criar", "texto": "beber água", "quando": time.time() + 600})
        assert ca.executar({"intent": "desfazer"}) == "Desfeito: cancelei o lembrete de beber água."

    def test_nada_para_desfazer(self, monkeypatch):
        from services import lembretes
        monkeypatch.setattr(lembretes, "ultimo_id", None)
        assert ca.executar({"intent": "desfazer"}) == "Não há nada para desfazer, senhor."


# Prova de 28/11: "por que o ceu e azul" tocou "Azul" no Spotify.
@pytest.mark.parametrize("msg", ["por que o céu é azul", "porque a água é molhada", "como toca violão",
                                 "qual música está tocando", "quanto custa um violão"])
def test_pergunta_nunca_vira_ordem_de_tocar(msg):
    i = ca.entender(msg, usar_llm=False)
    assert not i or i["intent"] != "tocar"


@pytest.mark.parametrize("msg,busca", [("põe Imagine Dragons", "imagine dragons"), ("por uma música do Queen", "queen")])
def test_verbo_por_continua_tocando(msg, busca):
    i = ca.entender(msg, usar_llm=False)
    assert i["intent"] == "tocar" and i["busca"] == busca


@pytest.mark.parametrize("msg", ["o que você consegue fazer", "o que você consegue fazer com sites",
                                 "você sabe criar sites?", "quais são seus comandos"])
def test_pergunta_sobre_capacidades_tem_resposta_certa(msg):
    i = ca.entender(msg, usar_llm=False)
    assert i and i["intent"] == "ajuda"
    assert "não posso" not in ca.executar(i)
