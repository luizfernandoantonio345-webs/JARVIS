"""
Cerebro da Sexta-Feira: uma pergunta entra, eventos saem.

`responder()` e o UNICO caminho de uma pergunta, usado pela tela e pela
extensao (/chat/stream), pelo /chat, pelo WebSocket e pela voz:

  1. Modo Dono (senha)                         -> resposta pronta, nada logado
  2. "isso esta errado", "o certo e ...",
     "quando eu disser X, faca Y"              -> nota no caderno/conhecimento
  3. atalho aprendido (habilidades)            -> a frase vira o pedido
  4. comandos da v6 (abas, timers, globo...)
  5. comandos de PC e respostas instantaneas (hora, conta, uso do PC)
  6. conhecimento proprio (resposta aprovada pelo Senhor)
  7. ferramentas: o modelo escolhe e o sistema executa (services/agir.py)
  8. modelo: pesquisa na internet quando o assunto e atual; senao uma
     chamada so, com a memoria do Senhor, documentos relevantes e o historico.

Eventos (dicts; a rota de stream manda cada um como "data: {...}"):
  {"type": "turbo", "tier": "instant|v6|conhecimento|acao", "response": "...", "fala"?: "..."}
  {"type": "token", "content": "..."}
  {"type": "step",  "id": "...", "estado": "ativo|ok|erro", "texto": "..."}
  {"type": "sources", "consulta": "...", "items": [...]}
  {"type": "reset"}                       a tela descarta o texto ja recebido
  {"type": "done",  "action": "...", "tier"?: "...", "task_id": None}
  {"type": "error", "detail": "..."}
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from typing import Generator, Iterable, Iterator

from core.identidade import chamado, mostrar, sem_repetir
from services.fala import nome_curto
from services.llm_service import call_llm, call_llm_stream
from services.memory_service import get_memory, privada, save_memory
from services.session_store import SYSTEM_PROMPT, append_message, append_turno, get_history  # noqa: F401

log = logging.getLogger(__name__)

Evento = dict

# ── Mensagem: contexto prefixado (compatibilidade) ───────────────────────────

_CONTEXT_PREFIXES = ("[MEMORIA DO USUARIO]", "[CONTEXTO RELEVANTE")
# Separa um contexto prefixado do pedido. Cortar na ultima linha em branco
# perdia pedido com paragrafos: da pergunta do VSCode sobrava so o codigo.
MARCA_PEDIDO = "\n\n[PEDIDO]\n"


def com_contexto(contexto: str, pedido: str) -> str:
    """Mensagem com um contexto na frente, a marca e o pedido."""
    return f"{contexto}{MARCA_PEDIDO}{pedido}" if contexto else pedido


def _entrada(message: str) -> str:
    """A mensagem como as regras a esperam: o nome dela com o rotulo interno e, na
    fala repetida ("que horas sao? Que horas sao?"), a frase uma vez so. Repetida, ela
    nao casava com regra nenhuma e ia ao modelo, que inventava a hora."""
    if MARCA_PEDIDO in message:
        return message
    return nome_curto(chamado(sem_repetir(message)))


def _raw_query(message: str) -> str:
    """Pergunta sem blocos de memoria/RAG prefixados."""
    if MARCA_PEDIDO in message:
        return message.split(MARCA_PEDIDO, 1)[1].strip()
    if message.startswith(_CONTEXT_PREFIXES) and "\n\n" in message:
        return message.rsplit("\n\n", 1)[-1].strip()
    return message


# Sessoes da prova fixa (avaliacao/prova.py): nao viram memoria nem historico.
PREFIXO_PROVA = "prova-"


# ── Montagem da conversa ──────────────────────────────────────────────────────

# Historico recente que vai ao modelo: as ultimas mensagens ate este total de
# caracteres (o modelo local roda com 4096 tokens; ~1 token = 3,5 caracteres).
HIST_MAX_MSGS = 8
HIST_MAX_CHARS = 3500
# Pergunta muito longa (codigo colado): o Ollama corta o COMECO do prompt
# quando passa do contexto, e la estao as instrucoes. Corta o meio do pedido.
PEDIDO_MAX_CHARS = 7000

# Modos explicitos (/analisar, /arquitetura, /explique): instrucao extra.
_MODOS = {
    "analyze": ("Modo revisão de código: aponte bugs, falhas de segurança e de desempenho, "
                "cada um com o trecho e a versão corrigida. Seções curtas em markdown."),
    "arch": ("Modo arquitetura: proponha componentes, fluxo de dados, tecnologias e trade-offs, "
             "justificando as escolhas. Seções curtas em markdown."),
    "explain": ("Modo professor: explique do simples ao complexo, com analogia e um exemplo concreto."),
    "run": ("Modo execução: mostre o resultado do cálculo ou do código pedido, passo a passo se ajudar."),
}


def _seed_history(session_id: str) -> list[dict]:
    """Historico da sessao; sessao nova comeca com as ultimas da memoria."""
    session_history = get_history(session_id)
    if session_history:
        return list(session_history)
    seeded: list[dict] = []
    for mem_msg, mem_resp in get_memory(session_id, limit=3):
        seeded.append({"role": "user", "content": mem_msg})
        seeded.append({"role": "assistant", "content": mem_resp})
    return seeded


def _historico_recente(session_id: str) -> list[dict]:
    escolhidas: list[dict] = []
    total = 0
    for m in reversed(_seed_history(session_id)[-HIST_MAX_MSGS:]):
        tam = len(str(m.get("content", "")))
        if escolhidas and total + tam > HIST_MAX_CHARS:
            break
        escolhidas.append({"role": m["role"], "content": str(m["content"])[:HIST_MAX_CHARS]})
        total += tam
    escolhidas.reverse()
    # a conversa comeca pelo usuario
    while escolhidas and escolhidas[0]["role"] != "user":
        escolhidas.pop(0)
    return escolhidas


def _caber(pedido: str) -> str:
    if len(pedido) <= PEDIDO_MAX_CHARS:
        return pedido
    inicio = pedido[:1500]
    fim = pedido[-(PEDIDO_MAX_CHARS - 1500):]
    return f"{inicio}\n\n[... trecho do meio cortado: o texto passava do limite do modelo ...]\n\n{fim}"


def _modo(pedido: str) -> tuple[str, str]:
    """(modo, pedido sem o prefixo) para /analisar, /arquitetura, /explique, /run."""
    if not pedido.startswith("/"):
        return "", pedido
    from services.ai_router import decide_action
    acao, conteudo = decide_action(pedido)
    return (acao, conteudo) if acao in _MODOS else ("", pedido)


def _agora() -> str:
    """O relogio do PC. Sem isto o modelo inventava ("Sao 14:30" as 22h46)."""
    from services import agir
    a = datetime.now()
    return (f"Agora são {a:%H:%M} de {agir._DIAS[a.weekday()]}, {a:%d/%m/%Y}, pelo relógio do computador. "
            "Hora ou data atual: use só estas.")


def _build_direct_chat_messages(message: str, session_id: str) -> list[dict]:
    """Conversa que vai ao modelo: persona + fatos do Senhor, modo, dica do
    conhecimento, documentos relevantes, historico recente e o pedido."""
    modo, pedido = _modo(mostrar(_raw_query(message)).strip())

    system = SYSTEM_PROMPT
    try:
        from actions.save_memory import load_user_memory
        user_facts = load_user_memory()
    except Exception:
        user_facts = ""
    if user_facts:
        system = f"{SYSTEM_PROMPT}\n\n{user_facts}"
    messages: list[dict] = [{"role": "system", "content": system},
                            {"role": "system", "content": _agora()}]
    if modo:
        messages.append({"role": "system", "content": _MODOS[modo]})
    try:
        from services import conhecimento
        dica = conhecimento.dica(pedido) if conhecimento.ligado() else ""
    except Exception:
        dica = ""
    if not dica:
        from services import biblioteca
        dica = biblioteca.apoio(pedido)
    if dica:
        messages.append({"role": "system", "content": dica})
    try:
        import extras
        extra = extras.contexto(pedido, session_id)
    except Exception:
        extra = ""
    if extra:
        messages.append({"role": "system", "content": extra[:1500]})
    messages.extend(_historico_recente(session_id))
    messages.append({"role": "user", "content": _caber(pedido)})
    return messages


def _persist_response(session_id: str, message: str, response: str, action: str) -> None:
    if (session_id or "").startswith(PREFIXO_PROVA) or not response:
        return
    message = mostrar(_raw_query(message))
    append_turno(session_id, message, response)
    save_memory(session_id, message, response, action=action)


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
    from services import internet
    texto = sanitizar("".join(partes))
    final = internet.fechar(pesquisa, texto, _raw_query(message))
    if final != texto:
        yield {"type": "reset"}
        yield {"type": "token", "content": final}
    return final


def _corrigir_recusa(message: str, session_id: str, response: str):
    """O modelo disse que nao tem internet: pesquisa e responde de novo.
    Devolve (texto_final, pesquisou). Emite 'reset' para a tela trocar o texto."""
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


# ── Idioma: trecho em chines vira portugues ──────────────────────────────────

def _traduzir_frase(frase: str) -> str | None:
    """Uma frase em chines -> portugues pelo modelo local, sem persona nem memoria."""
    from core import resposta_guard as guard
    tentativas = (
        [{"role": "system", "content": guard.TRADUZIR}, *guard.EXEMPLO_TRADUCAO, {"role": "user", "content": frase}],
        [{"role": "user", "content": "Traduza para o português do Brasil, só a tradução:\n" + frase}],
    )
    for msgs in tentativas:
        try:
            texto = guard.limpar_traducao(call_llm(msgs, force_local=True, interno=True)) or ""
        except Exception as e:
            log.warning("[IDIOMA] traducao falhou: %s", e)
            return None
        if texto and not guard.fora_do_portugues(texto) and not guard.parece_ingles(texto):
            return texto
    return None


def _em_portugues(message: str, response: str) -> str:
    """Resposta com trecho em chines: traduz so esse trecho, frase por frase.
    O portugues da frase e o resto da resposta ficam; frase que nao traduz sai."""
    from core import resposta_guard as guard
    if not guard.fora_do_portugues(response) or guard.pergunta_sobre_idioma(_raw_query(message)):
        return response
    trechos = guard.trechos_fora(response)
    log.info("[IDIOMA] resposta fora do portugues; traduzindo %d trecho(s)", len(trechos))
    texto, fim_anterior = "", 0
    for ini, chines, fim in trechos:
        comeco, traducao = response[ini:chines], _traduzir_frase(response[chines:fim].strip())
        texto += response[fim_anterior:ini]
        trecho = guard.juntar(comeco, traducao) if traducao else ""
        if trecho and texto and not texto[-1].isspace() and not trecho[0].isspace():
            trecho = " " + trecho                    # depois de "。" o chines nao poe espaco
        texto += trecho
        fim_anterior = fim
    texto = (texto + response[fim_anterior:]).strip()
    _registrar_idioma(len(trechos))
    return texto if len(texto) >= 10 else guard.SEM_PORTUGUES


def _registrar_idioma(frases: int) -> None:
    """Conta as traducoes no registro de acoes: o resumo da semana mostra quantas foram."""
    try:
        from features import actionlog
        actionlog.record("idioma", "traducao", {"frases": frases}, dry_run=False)
    except Exception:
        pass


# ── Modelo ────────────────────────────────────────────────────────────────────

def process_message_stream(message: str, session_id: str) -> Generator[Evento, None, None]:
    """A parte do modelo: internet quando o assunto e atual, senao uma chamada
    com a conversa montada por _build_direct_chat_messages."""
    from services import internet
    pergunta = _raw_query(message)
    if internet.precisa_internet(pergunta):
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

    from core.resposta_guard import sanitizar
    partes: list[str] = []
    try:
        for token in call_llm_stream(_build_direct_chat_messages(message, session_id)):
            partes.append(token)
            yield {"type": "token", "content": token}
    except Exception as e:
        yield {"type": "error", "detail": str(e)}
        return

    response = sanitizar("".join(partes))
    corrigida = _em_portugues(message, response)
    if corrigida != response:
        yield {"type": "reset"}
        yield {"type": "token", "content": corrigida}
        response = corrigida
    honesta = _sem_mentira(message, response)
    if honesta != response:
        yield {"type": "reset"}
        yield {"type": "token", "content": honesta}
        response = honesta
    try:
        response, pesquisou = yield from _corrigir_recusa(message, session_id, response)
    except Exception as e:
        log.warning("[INTERNET] correcao da recusa falhou: %s", e)
        pesquisou = False
    acao = "web" if pesquisou else "chat_fast"
    _persist_response(session_id, message, response, action=acao)
    yield {"type": "done", "action": acao, "task_id": None}


# ── Respostas instantaneas (sem modelo) ──────────────────────────────────────

def _fmt_num(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, float):
        return f"{v:.6g}".replace(".", ",")
    return f"{v:,}".replace(",", ".")


def _expressao_matematica(msg: str) -> str | None:
    """Converte "quanto é 15% de 240" em "(15/100)*240".

    So devolve expressao se a frase INTEIRA for conta: antes as palavras eram
    apagadas e o resto calculado ("15% de 240" virava "15 % 240")."""
    t = chamado(msg).lower().strip().rstrip("?!. ")
    t = re.sub(r"^((?:friday|jarvis)[, ]*)?(me )?(calcule|calcula|calculate|compute|quanto (é|e|vale|da|dá)|resultado de)\s*", "", t)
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


re_conta_pura = re.compile(r"[\d\s.,%+\-*/x×÷()]*\d[\d\s.,%+\-*/x×÷()]*(?:\s*(?:de|vezes|mais|menos|dividido por|"
                           r"ao quadrado|elevado a)\s*[\d\s.,%()]*)*")
_PEDE_CONTA = ("calcule", "calcula", "calculate", "quanto é", "quanto e ", "quanto vale",
               "quanto da", "quanto dá", "compute", "resultado de")

# Uso do PC so quando a pergunta e SOBRE o uso agora: "qual a diferenca entre
# RAM e SSD?" e "quantos planetas tem o sistema solar" vao ao modelo.
_SOBRE_USO = re.compile(
    r"\b(uso|consumo|usando|consumindo|ocupad[ao]|livre|quanto[a-z]*|como (?:esta|está|anda)|status)\b"
    r".{0,25}\b(cpu|processador|ram|memória|memoria|sistema(?!\s+(?:solar|operacional|nervoso|imun\w*|digestivo|"
    r"respirat\w*|circulat\w*|financeiro|pol[ií]tico|educacional|de\s))|pc|computador|disco)\b"
    r"|\b(cpu|processador|ram|memória|memoria)\b.{0,15}\b(em uso|agora|livre|usad[ao])\b"
    r"|\bdesempenho do (?:pc|sistema|computador)\b")
_CONCEITUAL = re.compile(r"\b(o que (?:é|e)|diferen[cç]a|explica|para que serve|pra que serve|como funciona)\b")


def _try_instant_agent(message: str) -> str | None:
    """Conta e uso do PC na hora, sem modelo (hora e data: command_agent)."""
    msg = message.lower()
    if any(k in msg for k in _PEDE_CONTA) or re_conta_pura.fullmatch(msg.strip().rstrip("?!. ")):
        expr = _expressao_matematica(msg)
        if expr:
            from utils.math_eval import safe_eval_math
            try:
                return f"O resultado é {_fmt_num(safe_eval_math(expr))}, senhor."
            except Exception:
                pass  # nao entendeu a conta: o modelo responde
    if _SOBRE_USO.search(msg) and not _CONCEITUAL.search(msg):
        try:
            import psutil
            cpu = psutil.cpu_percent(interval=0.5)
            ram = psutil.virtual_memory()
            return (f"CPU em {cpu:.0f}% e memória em {ram.percent:.0f}%, "
                    f"{ram.used / 1024**3:.1f} GB em uso, senhor.")
        except Exception:
            pass
    return None


def _instant_para_resposta(instant) -> tuple[str, str]:
    """Comando devolve str (card = fala) ou {'fala','card'}. -> (card, fala)."""
    if isinstance(instant, dict):
        card = instant.get("card") or instant.get("fala") or ""
        fala = instant.get("fala") or instant.get("card") or ""
        return card, fala
    return instant, instant


def _modo_dono(message: str) -> str | None:
    """Senha de autorizacao e pedidos do Modo Dono. Nao loga a senha."""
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
    if owner.is_configured() and owner.try_authorize(txt, "chat"):
        return (f"Modo Dono liberado, senhor. Acesso total por {owner.segundos_restantes()//60} minutos. "
                "É só pedir o que precisar.")
    return None


def _comando_v6(texto: str, sessao: str = "") -> str | None:
    try:
        from features import any_enabled
        if not any_enabled():
            return None
        from features.commands import tentar
        return tentar(texto, ui=not (sessao or "").startswith(PREFIXO_PROVA))   # a prova nao troca a aba
    except Exception:
        return None


def try_command(message: str, sessao: str = "default"):
    """Comando de PC (services.command_agent), importado so quando preciso."""
    from services.command_agent import try_command as _try
    return _try(message, sessao)


def _pronto(tier: str, card: str, fala: str | None = None) -> Iterator[Evento]:
    ev: Evento = {"type": "turbo", "tier": tier, "response": card}
    if fala and fala != card:
        ev["fala"] = fala
    yield ev
    yield {"type": "done", "action": "turbo" if tier != "v6" else "v6", "tier": tier}


# ── O caminho de uma pergunta ────────────────────────────────────────────────

def etapas_rapidas(message: str, session_id: str = "default",
                   registrar: list | None = None) -> tuple[tuple[str, str, str | None] | None, str]:
    """Tudo que responde sem o modelo. Devolve ((tier, card, fala) ou None,
    mensagem para o modelo). `registrar[0]` vira True quando a pergunta deve ir
    para o caderno (nao vale para senha e notas)."""
    dono = _modo_dono(message)
    if dono:
        return ("instant", dono, None), message

    from services import agir, caderno, conhecimento, habilidades
    confirmada = agir.responder_confirmacao(message, session_id)   # "sim" a uma acao que esperava
    if confirmada:
        return ("acao", *confirmada), message
    nota = (habilidades.comando(message)                      # "quando eu disser X, faça Y"
            or caderno.retorno(message, session_id)            # "isso está errado" / "boa resposta"
            or conhecimento.correcao(message, session_id))     # "o certo é ..."
    if nota:
        return ("instant", nota, None), message
    if registrar is not None:
        registrar[0] = True

    if not (session_id or "").startswith(PREFIXO_PROVA):       # a prova nunca executa um atalho de madrugada
        message = habilidades.traduzir(message) or message     # atalho aprendido
    import extras
    traduzida = extras.traduzir(message, session_id)
    if registrar is not None and registrar[0] and traduzida != message:
        registrar[0] = traduzida                               # o caderno guarda o pedido, nao o "sim"
    message = traduzida
    pronto = extras.direto(_raw_query(message), session_id) if len(message) < 2000 else None
    if pronto:
        return ("acao", *pronto), message
    proprio = _memoria_direta(message, session_id)             # "quais projetos eu tenho?", "anota no projeto X que..."
    if proprio:
        return ("acao", *proprio), message
    item = _da_biblioteca(message)                             # antes dos comandos: "como ver as portas abertas no Linux"
    if item:
        return item, message
    if agir.composto(message):
        return None, message                                   # varios pedidos: as regras entendem um so

    # v6 antes dos comandos de PC, que leriam "abrir o globo" como abrir um app
    v6 = _comando_v6(message, session_id)
    if v6 is not None:
        return ("v6", v6, None), message

    try:
        instant = try_command(message, session_id) or _try_instant_agent(message)
    except Exception as exc:
        log.warning("[CMD] comando falhou: %s", exc)
        instant = None
    if instant:
        card, fala = _instant_para_resposta(instant)
        return ("instant", card, fala), message

    if conhecimento.ligado():
        saber = conhecimento.responder(message)
        if saber:
            return ("conhecimento", saber, None), message
    return None, message


def responder(message: str, session_id: str = "default", registrar: list | None = None) -> Iterator[Evento]:
    """Eventos da resposta (ver docstring do modulo)."""
    pronto, message = etapas_rapidas(_entrada(message), session_id, registrar)
    if pronto:
        if pronto[0] == "conhecimento":                        # "me dá um exemplo disso" precisa saber do que
            _persist_response(session_id, message, pronto[2] or pronto[1], action="conhecimento")
        yield from _pronto(*pronto)
        return
    feito = (yield from _com_extras(message, session_id)) or (yield from _com_base(message, session_id)) or (yield from _com_ferramentas(message, session_id))
    if not feito:
        yield from process_message_stream(message, session_id)


def _memoria_direta(message: str, session_id: str) -> tuple[str, str] | None:
    """O que a memoria pessoal responde ou grava sem precisar do modelo."""
    from services import agir, base_pessoal
    pergunta = _raw_query(message)
    if not base_pessoal.ligado() or len(pergunta) > 500:
        return None
    try:
        nota = base_pessoal.pedido_de_nota(pergunta)
        if nota:
            return agir.uma("anotar_projeto", nota, session_id, simular=(session_id or "").startswith(PREFIXO_PROVA))
        return base_pessoal.direto(pergunta)
    except Exception as e:
        log.warning("[BASE] %s", e)
        return None


def _da_biblioteca(message: str) -> tuple[str, str, str | None] | None:
    """Pergunta de tecnologia que ela ja sabe responder. O que o Senhor ensinou vale mais."""
    from services import biblioteca, conhecimento
    pergunta = _raw_query(message)
    item = biblioteca.achar(pergunta)
    if not item:
        return None
    dele = conhecimento.responder(pergunta) if conhecimento.ligado() else None
    return ("conhecimento", dele, None) if dele else ("conhecimento", item.card, item.resposta)


def _com_extras(message: str, session_id: str):
    """Gerador: o primeiro extra (backend/extras) que souber responder."""
    import extras
    pergunta = _raw_query(message)
    if len(pergunta) > 4000:
        return False
    for m, f in extras.respondedores():
        serve = getattr(m, "serve", None)                    # filtro barato: evita mostrar um passo a toa
        if serve and not extras._chamar(m, serve, pergunta, session_id):
            continue
        passo = getattr(m, "PASSO", "") if serve else ""
        if passo:
            yield {"type": "step", "id": extras.nome(m), "estado": "ativo", "texto": passo}
        r = extras._chamar(m, f, pergunta, session_id)
        if passo:
            yield {"type": "step", "id": extras.nome(m), "estado": "ok" if r else "erro", "texto": passo}
        if r:
            _persist_response(session_id, message, getattr(m, "HISTORICO", "") or r[0], action=extras.nome(m))
            yield from _pronto("acao", *r)
            return True
    return False


def _com_base(message: str, session_id: str):
    """Gerador: pergunta sobre as anotacoes, estudos e projetos do Senhor."""
    from services import agir, base_pessoal
    pergunta = _raw_query(message)
    if agir.composto(pergunta) or not base_pessoal.pessoal(pergunta):
        return False
    yield {"type": "step", "id": "base", "estado": "ativo", "texto": "Procurando nas suas anotações"}
    try:
        r = base_pessoal.responder(pergunta)
    except Exception as e:
        log.warning("[BASE] %s", e)
        r = None
    yield {"type": "step", "id": "base", "estado": "ok" if r else "erro",
           "texto": "Procurei nas suas anotações" if r else "Nada nas suas anotações sobre isso"}
    if not r:
        return False
    _persist_response(session_id, message, r[0], action="base")
    yield from _pronto("acao", *r)
    return True


def _com_ferramentas(message: str, session_id: str):
    """Gerador: o modelo escolhe e usa ferramentas (services/agir.py). True se
    isso respondeu; False deixa para a conversa normal."""
    from services import agir, internet
    pergunta = _raw_query(message)
    varios = agir.composto(pergunta)
    if not (varios or agir.quer_acao(pergunta)) or (internet.precisa_internet(pergunta) and not varios):
        return False
    prova = (session_id or "").startswith(PREFIXO_PROVA)     # a prova pergunta, nunca mexe em nada
    saida = yield from agir.agir(pergunta, session_id, _historico_recente(session_id), simular=prova)
    if saida is None:
        return False
    _persist_response(session_id, message, saida.card, action="acao")
    yield from _pronto("acao", saida.card, saida.fala)
    return True


def _sem_mentira(message: str, response: str) -> str:
    """Conversa normal nao executa nada. Se o modelo disser que fez, corrige."""
    from services import agir
    if agir.pede_texto(_raw_query(message)) or not agir.afirma_ter_feito(response):
        return response
    log.info("[AGIR] resposta afirmava uma acao que nao houve; corrigida")
    resto = agir._sem_promessas(response)
    return f"{resto} {agir.NAO_FIZ}".strip()


_CAMINHO_TURBO = {"instant": ("comando", "regra"), "v6": ("v6", "regra"),
                  "conhecimento": ("conhecimento", "conhecimento"), "acao": ("comando", "ferramenta")}


def com_caderno(eventos: Iterable[Evento], session_id: str, pergunta: str, registrar: list,
                t0: float) -> Iterator[Evento]:
    """Repassa os eventos e, no fim, anota a conversa no caderno (services/caderno.py)."""
    from services import caderno, llm_service
    if not caderno.ligado():
        yield from eventos
        return
    llm_service._origem("")
    partes: list[str] = []
    caminho = origem = ""
    for ev in eventos:
        yield ev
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
            caminho = "web" if ev.get("action") == "web" else "modelo"
    if isinstance(registrar[0], str):
        pergunta = registrar[0]
    if not registrar[0] or privada(session_id):
        return
    origem = llm_service.ultima_origem() or origem
    ms = int(time.monotonic() * 1000 - t0)
    # depois do ultimo evento: a tela ja recebeu tudo, o insert nao atrasa a resposta
    resposta = "".join(partes)
    pergunta = mostrar(pergunta)
    caderno.registrar(session_id, pergunta, resposta, caminho or "modelo", origem, ms)
    # modo professor: o que o Claude respondeu fica para a Sexta-Feira responder sozinha depois
    if (caminho or "modelo") == "modelo" and origem.startswith("claude:"):
        try:
            from services import conhecimento
            conhecimento.professor(pergunta, resposta, origem)
        except Exception as e:
            log.warning("[PROFESSOR] nao guardou: %s", e)


def eventos(message: str, session_id: str = "default") -> Iterator[Evento]:
    """responder() com o caderno: o que todas as entradas usam."""
    registrar = [False]
    t0 = time.monotonic() * 1000
    message = _entrada(message)
    gerador = responder(message, session_id, registrar)

    def _seguro():
        try:
            yield from gerador
        except Exception as exc:
            log.exception("[CHAT] falha ao responder")
            yield {"type": "error", "detail": str(exc)}
    partes: list[str] = []
    if not (session_id or "").startswith(PREFIXO_PROVA):
        from extras import tom
        if tom.so_resumo():
            yield {"type": "fala", "modo": "resumo"}       # a tela fala frase a frase: precisa saber antes
    for ev in com_caderno(_seguro(), session_id, message, registrar, t0):
        if ev["type"] == "token":
            partes.append(ev.get("content") or "")
        elif ev["type"] == "reset":
            partes.clear()
        elif ev["type"] == "turbo":
            partes = [ev.get("response") or ""]
            if not (session_id or "").startswith(PREFIXO_PROVA):
                import extras
                fala = ev.get("fala") or partes[0]
                if (curta := extras.fala_inteira(fala)) != fala:
                    ev = {**ev, "fala": curta}      # copia: o caderno guarda a resposta inteira
        yield ev
    if not (session_id or "").startswith(PREFIXO_PROVA):
        import extras
        extras.depois(_raw_query(message), "".join(partes), session_id)


def sse(ev: Evento) -> str:
    return f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"


def coletar(evs: Iterable[Evento]) -> dict:
    """Junta os eventos numa resposta so: {'response', 'fala', 'action', 'erro'}."""
    partes: list[str] = []
    fala = None
    acao = ""
    erro = ""
    for ev in evs:
        tipo = ev.get("type")
        if tipo == "token":
            partes.append(ev.get("content") or "")
        elif tipo == "reset":
            partes.clear()
        elif tipo == "turbo":
            partes = [ev.get("response") or ""]
            fala = ev.get("fala")
        elif tipo == "error":
            erro = ev.get("detail") or "erro"
        elif tipo == "done":
            acao = ev.get("action") or ""
    texto = "".join(partes).strip()
    if not texto and erro:
        texto = erro if erro.startswith("Sexta-Feira offline") else f"Erro no sistema, senhor: {erro}"
    return {"response": texto, "fala": fala, "action": acao, "erro": erro}


def responder_texto(message: str, session_id: str = "default") -> str:
    """Resposta completa em texto (voz sem janela, WebSocket, /chat)."""
    return coletar(eventos(message, session_id))["response"]
