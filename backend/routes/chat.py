"""Rotas de conversa. Toda pergunta segue o mesmo caminho
(services.chat_service.eventos); aqui so muda o formato da saida."""
import logging

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from services import chat_service
from services.llm_service import get_model_info
from services.memory_service import clear_memory, get_memory, get_session_list
from services.session_store import clear_session
from utils.env import env_flag

log = logging.getLogger("jarvis.chat")

router = APIRouter()


class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"


class ChatResponse(BaseModel):
    response: str
    session_id: str
    # Fala curta (TTS) separada do texto do card. None = fala o proprio 'response'.
    fala: str | None = None


def _origem(sessao: str, http: Request) -> None:
    from services import permissoes
    permissoes.marcar_origem(sessao, bool(http.client) and http.client.host in ("127.0.0.1", "::1", "testclient"))


@router.post("", response_model=ChatResponse)
def chat(request: ChatRequest, http: Request):
    """Resposta completa de uma vez (mesmo caminho do /chat/stream)."""
    if env_flag("JARVIS_TEST_MODE"):
        return ChatResponse(response="resposta mock do LLM", session_id=request.session_id)
    _origem(request.session_id, http)
    r = chat_service.coletar(chat_service.eventos(request.message, request.session_id))
    return ChatResponse(response=r["response"], session_id=request.session_id, fala=r["fala"])


@router.post("/process", response_model=ChatResponse)
def chat_process_alias(request: ChatRequest, http: Request):
    """Alias para compatibilidade retroativa com clientes que usam /chat/process"""
    return chat(request, http)


@router.post("/stream")
def chat_stream(request: ChatRequest, http: Request):
    """
    Server-Sent Events: um "data: {json}" por evento.

      turbo   {"tier": "instant|v6|conhecimento", "response", "fala"?}  resposta pronta
      token   {"content"}                                              pedaco da resposta
      step    {"id", "estado", "texto"}                                passos (internet)
      sources {"consulta", "items"}                                    fontes da web
      reset   {}                                                       descarta o texto ja recebido
      done    {"action", "tier"?, "task_id"?}                          fim
      error   {"detail"}
    """
    _origem(request.session_id, http)

    def _gerar():
        for ev in chat_service.eventos(request.message, request.session_id):
            yield chat_service.sse(ev)

    return StreamingResponse(
        _gerar(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            # o GZipMiddleware segurava os pedacos pequenos ate juntar volume:
            # com encoding declarado ele deixa passar sem comprimir.
            "Content-Encoding": "identity",
        },
    )


@router.get("/caderno")
def caderno_resumo(dias: float = Query(7, ge=0.01, le=3650), falhas: int = Query(30, ge=1, le=500)):
    """O que o caderno de experiencias viu: caminhos, origens, resultados e falhas."""
    from services import caderno
    if not caderno.ligado():
        return {"ligado": False}
    from services import conhecimento
    saber = conhecimento.resumo() if conhecimento.ligado() else {"ligado": False}
    return {"ligado": True, **caderno.resumo(dias, falhas), "conhecimento": saber}


@router.get("/model-info")
def model_info():
    """Return which LLM providers are configured and active thresholds."""
    return get_model_info()


# ── RAG endpoints ─────────────────────────────────────────────────────────────

class RAGIndexRequest(BaseModel):
    content: str
    source: str = "manual"
    doc_type: str = "text"


@router.post("/rag/index")
async def rag_index(req: RAGIndexRequest):
    """Indexa conteúdo na base RAG da Friday."""
    from services.rag_service import index_document
    count = await index_document(req.content, {"source": req.source, "type": req.doc_type})
    return {"status": "ok", "chunks_indexed": count, "source": req.source}


@router.get("/rag/stats")
async def rag_stats_route():
    """Retorna estatísticas da base RAG."""
    from services.rag_service import rag_stats
    return await rag_stats()


@router.get("/rag/search")
async def rag_search(q: str, top_k: int = 5):
    """Busca na base RAG — útil para debug e inspeção."""
    from services.rag_service import get_rag_context
    context = await get_rag_context(q, top_k=top_k)
    return {"query": q, "context": context, "found": bool(context)}


@router.get("/memory/{session_id}")
def get_memory_route(session_id: str, limit: int = 20):
    history = get_memory(session_id, limit=limit)
    return {
        "session_id": session_id,
        "history": [{"message": m, "response": r} for m, r in history],
    }


@router.get("/history")
def get_history(session_id: str = Query("default"), limit: int = Query(30)):
    """Return conversation history from persistent memory for a session."""
    try:
        # Fonte principal: o historico que o chat da interface grava
        # (session_store/memory.db). Antes so lia o banco do orquestrador
        # antigo, que nao tem as conversas da caixa de texto nem da voz.
        from services.session_store import _get_conn
        conn = _get_conn()
        try:
            rows = conn.execute(
                "SELECT role, content, created_at FROM session_messages "
                "WHERE session_id = ? ORDER BY id DESC LIMIT ?", (session_id, limit)).fetchall()
        finally:
            conn.close()
        messages = [{"role": r[0], "content": r[1], "ts": r[2]} for r in rows]
        if not messages:
            from memory.persistent_memory import PersistentMemory
            messages = PersistentMemory().get_recent(session_id, limit=limit)
            messages.reverse()
        return {
            "session_id": session_id,
            "count": len(messages),
            "messages": messages,
        }
    except Exception as e:
        return {"session_id": session_id, "count": 0, "messages": [], "error": str(e)}


@router.get("/sessions")
def list_sessions():
    return {"sessions": get_session_list()}


@router.delete("/{session_id}")
def clear(session_id: str):
    clear_session(session_id)
    clear_memory(session_id)
    return {"cleared": session_id}


