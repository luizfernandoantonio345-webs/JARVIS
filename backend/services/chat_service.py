import re
import logging
from typing import Generator

from fastapi import HTTPException
from services.session_store import get_history, append_message, SYSTEM_PROMPT
from services.planner import build_plan
from services.executor import execute_plan
from services.memory_service import save_memory, get_memory
from services.preference_extractor import extract_async
from services.task_manager import is_autonomous_goal, create_task, run_task, build_task_report
from services.cache_service import get_cached, set_cached
from actions.action_loader import get_system_prompt
from services.llm_service import call_llm, call_llm_stream
from services.ai_router import route_with_intent
from services.ai_router import decide_action
from core.context_memory import save_intent, build_context_summary
from agents.intent_orchestrator import get_intent_orchestrator
from services.autodev_bridge import needs_full_autodev, run_autodev_from_intent

log = logging.getLogger(__name__)


def _seed_history(session_id: str) -> list[dict]:
    """Return session history, seeded from persistent memory if the session is new."""
    session_history = get_history(session_id)
    if not session_history:
        seeded: list[dict] = []
        for mem_msg, mem_resp in get_memory(session_id, limit=5):
            seeded.append({"role": "user",      "content": mem_msg})
            seeded.append({"role": "assistant", "content": mem_resp})
        return seeded
    return list(session_history)


def _inject_intent_context(
    seeded: list[dict],
    intent_model,
    ctx_summary: str,
) -> list[dict]:
    """
    Prepend an intent + project context system message to the seeded history.
    This ensures every LLM call is aware of WHAT the user is trying to build
    and WHERE the conversation is in the project lifecycle.
    """
    lines: list[str] = []
    if ctx_summary:
        lines.append(f"[Contexto do projeto]\n{ctx_summary}")
    subgoals_str  = ", ".join(intent_model.subgoals)  or "N/A"
    outputs_str   = ", ".join(intent_model.expected_outputs) or "N/A"
    lines.append(
        f"[Inten\u00e7\u00e3o detectada]\n"
        f"Objetivo: {intent_model.goal}\n"
        f"Dom\u00ednio: {intent_model.domain}\n"
        f"Sub-objetivos: {subgoals_str}\n"
        f"Sa\u00eddas esperadas: {outputs_str}"
    )
    system_msg = {"role": "system", "content": "\n\n".join(lines)}
    return [system_msg] + seeded


def _should_fast_path_chat(message: str) -> bool:
    # Extract actual user query — memory context is prepended with \n\n separator
    if "\n\n" in message:
        stripped = message.split("\n\n")[-1].strip()
    else:
        stripped = message.strip()
    if not stripped or len(stripped) > 160:
        return False
    if "```" in stripped or "\n" in stripped or stripped.startswith("/"):
        return False

    action, _ = decide_action(stripped)
    if action == "chat":
        return True
    # "O que e Python?" caia em 'explain' -> cadeia de agentes (architect +
    # critico): ~30 s e resposta com a etiqueta "**[ARCHITECT]**". Pergunta de
    # conhecimento curta, sem arquivo/codigo colado, vai direto ao modelo.
    if action == "explain" and not re.search(r"[/\\]|\.\w{1,4}\b|\barquivo\b|\bc[oó]digo\b|\bfile\b", stripped):
        return True
    return False


