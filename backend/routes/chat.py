import json
import logging
import time

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from actions.save_memory import load_user_memory
from services.chat_service import process_message, process_message_stream
from core.intent_classifier import get_intent_classifier
from core.telemetry import record_cache_hit, record_llm_latency

from services.session_store import clear_session
from services.memory_service import get_memory, clear_memory, get_session_list
from services.llm_service import get_model_info
from utils.env import env_flag
from config import get_config

log = logging.getLogger("jarvis.chat")
from services.command_agent import try_command

router = APIRouter()


class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"


class ChatResponse(BaseModel):
    response: str
    session_id: str
    # Fala curta (TTS) separada do texto do card. None = fala o próprio 'response'.
    fala: str | None = None


def _instant_para_resposta(instant):
    """Comando pode devolver str (card = fala) ou {'fala','card'}.
    Retorna (card_markdown, fala_curta)."""
    if isinstance(instant, dict):
        card = instant.get("card") or instant.get("fala") or ""
        fala = instant.get("fala") or instant.get("card") or ""
        return card, fala
    return instant, instant


def _with_memory_context(message: str) -> str:
    memory_context = load_user_memory()
    rag_context = _get_rag_context_sync(message)
    parts = [p for p in [rag_context, memory_context] if p]
    if parts:
        return "\n\n".join(parts) + "\n\n" + message
    return message


def _get_rag_context_sync(query: str) -> str:
    """Busca contexto RAG de forma síncrona (non-blocking fallback)."""
    try:
        import asyncio
        from services.rag_service import get_rag_context
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(get_rag_context(query))
        finally:
            loop.close()
    except Exception:
        return ""


def _fmt_num(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, float):
        return f"{v:.6g}".replace(".", ",")
    return f"{v:,}".replace(",", ".")


def _expressao_matematica(msg: str) -> str | None:
    """Converte "quanto é 15% de 240" em "(15/100)*240".

    So devolve expressao se a frase INTEIRA for conta. Antes as palavras eram
    apagadas e o resto calculado: "15% de 240" virava "15 % 240" (resto da
    divisao) e a resposta era 15 em vez de 36.
    """
    import re
    t = msg.lower().strip().rstrip("?!. ")
    t = re.sub(r"^(jarvis[, ]*)?(me )?(calcule|calcula|calculate|compute|quanto (é|e|vale|da|dá)|resultado de)\s*", "", t)
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)          # 2,5 -> 2.5
    t = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*(de|do|da|sobre)\s*", r"(\1/100)*", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", t)
    for pal, sim in [("dividido por", "/"), ("multiplicado por", "*"), ("elevado a", "**"),
                     ("ao quadrado", "**2"), ("vezes", "*"), ("mais", "+"), ("menos", "-"),
                     ("x", "*"), ("×", "*"), ("÷", "/")]:
        t = re.sub(rf"(?<=[\d)\s]){re.escape(pal)}(?=[\s\d(])" if pal.isalpha() else re.escape(pal), f" {sim} ", t)
    t = t.strip()
    if not t or not re.fullmatch(r"[\d\s.+\-*/()]+", t) or not re.search(r"\d", t):
        return None
    return t


import re as _re_mod
re_conta_pura = _re_mod.compile(r"[\d\s.,%+\-*/x×÷()]*\d[\d\s.,%+\-*/x×÷()]*(?:\s*(?:de|vezes|mais|menos|dividido por|ao quadrado|elevado a)\s*[\d\s.,%()]*)*")


def _modo_dono(message: str) -> str | None:
    """Trata a senha de autorização e os pedidos do Modo Dono. Não loga a senha."""
    try:
        from security import owner
    except Exception:
        return None
    txt = (message or "").strip()
    low = txt.lower()
    if low in ("sair do modo dono", "revogar acesso", "bloquear de novo", "sair modo dono"):
        owner.revoke()
        return "Modo Dono encerrado, senhor. Acessos protegidos de novo."
    if low in ("modo dono", "status do modo dono", "estou elevado"):
        if owner.is_elevated():
            return f"Modo Dono ativo, senhor. Restam {owner.segundos_restantes()//60} minutos."
        return owner.CHALLENGE if owner.is_configured() else "Modo Dono ainda não tem senha configurada, senhor."
    # a mensagem é a senha?
    if owner.is_configured() and owner.try_authorize(txt, "chat"):
        return (f"Modo Dono liberado, senhor. Acesso total por {owner.segundos_restantes()//60} minutos. "
                "É só pedir o que precisar.")
    return None


