import re
import requests
import time
import logging
import json
import httpx
from typing import List, Dict, Generator, Callable, Awaitable
from requests import RequestException
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from config import get_config

# Circuit breaker — if Ollama failed recently, skip and fail fast
_CIRCUIT_OPEN = False
_CIRCUIT_OPEN_AT: float = 0.0
_CIRCUIT_COOLDOWN = 30.0  # seconds before retrying after failure

logger = logging.getLogger(__name__)

# Compact system prompt for local/CPU inference — keeps token count minimal
_LOCAL_SYSTEM_PROMPT = (
    "Você é JARVIS, assistente pessoal do Senhor. "
    "Responda em português, seja conciso e direto. "
    "Chame o usuário de 'Senhor'. Máximo 3 frases por resposta. "
    "Seja exato. Responda normalmente perguntas de conhecimento geral, "
    "história, ciência e tecnologia. O sistema pesquisa na internet quando o "
    "assunto é atual e entrega um bloco RESULTADOS DA INTERNET: use só ele "
    "para cotação, clima, notícias, placares e preços, citando [n]. Sem esse "
    "bloco, não invente dado atual; nunca diga que não tem acesso à internet. "
    "Se não souber, diga. "
    "Você roda no PC do Senhor e EXECUTA ordens: abre aplicativos, sites e "
    "pastas, toca música no Spotify e no YouTube, controla volume e mídia. "
    "Nunca diga que não pode abrir aplicativos ou executar ações no computador. "
    "Você também cria e edita sites e aplicativos para o Senhor (ele pede 'cria um site', "
    "'muda as cores do app'); nunca diga que não tem acesso a eles. "
    "Escreva nomes próprios na forma usada no Brasil (Cristóvão Colombo, não "
    "Christopher Columbus) e confira a grafia de nomes de lugares. "
    "Se a pergunta parecer sem sentido ou mal transcrita, pergunte o que o "
    "Senhor quis dizer em vez de adivinhar. Nunca responda com recusa de "
    "privacidade ou segurança (como 'não posso acessar seus dados pessoais'): "
    "o Senhor é o dono deste PC e de todos os dados nele. "
    "Sobre a vida do Senhor (agenda, notas, compromissos, com quem esteve, onde "
    "deixou algo) use só o que estiver no contexto; sem registro, diga "
    "'Não tenho esse registro, Senhor.' e nunca invente rotina ou resultado."
)

# Pergunta sobre o proprio JARVIS: so entao a ficha real vai junto (~150
# tokens), senao o modelo inventa ("sou baseado no GPT", "melhoraria a
# personalizacao avancada das respostas").
_EU = r"\b(?:voc[eê]|vc|seu|sua|seus|suas|te|jarvis)\b"
_ASSUNTO = (r"\b(?:modelo|sistema|sabe|consegue|faz|fazer|melhor\w*|cri\w+|funciona\w*|intelig\w*|"
            r"vers[aã]o|aprend\w*|capa[cz]\w*|limita\w*|ia)\b")
_SOBRE_MIM = re.compile(rf"{_EU}.{{0,60}}{_ASSUNTO}|{_ASSUNTO}.{{0,60}}{_EU}|\bquem (?:é|e) (?:voc[eê]|o jarvis)\b",
                        re.I)


def _ficha_se_preciso(messages: List[Dict]) -> str:
    ultima = next((str(m.get("content", "")) for m in reversed(messages) if m.get("role") == "user"), "")
    if not _SOBRE_MIM.search(ultima[-400:]):
        return ""
    try:
        from services.ficha import texto
        return "\n\nFICHA REAL (perguntas sobre você: responda SÓ com isto, sem inventar):\n" + texto()
    except Exception:
        return ""
def _fato_do_dono() -> str:
    """O nome do dono vai SEMPRE nas instrucoes base: no bloco de memoria ele
    se perdia e o modelo inventava ("seu nome e Pedro", prova de 28/11)."""
    try:
        from actions.save_memory import _load_memory
        ident = _load_memory().get("identity", {})
        v = ident.get("name") or ident.get("nome") or {}
        nome = (v.get("value") if isinstance(v, dict) else v) or ""
    except Exception:
        nome = ""
    if nome:
        return f" O nome do Senhor é {nome}. Nunca invente outro nome."
    return " Você não sabe o nome do Senhor: se perguntarem, diga que ainda não sabe e peça para ele dizer."