def _build_direct_chat_messages(message: str, session_id: str) -> list[dict]:
    # Extract actual user query — memory context is prepended with \n\n separator
    if "\n\n" in message:
        user_query = message.split("\n\n")[-1].strip()
    else:
        user_query = message.strip()

    # O contexto prefixado (RAG + memoria) e descartado acima para manter o
    # caminho rapido leve; mas os fatos do usuario (nome etc.) sao poucos e
    # sem eles o modelo responde "[Nome do Usuario]".
    system = SYSTEM_PROMPT
    try:
        from actions.save_memory import load_user_memory
        user_facts = load_user_memory()
    except Exception:
        user_facts = ""
    if user_facts:
        system = f"{SYSTEM_PROMPT}\n\n{user_facts}"

    seeded = _seed_history(session_id)
    messages: list[dict] = [{"role": "system", "content": system}]
    try:
        from services import conhecimento
        dica = conhecimento.dica(user_query) if conhecimento.ligado() else ""
    except Exception:
        dica = ""
    if dica:
        messages.append({"role": "system", "content": dica})
    if seeded:
        messages.extend(seeded[-4:])  # reduced from 8 to 4 for local model efficiency
    messages.append({"role": "user", "content": user_query})
    return messages


_CONTEXT_PREFIXES = ("[MEMORIA DO USUARIO]", "[CONTEXTO RELEVANTE")


def _raw_query(message: str) -> str:
    """Pergunta sem os blocos de memoria/RAG que a rota prefixa.

    Gravar a mensagem enriquecida poluia o historico: o bloco antigo (com o
    nome errado, documentos irrelevantes) voltava ao modelo nos turnos seguintes.
    """
    if message.startswith(_CONTEXT_PREFIXES) and "\n\n" in message:
        return message.rsplit("\n\n", 1)[-1].strip()
    return message


# Sessoes da prova fixa (avaliacao/prova.py): nao viram memoria nem historico.
PREFIXO_PROVA = "prova-"


def _persist_response(session_id: str, message: str, response: str, action: str) -> None:
    if (session_id or "").startswith(PREFIXO_PROVA):
        return
    message = _raw_query(message)
    append_message(session_id, "user", message)
    append_message(session_id, "assistant", response)
    save_memory(session_id, message, response, action=action)
    extract_async(session_id, message)
    set_cached(session_id, message, response)



# ── Internet: pesquisa antes de responder (ou depois, se o modelo recusar) ───
def _pesquisa_web(message: str):
    """Gerador: emite os passos para a tela e devolve a Pesquisa (ou None)."""
    from services import internet
    pergunta = _raw_query(message)
    if internet.tem_codigo(pergunta):
        yield {"type": "step", "id": "web", "estado": "erro",
               "texto": "Pergunta com código: não pesquiso na internet (o código fica no PC)"}
        return None
    yield {"type": "step", "id": "web", "estado": "ativo",
           "texto": f"Pesquisando na internet: {internet.consulta_de(pergunta)}"}
    # a pesquisa roda numa thread; cada site que comeca a ser lido vira um
    # passo na tela na hora (o gerador nao pode emitir de dentro do callback)
    import queue
    import threading
    fila: "queue.Queue[str | None]" = queue.Queue()
    lendo: list[str] = []
    out: dict = {}

    def _roda():
        try:
            out["p"] = internet.pesquisar(pergunta, ao_ler=fila.put)
        except Exception as exc:
            log.warning("[INTERNET] pesquisa falhou: %s", exc)
        finally:
            fila.put(None)
    threading.Thread(target=_roda, name="pesquisa-web", daemon=True).start()
    while True:
        try:
            site = fila.get(timeout=internet.TIMEOUT_S * 3)
        except queue.Empty:
            break
        if site is None:
            break
        if site not in lendo:
            lendo.append(site)
            yield {"type": "step", "id": f"ler:{site}", "estado": "ativo", "texto": f"Lendo: {site}"}
    p = out.get("p")
    if not p or not p.contexto:
        yield {"type": "step", "id": "web", "estado": "erro",
               "texto": "Não consegui pesquisar agora (sem resultado ou sem conexão)"}
        return None
    for site in lendo:
        yield {"type": "step", "id": f"ler:{site}", "estado": "ok" if site in p.lidas else "erro",
               "texto": f"{'Li' if site in p.lidas else 'Não abriu'}: {site}"}
    yield {"type": "step", "id": "web", "estado": "ok",
           "texto": f"{len(p.resultados)} resultados para: {p.consulta}"}
    yield {"type": "sources", "consulta": p.consulta, "items": p.fontes()}
    return p


