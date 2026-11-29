import pytest
from fastapi.testclient import TestClient

from main import app, limpar

cliente = TestClient(app)


@pytest.fixture(autouse=True)
def dados_limpos():
    limpar()


def test_comeca_vazia():
    assert cliente.get("/notas").json() == []


def test_cria_e_obtem():
    r = cliente.post("/notas", json={"texto": "comprar pão"})
    assert r.status_code == 201
    nota = r.json()
    assert nota == {"id": 1, "texto": "comprar pão"}
    assert cliente.get(f"/notas/{nota['id']}").json() == nota


def test_texto_vazio_e_recusado():
    assert cliente.post("/notas", json={"texto": ""}).status_code == 422


def test_apaga():
    cliente.post("/notas", json={"texto": "x"})
    assert cliente.delete("/notas/1").status_code == 204
    assert cliente.get("/notas/1").status_code == 404


def test_apagar_inexistente_da_404():
    assert cliente.delete("/notas/99").status_code == 404