def _try_instant_agent(message: str) -> str | None:
    """Handle time/math/system/file queries instantly without LLM."""
    msg = message.lower()

    time_kw = ["que horas", "what time", "hora atual", "data de hoje", "que dia", "what day"]
    if any(k in msg for k in time_kw):
        from datetime import datetime
        now = datetime.now()
        pt = any(w in msg for w in ["hora", "dia", "data"])
        if pt:
            return f"São {now.strftime('%H:%M')} de {now.strftime('%d/%m/%Y')}, Senhor."
        return f"It's {now.strftime('%I:%M %p')}, {now.strftime('%B %d, %Y')}, Sir."

    math_kw = ["calcule", "calcula", "calculate", "quanto é", "quanto e ", "quanto vale",
               "quanto da", "quanto dá", "compute", "resultado de"]
    # Conta "pura" tambem ("15% de 240", "12 x 7"): por voz o "quanto e" some.
    if any(k in msg for k in math_kw) or re_conta_pura.fullmatch(msg.strip().rstrip("?!. ")):
        expr = _expressao_matematica(msg)
        if expr:
            from utils.math_eval import safe_eval_math
            try:
                return f"O resultado é {_fmt_num(safe_eval_math(expr))}, senhor."
            except Exception:
                pass  # nao entendeu a conta: o modelo responde

    # Status do PC so quando a pergunta e SOBRE o uso agora. Antes bastava a
    # palavra "RAM": "qual a diferenca entre RAM e SSD?" respondia o uso de memoria.
    import re as _re
    sobre_uso = _re.search(
        r"\b(uso|consumo|usando|consumindo|ocupad[ao]|livre|quanto[a-z]*|como (?:esta|está|anda)|status)\b"
        # "sistema" so como o PC: "quantos planetas tem o sistema solar" respondia o uso de CPU
        r".{0,25}\b(cpu|processador|ram|memória|memoria|sistema(?!\s+(?:solar|operacional|nervoso|imun\w*|digestivo|"
        r"respirat\w*|circulat\w*|financeiro|pol[ií]tico|educacional|de\s))|pc|computador|disco)\b"
        r"|\b(cpu|processador|ram|memória|memoria)\b.{0,15}\b(em uso|agora|livre|usad[ao])\b"
        r"|\bdesempenho do (?:pc|sistema|computador)\b", msg)
    conceitual = _re.search(r"\b(o que (?:é|e)|diferen[cç]a|explica|para que serve|pra que serve|como funciona)\b", msg)
    if sobre_uso and not conceitual:
        try:
            import psutil
            cpu = psutil.cpu_percent(interval=0.5)
            ram = psutil.virtual_memory()
            return (f"CPU em {cpu:.0f}% e memória em {ram.percent:.0f}%, "
                    f"{ram.used / 1024**3:.1f} GB em uso, senhor.")
        except Exception:
            pass

    file_kw = ["listar arquivos", "list files", "o que tem na pasta", "arquivos no diretório"]
    if any(k in msg for k in file_kw):
        import pathlib
        files = [f.name for f in pathlib.Path('.').iterdir()
                 if not f.name.startswith('.')][:10]
        return f"Current directory contains: {', '.join(files)}, Sir."

    return None


@router.post("", response_model=ChatResponse)
def chat(request: ChatRequest):
    if env_flag("JARVIS_TEST_MODE"):
        return ChatResponse(
            response="resposta mock do LLM",
            session_id=request.session_id,
        )

    # Fast-path: skip all expensive work if Ollama is down and no API keys
    from services.llm_service import _ANTHROPIC_KEY, _OPENAI_KEY
    if not _ANTHROPIC_KEY and not _OPENAI_KEY:
        from ai.client import is_ollama_available
        if not is_ollama_available():
            cfg = get_config()
            return ChatResponse(
                response=(
                    f"JARVIS offline - Ollama nao responde em {cfg.ollama_url}. "
                    "Verifique se o servico esta rodando e se JARVIS_OLLAMA_URL esta correto."
                ),
                session_id=request.session_id,
            )

    # Modo Dono: senha de autorização — tratada antes de tudo (não loga, não vai ao LLM)
    dono = _modo_dono(request.message)
    if dono:
        return ChatResponse(response=dono, session_id=request.session_id)

    # Instant agents: time/math/system/file — no LLM needed
    instant = try_command(request.message, request.session_id) or _try_instant_agent(request.message)
    if instant:
        card, fala = _instant_para_resposta(instant)
        return ChatResponse(response=card, session_id=request.session_id,
                            fala=(fala if fala != card else None))

    enriched_message = _with_memory_context(request.message)

    # Low-latency fast path for short natural messages.
    # This avoids planner/orchestrator overhead that can stall on constrained local setups.
    raw_message = (request.message or "").strip()
    if raw_message and len(raw_message) <= 160 and "```" not in raw_message and "\n" not in raw_message:
        lower_message = raw_message.lower()
        if lower_message in {"oi", "ola", "olá", "hello", "hi", "hey"}:
            return ChatResponse(
                response="Online, Senhor. Como posso ajudar?",
                session_id=request.session_id,
            )
        if any(term in lower_message for term in ("status", "online", "voce esta funcionando", "você está funcionando")):
            return ChatResponse(
                response="Estou online, Senhor. API, chat e Ollama local estao ativos.",
                session_id=request.session_id,
            )
        quick_messages = [
            {
                "role": "system",
                "content": (
                    "Voce e JARVIS, assistente pessoal do Senhor. "
                    "Responda em portugues do Brasil, direto, em no maximo uma frase."
                ),
            },
            {"role": "user", "content": raw_message},
        ]
        from ai.client import get_ai_client
        quick_response = get_ai_client().call(quick_messages)
        return ChatResponse(response=quick_response, session_id=request.session_id)

    t0 = time.monotonic() * 1000
    classifier = get_intent_classifier()
    tier = classifier.classify(enriched_message)
    record_cache_hit(f"classifier_{tier}")

    if tier != "complex":
        # so a pergunta: com o bloco de memoria na frente a busca por resposta
        # parecida casava com o bloco, nao com o assunto
        simple_resp = classifier.get_simple_response(request.message, request.session_id)
        if simple_resp:
            latency = (time.monotonic() * 1000 - t0)
            record_llm_latency(latency, "turbo_sync", tier, cached=True)
            return ChatResponse(response=simple_resp, session_id=request.session_id)

    response = process_message(enriched_message, request.session_id)
    latency = (time.monotonic() * 1000 - t0)
    record_llm_latency(latency, "chat_sync", "complex")
    return ChatResponse(response=response, session_id=request.session_id)