def _mensagens_com_web(message: str, session_id: str, pesquisa) -> list[dict]:
    from services import internet
    msgs = _build_direct_chat_messages(message, session_id)
    msgs.insert(len(msgs) - 1, {"role": "system", "content": internet.instrucao(pesquisa)})
    return msgs


def _responder_com_web(message: str, session_id: str, pesquisa):
    """Gerador de tokens da resposta baseada na pesquisa; devolve o texto."""
    from core.resposta_guard import sanitizar
    yield {"type": "step", "id": "resposta", "estado": "ativo", "texto": "Escrevendo a resposta com as fontes"}
    partes: list[str] = []
    for token in call_llm_stream(_mensagens_com_web(message, session_id, pesquisa)):
        partes.append(token)
        yield {"type": "token", "content": token}
    yield {"type": "step", "id": "resposta", "estado": "ok", "texto": "Resposta pronta"}
    return sanitizar("".join(partes))


def _corrigir_recusa(message: str, session_id: str, response: str, action: str):
    """
    O modelo disse que não tem internet: pesquisa e responde de novo.
    Devolve (texto_final, pesquisou). Emite 'reset' para a tela trocar o texto.
    """
    from services import internet
    if not internet.recusou_internet(response):
        return response, False
    log.info("[INTERNET] modelo recusou ('sem internet'); pesquisando e respondendo de novo")
    pesquisa = yield from _pesquisa_web(message)
    if pesquisa is None:
        return response, False
    yield {"type": "reset"}
    novo = yield from _responder_com_web(message, session_id, pesquisa)
    return novo, True


def process_message(message: str, session_id: str) -> str:
    # ── Cache hit ────────────────────────────────────────────────────────────
    cached = get_cached(session_id, message)
    if cached:
        log.debug("[session=%s] cache hit", session_id)
        return cached

    # ── Internet: pergunta que pede dado atual ───────────────────────────────
    from services import internet
    if internet.precisa_internet(_raw_query(message)):
        try:
            pesquisa = internet.pesquisar(_raw_query(message))
        except Exception as exc:
            log.warning("[INTERNET] pesquisa falhou: %s", exc)
            pesquisa = None
        if pesquisa and pesquisa.contexto:
            response = call_llm(_mensagens_com_web(message, session_id, pesquisa), force_local=True)
            _persist_response(session_id, message, response, action="web")
            return response

    if _should_fast_path_chat(message):
        response = call_llm(_build_direct_chat_messages(message, session_id), force_local=True)
        if internet.recusou_internet(response):
            pesquisa = internet.pesquisar(_raw_query(message))
            if pesquisa.contexto:
                response = call_llm(_mensagens_com_web(message, session_id, pesquisa), force_local=True)
        _persist_response(session_id, message, response, action="chat_fast")
        return response

    # ── Autonomous goal path ─────────────────────────────────────────────────
    if is_autonomous_goal(message):
        task = create_task(session_id, message)
        task = run_task(task.id)
        response = build_task_report(task)

        _persist_response(session_id, message, response, action="task")
        return response

    # ── Standard single/multi-step path ─────────────────────────────────────
    # intencao e agentes trabalham so com o pedido: o RAG e a memoria que a rota
    # prefixa viravam 'a tarefa' (um documento de FastAPI ia parar na revisao)
    pedido = _raw_query(message)
    intent, content, intent_model = route_with_intent(pedido, session_id)
    if content == pedido:
        content = message   # a conversa comum segue com memoria/RAG

    # FASE 3: Full AutoDev pipeline for complex multi-file projects
    if needs_full_autodev(intent_model):
        log.info("[session=%s] FASE 3: AutoDev bridge | domain=%s subgoals=%d",
                 session_id, intent_model.domain, len(intent_model.subgoals))
        response = run_autodev_from_intent(intent_model, pedido, session_id)
        _persist_response(session_id, message, response, action=f"autodev_{intent_model.domain}")
        save_intent(session_id, pedido, intent_model, response)
        return response

    # FASE 2: Try domain-aware agent-chain orchestration first
    orch_result = get_intent_orchestrator().orchestrate(intent_model, pedido, session_id)
    if orch_result:
        response = orch_result.output
        _persist_response(session_id, message, response, action=f"orchestrated_{intent_model.domain}")
        return response

    plan = build_plan(content, intent)
    log.debug("[session=%s] plan=%r", session_id, plan)

    seeded = _seed_history(session_id)
    ctx_summary = build_context_summary(session_id)
    seeded = _inject_intent_context(seeded, intent_model, ctx_summary)

    try:
        exec_result = execute_plan(plan, seeded, session_id=session_id)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Executor error: {e}")

    response       = exec_result.final_response
    primary_action = exec_result.primary_action

    _persist_response(session_id, message, response, action=primary_action)
    save_intent(session_id, pedido, intent_model, response)

    return response