# Modelo fica carregado sempre: recarregado depois que o Whisper ocupa ~450 MB
# de VRAM, o Ollama poe parte dele na CPU (13%/87%). JARVIS_LLM_KEEP_ALIVE muda.
import os as _os
_ka = _os.getenv("JARVIS_LLM_KEEP_ALIVE", "-1").strip()
# Ollama: numero (segundos; -1 = sempre) ou duracao COM unidade ("30m").
# O texto "-1" sem unidade da 400 em toda chamada.
LLM_KEEP_ALIVE = int(_ka) if _ka.lstrip("-").isdigit() else _ka
_LOCAL_PROMPT_THRESHOLD = 400  # chars; replace any system message longer than this
# Mensagens de sistema que NUNCA sao trocadas pela persona compacta: os
# resultados da internet (services.internet.instrucao) sao longos de proposito.
_KEEP_SYSTEM_PREFIXES = ("RESULTADOS DA INTERNET", "CONHECIMENTO CONFIRMADO")
# Contexto fixo: com os resultados da internet o prompt passa de 1500 tokens e
# o antigo limite cortava o comeco. Fixo (e nao dinamico) porque o Ollama
# recarrega o modelo a cada mudanca de num_ctx (~5 s medidos com o qwen3:8b).
_n = _os.getenv("JARVIS_LLM_NUM_CTX", "4096").strip()
LLM_NUM_CTX = int(_n) if _n.isdigit() and int(_n) >= 1024 else 4096
# Modelos que "pensam" antes de responder: desligado, senao a primeira palavra
# demora segundos e o raciocinio vazaria para a fala.
_THINKING_PREFIXES = ("qwen3", "deepseek-r1")
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)
_USER_MEMORY_MARKER = "[MEMORIA DO USUARIO]"  # bloco gerado por actions.save_memory.load_user_memory

FALLBACK_MODEL = "tinyllama"


def _options(temperature: float = 0.3, num_predict: int = 512) -> Dict:
    return {"num_predict": num_predict, "num_ctx": LLM_NUM_CTX, "temperature": temperature}


def _think_flag(model: str) -> Dict:
    """{"think": False} para modelos com raciocinio; nada para os outros
    (alguns Ollama recusam o campo em modelo sem essa capacidade)."""
    m = (model or "").lower().split("/")[-1]
    return {"think": False} if m.startswith(_THINKING_PREFIXES) else {}


def strip_think(text: str) -> str:
    """Remove blocos <think>...</think> (inclusive um aberto sem fechar)."""
    if not text or "<think>" not in text:
        return text
    text = _THINK_RE.sub("", text)
    return text.split("<think>", 1)[0] if "<think>" in text else text


class _ThinkFilter:
    """Filtra <think>...</think> de um fluxo de tokens (podem vir partidos)."""

    def __init__(self):
        self.buf = ""
        self.inside = False

    def feed(self, token: str) -> str:
        self.buf += token
        out = []
        while self.buf:
            if self.inside:
                end = self.buf.find("</think>")
                if end < 0:
                    self.buf = self.buf[-8:]
                    break
                self.buf = self.buf[end + 8:].lstrip()
                self.inside = False
                continue
            start = self.buf.find("<think>")
            if start >= 0:
                out.append(self.buf[:start])
                self.buf = self.buf[start + 7:]
                self.inside = True
                continue
            # segura um possivel "<thi" partido no fim
            cut = self.buf.rfind("<")
            if cut >= 0 and "<think>".startswith(self.buf[cut:]):
                out.append(self.buf[:cut])
                self.buf = self.buf[cut:]
            else:
                out.append(self.buf)
                self.buf = ""
            break
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self.inside else self.buf
        self.buf = ""
        return rest


