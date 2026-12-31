"""Fase 4 da v6: globo (fontes, privacidade, cache stale-while-revalidate, API, voz)."""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import config
import features
from features import commands, http
from features.http import SourceUnavailable

QUAKES = {"features": [
    {"properties": {"mag": 6.1, "place": "Perto de Lima", "time": 1700000000000, "url": "https://usgs/x", "tsunami": 1},
     "geometry": {"coordinates": [-77.0, -12.0, 30.0]}},
    {"properties": {"mag": 4.2, "place": "Chile", "time": 1700000000000}, "geometry": {"coordinates": [-70, -30, 10]}},
    {"properties": {"mag": None}, "geometry": {"coordinates": [0, 0, 0]}},
]}
FIRMS_CSV = ("latitude,longitude,bright_ti4,frp\n-10.01,-50.02,330,12.5\n-10.10,-50.10,331,3.0\n"
             "-3.0,-60.0,300,1.0\n")
RSS = """<?xml version="1.0"?><rss xmlns:gdacs="http://www.gdacs.org" xmlns:georss="http://www.georss.org/georss">
<channel><item><title>Red flood in Brazil</title><link>https://gdacs.org/r?1</link>
<gdacs:eventtype>FL</gdacs:eventtype><gdacs:alertlevel>Red</gdacs:alertlevel><gdacs:country>Brazil</gdacs:country>
<gdacs:fromdate>Wed, 09 Dec 2026 14:49:05 GMT</gdacs:fromdate><gdacs:iscurrent>true</gdacs:iscurrent>
<georss:point>-30.0 -51.2</georss:point><gdacs:severity unit="" value="3">Severe</gdacs:severity></item>
<item><title>sem ponto</title></item></channel></rss>"""
OPENSKY = {"states": [
    ["e80241", "LAE2512 ", "Chile", 1, 1, -47.1, -22.9, 1196.3, False, 117.4, 286.3],
    ["abc123", "PPXYZ   ", "Brazil", 1, 1, -46.0, -23.0, 900.0, False, 60.0, 90.0],    # particular
    ["def456", "TAM3054 ", "Brazil", 1, 1, -46.6, -23.6, 0.0, True, 0.0, 0.0],       # no solo
]}
TLE = ("ISS (ZARYA)\n1 25544U 98067A   26343.90563013  .00007536  00000+0  14076-3 0  9996\n"
       "2 25544  51.6298 150.4438 0007256 113.1141 247.0613 15.49811391598995\n")
RADIO = [{"name": "Rádio Boa", "geo_lat": -8.05, "geo_long": -34.9, "url_resolved": "https://stream/boa",
          "clickcount": 10, "country": "Brazil", "tags": "mpb"},
         {"name": "Ruim", "geo_lat": 1, "geo_long": 1, "url_resolved": "javascript:alert(1)"}]


