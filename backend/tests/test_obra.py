import asyncio

import httpx
from fastapi import FastAPI

from routes import obra


def _cliente(host="127.0.0.1"):
    app = FastAPI()
    app.include_router(obra.router, prefix="/obra")


    class C:
        def post(self, url, **k):
            async def ir():
                t = httpx.ASGITransport(app=app, client=(host, 5000))
                async with httpx.AsyncClient(transport=t, base_url="http://t") as c:
                    return await c.post(url, **k)
            return asyncio.run(ir())
    return C()


def test_fala_so_quando_pedido(monkeypatch):
    ditos = []
    monkeypatch.setattr(obra.construtor, "avisar", ditos.append)
    c = _cliente()
    assert c.post("/obra/evento", json={"texto": "a"}).status_code == 200
    assert c.post("/obra/evento", json={"texto": "b", "falar": True}).status_code == 200
    assert ditos == ["b"]


def test_recusa_de_fora():
    assert _cliente("100.1.2.3").post("/obra/evento", json={"texto": "a"}).status_code == 403
    assert _cliente().post("/obra/evento", json={"texto": "a"}, headers={"x-forwarded-for": "100.1.2.3"}).status_code == 403


def test_recusa_tipo_invalido():
    assert _cliente().post("/obra/evento", json={"texto": "a", "kind": "x"}).status_code == 422
