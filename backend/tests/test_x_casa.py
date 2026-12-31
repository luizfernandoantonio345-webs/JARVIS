"""Casa inteligente com um Home Assistant falso: so diz que fez o que o estado confirma."""
import json
import logging
import time

import pytest
import requests

import extras
from extras import casa
from extras._casa import aparelhos as ap, fala as fl, ha
from services import agir, chat_service as cs, command_agent as ca, ferramentas as fx

TOKEN = "tokenDeTeste.abc-123"
URL = "http://casa.local:8123"


class Resposta:
    def __init__(self, corpo, codigo=200, cab=None):
        self.corpo, self.status_code, self.headers = corpo, codigo, cab or {}
        self.text = corpo if isinstance(corpo, str) else json.dumps(corpo)

    def json(self):
        return json.loads(self.text)


class HA:
    """Guarda o estado e obedece, como o de verdade."""

    def __init__(self):
        self.chamadas, self.pedidos, self.mortos, self.falha = [], [], set(), None
        self.e = {}
        cor = {"supported_color_modes": ["hs", "color_temp"], "min_color_temp_kelvin": 2200, "max_color_temp_kelvin": 6500}
        self.por("light.sala", "Luz da sala", "off", **cor)
        self.por("light.abajur", "Abajur", "on", brightness=255, supported_color_modes=["brightness"])
        self.por("light.quarto", "Luz do quarto", "on", brightness=128, color_mode="hs", rgb_color=[255, 0, 0], **cor)
        self.por("light.coz1", "Luz da cozinha teto", "off", supported_color_modes=["onoff"])
        self.por("light.coz2", "Luz da cozinha bancada", "off", supported_color_modes=["onoff"])
        self.por("light.varanda", "Luz da varanda", "unavailable")
        self.por("switch.cafe", "Cafeteira", "off", device_class="outlet")
        self.por("switch.geladeira", "Tomada da geladeira", "on", device_class="outlet")
        self.por("switch.gas", "Gás do fogão", "off")
        self.por("media_player.tv", "TV da sala", "on", device_class="tv", volume_level=0.3, is_volume_muted=False, supported_features=4 | 8 | 128 | 256)
        self.por("climate.quarto", "Ar condicionado", "off", hvac_modes=["off", "cool", "heat"], temperature=24, current_temperature=27.5, min_temp=16, max_temp=30)
        self.por("sensor.t_sala", "Sensor da sala", "25.4", device_class="temperature")
        self.por("lock.porta", "Porta da frente", "locked")
        self.por("cover.portao", "Portão da garagem", "closed", device_class="garage")
        self.por("cover.cortina", "Cortina da sala", "open", device_class="curtain")
        self.por("alarm_control_panel.casa", "Alarme", "armed_away")
        self.por("scene.cinema", "Cinema", "unknown", entity_id=["light.sala", "light.abajur"])
        self.por("scene.saida", "Saída", "unknown", entity_id=["light.sala", "lock.porta"])
        self.comodos = [["light.abajur", "Quarto"], ["climate.quarto", "Quarto"], ["light.sala", "Sala"], ["media_player.tv", "Sala"]]

    def por(self, i, nome, estado, **a):
        self.e[i] = {"entity_id": i, "state": estado, "attributes": {"friendly_name": nome, **a}}

    def __getitem__(self, i):
        return self.e[i]["state"]

    def request(self, metodo, url, json=None, headers=None, timeout=None, allow_redirects=True):
        assert allow_redirects is False and timeout
        self.pedidos.append((metodo, url, headers["Authorization"]))
        if self.falha is not None:
            if isinstance(self.falha, Exception):
                raise self.falha
            return self.falha
        cam = url.split("/api/")[1]
        if cam == "states":
            return Resposta(list(self.e.values()))
        if cam == "template":
            return Resposta(__import__("json").dumps(self.comodos))
        _, dom, serv = cam.split("/")
        self.chamadas.append((dom, serv, json))
        for i in json["entity_id"]:
            if i not in self.mortos:
                self.obedecer(self.e[i], serv, json)
        return Resposta([])

    def obedecer(self, e, serv, d):
        a = e["attributes"]
        novo = {"turn_on": "on", "turn_off": "off", "lock": "locked", "unlock": "unlocked", "open_cover": "opening", "close_cover": "closed",
                "alarm_disarm": "disarmed", "set_hvac_mode": d.get("hvac_mode")}.get(serv)
        if e["entity_id"].startswith("scene."):
            self.e["light.sala"]["state"], novo = "on", "2026-12-30T20:00:00"
        e["state"] = novo or e["state"]
        if "brightness_pct" in d:
            a["brightness"] = round(d["brightness_pct"] * 2.55)
        for k in ("rgb_color", "color_temp_kelvin", "brightness", "temperature", "volume_level", "is_volume_muted"):
            if k in d:
                a[k] = d[k]


