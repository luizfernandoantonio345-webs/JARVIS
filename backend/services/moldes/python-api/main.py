"""Exemplo: API de anotações (em memória). Troque pela funcionalidade pedida."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Anotações")


class NovaNota(BaseModel):
    texto: str = Field(min_length=1, max_length=500)


class Nota(NovaNota):
    id: int


_notas: dict[int, Nota] = {}


def limpar() -> None:
    """Zera os dados (usado pelos testes)."""
    _notas.clear()


@app.get("/notas")
def listar() -> list[Nota]:
    return list(_notas.values())


@app.post("/notas", status_code=201)
def criar(nova: NovaNota) -> Nota:
    nota = Nota(id=max(_notas, default=0) + 1, texto=nova.texto)
    _notas[nota.id] = nota
    return nota


@app.get("/notas/{nota_id}")
def obter(nota_id: int) -> Nota:
    if nota_id not in _notas:
        raise HTTPException(404, "nota não encontrada")
    return _notas[nota_id]


@app.delete("/notas/{nota_id}", status_code=204)
def apagar(nota_id: int) -> None:
    if _notas.pop(nota_id, None) is None:
        raise HTTPException(404, "nota não encontrada")
