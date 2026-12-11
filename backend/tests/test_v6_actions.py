"""Fase 7 da v6: atalhos (POST /api/actions/{nome}) e widget de clima."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import config
import features
from features.http import SourceUnavailable

GEO = {"results": [{"name": "Recife", "admin1": "Pernambuco", "country": "Brasil", "latitude": -8.05389,
                    "longitude": -34.88111}]}
METEO = {"timezone": "America/Recife",
         "current": {"time": "2026-12-10T14:00", "temperature_2m": 29.4, "apparent_temperature": 32.1,
                     "weather_code": 2, "wind_speed_10m": 18.2, "relative_humidity_2m": 66, "is_day": 1},
         "daily": {"time": ["2026-12-10"], "temperature_2m_max": [31], "temperature_2m_min": [24],
                   "precipitation_probability_max": [40], "weather_code": [2]},
         "hourly": {"time": [f"2026-12-{d}T{h:02d}:00" for d in (10, 11) for h in range(24)],
                    "temperature_2m": [20 + h % 12 for h in range(48)],
                    "precipitation_probability": [h % 100 for h in range(48)]}}
CONFIRM = {"X-Jarvis-Confirm": "1"}


@pytest.fixture
def qa(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_V6_DB", str(tmp_path / "db" / "v6.db"))
    for env in ("JARVIS_ACTIONS_TOKEN", "JARVIS_API_KEY", "JARVIS_SECRET_KEY"):
        monkeypatch.delenv(env, raising=False)
    for name in features.FLAGS:
        monkeypatch.delenv(f"FEATURE_{name.upper()}", raising=False)
        monkeypatch.delenv(f"JARVIS_FEATURE_{name.upper()}", raising=False)
    monkeypatch.setenv("FEATURE_ACTIONS", "true")
    monkeypatch.delenv("JARVIS_CIDADE", raising=False)
    config._config = None
    from features import http
    from quick_actions import api, weather
    weather.clear_cache()
    api._hits.clear()
    state = {"down": False, "calls": 0}

    async def fake(method, url, **kw):
        state["calls"] += 1
        if state["down"]:
            raise SourceUnavailable("fora")
        if "geocoding-api" in url:
            return GEO if kw["params"]["name"] != "Xyzxyz" else {}
        return METEO

    monkeypatch.setattr(http, "request", fake)
    monkeypatch.setattr(weather, "request", fake)
    published = []

    async def pub(topic, type_, data=None):
        published.append((topic, type_, data))
    monkeypatch.setattr(api.actions.hub, "publish", pub)
    app = FastAPI()
    app.include_router(api.router)

    async def from_loopback(scope, receive, send):
        scope["client"] = ("127.0.0.1", 50000)
        await app(scope, receive, send)
    yield {"local": TestClient(from_loopback), "remote": TestClient(app), "state": state, "pub": published,
           "weather": weather}
    config._config = None


def test_clima_sem_cidade_depois_com_cidade(qa):
    c = qa["local"]
    assert c.get("/api/actions/weather").json() == {"status": "sem_cidade"}
    assert c.put("/api/actions/weather/city", json={"nome": "Xyzxyz"}).status_code == 404
    d = c.put("/api/actions/weather/city", json={"nome": "Recife"}).json()
    assert d["cidade"] == {"nome": "Recife", "regiao": "Pernambuco, Brasil", "lat": -8.0539, "lon": -34.8811}
    assert d["status"] == "ok" and d["temperatura_c"] == 29.4 and d["umidade"] == 66 and d["vento_kmh"] == 18.2
    assert len(d["horas"]) == 24 and d["horas"][0] == {"hora": "14:00", "temp": 22, "chuva_pct": 14}
    assert c.get("/api/actions/weather/cities?q=Recife").json()["items"][0]["nome"] == "Recife"


def test_clima_usa_a_cidade_do_env(qa, monkeypatch):
    """Sem cidade salva, o widget usa a mesma do comando de voz (JARVIS_CIDADE)."""
    monkeypatch.setenv("JARVIS_CIDADE", "Recife")
    d = qa["local"].get("/api/actions/weather").json()
    assert d["status"] == "ok" and d["cidade"]["nome"] == "Recife"


def test_clima_cache_e_fonte_fora(qa, monkeypatch):
    c, w = qa["local"], qa["weather"]
    c.put("/api/actions/weather/city", json={"nome": "Recife"})
    n = qa["state"]["calls"]
    assert c.get("/api/actions/weather").json()["status"] == "ok"
    assert qa["state"]["calls"] == n                       # do cache
    qa["state"]["down"] = True
    monkeypatch.setattr(w, "TTL_S", -1)
    assert c.get("/api/actions/weather").json()["status"] == "stale"
    w.clear_cache()
    assert c.get("/api/actions/weather").json()["status"] == "indisponivel"


def test_modo_local_exige_pc_e_cabecalho(qa):
    assert qa["remote"].post("/api/actions/falar", headers=CONFIRM, json={"texto": "oi"}).status_code == 403
    assert qa["local"].post("/api/actions/falar", json={"texto": "oi"}).status_code == 403
    r = qa["local"].post("/api/actions/falar", headers=CONFIRM, json={"texto": "Reunião em 5"})
    assert r.json() == {"ok": True, "texto": "Reunião em 5"}
    assert qa["pub"][-1] == ("ui", "notify", {"toast": "Reunião em 5", "speak": "Reunião em 5", "level": "info"})


def test_token_dedicado(qa, monkeypatch):
    monkeypatch.setenv("JARVIS_ACTIONS_TOKEN", "tok-celular")
    c = qa["remote"]                                      # celular na rede
    assert c.post("/api/actions/falar", json={"texto": "x"}).status_code == 401
    bad = {"Authorization": "Bearer errado"}
    assert c.post("/api/actions/falar", headers=bad, json={"texto": "x"}).status_code == 401
    ok = c.post("/api/actions/falar", headers={"Authorization": "Bearer tok-celular"}, json={"texto": "x"})
    assert ok.status_code == 200
    assert c.get("/api/actions").json()["auth"] == "token"


def test_acoes_comando_clima_e_erros(qa, monkeypatch):
    monkeypatch.setenv("FEATURE_OFFICE3D", "true")
    config._config = None
    import office.api  # noqa: F401
    c = qa["local"]
    r = c.post("/api/actions/comando", headers=CONFIRM, json={"texto": "o que os agentes estão fazendo?"}).json()
    assert r["comando"] == "escritorio_status"
    assert c.post("/api/actions/comando", headers=CONFIRM, json={"texto": "bla bla"}).status_code == 400
    assert c.post("/api/actions/clima", headers=CONFIRM).json()["detail"].startswith("defina a cidade")
    c.put("/api/actions/weather/city", json={"nome": "Recife"})
    assert c.post("/api/actions/clima", headers=CONFIRM).json()["texto"].startswith("Em Recife: 29 graus")
    assert c.post("/api/actions/apagar_tudo", headers=CONFIRM).status_code == 404
    assert c.post("/api/actions/rotina:Bom dia", headers=CONFIRM).json()["detail"].startswith("rotinas precisam")


def test_rotina_por_atalho(qa, monkeypatch):
    monkeypatch.setenv("FEATURE_PRODUCTIVITY", "true")
    config._config = None
    from productivity import store
    store.routine_save("Bom dia", [], [{"type": "say", "text": "Bom dia, senhor."}])
    c = qa["local"]
    assert any(a["nome"] == "rotina:Bom dia" for a in c.get("/api/actions").json()["acoes"])
    r = c.post("/api/actions/rotina:bom dia", headers=CONFIRM).json()
    assert r == {"ok": True, "rotina": "Bom dia", "passos_ok": 1, "total": 1}
    assert qa["pub"][-1][2]["speak"] == "Bom dia, senhor."
    from features import actionlog
    assert [x["action"] for x in actionlog.recent("actions")][:1] == ["rotina:bom dia"]


def test_limite_por_minuto(qa):
    c = qa["local"]
    codes = [c.post("/api/actions/falar", headers=CONFIRM, json={"texto": "x"}).status_code for _ in range(32)]
    assert codes[:30] == [200] * 30 and codes[30:] == [429, 429]