@pytest.fixture
def limpo(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_EXTRAS_DIR", str(tmp_path))
    monkeypatch.delenv("JARVIS_CASA_URL", raising=False)
    monkeypatch.delenv("JARVIS_CASA_TOKEN", raising=False)
    monkeypatch.setattr(ha, "_nomes", None)
    monkeypatch.setattr(ha, "_comodos", (0.0, "", {}))
    monkeypatch.setattr(ap, "INTERVALO", 0)
    monkeypatch.setattr(ap, "PRAZO_LONGO", 0.02)
    monkeypatch.setattr(ap, "PRAZO", {})
    for d in (casa._fila, casa._ultimo, casa._espera, casa._repetida, casa._ditos, casa._prontos, casa._protegidos, agir._pendentes):
        d.clear()
    ca._DESFAZER = None
    # nada daqui pode chegar ao PC, ao Spotify ou ao modelo
    monkeypatch.setattr(ca, "executar", lambda i: ca._x_desfazer(i) if i["intent"] == "desfazer" else f"PC:{i}")
    monkeypatch.setattr(ca, "_nlu_llm", lambda t: None)
    monkeypatch.setattr(agir, "_turno", lambda *a: {"content": ""})
    monkeypatch.setattr(cs, "process_message_stream", lambda m, s: iter([{"type": "token", "content": "MODELO"}, {"type": "done"}]))
    yield
    ca._DESFAZER = None


@pytest.fixture
def h(limpo, monkeypatch):
    monkeypatch.setenv("JARVIS_CASA_URL", URL)
    monkeypatch.setenv("JARVIS_CASA_TOKEN", TOKEN)
    falso = HA()
    monkeypatch.setattr(requests.Session, "request", lambda self, *a, **k: falso.request(*a, **k))
    ap.ler()
    falso.pedidos.clear()
    return falso


def diz(frase, sessao="s1"):
    return cs.coletar(cs.responder(frase, sessao))["response"]


# ── Sem configurar ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("frase", ["acende a luz da sala", "Sexta-Feira, liga a luz da sala por favor", "aumenta o volume da TV", "abre o portão",
                                   "coloca o ar em 22 graus", "quantos graus está no quarto?", "ativa a cena cinema", "acende a lâmpada do escritório"])
def test_sem_configurar_explica(limpo, frase):
    r = diz(frase)
    assert "falta ligar o Home Assistant" in r and "JARVIS_CASA_URL" in r


COMUNS = ["aumenta o volume", "abaixa o som", "volume em 30", "toca luz da sala do Tim Maia", "coloca uma música", "liga para a mãe",
          "abre o spotify", "abre o youtube", "aumenta o brilho", "desliga o computador", "desliga o alarme", "liga o alarme às 7",
          "me lembra de pagar a conta de luz amanhã às 9h", "me lembra de apagar a luz da sala às 22h", "qual a temperatura em São Paulo?",
          "quantos graus está lá fora?", "o que é uma tomada?", "como funciona o ar condicionado?", "fecha a porta 8080", "a porta 5432 está aberta?",
          "abre a janela", "coloca em 50%", "desliga o wifi", "apaga o arquivo da sala", "liga o modo escuro", "qual a velocidade da luz?",
          "não apaga a luz da sala", "vou ali e depois apagar a luz da sala", "muda a cor do botão para azul", "deixa o site mais claro",
          "quais aparelhos usam bluetooth?", "o servidor está ligado?", "toca música", "pausa", "que horas são?", "desfaz"]


@pytest.mark.parametrize("frase", COMUNS)
def test_frase_comum_nao_e_da_casa(h, frase, monkeypatch):
    assert casa._entender(frase) is None and casa.traduzir(frase, "s1") is None and casa.direto(frase, "s1") is None
    monkeypatch.delenv("JARVIS_CASA_URL")
    assert casa.direto(frase, "s1") is None
    assert not h.pedidos