@router.post("/process", response_model=ChatResponse)
def chat_process_alias(request: ChatRequest):
    """Alias para compatibilidade retroativa com clientes que usam /chat/process"""
    return chat(request)


def _comando_v6(texto: str) -> str | None:
    try:
        from features import any_enabled
        if not any_enabled():
            return None
        from features.commands import tentar
        return tentar(texto)
    except Exception:
        return None


_CAMINHO_TURBO = {"instant": ("comando", "regra"), "v6": ("v6", "regra"),
                  "conhecimento": ("conhecimento", "conhecimento")}


def _com_caderno(eventos, request, registrar, t0, pergunta):
    """Repassa os eventos e, no fim, anota a conversa no caderno (services/caderno.py)."""
    from services import caderno
    if not caderno.ligado():
        yield from eventos
        return
    from services import llm_service
    llm_service._origem("")
    partes: list[str] = []
    caminho = origem = ""
    for linha in eventos:
        yield linha
        try:
            ev = json.loads(linha[6:])
        except Exception:
            continue
        tipo = ev.get("type")
        if tipo == "token":
            partes.append(ev.get("content") or "")
        elif tipo == "reset":
            partes.clear()
        elif tipo == "turbo":
            partes = [ev.get("fala") or ev.get("response") or ""]
            caminho, origem = _CAMINHO_TURBO.get(ev.get("tier"), ("cache", "cache"))
        elif tipo == "error":
            caminho = "erro"
            partes.append(ev.get("detail") or "")
        elif tipo == "done" and not caminho:
            acao = ev.get("action") or ""
            caminho = "web" if acao == "web" else "modelo"
    if not registrar[0]:
        return
    origem = llm_service.ultima_origem() or origem
    ms = int(time.monotonic() * 1000 - t0)
    # depois do ultimo evento: a tela ja recebeu tudo, o insert nao atrasa a resposta
    resposta = "".join(partes)
    caderno.registrar(request.session_id, pergunta, resposta, caminho or "modelo", origem, ms)
    # modo professor: o que o Claude respondeu fica para o JARVIS responder sozinho depois
    if (caminho or "modelo") == "modelo" and origem.startswith("claude:"):
        try:
            from services import conhecimento
            conhecimento.professor(pergunta, resposta, origem)
        except Exception as e:
            log.warning("[PROFESSOR] nao guardou: %s", e)