@pytest.fixture
def globe(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "db" / "v6.db"))
    for name in features.FLAGS:
        monkeypatch.delenv(f"FEATURE_{name.upper()}", raising=False)
        monkeypatch.delenv(f"JARVIS_FEATURE_{name.upper()}", raising=False)
    for env in ("FIRMS_MAP_KEY", "MAPILLARY_TOKEN", "WINDY_WEBCAMS_KEY", "OPENSKY_CLIENT_ID", "OPENSKY_CLIENT_SECRET"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("FEATURE_GLOBE", "true")
    config._config = None
    import globe.api  # noqa: F401
    from globe import cache
    cache.clear()
    calls: list[dict] = []

    async def fake(method, url, **kw):
        calls.append({"method": method, "url": url, **kw})
        if "earthquake.usgs.gov" in url:
            return QUAKES
        if "firms.modaps" in url:
            return FIRMS_CSV
        if "gdacs" in url:
            return RSS
        if "opensky" in url:
            return OPENSKY
        if "celestrak" in url:
            return TLE
        if "radio-browser" in url:
            return RADIO
        if "open-meteo" in url:
            return [{"current": {"temperature_2m": 20 + i, "weather_code": 61}} for i in range(60)]
        if "overpass" in url:
            return {"elements": [{"lat": -8.0, "lon": -34.9, "tags": {"name": "Hospital X", "phone": "123"}},
                                 {"center": {"lat": -8.1, "lon": -34.8}, "tags": {}}]}
        if "nominatim" in url:
            return [{"lat": "38.72", "lon": "-9.14", "display_name": "Lisboa, Portugal", "importance": 0.9}]
        if "viacep" in url:
            return {"cep": "01001-000", "logradouro": "Praça da Sé", "bairro": "Sé", "localidade": "São Paulo",
                    "uf": "SP"}
        raise SourceUnavailable("url inesperada no teste")

    monkeypatch.setattr(http, "request", fake)
    yield calls
    config._config = None
    cache.clear()


def load(layer, params=None):
    from globe import layers
    return asyncio.run(layers.load(layer, params or {}))


# ── fontes ───────────────────────────────────────────────────────────────────

def test_terremotos(globe):
    r = load("earthquakes", {"min_mag": "5"})
    assert r["status"] == "ok" and r["count"] == 1
    q = r["items"][0]
    assert (q["lat"], q["lon"], q["value"]) == (-12.0, -77.0, 6.1) and q["info"]["tsunami"] is True
    assert "4.5_day" in globe[0]["url"]                          # feed certo para a magnitude
    assert "all_week" in (load("earthquakes", {"period": "week", "min_mag": "1"}) and globe[-1]["url"])


def test_incendios_precisam_de_chave_e_sao_agregados(globe, monkeypatch):
    r = load("fires")
    assert r["status"] == "needs_key" and "FIRMS_MAP_KEY" in r["message"] and not globe
    monkeypatch.setenv("FIRMS_MAP_KEY", "segredo-firms-123")
    r = load("fires")
    assert r["status"] == "ok" and r["count"] == 2              # 3 focos -> 2 celulas de 0,5 grau
    top = r["items"][0]
    assert top["info"]["focos"] == 2 and top["info"]["potencia_max_mw"] == 12.5
    assert "segredo-firms-123" not in json.dumps(r)              # chave nunca vai para a resposta


def test_desastres_rss_e_xml_com_dtd_recusado(globe, monkeypatch):
    r = load("disasters")
    assert r["count"] == 1 and r["items"][0]["info"]["tipo"] == "Enchente" and r["items"][0]["value"] == 3
    from globe import cache, sources
    cache.clear()

    async def evil(method, url, **kw):
        return '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss>&a;</rss>'
    monkeypatch.setattr(http, "request", evil)
    assert load("disasters")["status"] == "unavailable"
    with pytest.raises(SourceUnavailable):
        sources._safe_xml("<!DOCTYPE x><x/>")


def test_voos_sem_identificar_aeronave(globe):
    r = load("flights")
    assert r["count"] == 2                                        # o que esta no solo sai
    dump = json.dumps(r)
    assert "e80241" not in dump and "abc123" not in dump          # sem icao24
    assert "PPXYZ" not in dump                                    # callsign particular some
    assert {i["info"]["voo"] for i in r["items"]} == {"LAE2512", None}


def test_satelites_clima_radios(globe):
    s = load("satellites")["items"][0]
    assert s["label"] == "ISS (ZARYA)" and s["tle"][0].startswith("1 25544") and s["info"]["norad"] == "25544"
    w = load("weather")
    assert w["count"] > 30 and w["items"][0]["info"]["condicao"] == "chuva fraca"   # tabela do info_tempo_real
    rd = load("radio")
    assert rd["count"] == 1 and rd["items"][0]["info"]["stream"] == "https://stream/boa"


def test_lugares_proximos_validam_parametros(globe):
    from globe import layers
    with pytest.raises(ValueError, match="lat e lon"):
        load("poi")
    with pytest.raises(ValueError):
        load("poi", {"lat": "91", "lon": "0"})
    with pytest.raises(ValueError):
        load("poi", {"lat": "-8", "lon": "-34", "type": "bank"})
    r = load("poi", {"lat": "-8.05", "lon": "-34.9", "type": "hospital", "radius": "99999"})
    assert r["count"] == 2 and r["items"][0]["info"]["telefone"] == "123"
    q = globe[-1]["data"]["data"]
    assert 'around:5000,-8.05000,-34.90000' in q and '"amenity"="hospital"' in q   # raio limitado
    assert layers.LAYERS["streetview"].chave == "MAPILLARY_TOKEN"


# ── cache ────────────────────────────────────────────────────────────────────

def test_cache_fresco_nao_refaz_a_chamada(globe):
    load("earthquakes")
    n = len(globe)
    load("earthquakes")
    assert len(globe) == n


def test_fonte_lenta_vira_carregando_e_chega_depois(globe, monkeypatch):
    from globe import cache, layers
    monkeypatch.setattr(cache, "FAST_TIMEOUT_S", 0.05)

    async def slow(method, url, **kw):
        await asyncio.sleep(0.2)
        return RSS

    monkeypatch.setattr(http, "request", slow)

    async def run():
        first = await layers.load("disasters")
        await asyncio.sleep(0.3)
        return first, await layers.load("disasters")

    first, second = asyncio.run(run())
    assert first["status"] == "loading" and second["status"] == "ok" and second["count"] == 1


def test_dado_vencido_e_servido_enquanto_renova(globe, monkeypatch):
    from globe import cache

    async def run():
        v1 = await cache.swr("k", 0.05, lambda t: asyncio.sleep(0, result="v1"))
        await asyncio.sleep(0.1)
        v2 = await cache.swr("k", 0.05, lambda t: asyncio.sleep(0, result="v2"))
        await asyncio.sleep(0.01)
        v3 = await cache.swr("k", 10, lambda t: asyncio.sleep(0, result="v3"))
        return v1, v2, v3

    v1, v2, v3 = asyncio.run(run())
    assert (v1[0], v1[2]) == ("v1", False) and (v2[0], v2[2]) == ("v1", True) and v3[0] == "v2"


def test_falha_da_fonte_e_silenciosa(globe, monkeypatch):
    async def down(method, url, **kw):
        raise SourceUnavailable("earthquake.usgs.gov: timeout")
    monkeypatch.setattr(http, "request", down)
    r = load("earthquakes")
    assert r["status"] == "unavailable" and r["items"] == [] and "USGS" in r["message"]


def test_throttle_respeita_intervalo(globe):
    from globe import cache

    async def run():
        t0 = time.perf_counter()
        await cache.throttle("teste.local", 0.15)
        await cache.throttle("teste.local", 0.15)
        return time.perf_counter() - t0

    assert asyncio.run(run()) >= 0.14


# ── API ──────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(globe):
    from globe.api import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_api(client):
    cat = {c["id"]: c for c in client.get("/api/globe/layers").json()["layers"]}
    assert len(cat) == 10 and not cat["fires"]["disponivel"] and cat["earthquakes"]["disponivel"]
    assert client.get("/api/globe/earthquakes?min_mag=5").json()["count"] == 1
    assert client.get("/api/globe/earthquakes?min_mag=abc").status_code == 422
    assert client.get("/api/globe/nada").status_code == 404
    assert client.get("/api/globe/poi").status_code == 422
    assert client.get("/api/globe/cep/123").status_code == 422
    cep = client.get("/api/globe/cep/01001-000").json()
    assert cep["endereco"].startswith("Praça da Sé") and cep["local"]["lat"] == 38.72
    assert client.get("/api/globe/geocode?q=Lisboa").json()["items"][0]["label"] == "Lisboa, Portugal"
    assert client.get("/api/globe/weather").json()["count"] > 30        # a camada, nao a previsao
    fc = client.get("/api/globe/forecast?lat=-8.05&lon=-34.9")
    assert fc.status_code in (200, 503)
    assert client.get("/api/globe/forecast?lat=99&lon=0").status_code == 422


# ── voz e ferramentas ────────────────────────────────────────────────────────

def test_voz_terremotos(globe):
    r = commands.interceptar("Sexta-Feira, mostra terremotos acima de 5")
    assert r.comando == "globo_terremotos"
    assert r.texto.startswith("1 terremoto de magnitude 5 ou mais nas últimas 24 horas. O maior foi de 6,1")
    assert r.ui["page"] == "globe" and r.ui["layers"] == {"earthquakes": {"min_mag": "5.0", "period": "day"}}
    assert r.ui["focus"] == {"lat": -12.0, "lon": -77.0}


@pytest.mark.parametrize("frase,nome", [
    ("mostrar queimadas", "globo_fires"), ("mostra os voos", "globo_flights"),
    ("mostrar satélites", "globo_satellites"), ("mostrar o clima no mundo", "globo_weather"),
    ("mostrar rádios do mundo", "globo_radio"), ("abrir o globo", "globo_abrir"),
    ("mostrar no globo Lisboa", "globo_lugar"), ("onde fica Lisboa no mapa", "globo_lugar"),
    ("mostrar cep 01001-000", "globo_cep"), ("mostrar desastres", "globo_disasters"),
])
def test_voz_camadas(globe, frase, nome):
    r = commands.interceptar(frase)
    assert r is not None and r.comando == nome, frase


def test_voz_lugar_foca_no_globo(globe):
    r = commands.interceptar("mostrar no globo Lisboa")
    assert r.ui["focus"]["lat"] == 38.72 and r.texto.startswith("Lisboa:")


def test_frases_da_v5_nao_sao_capturadas(globe):
    for frase in ("mostrar mapa", "mostrar dados", "modo alerta", "qual o clima em Recife?",
                  "onde fica o arquivo main.py"):
        assert commands.interceptar(frase) is None, frase


def test_todo_exemplo_casa_com_o_proprio_comando(globe):
    import pc_health.api  # noqa: F401
    import productivity.api  # noqa: F401
    for c in commands.registrados():
        for ex in c.exemplos:
            assert any(p.fullmatch(commands.normalizar(ex)) for p in c.padroes), (c.nome, ex)
            assert commands.colide_com_v5(ex) is None, (c.nome, ex)


def test_ferramentas(globe):
    from core.tool_registry import get_tool
    t = get_tool("globe_layer")
    assert t.read_only and get_tool("geocode_place").read_only
    out = json.loads(t.handler(layer="earthquakes", min_mag=5))
    assert out["count"] == 1 and out["top"][0]["magnitude"] == 6.1
    assert t.handler(layer="xyz").startswith("ERRO")