def test_apaga_tudo_sem_casa_nao_e_comigo(limpo):
    assert casa.direto("apaga tudo", "s1") is None


def test_rapido_e_sem_rede(h):
    t0 = time.perf_counter()
    for f in COMUNS + ["me explica " + "a luz da sala e " * 11]:
        casa.traduzir(f, "s1")
        casa.direto(f, "s1")
    assert (time.perf_counter() - t0) / (len(COMUNS) + 1) < 0.02 and not h.pedidos


# ── Fazer e conferir ─────────────────────────────────────────────────────────

def test_acende_confere_e_desfaz(h):
    assert diz("Sexta-Feira, acende a luz da sala").startswith("Acendi a luz da sala, senhor.")
    assert h["light.sala"] == "on"
    assert "já estava acesa" in diz("liga a luz da sala") and len(h.chamadas) == 1
    assert diz("desfaz").startswith("Desfeito") and h["light.sala"] == "off"


def test_nao_confirma_nao_diz_que_fez(h):
    h.mortos.add("light.sala")
    r = diz("acende a luz da sala")
    assert "não confirmou" in r and "continua apagada" in r and "Acendi" not in r
    assert "Desfeito" not in diz("desfaz")


def test_sem_conexao(h):
    assert "sem conexão" in diz("acende a luz da varanda") and not h.chamadas


def test_brilho_cor_e_volta(h):
    assert "30%" in diz("deixa a luz do quarto em trinta por cento") and h.e["light.quarto"]["attributes"]["brightness"] == 76
    assert "azul" in diz("deixa a luz do quarto azul") and h.e["light.quarto"]["attributes"]["rgb_color"] == [0, 0, 255]
    diz("desfaz")
    diz("desfaz")
    a = h.e["light.quarto"]["attributes"]
    assert a["rgb_color"] == [255, 0, 0] and a["brightness"] == 128
    assert "não muda de cor" in diz("deixa o abajur vermelho")
    assert "não regula o brilho" in diz("luz da cozinha teto em 40%")
    assert "branco quente" in diz("coloca a luz da sala em branco quente") and h.e["light.sala"]["attributes"]["color_temp_kelvin"] == 2700
    assert "80%" in diz("diminui o abajur")


def test_ar(h):
    assert "22 graus" in diz("coloca o ar em 22 graus")
    assert h["climate.quarto"] == "cool" and h.e["climate.quarto"]["attributes"]["temperature"] == 22
    assert "21 graus" in diz("deixa o ar mais frio")
    assert "só vai de 16 a 30" in diz("ar condicionado em 40 graus")
    assert "Desliguei o ar" in diz("desliga o ar do quarto")
    for _ in range(3):
        diz("desfaz")
    assert h["climate.quarto"] == "off"


def test_tv_nao_e_o_pc(h):
    assert "volume da TV da sala em 40" in diz("aumenta o volume da TV") and h.e["media_player.tv"]["attributes"]["volume_level"] == 0.4
    assert diz("aumenta o volume").startswith("PC:")
    assert "em 15" in diz("volume da televisão em 15")
    assert "Tirei o som da TV" in diz("deixa a TV muda")
    assert "Desliguei a TV" in diz("desliga a TV")
    assert "está desligada" in diz("aumenta o volume da TV")


def test_cena_volta_as_luzes(h):
    assert "cena Cinema" in diz("ativa a cena cinema") and h["light.sala"] == "on"
    assert "Desfeito" in diz("desfaz") and h["light.sala"] == "off"
    assert "Não achei" in diz("ativa a cena praia")


def test_tudo(h):
    r = diz("apaga tudo")
    assert h["light.abajur"] == h["light.quarto"] == "off" and h["media_player.tv"] == "on" and "varanda está sem conexão" in r
    assert "TV" in diz("desliga tudo") and h["media_player.tv"] == "off" and h["switch.geladeira"] == "on"


def test_apagar_o_comodo_nao_desliga_a_tv(h):
    diz("acende a sala")
    assert h["light.sala"] == "on"
    assert "Apaguei a luz da sala" in diz("apaga a sala") and h["media_player.tv"] == "on"