@router.post("/stream")
def chat_stream(request: ChatRequest):
    """
    Server-Sent Events endpoint — streams tokens as they are generated.

    Event format (newline-delimited JSON):
      data: {"type": "plan",  "steps": [...]}          ← plan emitted first
      data: {"type": "token", "content": "word "}      ← repeated per token
      data: {"type": "turbo", "tier": "simple|cached", "response": "..."}   ← turbo fast path <500ms
      data: {"type": "done",  "action": "chat|turbo",
             "task_id": null | "uuid", "tier": "simple|cached|complex"}     ← final event
      data: {"type": "error", "detail": "..."}          ← on failure
    """
    t0 = time.monotonic() * 1000
    enriched_message = _with_memory_context(request.message)

    registrar = [False]  # o caderno so entra depois da senha do Modo Dono

    def _generate():
        # Modo Dono: senha de autorização antes de tudo (não loga, não vai ao LLM)
        dono = _modo_dono(request.message)
        if dono:
            yield f"data: {json.dumps({'type': 'turbo', 'tier': 'instant', 'response': dono})}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'action': 'turbo', 'tier': 'instant'})}\n\n"
            return
        # "isso esta errado" / "boa resposta": marca a resposta anterior no caderno
        from services import caderno, habilidades
        nota = habilidades.comando(request.message)   # "quando eu disser X, faça Y"
        if not nota:
            nota = caderno.retorno(request.message, request.session_id)
        if not nota:
            from services import conhecimento
            nota = conhecimento.correcao(request.message, request.session_id)  # "o certo é ..."
        if nota:
            yield f"data: {json.dumps({'type': 'turbo', 'tier': 'instant', 'response': nota})}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'action': 'turbo', 'tier': 'instant'})}\n\n"
            return
        registrar[0] = True
        # atalho aprendido: a frase vira o alvo e segue o caminho normal
        alvo = habilidades.traduzir(request.message)
        if alvo:
            nonlocal enriched_message
            request.message = alvo
            enriched_message = _with_memory_context(alvo)
        # v6: comando de frase exata (paginas, timers, globo...). Antes dos
        # comandos de PC, que leriam "abrir o globo" como abrir um aplicativo.
        # None (flags desligadas ou frase que nao e da v6) segue igual.
        v6 = _comando_v6(request.message)
        if v6 is not None:
            yield f'data: {json.dumps({"type": "turbo", "tier": "v6", "response": v6})}\n\n'
            yield f'data: {json.dumps({"type": "done", "action": "v6", "tier": "v6"})}\n\n'
            return
        # Comandos de PC (hora, musica, apps, volume) e respostas instantaneas:
        # a interface usa esta rota, mas so a /chat consultava os atalhos, e
        # "que horas sao" caia no modelo, que recusava.
        try:
            instant = try_command(request.message, request.session_id) or _try_instant_agent(request.message)
        except Exception:
            instant = None
        if instant:
            card, fala = _instant_para_resposta(instant)
            ev = {'type': 'turbo', 'tier': 'instant', 'response': card}
            if fala != card:
                ev['fala'] = fala
            yield f"data: {json.dumps(ev)}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'action': 'turbo', 'tier': 'instant'})}\n\n"
            return
        # conhecimento proprio: resposta aprovada/corrigida pelo Senhor, sem modelo
        from services import conhecimento
        if conhecimento.ligado():
            saber = conhecimento.responder(request.message)
            if saber:
                yield f"data: {json.dumps({'type': 'turbo', 'tier': 'conhecimento', 'response': saber})}\n\n"
                yield f"data: {json.dumps({'type': 'done', 'action': 'turbo', 'tier': 'conhecimento'})}\n\n"
                return
        try:
            classifier = get_intent_classifier()
            tier = classifier.classify(enriched_message)
            record_cache_hit(f"classifier_{tier}")

            if tier != "complex":
                # so a pergunta: com o bloco de memoria na frente a busca por resposta
                # parecida casava com o bloco, nao com o assunto
                simple_resp = classifier.get_simple_response(request.message, request.session_id)
                if simple_resp:
                    latency = (time.monotonic() * 1000 - t0)
                    record_llm_latency(latency, "turbo_stream", tier, cached=True)
                    # Montar o dict fora do f-string: {{...}} dentro do campo
                    # vira um set contendo um dict -> "unhashable type: 'dict'".
                    turbo_ev = {"type": "turbo", "tier": tier, "response": simple_resp}
                    done_ev = {"type": "done", "action": "turbo", "tier": tier}
                    yield f"data: {json.dumps(turbo_ev)}\n\n"
                    yield f"data: {json.dumps(done_ev)}\n\n"
                    return

            # Full LLM stream for complex queries
            for event in process_message_stream(enriched_message, request.session_id):
                yield f"data: {json.dumps(event)}\n\n"
            
            latency = (time.monotonic() * 1000 - t0)
            record_llm_latency(latency, "chat_stream", "complex")

        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'detail': str(exc)})}\n\n"

    return StreamingResponse(
        _com_caderno(_generate(), request, registrar, t0, request.message),
        media_type="text/event-stream",
        headers={
            "Cache-Control":               "no-cache",
            "X-Accel-Buffering":           "no",
            # o GZipMiddleware segurava os pedacos pequenos ate juntar volume:
            # no navegador os tokens e os passos chegavam em lotes atrasados.
            # Com encoding declarado ele deixa passar sem comprimir.
            "Content-Encoding":            "identity",
            "Access-Control-Allow-Origin": "*",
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
    """Indexa conteúdo na base RAG do JARVIS."""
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

# Turbo stats endpoint (bonus)
@router.get("/turbo/stats")
def turbo_stats():
    classifier = get_intent_classifier()
    return classifier.stats()

