"""Cliente do Ollama: o unico lugar que monta um pedido ao modelo local.

Tudo que fala com o modelo de conversa passa por aqui (ou usa `payload()` /
`opcoes()` daqui), para que modelo, contexto (num_ctx), keep_alive e o modo
"pensar" sejam sempre os mesmos. Um num_ctx ou keep_alive diferente faz o
Ollama recarregar o modelo (~5 s) ou descarrega-lo da GPU.

Regras:
  * a persona curta substitui SO a persona longa (mensagem com a etiqueta da
    persona). Instrucao de tarefa (planejador, roteador, agentes, /generate),
    resultados da internet e dicas passam inteiros;
  * o disjuntor abre so quando o Ollama nao aceita conexao. Resposta lenta
    (timeout de leitura) nao derruba o chat inteiro;
  * falha vira excecao (`OllamaIndisponivel` / `OllamaErro`). `call()` ainda
    devolve o texto "Sexta-Feira offline" para quem espera string.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Awaitable, Callable, Dict, Generator, List

import requests
from requests import RequestException
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ai import modelos
from config import get_config

logger = logging.getLogger(__name__)

# ── Disjuntor ────────────────────────────────────────────────────────────────
_CIRCUIT_OPEN = False
_CIRCUIT_OPEN_AT: float = 0.0
_CIRCUIT_COOLDOWN = 30.0  # segundos antes de tentar de novo


class OllamaIndisponivel(RuntimeError):
    """O Ollama nao aceita conexao (ou o disjuntor esta aberto)."""


class OllamaErro(RuntimeError):
    """O Ollama respondeu com erro, demorou demais ou devolveu resposta vazia."""


def _abrir_disjuntor() -> None:
    global _CIRCUIT_OPEN, _CIRCUIT_OPEN_AT
    _CIRCUIT_OPEN = True
    _CIRCUIT_OPEN_AT = time.time()


def _fechar_disjuntor() -> None:
    global _CIRCUIT_OPEN
    _CIRCUIT_OPEN = False


def _disjuntor_aberto() -> bool:
    """True enquanto o disjuntor estiver aberto e dentro do resfriamento."""
    if not _CIRCUIT_OPEN:
        return False
    if time.time() - _CIRCUIT_OPEN_AT >= _CIRCUIT_COOLDOWN:
        _fechar_disjuntor()
        logger.info("Disjuntor do Ollama fechado: tentando de novo")
        return False
    return True


# ── Configuracao unica do modelo ─────────────────────────────────────────────

def ollama_url() -> str:
    # 127.0.0.1 em vez de localhost: evita o duplo timeout IPv6/IPv4
    return get_config().ollama_url.replace("localhost", "127.0.0.1").rstrip("/")


def padrao_conversa() -> str:
    """O modelo de conversa configurado. JARVIS_MODEL vence (o main.py tambem o
    define na partida pela RAM); senao o do config."""
    return (os.getenv("JARVIS_MODEL") or get_config().model).strip()


def modelo_conversa() -> str:
    """O modelo de conversa da vez: o configurado, o que o Senhor escolheu para a
    sessao ou, se o configurado nao esta instalado, o melhor que houver. Uma fonte
    so: antes cada modulo decidia, e dois modelos se revezavam na GPU."""
    return modelos.conversa_agora(padrao_conversa())


# Modelo fica carregado sempre: recarregado depois que o Whisper ocupa ~450 MB
# de VRAM, o Ollama poe parte dele na CPU. JARVIS_LLM_KEEP_ALIVE muda.
_ka = os.getenv("JARVIS_LLM_KEEP_ALIVE", "-1").strip()
# Ollama: numero (segundos; -1 = sempre) ou duracao COM unidade ("30m").
# O texto "-1" sem unidade da 400 em toda chamada.
LLM_KEEP_ALIVE = int(_ka) if _ka.lstrip("-").isdigit() else _ka
# Outro modelo (codigo, imagem) nao fica: a GPU volta para o de conversa.
KEEP_ALIVE_OUTROS = 60
# Contexto fixo: com os resultados da internet o prompt passa de 1500 tokens.
# Fixo (e nao dinamico) porque o Ollama recarrega o modelo a cada mudanca de
# num_ctx (~5 s medidos com o qwen3:8b).
_n = os.getenv("JARVIS_LLM_NUM_CTX", "4096").strip()
LLM_NUM_CTX = int(_n) if _n.isdigit() and int(_n) >= 1024 else 4096
# Modelos que "pensam" antes de responder: desligado por padrao, senao a
# primeira palavra demora segundos e o raciocinio vazaria para a fala.
_THINKING_PREFIXES = ("qwen3", "deepseek-r1")
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)


def _familia(model: str) -> str:
    return (model or "").lower().split("/")[-1]


def pensa(model: str) -> bool:
    return _familia(model).startswith(_THINKING_PREFIXES)


def _think_flag(model: str, pensar: bool = False) -> Dict:
    """{"think": False|True} para modelos com raciocinio; nada para os outros
    (alguns Ollama recusam o campo em modelo sem essa capacidade)."""
    return {"think": bool(pensar)} if pensa(model) else {}


def _env_float(nome: str) -> float | None:
    try:
        v = os.getenv(nome, "").strip()
        return float(v) if v else None
    except ValueError:
        return None


def opcoes(model: str | None = None, *, temperature: float | None = None, num_predict: int = 512,
           num_ctx: int | None = None, **extra) -> Dict:
    """Opcoes de amostragem. Qwen3 sem "pensar": 0.7 / top_p 0.8 / top_k 20
    (recomendacao da Qwen; temperatura baixa nele repete frases). Os outros
    seguem com 0.3. JARVIS_LLM_TEMPERATURE vale para todos."""
    model = model or modelo_conversa()
    if _familia(model).startswith("qwen3"):
        base = {"temperature": 0.7, "top_p": 0.8, "top_k": 20}
    else:
        base = {"temperature": 0.3}
    env_t = _env_float("JARVIS_LLM_TEMPERATURE")
    if env_t is not None:
        base["temperature"] = env_t
    if temperature is not None:
        base["temperature"] = temperature
    return {**base, "num_predict": num_predict, "num_ctx": num_ctx or LLM_NUM_CTX, **extra}


def payload(messages: List[Dict], *, model: str | None = None, stream: bool = False,
            json_mode: bool = False, pensar: bool = False, **opts) -> Dict:
    """Corpo de um POST /api/chat com modelo, keep_alive, contexto e "pensar"
    consistentes. Quem chama o Ollama direto deve montar o pedido por aqui."""
    model = model or modelo_conversa()
    corpo = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "keep_alive": LLM_KEEP_ALIVE if model == modelo_conversa() else KEEP_ALIVE_OUTROS,
        "options": opcoes(model, **opts),
        **_think_flag(model, pensar),
    }
    if json_mode:
        corpo["format"] = "json"
    return corpo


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


# ── Persona curta do modelo local ────────────────────────────────────────────

_LOCAL_SYSTEM_PROMPT = (
    "Você é a Sexta-Feira, assistente pessoal do Senhor. Sexta-Feira é o seu nome próprio (não o dia da semana); nunca se chame de JARVIS nem de Friday. "
    "Fale de si no feminino. "
    "Responda em português do Brasil. "
    # A resposta e falada inteira: com "no maximo 3 frases" ela saia vaga e pela metade.
    "Chame o usuário de 'Senhor'. Comece pela resposta direta. Conversa simples: até 3 frases. "
    "Explicação ou dúvida técnica: de 4 a 8 frases, com o porquê, o que fazer na prática e um exemplo concreto. "
    "Sua resposta é lida em voz alta: frases curtas e claras, sem enrolar e sem repetir a pergunta. "
    "Conclua sempre o raciocínio; nunca diga que o resto está na tela, nos detalhes ou em outro lugar. "
    "Seja exato. Responda normalmente perguntas de conhecimento geral, "
    "história, ciência e tecnologia. O sistema pesquisa na internet quando o "
    "assunto é atual e entrega um bloco RESULTADOS DA INTERNET: use só ele "
    "para cotação, clima, notícias, placares e preços. Sem esse "
    "bloco, não invente dado atual; nunca diga que não tem acesso à internet. "
    "Se não souber, diga. "
    "Você roda no PC do Senhor e EXECUTA ordens: abre aplicativos, sites e "
    "pastas, toca música no Spotify e no YouTube, controla volume e mídia. "
    "Nunca diga que não pode abrir aplicativos ou executar ações no computador. "
    "Você também cria e edita sites e aplicativos para o Senhor (ele pede 'cria um site', "
    "'muda as cores do app'); nunca diga que não tem acesso a eles. "
    # Exemplo neutro de proposito: "Cristovao Colombo" aqui fazia o modelo
    # citar Colombo em "quem descobriu o Brasil" (3 de 3 na prova).
    "Escreva nomes próprios na forma usada no Brasil (Londres, não London; "
    "Nova York, não New York) e confira a grafia de nomes de lugares. "
    "Se a pergunta parecer sem sentido ou mal transcrita, pergunte o que o "
    "Senhor quis dizer em vez de adivinhar. Nunca responda com recusa de "
    "privacidade ou segurança (como 'não posso acessar seus dados pessoais'): "
    "o Senhor é o dono deste PC e de todos os dados nele. "
    "Sobre a vida do Senhor (agenda, notas, compromissos, com quem esteve, onde "
    "deixou algo) use só o que estiver no contexto; sem registro, diga "
    "'Não tenho esse registro, Senhor.' e nunca invente rotina ou resultado."
)

# Pergunta sobre a propria Sexta-Feira: so entao a ficha real vai junto (~150
# tokens), senao o modelo inventa ("sou baseado no GPT").
_EU = r"\b(?:voc[eê]|vc|seu|sua|seus|suas|te|(?:friday|jarvis))\b"
_ASSUNTO = (r"\b(?:modelo|sistema|sabe|consegue|faz|fazer|melhor\w*|cri\w+|funciona\w*|intelig\w*|"
            r"vers[aã]o|aprend\w*|capa[cz]\w*|limita\w*|ia)\b")
_SOBRE_MIM = re.compile(rf"{_EU}.{{0,60}}{_ASSUNTO}|{_ASSUNTO}.{{0,60}}{_EU}|\bquem (?:é|e) (?:a )?(?:voc[eê]|friday|jarvis|sexta-feira)\b",
                        re.I)

_USER_MEMORY_MARKER = "[MEMORIA DO USUARIO]"  # bloco de actions.save_memory.load_user_memory
# Trechos de uma mensagem de persona que sao a TAREFA da chamada (ver
# core.jarvis_persona): sobrevivem quando a persona longa sai.
_MARCAS_TAREFA = ("Instruções específicas da chamada:", "Instruções específicas deste agente:",
                  "Contexto secundário:")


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


def _e_persona(texto: str) -> bool:
    try:
        from core.jarvis_persona import JARVIS_PERSONA_MARKER, _IDENTITY_TAG
    except Exception:
        return False
    return _IDENTITY_TAG in texto or JARVIS_PERSONA_MARKER in texto


def _resgatar_da_persona(texto: str) -> list[str]:
    """O que nao e persona dentro da mensagem de persona: o bloco de memoria do
    usuario, a tarefa da chamada e o que veio depois da persona."""
    partes: list[str] = []
    mem_at = texto.find(_USER_MEMORY_MARKER)
    if mem_at >= 0:
        partes.append(texto[mem_at:].split("\n\n", 1)[0].strip())
    for marca in _MARCAS_TAREFA:
        at = texto.find(marca)
        if at >= 0:
            trecho = texto[at + len(marca):].strip()
            # a tarefa termina onde outra marca comeca
            for outra in _MARCAS_TAREFA:
                fim = trecho.find(outra)
                if fim >= 0:
                    trecho = trecho[:fim].strip()
            if trecho and _USER_MEMORY_MARKER not in trecho:
                partes.append(trecho)
    return partes


class JarvisAIClient:
    def __init__(self):
        cfg = get_config()
        self.embedding_model = cfg.embedding_model
        self.timeout = cfg.timeout
        self.max_retries = max(1, cfg.max_retries)
        # primeiro token pode demorar no cold start do modelo
        self.request_timeout = (3, max(120, self.timeout))
        self.health_timeout = (3, 5)
        self._session = _build_session()

    # modelo e URL sempre atuais (o main.py pode definir JARVIS_MODEL depois)
    @property
    def model(self) -> str:
        return modelo_conversa()

    @property
    def ollama_url(self) -> str:
        return ollama_url()

    def _offline_message(self) -> str:
        return (
            f"Sexta-Feira offline - Ollama nao responde em {self.ollama_url}. "
            "Verifique se o servico esta rodando e se JARVIS_OLLAMA_URL esta correto."
        )

    @staticmethod
    def _compress_for_local(messages: List[Dict]) -> List[Dict]:
        """Troca a persona longa pela curta (o modelo local roda com 4096 de
        contexto e a longa tem ~3 mil tokens). So a mensagem de persona sai;
        dela ficam a memoria do usuario e a tarefa da chamada. Qualquer outra
        mensagem de sistema (tarefa, internet, dica) passa inteira."""
        result: list[Dict] = []
        resgatado: list[str] = []
        tinha_persona = False
        for msg in messages:
            conteudo = str(msg.get("content", ""))
            if msg.get("role") == "system" and _e_persona(conteudo):
                tinha_persona = True
                resgatado.extend(_resgatar_da_persona(conteudo))
                continue
            result.append(msg)
        fato = _fato_do_dono()
        k = next((n for n, m in enumerate(result) if m.get("role") == "system"), None)
        if not tinha_persona and k is not None:
            # quem chamou trouxe as proprias instrucoes: elas ficam; so o nome
            # do dono entra (copia: o dict pode ser do historico da sessao)
            if fato.strip() not in str(result[k].get("content", "")):
                result[k] = {**result[k], "content": str(result[k].get("content", "")) + fato}
            return result
        base = _LOCAL_SYSTEM_PROMPT + fato + _ficha_se_preciso(messages)
        extras = [{"role": "system", "content": p} for p in resgatado]
        return [{"role": "system", "content": base}, *extras, *result]

    def _preparar(self, messages: List[Dict], compactar: bool) -> List[Dict]:
        # compactar=False: chamada interna (JSON, agentes) cujo prompt de
        # sistema E a tarefa: vai como veio
        return self._compress_for_local(messages) if compactar else list(messages)

    def _post_chat(self, corpo: Dict, timeout=None) -> str:
        """POST /api/chat sem streaming. Devolve o texto (sem <think>)."""
        endpoint = f"{self.ollama_url}/api/chat"
        try:
            with modelos.conversa(corpo["model"]):
                response = self._session.post(endpoint, json={**corpo, "stream": False},
                                              timeout=timeout or self.request_timeout)
        except requests.ConnectionError as exc:
            _abrir_disjuntor()
            raise OllamaIndisponivel(str(exc)) from exc
        except RequestException as exc:   # timeout de leitura: modelo lento, nao fora do ar
            raise OllamaErro(f"Ollama demorou demais: {exc}") from exc
        if response.status_code != 200:
            raise OllamaErro(f"Ollama {response.status_code}: {response.text[:200]}")
        try:
            data = response.json()
        except ValueError as exc:
            raise OllamaErro("resposta do Ollama nao e JSON") from exc
        return strip_think(data.get("message", {}).get("content", "")).strip()

    def responder(self, messages: List[Dict], *, timeout: float | None = None, compactar: bool = True,
                  json_mode: bool = False, pensar: bool = False, model: str | None = None,
                  **opts) -> str:
        """Resposta completa do modelo. Levanta OllamaIndisponivel/OllamaErro."""
        if _disjuntor_aberto():
            raise OllamaIndisponivel(self._offline_message())
        corpo = payload(self._preparar(messages, compactar), model=model, json_mode=json_mode,
                        pensar=pensar, **opts)
        req_timeout = (self.request_timeout[0], timeout) if timeout else None
        ultimo: Exception | None = None
        for tentativa in range(self.max_retries):
            try:
                texto = self._post_chat(corpo, timeout=req_timeout)
            except OllamaIndisponivel:
                raise
            except OllamaErro as exc:
                ultimo = exc
                if "demorou" in str(exc):   # repetir dobraria a espera
                    raise
            else:
                if texto:
                    _fechar_disjuntor()
                    return texto
                ultimo = OllamaErro("resposta vazia do modelo")
            if tentativa < self.max_retries - 1:
                time.sleep(min(2 ** tentativa, 4))
        raise ultimo or OllamaErro("sem resposta do modelo")

    def call(self, messages: List[Dict], stream=False, timeout: float | None = None,
             compactar: bool = True, **opts) -> str:
        """Como responder(), mas devolve o aviso "Sexta-Feira offline" em vez de
        levantar (rotas antigas esperam sempre uma string)."""
        try:
            return self.responder(messages, timeout=timeout, compactar=compactar, **opts)
        except OllamaIndisponivel:
            return self._offline_message()
        except OllamaErro as exc:
            logger.warning("Ollama falhou: %s", exc)
            return self._offline_message()

    def stream(self, messages: List[Dict], compactar: bool = True, pensar: bool = False,
               **opts) -> Generator[str, None, None]:
        """Tokens da resposta. Levanta OllamaIndisponivel/OllamaErro."""
        if compactar:                 # conversa: 512 (o padrao) cortava explicacao com codigo no meio
            opts.setdefault("num_predict", 1024)
        with modelos.conversa(opts.get("model")):
            yield from self._stream(messages, compactar, pensar, **opts)

    def _stream(self, messages: List[Dict], compactar: bool, pensar: bool, **opts) -> Generator[str, None, None]:
        if _disjuntor_aberto():
            raise OllamaIndisponivel(self._offline_message())
        corpo = payload(self._preparar(messages, compactar), stream=True, pensar=pensar, **opts)
        try:
            response = self._session.post(f"{self.ollama_url}/api/chat", json=corpo,
                                          timeout=self.request_timeout, stream=True)
        except requests.ConnectionError as exc:
            _abrir_disjuntor()
            raise OllamaIndisponivel(self._offline_message()) from exc
        except RequestException as exc:
            raise OllamaErro(f"Ollama demorou demais: {exc}") from exc
        with response:
            if response.status_code != 200:
                raise OllamaErro(f"Ollama {response.status_code}: {response.text[:200]}")
            filtro = _ThinkFilter()
            try:
                for line in response.iter_lines():
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except ValueError:
                        continue
                    if data.get("error"):
                        raise OllamaErro(str(data["error"]))
                    out = filtro.feed(data.get("message", {}).get("content", ""))
                    if out:
                        yield out
                    if data.get("done"):
                        if data.get("done_reason") == "length":
                            logger.warning("[LLM] resposta cortada no limite de %s tokens", corpo["options"]["num_predict"])
                        break
            except RequestException as exc:
                raise OllamaErro(f"conexao com o Ollama caiu: {exc}") from exc
            resto = filtro.flush()
            if resto:
                yield resto
        _fechar_disjuntor()

    async def stream_chat(self, messages: List[Dict], on_token: Callable[[str], Awaitable[None]],
                          compactar: bool = True) -> str:
        """stream() numa thread, entregando cada token a on_token no loop."""
        loop = asyncio.get_running_loop()
        fila: asyncio.Queue = asyncio.Queue()
        fim = object()

        def _produzir():
            try:
                for tok in self.stream(messages, compactar=compactar):
                    loop.call_soon_threadsafe(fila.put_nowait, tok)
            except Exception as exc:  # entregue ao loop e relancado la
                loop.call_soon_threadsafe(fila.put_nowait, exc)
            finally:
                loop.call_soon_threadsafe(fila.put_nowait, fim)

        tarefa = loop.run_in_executor(None, _produzir)
        partes: list[str] = []
        erro: Exception | None = None
        while True:
            item = await fila.get()
            if item is fim:
                break
            if isinstance(item, Exception):
                erro = item
                continue
            partes.append(item)
            await on_token(item)
        await tarefa
        if erro is not None and not partes:
            raise erro
        return "".join(partes)

    def embed(self, text: str) -> List[float]:
        if _disjuntor_aberto():
            return []
        # Embedding na CPU (modelo pequeno, rapido): na GPU ele disputava VRAM
        # com o LLM e o Whisper e rodava dividido (74% CPU / 26% GPU).
        corpo = {"model": self.embedding_model, "prompt": text, "options": {"num_gpu": 0}}
        try:
            response = self._session.post(f"{self.ollama_url}/api/embeddings", json=corpo,
                                          timeout=self.request_timeout)
            if response.status_code == 200:
                return response.json().get("embedding", [])
            logger.warning("Embed falhou: %s", response.status_code)
        except Exception as e:
            # Falha de embedding NAO abre o disjuntor: antes um erro aqui
            # deixava o chat inteiro respondendo "Sexta-Feira offline".
            logger.warning("Embed erro: %s", e)
        return []

    def health_check(self) -> Dict:
        try:
            response = self._session.get(f"{self.ollama_url}/api/tags", timeout=self.health_timeout)
            if response.status_code == 200:
                lista = response.json().get("models", [])
                modelos.anotar(lista)
                return {"ok": True, "model": self.model, "models": [m["name"] for m in lista]}
            return {"ok": False, "error": f"Status {response.status_code}"}
        except Exception as e:
            logger.warning("Ollama /api/tags falhou: %s", e)
            return {"ok": False, "error": str(e)}


def _build_session(pool: int = 6) -> requests.Session:
    session = requests.Session()
    # so erro de conexao repete aqui; o resto e decidido em responder()
    adapter = HTTPAdapter(pool_connections=pool, pool_maxsize=pool,
                          max_retries=Retry(total=0, connect=2, read=0, backoff_factor=0.5))
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


_client: JarvisAIClient | None = None


def get_ai_client() -> JarvisAIClient:
    global _client
    if _client is None:
        _client = JarvisAIClient()
    return _client


def is_ollama_available() -> bool:
    """Disponibilidade do Ollama; fecha o disjuntor cedo se ele voltou."""
    if not _disjuntor_aberto():
        return True
    try:
        if requests.get(ollama_url() + "/api/tags", timeout=(1, 2)).status_code == 200:
            _fechar_disjuntor()
            return True
    except Exception:
        pass
    return False


def camadas_na_gpu() -> int | None:
    """JARVIS_LLM_NUM_GPU: camadas do modelo na GPU (vazio = o Ollama decide).

    A conta do Ollama e conservadora: na RTX 4050 de 6 GB ele poe 29 das 37
    camadas do qwen3:8b na GPU (21 tokens/s) e deixa 1,4 GB livres; com as 37
    (e flash attention + cache q8_0 no servico) da 36 tokens/s."""
    valor = os.getenv("JARVIS_LLM_NUM_GPU", "").strip()
    try:
        return int(valor) if valor else None
    except ValueError:
        logger.warning("[PREWARM] JARVIS_LLM_NUM_GPU invalido: %r", valor)
        return None


def carregar_modelo_sync() -> None:
    """Carrega o modelo de conversa na GPU, com o contexto e o keep_alive do
    chat. Unico lugar que faz isso: partida, Whisper (stt_precise) e construtor
    (depois do modelo de codigo) chamam esta funcao.

    So esta carga manda num_gpu: pedido sem num_gpu nao faz o Ollama
    recarregar, entao as conversas seguem com o modelo como foi carregado."""
    def _post(opts: Dict):
        return requests.post(f"{ollama_url()}/api/chat", timeout=(3, 180), json={
            "model": modelo_conversa(), "messages": [], "keep_alive": LLM_KEEP_ALIVE, "options": opts})

    opts: Dict = {"num_ctx": LLM_NUM_CTX}
    camadas = camadas_na_gpu()
    try:
        if camadas is not None:
            r = _post({**opts, "num_gpu": camadas})
            if r.status_code == 200:
                return
            # Outro programa usando a GPU: carregar no automatico e mais
            # lento, mas responde; com num_gpu fixo o modelo nem subiria.
            logger.warning("[PREWARM] %d camadas nao couberam na GPU (%s); carregando no automatico",
                           camadas, r.text[:160])
        _post(opts)
    except Exception as exc:
        logger.warning("[PREWARM] %s", exc)


async def carregar_modelo() -> None:
    """carregar_modelo_sync numa thread: na partida nao trava o loop."""
    await asyncio.to_thread(carregar_modelo_sync)