def test_varios_num_pedido(h):
    r = diz("acende a luz da sala e do quarto e liga a cafeteira")
    assert "luz da sala" in r and "cafeteira" in r and h["light.sala"] == h["switch.cafe"] == "on"
    r = diz("apaga a luz da sala e toca Tim Maia")
    assert h["light.sala"] == "off" and "peça em seguida: “toca Tim Maia”" in r


# ── Perguntas ────────────────────────────────────────────────────────────────

def test_perguntas(h):
    r = diz("quais luzes estão acesas?")
    assert r.startswith("Estão acesas, senhor: Abajur e Luz do quarto.") and "Luz da varanda" in r
    assert diz("quantos graus está no quarto?") == "27,5 graus, senhor."
    assert diz("qual a temperatura da sala?") == "25,4 graus, senhor."
    assert "Não tenho sensor" in diz("quantos graus está na cozinha?")
    assert diz("a porta da frente está trancada?") == "A porta da frente está trancada, senhor."
    assert "aparelhos, senhor" in diz("quais aparelhos da casa você controla?")
    assert not h.chamadas


# ── Qual? ────────────────────────────────────────────────────────────────────

def test_ambiguo_pergunta(h):
    r = diz("acende a luz da cozinha")
    assert r.startswith("Qual, senhor") and "teto" in r and "bancada" in r and not h.chamadas
    assert "bancada" in diz("a da bancada") and h["light.coz2"] == "on" and h["light.coz1"] == "off"
    diz("acende a luz da cozinha")
    assert "Tudo bem" in diz("deixa pra lá") and h["light.coz1"] == "off"
    diz("acende a luz da cozinha")
    assert diz("aumenta o volume").startswith("PC:")
    assert h["light.coz1"] == "off" and diz("teto") == "MODELO"        # mudou de assunto: a pergunta morreu
    assert diz("acende as luzes da cozinha") and h["light.coz1"] == "on"


# ── Perigosos ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("frase,quem,depois", [
    ("destranca a porta da frente", "lock.porta", "unlocked"), ("abre o portão", "cover.portao", "opening"),
    ("desarma o alarme", "alarm_control_panel.casa", "disarmed"), ("liga o gás do fogão", "switch.gas", "on"),
    ("ativa a cena saída", "scene.saida", "2026-12-30T20:00:00")])
def test_perigoso_so_com_sim(h, frase, quem, depois):
    antes = h[quem]
    assert diz(frase).startswith("Posso ") and h[quem] == antes and not h.chamadas
    assert "não fiz nada" in diz("não") and h[quem] == antes
    diz(frase)
    diz("que horas são?")
    diz("sim")
    assert h[quem] == antes                                             # o "sim" de depois nao vale
    diz(frase)
    r = diz("sim")
    assert h[quem] == depois and "senhor" in r
    n = len(h.chamadas)
    diz("sim")
    diz("desfaz")
    assert len(h.chamadas) == n                                         # uso unico, e desfazer nao reabre


def test_rotina_e_modelo_nao_abrem(h):
    casa._ditos["s1"] = (time.time(), "abre o portão e destranca a porta da frente")
    for ordem in ("abre o portão", "destranca a porta da frente"):
        r = fx.executar("controlar_casa", {"ordem": ordem})
        assert not r.ok and "seu sim" in r.texto
    assert not fx.executar("casa_protegida", {"o_que": "abrir", "pedido": "0"}).ok
    assert not fx.executar("mexer_na_casa", {"o_que": "abrir Portão da garagem"}).ok
    assert not h.chamadas and casa.sensivel("abre o portão") and not casa.sensivel("fecha a cortina")
    assert not {"casa_protegida", "mexer_na_casa"} & {f.nome for f in fx.especiais("abre o portão e acende a luz")}


def test_tomadas_em_massa_pedem_sim(h):
    assert "Posso desligar" in diz("desliga todas as tomadas") and h["switch.geladeira"] == "on"


# ── O modelo ─────────────────────────────────────────────────────────────────