def process_message_stream(
    message: str,
    session_id: str,
) -> Generator[dict, None, None]:
    """
    Streaming variant. Yields SSE-ready dicts:
      {"type": "plan",  "steps": [...]}
      {"type": "token", "content": "..."}
      {"type": "done",  "action": "...", "task_id": None}
      {"type": "error", "detail": "..."}
      {"type": "step",  "id": "...", "estado": "ativo|ok|erro", "texto": "..."}  passos (tela)
      {"type": "sources", "consulta": "...", "items": [...]}                    fontes da web
      {"type": "reset"}                                    a tela descarta o texto ja recebido
    """
    # ── Internet: pergunta que pede dado atual ───────────────────────────────
    from services import internet
    if internet.precisa_internet(_raw_query(message)):
        pesquisa = yield from _pesquisa_web(message)
        if pesquisa is not None:
            try:
                response = yield from _responder_com_web(message, session_id, pesquisa)
            except Exception as e:
                yield {"type": "error", "detail": str(e)}
                return
            _persist_response(session_id, message, response, action="web")
            yield {"type": "done", "action": "web", "task_id": None}
            return

    if _should_fast_path_chat(message):
        full_response_parts: list[str] = []
        try:
            for token in call_llm_stream(_build_direct_chat_messages(message, session_id)):
                full_response_parts.append(token)
                yield {"type": "token", "content": token}
        except Exception as e:
            yield {"type": "error", "detail": str(e)}
            return

        from core.resposta_guard import sanitizar
        response = sanitizar("".join(full_response_parts))
        try:
            response, _ = yield from _corrigir_recusa(message, session_id, response, "chat_fast")
        except Exception as e:
            log.warning("[INTERNET] correcao da recusa falhou: %s", e)
        _persist_response(session_id, message, response, action="chat_fast")
        yield {"type": "done", "action": "chat_fast", "task_id": None}
        return

    # ── Autonomous goal path (stream progress events, not tokens) ────────────
    if is_autonomous_goal(message):
        task = create_task(session_id, message)
        yield {
            "type":  "plan",
            "steps": [
                {"description": s.description, "action": s.action}
                for s in task.steps
            ],
            "task_id": task.id,
        }

        completed_task = run_task(task.id)
        report = build_task_report(completed_task)

        _persist_response(session_id, message, report, action="task")

        # Stream the report as tokens
        for word in report.split(" "):
            yield {"type": "token", "content": word + " "}

        yield {"type": "done", "action": "task", "task_id": task.id}
        return

    # ── Standard streaming path ──────────────────────────────────────────────
    # intencao e agentes trabalham so com o pedido: o RAG e a memoria que a rota
    # prefixa viravam 'a tarefa' (um documento de FastAPI ia parar na revisao)
    pedido = _raw_query(message)
    intent, content, intent_model = route_with_intent(pedido, session_id)
    if content == pedido:
        content = message   # a conversa comum segue com memoria/RAG

    # FASE 3: Full AutoDev pipeline for complex multi-file projects (stream word-by-word)
    if needs_full_autodev(intent_model):
        log.info("[session=%s] FASE 3 stream: AutoDev bridge | domain=%s", session_id, intent_model.domain)
        yield {"type": "plan", "steps": [{"action": f"autodev_{intent_model.domain}", "input": message[:120]}], "task_id": None}
        response = run_autodev_from_intent(intent_model, pedido, session_id)
        for word in response.split(" "):
            yield {"type": "token", "content": word + " "}
        _persist_response(session_id, message, response, action=f"autodev_{intent_model.domain}")
        save_intent(session_id, pedido, intent_model, response)
        yield {"type": "done", "action": f"autodev_{intent_model.domain}", "task_id": None}
        return

    # FASE 2: Try domain-aware agent-chain orchestration first (stream as word tokens)
    orch_result = get_intent_orchestrator().orchestrate(intent_model, pedido, session_id)
    if orch_result:
        yield {"type": "plan", "steps": [{"action": f"orchestrated_{intent_model.domain}", "input": message[:120]}], "task_id": None}
        for word in orch_result.output.split(" "):
            yield {"type": "token", "content": word + " "}
        _persist_response(session_id, message, orch_result.output, action=f"orchestrated_{intent_model.domain}")
        yield {"type": "done", "action": f"orchestrated_{intent_model.domain}", "task_id": None}
        return

    plan = build_plan(content, intent)

    yield {
        "type":  "plan",
        "steps": [
            {"action": s.action, "input": s.input[:120]}
            for s in plan.content_steps
        ],
        "task_id": None,
    }

    seeded = _seed_history(session_id)
    ctx_summary = build_context_summary(session_id)
    seeded = _inject_intent_context(seeded, intent_model, ctx_summary)

    # For multi-step plans, run non-streaming (executor handles chaining)
    # then stream the final response word-by-word for perceived performance.
    if plan.is_multi:
        try:
            exec_result = execute_plan(plan, seeded, session_id=session_id)
        except Exception as e:
            yield {"type": "error", "detail": str(e)}
            return

        response       = exec_result.final_response
        primary_action = exec_result.primary_action

        _persist_response(session_id, message, response, action=primary_action)
        save_intent(session_id, pedido, intent_model, response)

        for word in response.split(" "):
            yield {"type": "token", "content": word + " "}
        yield {"type": "done", "action": primary_action, "task_id": None}
        return

    # Single-step — true token streaming
    first_step = plan.content_steps[0]
    sys_prompt = get_system_prompt(first_step.action, SYSTEM_PROMPT)

    from services.memory_service import build_context_for_task
    messages: list[dict] = [{"role": "system", "content": sys_prompt}]

    ctx_block = build_context_for_task(session_id, content, task_type=first_step.action)
    if ctx_block:
        messages.append({"role": "system", "content": f"Personalization context:\n{ctx_block}"})

    messages.extend(seeded)
    messages.append({"role": "user", "content": content})

    full_response_parts: list[str] = []
    try:
        for token in call_llm_stream(messages):
            full_response_parts.append(token)
            yield {"type": "token", "content": token}
    except Exception as e:
        yield {"type": "error", "detail": str(e)}
        return

    response       = "".join(full_response_parts)
    primary_action = first_step.action
    try:
        response, _ = yield from _corrigir_recusa(message, session_id, response, primary_action)
    except Exception as e:
        log.warning("[INTERNET] correcao da recusa falhou: %s", e)

    _persist_response(session_id, message, response, action=primary_action)
    save_intent(session_id, pedido, intent_model, response)

    yield {"type": "done", "action": primary_action, "task_id": None}
