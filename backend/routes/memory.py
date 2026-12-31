"""Memoria de uma sessao e a base pessoal (arquivos lidos do computador).

GET    /memory                        sessoes com memoria
GET    /memory/base                   pastas lidas, arquivos e projetos
POST   /memory/base/atualizar         le os arquivos de novo
POST   /memory/consolidate            junta memorias repetidas
GET    /memory/{session_id}           tudo de uma sessao (/preferences, /project)
POST   /memory/{session_id}/project   grava um contexto de projeto

Apagar a conversa e DELETE /chat/{session_id}; ver, corrigir e apagar memorias
na tela e o extra `memoria_editavel`.
"""

from fastapi import APIRouter
from pydantic import BaseModel

from services.memory_service import (
    get_memory,
    get_preferences,
    get_project_context,
    get_session_list,
    set_project_context,
)

router = APIRouter()


class ProjectContextRequest(BaseModel):
    name: str
    content: str


@router.get("")
def list_sessions():
    return {"sessions": get_session_list()}


@router.get("/base")
def base_estado():
    """Memoria pessoal: pastas lidas, quantos arquivos e quais projetos."""
    from services import base_pessoal
    return base_pessoal.estado()


@router.post("/base/atualizar")
def base_atualizar():
    from services import base_pessoal
    return base_pessoal.indexar()


@router.post("/consolidate")
async def consolidate_memory():
    import asyncio
    from services.memory_service import consolidate
    return await asyncio.to_thread(consolidate)


@router.get("/{session_id}")
def get_session_memory(session_id: str, limit: int = 20):
    return {
        "session_id":      session_id,
        "episodic":        [{"message": m, "response": r} for m, r in get_memory(session_id, limit)],
        "preferences":     get_preferences(session_id),
        "project_context": get_project_context(session_id),
    }


@router.get("/{session_id}/preferences")
def get_session_preferences(session_id: str):
    return {"session_id": session_id, "preferences": get_preferences(session_id)}


@router.get("/{session_id}/project")
def get_session_project(session_id: str):
    return {"session_id": session_id, "project_context": get_project_context(session_id)}


@router.post("/{session_id}/project")
def upsert_project_context(session_id: str, body: ProjectContextRequest):
    set_project_context(session_id, body.name, body.content)
    return {"status": "ok", "name": body.name}