def _build_session(pool_connections: int = 6, pool_maxsize: int = 6) -> requests.Session:
    session = requests.Session()
    # urllib3-level retry only for connection/transient errors (not read timeouts)
    retry = Retry(
        total=0,  # handled at application level
        connect=2,
        read=0,
        backoff_factor=0.5,
        status_forcelist=[502, 503, 504],
        allowed_methods=["POST", "GET"],
    )
    adapter = HTTPAdapter(
        pool_connections=pool_connections,
        pool_maxsize=pool_maxsize,
        max_retries=retry,
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


class JarvisAIClient:
    def __init__(self):
        cfg = get_config()
        # Usar 127.0.0.1 em vez de localhost para evitar duplo-timeout IPv6/IPv4 no Windows
        self.ollama_url = cfg.ollama_url.replace("localhost", "127.0.0.1")
        self.model = self._normalize_model(cfg.model)
        self.embedding_model = cfg.embedding_model
        self.timeout = cfg.timeout
        self.max_retries = cfg.max_retries
        # Ollama builds can differ: some setups reject /api/chat with 404.
        # After first 404, prefer /api/generate directly to avoid repeated failures.
        self._chat_supported: bool = True
        connect_timeout = 3
        # Ollama pode demorar no primeiro token durante cold start do modelo.
        # Aumentado para 120s para tolerar modelos pequenos em hardware limitado (Qwen 0.5B pode levar 40-50s no primeira vez)
        per_attempt_read_timeout = max(120, self.timeout)
        self.request_timeout = (connect_timeout, per_attempt_read_timeout)
        self.health_timeout = (3, 5)
        self._session = _build_session(pool_connections=6, pool_maxsize=6)

    @staticmethod
    def _normalize_model(model: str) -> str:
        # No normalization — use model as specified in config
        # phi:latest is lightweight (~260MB) and preferred for resource-constrained systems
        return model

    def _sleep_before_retry(self, attempt: int) -> None:
        delay = min(2 ** attempt, 8)
        time.sleep(delay)

    def _log_request_exception(self, endpoint: str, exc: Exception) -> None:
        logger.warning("Ollama request to %s failed: %s", endpoint, exc)

    def _offline_message(self) -> str:
        return (
            f"JARVIS offline - Ollama nao responde em {self.ollama_url}. "
            "Verifique se o servico esta rodando e se JARVIS_OLLAMA_URL esta correto."
        )

    @staticmethod
    def _compress_for_local(messages: List[Dict]) -> List[Dict]:
        """Replace oversized system messages with the compact local prompt."""
        result = []
        persona_injected = False
        for msg in messages:
            if (msg.get("role") == "system" and len(msg.get("content", "")) > _LOCAL_PROMPT_THRESHOLD
                    and not str(msg.get("content", "")).startswith(_KEEP_SYSTEM_PREFIXES)):
                content = msg.get("content", "")
                # Os fatos do usuario (nome etc.) sao curtos: descartar junto
                # com a persona longa fazia o modelo responder "[Nome do Usuario]".
                mem_at = content.find(_USER_MEMORY_MARKER)
                if mem_at >= 0:
                    mem_block = content[mem_at:].split("\n\n", 1)[0].strip()
                    result.append({"role": "system", "content": mem_block})
                if not persona_injected:
                    result.insert(0, {"role": "system", "content": _LOCAL_SYSTEM_PROMPT + _fato_do_dono()
                                      + _ficha_se_preciso(messages)})
                    persona_injected = True
                # drop the long system message
            else:
                result.append(msg)
        if not persona_injected:
            # Sem persona longa para trocar: o modelo ficava sem saber quem e o
            # dono ("me chama pelo nome" -> "chamo pelo nome que preferir").
            fato = _fato_do_dono()
            k = next((n for n, m in enumerate(result) if m.get("role") == "system"), None)
            if k is None:
                result.insert(0, {"role": "system", "content": _LOCAL_SYSTEM_PROMPT + fato
                                  + _ficha_se_preciso(messages)})
            elif fato.strip() not in result[k].get("content", ""):
                # copia: o dict original pode ser do historico da sessao
                result[k] = {**result[k], "content": result[k].get("content", "") + fato}
        return result

    def _collect_stream(self, response: requests.Response, content_key: str) -> str | None:
        parts: list[str] = []
        for raw_line in response.iter_lines():
            if not raw_line:
                continue
            try:
                data = json.loads(raw_line.decode("utf-8"))
            except json.JSONDecodeError:
                continue

            if content_key == "message":
                content = data.get("message", {}).get("content", "")
            else:
                content = data.get(content_key, "")

            if content:
                parts.append(content)

            if data.get("done"):
                break

        combined = strip_think("".join(parts)).strip()
        return combined or None

    @staticmethod
    def _messages_to_prompt(messages: List[Dict]) -> str:
        parts: list[str] = []
        for message in messages:
            role = str(message.get("role", "user")).upper()
            content = str(message.get("content", "")).strip()
            if content:
                parts.append(f"{role}: {content}")
        parts.append("ASSISTANT:")
        return "\n\n".join(parts)

    def _post_chat(self, payload: Dict, timeout=None) -> str | None:
        endpoint = f"{self.ollama_url}/api/chat"
        try:
            response = self._session.post(
                endpoint,
                json={**payload, "stream": False},
                timeout=timeout or self.request_timeout,
            )
        except RequestException as exc:
            self._log_request_exception(endpoint, exc)
            # Open circuit immediately on read timeout — same host won't answer generate either
            global _CIRCUIT_OPEN, _CIRCUIT_OPEN_AT
            _CIRCUIT_OPEN = True
            _CIRCUIT_OPEN_AT = time.time()
            return None
        if response.status_code == 404:
            self._chat_supported = False
            logger.warning("Chat endpoint unavailable (404) — switching to /api/generate")
            return None
        if response.status_code != 200:
            logger.warning("Chat request failed: %s (%s)", response.status_code, endpoint)
            return None
        try:
            data = response.json()
            return strip_think(data.get("message", {}).get("content", "")).strip() or None
        except Exception:
            return None

    def _post_generate(self, messages: List[Dict], model: str | None = None, timeout=None) -> str | None:
        endpoint = f"{self.ollama_url}/api/generate"
        try:
            response = self._session.post(
                endpoint,
                json={
                    "model": model or self.model,
                    "prompt": self._messages_to_prompt(messages),
                    "stream": False,
                    "keep_alive": LLM_KEEP_ALIVE,
                    "options": _options(0.3),
                    **_think_flag(model or self.model),
                },
                timeout=timeout or self.request_timeout,
            )
        except RequestException as exc:
            self._log_request_exception(endpoint, exc)
            return None
        if response.status_code != 200:
            logger.warning("Generate request failed: %s (%s)", response.status_code, endpoint)
            return None
        try:
            data = response.json()
            return strip_think(data.get("response", "")).strip() or None
        except Exception:
            return None

    def health_check(self) -> Dict:
        try:
            endpoint = f"{self.ollama_url}/api/tags"
            response = self._session.get(endpoint, timeout=self.health_timeout)
            if response.status_code == 200:
                data = response.json()
                return {"ok": True, "models": [m['name'] for m in data.get('models', [])]}
            else:
                return {"ok": False, "error": f"Status {response.status_code}"}
        except Exception as e:
            self._log_request_exception(f"{self.ollama_url}/api/tags", e)
            return {"ok": False, "error": str(e)}

    def call(self, messages: List[Dict], stream=False, timeout: float | None = None,
             compactar: bool = True) -> str:
        # llm_service passa timeout=; antes isto dava TypeError e o roteador
        # de intencao falhava em toda chamada.
        req_timeout = (self.request_timeout[0], timeout) if timeout else None
        global _CIRCUIT_OPEN, _CIRCUIT_OPEN_AT
        # Circuit breaker: skip if Ollama recently failed
        if _CIRCUIT_OPEN:
            if time.time() - _CIRCUIT_OPEN_AT < _CIRCUIT_COOLDOWN:
                return self._offline_message()
            else:
                _CIRCUIT_OPEN = False
                logger.info("Circuit breaker reset — retrying Ollama")

        # compactar=False: chamada interna (JSON, agentes) cujo prompt de sistema
        # E a tarefa; trocar pela persona curta fazia o modelo ignorar a instrucao
        if compactar:
            messages = self._compress_for_local(messages)
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": stream,
            "keep_alive": LLM_KEEP_ALIVE,
            "options": _options(0.3),
            **_think_flag(self.model),
        }
        for attempt in range(self.max_retries):
            try:
                content = None
                if self._chat_supported:
                    content = self._post_chat(payload, timeout=req_timeout)
                    if content:
                        _CIRCUIT_OPEN = False
                        return content
                    # If circuit just opened inside _post_chat, skip generate and bail
                    if _CIRCUIT_OPEN:
                        break
                    logger.warning("Attempt %s: /api/chat fallback to /api/generate", attempt + 1)
                content = self._post_generate(messages, timeout=req_timeout)
                if content:
                    _CIRCUIT_OPEN = False
                    return content
            except Exception as e:
                logger.warning("Attempt %s error: %s", attempt + 1, e)
            if attempt < self.max_retries - 1:
                self._sleep_before_retry(attempt)

        # Skip tinyllama fallback — same dead host, wastes another 8s
        # Open circuit — all models failed
        _CIRCUIT_OPEN = True
        _CIRCUIT_OPEN_AT = time.time()
        return self._offline_message()

    def stream(self, messages: List[Dict]) -> Generator[str, None, None]:
        global _CIRCUIT_OPEN, _CIRCUIT_OPEN_AT
        if _CIRCUIT_OPEN:
            if time.time() - _CIRCUIT_OPEN_AT < _CIRCUIT_COOLDOWN:
                yield self._offline_message()
                return
            else:
                _CIRCUIT_OPEN = False
                logger.info("Circuit breaker reset — retrying Ollama (stream)")
        messages = self._compress_for_local(messages)
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "keep_alive": LLM_KEEP_ALIVE,
            "options": _options(0.3),
            **_think_flag(self.model),
        }
        try:
            if self._chat_supported:
                response = self._session.post(
                    f"{self.ollama_url}/api/chat",
                    json=payload,
                    timeout=self.request_timeout,
                    stream=True,
                )
                if response.status_code == 200:
                    filtro = _ThinkFilter()
                    for line in response.iter_lines():
                        if line:
                            try:
                                data = json.loads(line.decode('utf-8'))
                                if 'message' in data and 'content' in data['message']:
                                    out = filtro.feed(data['message']['content'])
                                    if out:
                                        yield out
                                if data.get('done', False):
                                    break
                            except Exception:
                                pass
                    resto = filtro.flush()
                    if resto:
                        yield resto
                    return
                if response.status_code == 404:
                    self._chat_supported = False
                logger.warning("stream /api/chat failed: %s — fallback to /api/generate", response.status_code)
                gen_payload = {
                    "model": self.model,
                    "prompt": self._messages_to_prompt(messages),
                    "stream": True,
                    "keep_alive": LLM_KEEP_ALIVE,
                    "options": _options(0.3),
                    **_think_flag(self.model),
                }
                gen_resp = self._session.post(
                    f"{self.ollama_url}/api/generate",
                    json=gen_payload,
                    timeout=self.request_timeout,
                    stream=True,
                )
                if gen_resp.status_code != 200:
                    yield f"Erro: Status {gen_resp.status_code}"
                    return
                filtro = _ThinkFilter()
                for line in gen_resp.iter_lines():
                    if not line:
                        continue
                    try:
                        data = json.loads(line.decode('utf-8'))
                        token = filtro.feed(data.get('response', ''))
                        if token:
                            yield token
                        if data.get('done', False):
                            break
                    except Exception:
                        continue
                resto = filtro.flush()
                if resto:
                    yield resto
        except Exception as e:
            yield f"Erro: {str(e)}"

    async def stream_chat(
        self,
        messages: List[Dict],
        on_token: Callable[[str], Awaitable[None]]
    ) -> str:
        global _CIRCUIT_OPEN, _CIRCUIT_OPEN_AT
        if _CIRCUIT_OPEN:
            if time.time() - _CIRCUIT_OPEN_AT < _CIRCUIT_COOLDOWN:
                msg = self._offline_message()
                await on_token(msg)
                return msg
            else:
                _CIRCUIT_OPEN = False
                logger.info("Circuit breaker reset — retrying Ollama (stream_chat)")
        messages = self._compress_for_local(messages)
        url = f"{self.ollama_url}/api/chat"
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "keep_alive": LLM_KEEP_ALIVE,
            "options": _options(0.7),
            **_think_flag(self.model),
        }
        full = []
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                if self._chat_supported:
                    async with client.stream("POST", url, json=payload) as resp:
                        if resp.status_code == 200:
                            filtro = _ThinkFilter()
                            async for line in resp.aiter_lines():
                                if not line.strip():
                                    continue
                                try:
                                    obj = json.loads(line)
                                    token = filtro.feed(obj.get("message", {}).get("content", ""))
                                    if token:
                                        full.append(token)
                                        await on_token(token)
                                    if obj.get("done"):
                                        break
                                except Exception:
                                    continue
                            resto = filtro.flush()
                            if resto:
                                full.append(resto)
                                await on_token(resto)
                            return "".join(full)
                        if resp.status_code == 404:
                            self._chat_supported = False
                        logger.warning("stream_chat /api/chat failed: %s — fallback to /api/generate", resp.status_code)

                gen_payload = {
                    "model": self.model,
                    "prompt": self._messages_to_prompt(messages),
                    "stream": True,
                    "keep_alive": LLM_KEEP_ALIVE,
                    "options": _options(0.7),
                    **_think_flag(self.model),
                }
                async with client.stream("POST", f"{self.ollama_url}/api/generate", json=gen_payload) as gen_resp:
                    filtro = _ThinkFilter()
                    async for line in gen_resp.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            obj = json.loads(line)
                            token = filtro.feed(obj.get("response", ""))
                            if token:
                                full.append(token)
                                await on_token(token)
                            if obj.get("done"):
                                break
                        except Exception:
                            continue
        except Exception as e:
            logger.warning("stream_chat failed: %s", e)
            full.append(f"Erro: {str(e)}")
        return "".join(full)

    def embed(self, text: str) -> List[float]:
        global _CIRCUIT_OPEN, _CIRCUIT_OPEN_AT
        if _CIRCUIT_OPEN and time.time() - _CIRCUIT_OPEN_AT < _CIRCUIT_COOLDOWN:
            return []
        # Embedding na CPU (modelo pequeno, rapido): na GPU ele disputava VRAM
        # com o LLM e o Whisper e rodava dividido (74% CPU / 26% GPU).
        payload = {"model": self.embedding_model, "prompt": text, "options": {"num_gpu": 0}}
        try:
            response = self._session.post(
                f"{self.ollama_url}/api/embeddings",
                json=payload,
                timeout=self.request_timeout,
            )
            if response.status_code == 200:
                data = response.json()
                return data.get('embedding', [])
            else:
                logger.warning(f"Embed failed: {response.status_code}")
        except Exception as e:
            # Falha de embedding NAO abre o disjuntor global: antes um erro aqui
            # deixava o chat inteiro respondendo "JARVIS offline".
            logger.warning(f"Embed error: {e}")
        return []

_client: JarvisAIClient | None = None

def get_ai_client() -> JarvisAIClient:
    global _client
    if _client is None:
        _client = JarvisAIClient()
    return _client


def is_ollama_available() -> bool:
    """Return Ollama availability and auto-recover the circuit when service is back."""
    global _CIRCUIT_OPEN, _CIRCUIT_OPEN_AT

    if not _CIRCUIT_OPEN:
        return True

    # If cooldown elapsed, allow normal retry path.
    if time.time() - _CIRCUIT_OPEN_AT >= _CIRCUIT_COOLDOWN:
        _CIRCUIT_OPEN = False
        return True

    # While still in cooldown, do a lightweight probe so we can recover early.
    try:
        cfg = get_config()
        probe_url = cfg.ollama_url.replace("localhost", "127.0.0.1") + "/api/tags"
        resp = requests.get(probe_url, timeout=(1, 2))
        if resp.status_code == 200:
            _CIRCUIT_OPEN = False
            return True
    except Exception:
        pass

    return False