def test_ferramenta_do_modelo_so_o_que_foi_dito(h):
    casa._ditos["s1"] = (time.time(), "será que dá pra acender a luz da sala pra mim ler")
    assert fx.executar("controlar_casa", {"ordem": "acende a luz da sala"}).ok and h["light.sala"] == "on"
    assert not fx.executar("controlar_casa", {"ordem": "liga a TV"}).ok
    casa._ditos["s1"] = (time.time(), "apaga a luz da sala quando eu sair")
    assert "agendada" in fx.executar("controlar_casa", {"ordem": "apaga a luz da sala"}).texto and h["light.sala"] == "on"


def test_agendar_nao_faz_agora(h):
    for f in ("apaga a luz do quarto às 22h", "desliga o abajur em 10 minutos"):
        assert "não mexi em nada" in diz(f)
    assert not h.chamadas


def test_prova_nao_mexe(h):
    assert "não mexo" in diz("acende a luz da sala", "prova-1") and not h.pedidos


def test_de_novo_pelo_socket(h):
    assert extras.traduzir("acende a luz da cozinha", "s1") == casa.FRASE
    casa.responder(casa.FRASE, "s1")
    assert casa.traduzir("a do teto", "s1") == casa.traduzir("a do teto", "s1") == casa.FRASE
    assert "teto" in casa.responder(casa.FRASE, "s1")[0]


# ── Rede e segredo ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("url", ["ftp://casa.local", "casa.local:8123", "http://", "http://u:s@casa.local", "http://casa.local?x=1", "http://casa.local:abc",
                                 "http://exemplo.com:8123", "javascript:alert(1)", "http://casa.local\\@mau.com"])
def test_url_ruim(h, monkeypatch, url):
    monkeypatch.setenv("JARVIS_CASA_URL", url)
    assert "JARVIS_CASA_URL" in diz("acende a luz da sala") and not h.pedidos


@pytest.mark.parametrize("url,certa", [("http://192.168.0.10:8123/", "http://192.168.0.10:8123"), ("https://casa.exemplo.com/api/", "https://casa.exemplo.com"),
                                       ("http://100.101.1.2:8123", "http://100.101.1.2:8123"), ("http://[::1]:8123", "http://[::1]:8123")])
def test_url_boa(limpo, monkeypatch, url, certa):
    monkeypatch.setenv("JARVIS_CASA_URL", url)
    assert ha.endereco() == certa


@pytest.mark.parametrize("falha,dito", [
    (Resposta("", 302, {"Location": "http://mau.com/api/states"}), "outro endereço"), (Resposta("", 401), "recusou o token"), (Resposta("", 500), "erro 500"),
    (Resposta("<html>roteador</html>"), "não parece ser o Home Assistant"), (requests.ConnectionError(f"Bearer {TOKEN}"), "Não consegui falar"),
    (requests.exceptions.SSLError("x"), "certificado"), (requests.ReadTimeout("x"), "demorou")])
def test_falhas_da_rede(h, falha, dito, caplog):
    caplog.set_level(logging.DEBUG)
    h.falha = falha
    r = diz("acende a luz da sala")
    assert dito in r and TOKEN not in r and TOKEN not in caplog.text
    assert all(u.startswith(URL + "/api/") and c == f"Bearer {TOKEN}" for _, u, c in h.pedidos)


def test_token_ruim_e_segredo_fora_do_disco(h, tmp_path, monkeypatch, caplog):
    diz("acende a luz da sala")
    assert all(TOKEN.encode() not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    monkeypatch.setenv("JARVIS_CASA_TOKEN", "abc\ndefghijkl")
    assert "JARVIS_CASA_TOKEN" in diz("apaga a luz da sala") and "defghijkl" not in caplog.text


def test_sem_comodos_ainda_funciona(h, monkeypatch):
    monkeypatch.setattr(ha, "_comodos", (0.0, "", {}))
    original = h.request
    monkeypatch.setattr(h, "request", lambda m, u, **k: Resposta("", 401) if u.endswith("template") else original(m, u, **k))
    assert diz("acende a luz da sala").startswith("Acendi a luz da sala, senhor.")


def test_nomes_guardados_no_disco(h, monkeypatch):
    monkeypatch.setattr(ha, "_nomes", None)
    assert casa._entender("liga a cafeteira") and fl.palavras("Lâmpadas do escritório") == {"luz", "escritorio"}
    ha._arquivo().write_text("lixo", encoding="utf-8")
    monkeypatch.setattr(ha, "_nomes", None)
    assert ha.nomes() == []
