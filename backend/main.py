"""Sexta-Feira Backend — FastAPI v9.0"""
import asyncio
import json
import logging
import os
import re
import sys
import time
import uuid
from typing import List

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

# JARVIS_LOG_DIR: os testes apontam para uma pasta temporaria (conftest.py)
LOG_DIR = os.getenv('JARVIS_LOG_DIR') or os.path.join(BACKEND_DIR, 'logs')
os.makedirs(LOG_DIR, exist_ok=True)

from logging.handlers import RotatingFileHandler as _RFH
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.StreamHandler(),
        _RFH(
            os.path.join(LOG_DIR, 'jarvis.log'),
            maxBytes=10 * 1024 * 1024,  # 10 MB por arquivo
            backupCount=5,
            encoding='utf-8'
        ),
    ]
)
log = logging.getLogger('Sexta-Feira')

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from config import get_config
from schemas.ws_messages import idle_msg, speaking_msg, thinking_msg

_cfg = get_config()

# ── Guardian / Security ────────────────────────────────────────────────────────
_guardian = None
_JARVIS_SECRET = os.getenv('JARVIS_SECRET_KEY', '')
if _JARVIS_SECRET:
    try:
        from security.guardian import init_guardian
        _guardian = init_guardian(_JARVIS_SECRET)
        log.info('[SECURITY] Guardian: ATIVO (tokens HMAC-SHA256 + detecção de ameaças)')
    except Exception as _ge:
        log.warning('[SECURITY] Guardian não carregado: %s', _ge)
else:
    log.info('[SECURITY] JARVIS_SECRET_KEY não definida — Guardian desativado (modo aberto)')

# ── CORS ───────────────────────────────────────────────────────────────────────
_raw_origins = _cfg.cors_origins.strip()
CORS_ORIGINS: List[str] = (
    ["*"] if _raw_origins == "*"
    else [o.strip() for o in _raw_origins.split(",") if o.strip()]
)

app = FastAPI(
    title='Sexta-Feira v8.0',
    version='8.0.0',
    description='SEXTA-FEIRA — assistente pessoal. Personal AI Backend.',
    docs_url='/docs',
    redoc_url='/redoc',
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)


# ── Anti-CSRF: POST/PUT/DELETE de outro site sao recusados ─────────────────────
# Formulario/multipart/POST sem corpo nao passam pelo preflight do CORS: um
# site qualquer conseguia mandar audio para /voice/command (que aciona o
# agente do computador) ou chamar /security/lockdown.
@app.middleware("http")
async def _anti_csrf(request: Request, call_next):
    from middleware.origin_policy import host_permitido
    if not host_permitido(request.headers.get('host')):
        log.warning('[HOST] %s recusado: endereco %s', request.url.path, request.headers.get('host'))
        return JSONResponse(status_code=400, content={'error': 'endereço não reconhecido'})
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        from middleware.origin_policy import pedido_cruzado
        ip = request.client.host if request.client else None
        if pedido_cruzado(request.headers, ip):
            log.warning('[CSRF] %s %s recusado — origem %s', request.method, request.url.path,
                        request.headers.get("origin") or request.headers.get("sec-fetch-site"))
            return JSONResponse(status_code=403, content={'error': 'origem não autorizada'})
    return await call_next(request)

# ── Request-ID + Timing middleware ─────────────────────────────────────────────
@app.middleware("http")
async def _request_id_timing(request: Request, call_next):
    req_id = request.headers.get("X-Request-ID") or f"j{uuid.uuid4().hex[:10]}"
    t0 = time.monotonic()
    response = await call_next(request)
    elapsed_ms = round((time.monotonic() - t0) * 1000)
    response.headers["X-Request-ID"] = req_id
    response.headers["X-Response-Time"] = f"{elapsed_ms}ms"
    response.headers["X-JARVIS-Version"] = "9.0"
    return response

# ── Security Middleware Stack ──────────────────────────────────────────────────
try:
    from middleware.security_headers import SecurityHeadersMiddleware
    app.add_middleware(SecurityHeadersMiddleware)
    log.info('[SECURITY] SecurityHeaders: ATIVO')
except Exception as e:
    log.warning('[SECURITY] SecurityHeaders não carregado: %s', e)

try:
    from middleware.input_guard import InputGuardMiddleware
    app.add_middleware(InputGuardMiddleware)
    log.info('[SECURITY] InputGuard (anti-injection): ATIVO')
except Exception as e:
    log.warning('[SECURITY] InputGuard não carregado: %s', e)

try:
    from middleware.audit import AuditMiddleware
    app.add_middleware(AuditMiddleware)
    log.info('[SECURITY] AuditLog: ATIVO → logs/audit.jsonl')
except Exception as e:
    log.warning('[SECURITY] AuditLog não carregado: %s', e)

try:
    from middleware.rate_limiter import rate_limit_middleware
    from starlette.middleware.base import BaseHTTPMiddleware
    app.add_middleware(BaseHTTPMiddleware, dispatch=rate_limit_middleware)
    log.info('[SECURITY] RateLimiter: ATIVO')
except Exception as e:
    log.warning('[SECURITY] RateLimiter não carregado: %s', e)

# ── Guardian security middleware ───────────────────────────────────────────────
# Roda quando JARVIS_SECRET_KEY está definida — valida token Bearer em todas as rotas
# (exceto /health, /ping, /sw.js, /manifest.json, /static/)
if _guardian:
    @app.middleware("http")
    async def _guardian_middleware(request: Request, call_next):
        ip = request.client.host if request.client else "unknown"
        path = request.url.path
        method = request.method

        # Leitura do body (limitada a 8KB para payload scan)
        body = ""
        if method in ("POST", "PUT", "PATCH"):
            try:
                raw = await request.body()
                body = raw[:8192].decode("utf-8", errors="replace")
            except Exception:
                pass

        token = ""
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
        if not token:
            token = request.query_params.get("auth", "")

        user_agent = request.headers.get("User-Agent", "")

        allowed, status_code, detail = _guardian.check_request(
            ip=ip, path=path, method=method,
            body=body, user_agent=user_agent, token=token,
        )

        if not allowed:
            return JSONResponse(
                {"error": "Acesso negado", "detail": detail},
                status_code=status_code,
                headers={"X-JARVIS-Blocked": "true"},
            )

        return await call_next(request)

# ── Optional Bearer-token auth (legado — substituído pelo Guardian quando JARVIS_SECRET_KEY definida) ──
_API_KEY = _cfg.api_key.strip()

if _API_KEY:
    _PUBLIC_PATHS = {"/", "/health", "/status", "/docs", "/openapi.json", "/redoc"}

    @app.middleware("http")
    async def _auth(request: Request, call_next):
        if request.url.path in _PUBLIC_PATHS:
            return await call_next(request)
        # WebSocket: aceita token via query param ?token=...
        if request.url.path.startswith("/ws"):
            ws_token = request.query_params.get("token", "")
            if ws_token == _API_KEY:
                return await call_next(request)
            # Sem token → recusa (retorna 401; o WS client verá onclose)
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or auth[7:] != _API_KEY:
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        return await call_next(request)

# ── Static frontend ────────────────────────────────────────────────────────────
FRONTEND_DIR = os.path.join(os.path.dirname(BACKEND_DIR), 'frontend')
if os.path.exists(FRONTEND_DIR):
    class _Estaticos(StaticFiles):
        """Sempre conferidos no servidor (304 se nao mudou). Sem isto o Chrome
        guardava um app.js velho por dias e o misturava com os arquivos novos."""
        def file_response(self, *a, **k):
            r = super().file_response(*a, **k)
            r.headers['Cache-Control'] = 'no-cache'
            return r
    app.mount('/static', _Estaticos(directory=FRONTEND_DIR), name='static')


@app.get('/', include_in_schema=False)
async def serve_frontend():
    index = os.path.join(FRONTEND_DIR, 'index.html')
    if os.path.exists(index):
        # ?v= muda a cada edicao: nem um cache antigo mistura versoes
        def _versao(m):
            arq = os.path.join(FRONTEND_DIR, m.group(1))
            return f'/static/{m.group(1)}?v={int(os.path.getmtime(arq))}' if os.path.exists(arq) else m.group(0)
        with open(index, encoding='utf-8') as f:
            import extras
            from pathlib import Path
            pagina = f.read().replace('</body>', extras.da_tela(Path(FRONTEND_DIR)) + '\n</body>', 1)
            html = re.sub(r'/static/([\w./-]+\.(?:js|css))(?=")', _versao, pagina)
        return HTMLResponse(html, headers={'Cache-Control': 'no-cache'})
    return {'message': 'Sexta-Feira API v9.0'}


@app.get('/sw.js', include_in_schema=False)
async def serve_service_worker():
    """Serve o service worker com escopo raiz para PWA funcionar corretamente."""
    sw_path = os.path.join(FRONTEND_DIR, 'sw.js')
    if os.path.exists(sw_path):
        return FileResponse(
            sw_path,
            media_type='application/javascript',
            headers={'Service-Worker-Allowed': '/'},
        )
    return JSONResponse({'error': 'sw.js not found'}, status_code=404)


@app.get('/manifest.json', include_in_schema=False)
async def serve_manifest():
    """Serve o manifest PWA para instalação em mobile."""
    m_path = os.path.join(FRONTEND_DIR, 'manifest.json')
    if os.path.exists(m_path):
        return FileResponse(m_path, media_type='application/manifest+json')
    return JSONResponse({'error': 'manifest.json not found'}, status_code=404)


# ── WebSocket connection manager ───────────────────────────────────────────────
class ConnectionManager:
    """Janelas conectadas. "Locais" = abertas no proprio PC (localhost); as
    outras vem do celular/notebook pelo Tailscale. Comandos da escuta local e
    do Super+J vao so para as locais: senao o iPhone executaria a mesma ordem."""

    def __init__(self):
        self.active: List[WebSocket] = []
        self.locais: set = set()
        # Janela do PC que fala e executa. Com duas abertas, as duas falavam
        # juntas e cada comando de voz rodava duas vezes.
        self.principal: WebSocket | None = None
        self.unica_ate = 0.0           # o icone acabou de abrir uma janela: so a ultima fica
        self._mudas: set = set()       # janelas ja avisadas de que nao falam

    @staticmethod
    def _eh_local(ws: WebSocket) -> bool:
        from urllib.parse import urlsplit
        origin = ws.headers.get('origin') or ''
        host = (urlsplit(origin).hostname or '') if origin else 'localhost'
        return host in ('localhost', '127.0.0.1', '::1', 'testserver')

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)
        if self._eh_local(ws):
            self.locais.add(id(ws))
            if time.time() < self.unica_ate:     # clique duplo no icone: duas abriam juntas
                await self.fechar_locais(menos=ws)
            if self.principal is None:
                self.principal = ws
            await self._avisar_papeis()
        log.info('[WS] Conectado (%s). Total: %d', 'PC' if id(ws) in self.locais else 'remoto', len(self.active))

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)
        self.locais.discard(id(ws))
        self._mudas.discard(id(ws))
        if ws is self.principal:
            restantes = self.janelas_locais()
            self.principal = restantes[-1] if restantes else None
            if self.principal:
                asyncio.get_running_loop().create_task(self._avisar_papeis())

    async def fechar_locais(self, menos: WebSocket | None = None) -> int:
        """Manda as janelas do PC sairem de cena. Devolve quantas."""
        velhas = [w for w in self.janelas_locais() if w is not menos]
        for w in velhas:
            try:
                await w.send_json({'type': 'substituida'})
            except Exception:
                pass
            self.disconnect(w)
        return len(velhas)

    async def assumir(self, ws: WebSocket) -> None:
        """O dono usou esta janela: ela passa a ser a que fala."""
        if id(ws) in self.locais and ws is not self.principal:
            self.principal = ws
            await self._avisar_papeis()

    async def _avisar_papeis(self) -> None:
        """Avisa so quem mudou de papel (uma janela sozinha nao recebe nada)."""
        for w in self.janelas_locais():
            muda = w is not self.principal
            if muda == (id(w) in self._mudas):
                continue
            (self._mudas.add if muda else self._mudas.discard)(id(w))
            try:
                await w.send_json({'type': 'voz', 'principal': not muda})
            except Exception as e:
                log.debug('[WS] aviso de papel: %s', e)

    def janelas_locais(self) -> List[WebSocket]:
        return [w for w in self.active if id(w) in self.locais]

    async def enviar_locais(self, msg: dict) -> int:
        """Manda para a janela do PC que fala; devolve 1, ou 0 sem janela."""
        while self.principal is not None:
            ws = self.principal
            try:
                await ws.send_json(msg)
                return 1
            except Exception:
                self.disconnect(ws)
        return 0

    async def broadcast(self, msg: dict):
        dead = []
        for ws in self.active:
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()


@app.post('/voice/janela_nova')
async def voice_janela_nova():
    """O icone vai abrir uma janela: as que ja estao abertas no PC fecham."""
    manager.unica_ate = time.time() + 15
    return {'janelas': await manager.fechar_locais()}


@app.post('/voice/ouvir')
async def voice_ouvir():
    """Atalho global (Super+J): manda a interface aberta comecar a ouvir, como
    o botao do microfone. Pressionar de novo durante a escuta encerra.
    Outro site nao chama isto: o anti-CSRF recusa POST de outra origem."""
    n = len(manager.janelas_locais())
    if n:
        try:
            from voice_v2.escuta_local import instancia
            if instancia():
                instancia().pausar(12)   # a janela vai gravar: a escuta local nao duplica
        except Exception:
            pass
        await manager.enviar_locais({'type': 'ouvir'})
    return {'janelas': n}


# ── Router loader (executado no nível de módulo — rotas disponíveis imediatamente) ──
# Chamado no nível de módulo para que as rotas estejam disponíveis desde o import
# (TestClient e imports diretos funcionam sem precisar do evento startup)
def _mount_routers():
    cfg_map = [
        # (module,              url_prefix,       required)
        ('routes.health',       '',               True),
        ('routes.chat',         '/chat',          True),
        ('routes.agents',       '/agents',        False),
        ('routes.jarvis_tts',   '/tts-iron',      False),
        ('routes.intro',        '/intro',         False),  # musica de abertura + saudacao
        ('routes.memory',       '/memory',        False),
        ('routes.voice',        '/voice',         False),
        # ── Sexta-Feira v7.0: Power routes ──────────────────────────────────────
        ('routes.investigate',  '/investigate',   False),  # OSINT: phone/IP/email
        ('routes.analyze',      '/analyze',       False),  # Code analysis + errors
        ('routes.architect',    '/architect',     False),  # System architecture planner
        # ── Sexta-Feira v8.0: Generation + Task queue ───────────────────────────
        ('routes.generate',     '/generate',      False),  # Code/docs/diagrams/tests generation
        # ── Sexta-Feira v9.0: Security dashboard ───────────────────────────────────
        ('routes.security',     '/security',      False),  # Auth tokens + threat dashboard
        ('routes.saude',        '/status',        False),  # Painel de saude da interface
        ('routes.push',         '/push',          False),  # Notificacoes no iPhone (Web Push)
        ('routes.obra',         '/obra',          False),  # Obra em andamento (orquestrador local)
    ]
    for module, prefix, required in cfg_map:
        try:
            mod = __import__(module, fromlist=['router'])
            app.include_router(mod.router, prefix=prefix)
            log.info('[ROUTES] Carregado: %s%s', module, prefix or '/')
        except ImportError as e:
            if required:
                log.error('[ROUTES] CRITICO %s: %s', module, e)
            else:
                log.debug('[ROUTES] Opcional nao carregado: %s — %s', module, e)
        except Exception as e:
            log.warning('[ROUTES] %s falhou: %s', module, e)


# Registrar todas as rotas imediatamente ao importar o módulo
_mount_routers()


def _montar_extras():
    import extras
    extras.montar(app)

    @app.get('/x', tags=['extras'])
    def lista_de_extras():
        """Os extras, se estao ligados e a ultima falha de cada um."""
        return {'extras': extras.estado()}


_montar_extras()

# v6: recursos atrás de feature flags. Com todas desligadas só existem
# GET /api/features e o WS /ws/v6 (vazio): o app se comporta como a v5.
try:
    from features.mount import mount as _mount_v6
    _mount_v6(app)
except Exception as _v6e:
    log.error('[V6] recursos não montados: %s', _v6e)

# ── Lifecycle ──────────────────────────────────────────────────────────────────
@app.on_event('startup')
async def startup():
    log.info('=' * 50)
    log.info('Sexta-Feira v8.0 iniciando...')
    log.info('Ollama: %s', _cfg.ollama_url)

    # Seleciona modelo por RAM (JARVIS_MODEL manual sempre tem prioridade)
    try:
        from utils.model_selector import resolve_model
        resolved = resolve_model(_cfg)
        if resolved != _cfg.local_model:
            os.environ['JARVIS_MODEL'] = resolved
            os.environ['JARVIS_LOCAL_MODEL'] = resolved
            log.info('Model : %s (auto-selecionado por RAM)', resolved)
        else:
            log.info('Model : %s', _cfg.local_model)
    except Exception as _e:
        log.warning('[MODEL_SEL] %s — usando %s', _e, _cfg.local_model)

    auth_status = 'habilitado' if _API_KEY else 'desabilitado (local)'
    log.info('Auth  : %s', auth_status)
    log.info('CORS  : %s', CORS_ORIGINS)

    # Registrar callback do Guardian para broadcast de alertas via WebSocket
    if _guardian:
        async def _broadcast_security_alert(payload: dict):
            await manager.broadcast(payload)
        _guardian.register_alert_callback(_broadcast_security_alert)
        log.info('[SECURITY] Alertas de ameaça conectados ao WebSocket.')

    # Bancada de pentest: porta propria (127.0.0.1:8077), so com JARVIS_PENTEST_KEY.
    # Fica fora do WAF do chat de proposito — ver backend/pentest/server.py.
    try:
        from pentest.server import start_background as _pentest_start
        app.state.pentest_task = await _pentest_start()
    except Exception as _pe:
        log.warning('[PENTEST] bancada nao subiu: %s', _pe)

    asyncio.create_task(_init_voice())
    asyncio.create_task(_lembretes())
    if os.getenv('JARVIS_TEST_MODE') != '1' and os.getenv('JARVIS_NO_DESKTOP') != '1':
        from services import base_pessoal
        asyncio.create_task(base_pessoal.laco())
    import extras
    extras.iniciar(asyncio.get_running_loop(), _falar_ao_dono, lacos=os.getenv('JARVIS_NO_DESKTOP') != '1')
    asyncio.create_task(_prewarm_ollama())
    asyncio.create_task(_check_model_health())

    await manager.broadcast(idle_msg('Sexta-Feira online. Ready, Sir.'))
    log.info('Sexta-Feira pronta.')
    log.info('=' * 50)


async def _falar_ao_dono(msg: str):
    """Aviso espontaneo (lembrete, site pronto): janela do PC; senao qualquer
    janela aberta (iPhone); senao a caixa de som do PC. E notificacao no
    iPhone, a menos que o app do iPhone esteja aberto e ja tenha falado."""
    falou_no_celular = False
    if not await manager.enviar_locais(speaking_msg(msg)):
        if manager.active:
            await manager.broadcast(speaking_msg(msg))
            falou_no_celular = any(id(w) not in manager.locais for w in manager.active)
        else:
            from voice_v2.escuta_local import tocar_wav
            from routes.jarvis_tts import sintetizar_wav
            audio = await sintetizar_wav(msg)
            if audio:
                await asyncio.to_thread(tocar_wav, audio)
    if not falou_no_celular:
        try:
            from services import notificacoes
            titulo = 'Lembrete' if msg.lower().startswith(('lembrete', 'senhor, lembrete', 'senhor, o tempo', 'hora de')) else 'Sexta-Feira'
            notificacoes.enviar_em_segundo_plano(titulo, msg)
        except Exception as e:
            log.debug('[PUSH] %s', e)


async def _lembretes():
    """Dispara lembretes/timers na hora: a interface fala e aparece notificacao."""
    if os.getenv('JARVIS_NO_DESKTOP') == '1':
        return
    try:
        from services import construtor
        construtor.configurar(asyncio.get_running_loop(), _falar_ao_dono)
    except Exception as e:
        log.warning('[CONSTRUTOR] indisponivel: %s', e)
    try:
        from services import lembretes
    except Exception as e:
        log.warning('[LEMBRETE] modulo indisponivel: %s', e)
        return

    await lembretes.laco(_falar_ao_dono)


async def _init_voice():
    # JARVIS_VOICE_ENABLED=false desliga tudo (antes a opcao so aparecia no
    # /health e o Whisper subia na GPU mesmo assim).
    if os.getenv('JARVIS_VOICE_ENABLED', 'true').strip().lower() in ('false', '0', 'no', 'off'):
        log.info('[VOICE] desligada (JARVIS_VOICE_ENABLED=false)')
        return
    await asyncio.sleep(2)
    # Whisper do comando de voz ja carregado: o primeiro "Sexta-Feira, ..." nao
    # paga a carga do modelo.
    if os.getenv('JARVIS_NO_DESKTOP') != '1':
        try:
            from voice_v2.stt_precise import aquecer
            aquecer()
        except Exception as e:
            log.warning('[STT] aquecimento falhou: %s', e)
        # a lista de vozes vem da rede: sem isso a primeira fala esperava por ela
        from routes.jarvis_tts import _perfil_de_voz
        asyncio.create_task(_perfil_de_voz(None))
    try:
        from voice_v2.resilient_loader import load_voice_safe
        result = load_voice_safe()
        mode = result.get('mode', 'none')
        log.info('[VOICE] Modo: %s', mode)
        if mode in ('tts_only', 'full'):
            asyncio.create_task(_speak_boot())
    except Exception as e:
        log.warning('[VOICE] %s', e)

    if os.getenv('JARVIS_HEADSET_MODE', 'false').lower() == 'true':
        asyncio.create_task(_init_headset_pipeline())

    if os.getenv('JARVIS_ESCUTA_LOCAL', '1') != '0' and os.getenv('JARVIS_NO_DESKTOP') != '1':
        asyncio.create_task(_init_escuta_local())

    # celular fora do Tailscale ha dias: aviso por notificacao (vai pela Apple)
    from services import celular as _celular
    if _celular.ligado() and os.getenv('JARVIS_NO_DESKTOP') != '1':
        asyncio.create_task(_celular.laco())

    # prova fixa toda noite (as 2h): avisa se um erro corrigido voltou
    from services import prova_noturna as _prova_noturna
    if _prova_noturna.ligado() and os.getenv('JARVIS_NO_DESKTOP') != '1':
        asyncio.create_task(_prova_noturna.laco())

    # treino noturno do modelo proprio (as 3h, processo separado)
    from training import noturno as _noturno
    if _noturno.ligado() and os.getenv('JARVIS_NO_DESKTOP') != '1':
        asyncio.create_task(_noturno.laco())


_STOP_FALA = re.compile(r"^(para|pare|parar|chega|silencio|silêncio|cala a boca|cala|stop)\W*$", re.I)


async def _executar_comando_voz(cmd: str):
    """Comando ouvido pela escuta local. Com a janela aberta, ela executa (fala,
    painel, pergunta de volta); sem janela, o backend executa e fala sozinho."""
    if await manager.enviar_locais({'type': 'comando_voz', 'texto': cmd}):
        return
    from services import chat_service, fala_longa
    _calar_fala_local()
    if _STOP_FALA.match(cmd):
        return
    frases = fala_longa.continuar(cmd)
    if frases is None:
        r = await asyncio.to_thread(lambda: chat_service.coletar(chat_service.eventos(cmd, 'voz_local')))
        import extras
        resposta = extras.fala_inteira(r.get('fala') or r['response'] or '')
        log.info('[ESCUTA] resposta (sem janela): %s', (resposta or '')[:120])
        frases = fala_longa.dividir(fala_longa.pedacos(resposta))
    if len(frases) <= 3:
        await _falar_local(frases)
        return
    # resposta comprida: a escuta segue livre para ouvir "Sexta-Feira, para"
    _fala_local['tarefa'] = asyncio.create_task(_falar_local(frases, abrir=True))


_fala_local: dict = {'tarefa': None, 'falta': []}


def _calar_fala_local() -> None:
    """Pedido novo (ou "para") no meio da fala: corta e guarda o que faltava para o "continua"."""
    tarefa = _fala_local['tarefa']
    if not tarefa or tarefa.done():
        return
    from services import fala_longa
    from voice_v2.escuta_local import parar_wav
    fala_longa.parou([f for f in _fala_local['falta'] if f != fala_longa.PERGUNTA] + fala_longa.guardado())
    tarefa.cancel()
    parar_wav()


async def _falar_local(frases: list[str], abrir: bool = False) -> None:
    from routes.jarvis_tts import sintetizar_wav
    from voice_v2.escuta_local import instancia as _escuta, tocar_wav
    # sintetiza as proximas enquanto uma toca; a primeira sai sem esperar as outras
    sinteses = [asyncio.create_task(sintetizar_wav(f)) for f in frases[:3]]
    try:
        for i, frase in enumerate(frases):
            _fala_local['falta'] = frases[i:]
            if len(sinteses) < min(len(frases), i + 3):
                sinteses.append(asyncio.create_task(sintetizar_wav(frases[len(sinteses)])))
            audio = await sinteses[i]
            if audio:
                if _escuta():
                    _escuta().voz('tocando', frase)
                await asyncio.to_thread(tocar_wav, audio)
    finally:
        for tarefa in sinteses:
            tarefa.cancel()
        if _escuta():
            _escuta().voz('fim')
    if abrir and _escuta():
        _escuta().conversa.abrir(pergunta=frases[-1].endswith('?'))


async def _init_escuta_local():
    await asyncio.sleep(6)  # depois do Whisper carregar
    try:
        from voice_v2 import escuta_local
        escuta_local.iniciar(asyncio.get_running_loop(), _executar_comando_voz)
    except Exception as e:
        log.warning('[ESCUTA] nao iniciou (sem microfone?): %s', e)


async def _init_headset_pipeline():
    """Start headset listener pipeline for hands-free voice interaction."""
    await asyncio.sleep(4)
    try:
        from voice_v2.voice_pipeline_v3 import get_voice_pipeline
        import main as _main_mod
        pipeline = get_voice_pipeline()
        pipeline.manager = _main_mod.manager
        await pipeline.initialize()
        log.info('[HEADSET_PIPELINE] Hands-free mode active')
    except Exception as e:
        log.warning('[HEADSET_PIPELINE] Could not start: %s', e)

    # ── Wake word engine ─────────────────────────────────────────────────────
    if os.getenv('JARVIS_WAKE_WORD_ENABLED', 'true').lower() == 'true':
        await asyncio.sleep(2)
        try:
            from voice_v2.wake_word import start_wake_word
            from voice_v2.voice_pipeline_v3 import get_voice_pipeline as _gvp

            _pipeline = _gvp()

            async def _on_wake(audio):
                """Callback: processa áudio capturado após wake word."""
                await _pipeline._on_audio(audio)

            loop = asyncio.get_event_loop()
            start_wake_word(on_wake=_on_wake, loop=loop)
            log.info('[WAKE_WORD] Engine ativo — diga "Hey Sexta-Feira" para ativar')
        except Exception as e:
            log.warning('[WAKE_WORD] Não foi possível iniciar: %s', e)


async def _speak_boot():
    await asyncio.sleep(1)
    try:
        from routes.intro import saudacao
        from voice_v2.output import speak
        await speak(saudacao())
    except Exception as e:
        log.debug('[BOOT_TTS] %s', e)


async def _prewarm_ollama():
    """Modelo de conversa carregado na GPU antes da primeira pergunta. Roda
    numa thread: na versao antiga a chamada sincrona travava o servidor
    inteiro (WebSocket e rotas) enquanto o modelo carregava. O Whisper so
    sobe depois do modelo (stt_precise._esperar_llm_na_gpu)."""
    from ai.client import carregar_modelo
    await carregar_modelo()
    log.info('[PREWARM] modelo carregado')


async def _check_model_health():
    """Avisa no log se o modelo configurado nao esta no Ollama."""
    await asyncio.sleep(3)
    try:
        from ai.client import get_ai_client
        client = get_ai_client()
        result = await asyncio.to_thread(client.health_check)
        if not result.get("ok"):
            log.warning("[STARTUP] Ollama não disponível — modo offline")
        elif not any(m == client.model or m.split(":")[0] == client.model for m in result.get("models", [])):
            log.warning("[STARTUP] Modelo '%s' não está no Ollama: rode 'ollama pull %s'",
                        client.model, client.model)
        else:
            log.info("[STARTUP] Modelo '%s' disponível", client.model)
    except Exception as e:
        log.warning("[STARTUP] Health check do modelo falhou: %s", e)


# ── WebSocket endpoint ─────────────────────────────────────────────────────────
def _controle_ws(data: str) -> str | None:
    """
    'ping' ou 'pong' se a mensagem for heartbeat, None se for conteúdo.

    O app.js manda o heartbeat como JSON ({"type":"ping"}) e responde ao ping
    do servidor com {"type":"pong"}; só '__ping__' era reconhecido, então
    cada heartbeat virava uma pergunta ao LLM, a cada 20-30 s.
    """
    t = data.strip()
    if t == '__ping__':
        return 'ping'
    if t.startswith('{') and len(t) < 200:
        try:
            import json
            tipo = json.loads(t).get('type')
        except (ValueError, AttributeError):
            return None
        if tipo in ('ping', 'pong'):
            return tipo
    return None


@app.websocket('/ws/jarvis')
async def websocket_endpoint(ws: WebSocket, session_id: str = ''):
    # ── WS Guard: validar IP e origem ─────────────────────────────────────────
    try:
        from middleware.ws_guard import check_ws_allowed
        client_ip = ws.client.host if ws.client else "unknown"
        origin = ws.headers.get("origin")
        allowed, reason = check_ws_allowed(client_ip, origin, ws.headers.get("host"))
    except Exception as e:
        # Fail-closed: antes um erro aqui liberava a conexao.
        allowed, reason = False, f"guard indisponivel: {e}"
    if not allowed:
        await ws.close(code=1008, reason=reason[:120])
        log.warning('[WS] Conexão recusada: %s — %s', ws.client.host if ws.client else '?', reason)
        return

    # ── Guardian: o middleware HTTP não cobre WebSocket, então o token
    # (?auth=, enviado pelo frontend) é validado aqui. Fail-closed.
    if _guardian:
        client_ip = ws.client.host if ws.client else "unknown"
        ok, reason = _guardian.check_ws(client_ip, ws.query_params.get('auth', ''))
        if not ok:
            await ws.close(code=1008, reason=reason)
            log.warning('[WS] Conexão recusada pelo Guardian: %s — %s', client_ip, reason)
            return
    await manager.connect(ws)

    # Accept a stable session_id from the client (stored in localStorage).
    # If none provided, generate a new one and return it so the client can persist it.
    if not session_id:
        session_id = f'ws_{uuid.uuid4().hex[:16]}'
    from services import permissoes
    permissoes.marcar_origem(session_id, permissoes.veio_do_pc(ws))

    try:
        init_msg = idle_msg('Sexta-Feira online. Awaiting your command, Sir.')
        init_msg['session_id'] = session_id
        await ws.send_json(init_msg)

        async def _heartbeat():
            while ws in manager.active:
                await asyncio.sleep(20)
                try:
                    await ws.send_json({'type': 'ping'})
                except Exception:
                    break

        asyncio.create_task(_heartbeat())

        # Uma ponte por conexão: a resposta de confirmação chega pelo mesmo
        # socket que fez a pergunta.
        ponte_ativa: dict = {}

        while True:
            data = await ws.receive_text()

            if not data.strip():
                continue
            controle = _controle_ws(data)
            if controle == 'ping':
                await ws.send_json({'type': 'pong'})
                continue
            if controle == 'pong':
                continue
            # O frontend manda heartbeat como JSON ({"type":"ping"} a cada 30s e
            # {"type":"pong"} em resposta ao nosso ping). Sem isto, cada um virava
            # mensagem de chat e ia ao LLM ("Pong. Como posso ajudar?").
            if data.lstrip().startswith('{'):
                try:
                    _ctl = json.loads(data).get('type')
                except Exception:
                    _ctl = None
                if _ctl == 'ping':
                    await ws.send_json({'type': 'pong'})
                    continue
                if _ctl == 'pong':
                    continue
                if _ctl == 'assumir':
                    await manager.assumir(ws)
                    continue
                if _ctl == 'diag':  # relato da janela (voz), so para o log
                    # so falha de audio interessa no dia a dia; o resto e debug
                    _nivel = logging.INFO if ('"voz:erro"' in data or '"voz:bloqueado"' in data) else logging.DEBUG
                    log.log(_nivel, '[DIAG-UI] %s', data[:400])
                    # a escuta local nao toma a voz da Sexta-Feira por comando
                    try:
                        _diag = json.loads(data)
                        _ev = str(_diag.get('ev') or '')
                        if _ev.startswith('voz:'):
                            from voice_v2.escuta_local import instancia as _escuta
                            if _escuta():
                                _escuta().voz(_ev[4:], str(_diag.get('info') or ''))
                    except Exception:
                        pass
                    continue

            # Resposta de confirmação de ação irreversível: libera a thread do
            # agente que está parada esperando e volta a ouvir.
            try:
                from core.agent_bridge import ler_resposta_confirmacao
                resposta = ler_resposta_confirmacao(data)
            except Exception:
                resposta = None
            if resposta is not None:
                id_pedido, aprovado = resposta
                ponte = ponte_ativa.get('ponte')
                atendido = ponte.responder(id_pedido, aprovado) if ponte else False
                await ws.send_json({'type': 'agent_confirm_ack',
                                    'id': id_pedido,
                                    'approved': aprovado,
                                    'handled': atendido})
                continue

            log.info('[WS] Input (%s): %s', session_id, data[:60])
            await ws.send_json(thinking_msg('Processing...'))
            t0 = time.time()

            # Pedido de trabalho vai para o laço com ferramentas (se nenhum
            # comando pronto responder); conversa segue pelo caminho de sempre.
            # Modelo pequeno com 9 schemas na frente de um "bom dia" se perde.
            usar_agente, pronto = False, None
            try:
                from core.agent_bridge import precisa_de_ferramentas
                from services import agir
                usar_agente = precisa_de_ferramentas(data) and not agir.composto(data)
            except Exception as exc:
                log.debug('[WS] detector de tarefa indisponível: %s', exc)
            if usar_agente:
                from services import chat_service
                pronto, _ = await asyncio.to_thread(chat_service.etapas_rapidas, data, session_id)
                if pronto is None:
                    full = await _rodar_agente(ws, data, session_id, ponte_ativa)
                    if full is not None:
                        await ws.send_json({'type': 'done', 'action': 'agent',
                                            'full_response': full[:300]})
                        if full:
                            asyncio.create_task(_speak_bg(full))
                        await ws.send_json(speaking_msg(full))      # so a tela que pediu fala
                        continue
                    # Laço indisponível: cai no caminho de conversa sem reclamar.

            try:
                r = await asyncio.wait_for(_responder_ws(ws, data, session_id, pronto), timeout=180.0)
            except asyncio.TimeoutError:
                r = {'response': 'A resposta demorou demais, senhor. Tente de novo.', 'fala': None,
                     'action': 'erro'}
                await ws.send_json({'type': 'token', 'content': r['response']})
            full = r['response'] or ''
            elapsed = time.time() - t0
            log.info('[WS] Resposta em %.1fs', elapsed)
            await ws.send_json({
                'type': 'done',
                'action': r.get('action') or 'chat',
                'full_response': full[:300],
                'latency_ms': int(elapsed * 1000),
            })
            fala = r.get('fala') or full
            if fala:
                asyncio.create_task(_speak_bg(fala))
            await ws.send_json(speaking_msg(fala))

    except WebSocketDisconnect:
        log.info('[WS] Desconectado: %s', session_id)
        manager.disconnect(ws)
    except Exception as e:
        log.error('[WS] Erro fatal: %s', e)
        manager.disconnect(ws)


async def _responder_ws(ws, texto: str, session_id: str, pronto: tuple | None = None) -> dict:
    """O mesmo caminho do /chat/stream (services.chat_service.eventos), com os
    tokens repassados ao socket enquanto chegam. Devolve chat_service.coletar().
    `pronto` = etapas_rapidas ja respondeu (e ja executou): so mostra, senao o
    comando rodava duas vezes."""
    from services import chat_service
    loop = asyncio.get_running_loop()
    fila: asyncio.Queue = asyncio.Queue()
    fim = object()

    def _produzir():
        try:
            for ev in (chat_service._pronto(*pronto) if pronto else chat_service.eventos(texto, session_id)):
                loop.call_soon_threadsafe(fila.put_nowait, ev)
        finally:
            loop.call_soon_threadsafe(fila.put_nowait, fim)

    tarefa = loop.run_in_executor(None, _produzir)
    recebidos: list[dict] = []
    while True:
        ev = await fila.get()
        if ev is fim:
            break
        recebidos.append(ev)
        tipo = ev.get('type')
        try:
            if tipo == 'token':
                await ws.send_json({'type': 'token', 'content': ev.get('content', '')})
            elif tipo == 'turbo':
                await ws.send_json({'type': 'token', 'content': ev.get('response', '')})
            elif tipo in ('reset', 'step', 'sources'):
                await ws.send_json(ev)
        except Exception:
            pass   # socket caiu: a resposta termina e fica no historico
    await tarefa
    r = chat_service.coletar(recebidos)
    if r['erro'] and not any(e.get('type') in ('token', 'turbo') for e in recebidos):
        try:
            await ws.send_json({'type': 'token', 'content': r['response']})
        except Exception:
            pass
    return r


AGENT_WS_TIMEOUT = float(os.getenv('JARVIS_AGENT_WS_TIMEOUT', '900'))


async def _rodar_agente(ws, objetivo: str, session_id: str, ponte_ativa: dict):
    """
    Executa o laço com ferramentas e devolve o texto final.

    Devolve None quando o laço não está disponível — aí o chamador segue pelo
    caminho de conversa, que é o comportamento antigo e sempre funciona.
    """
    try:
        from core.agent_bridge import PonteAgente
    except Exception as exc:
        log.debug('[WS] laço de agente indisponível: %s', exc)
        return None

    from core.agent_bridge import ler_resposta_confirmacao

    ponte = PonteAgente(enviar=ws.send_json)
    ponte_ativa['ponte'] = ponte

    # Enquanto o laço roda, o handler principal não está lendo o socket — e a
    # confirmação que o laço espera chega justamente por ele. Sem este ouvinte
    # concorrente os dois ficam parados um pelo outro: o agente esperando a
    # autorização, o servidor esperando o agente.
    async def _ouvir_durante_a_tarefa():
        while True:
            texto = await ws.receive_text()
            if not texto.strip() or _controle_ws(texto):
                continue
            resposta = ler_resposta_confirmacao(texto)
            if resposta is not None:
                id_pedido, aprovado = resposta
                atendido = ponte.responder(id_pedido, aprovado)
                await ws.send_json({'type': 'agent_confirm_ack',
                                    'id': id_pedido,
                                    'approved': aprovado,
                                    'handled': atendido})
            else:
                # Mensagem nova no meio da tarefa: avisa em vez de engolir.
                await ws.send_json({
                    'type': 'agent_busy',
                    'message': 'Estou no meio de uma tarefa, Sir. '
                               'Me manda de novo quando eu terminar.'})

    ouvinte = asyncio.create_task(_ouvir_durante_a_tarefa())
    try:
        resultado = await asyncio.wait_for(
            ponte.executar(objetivo, session_id=session_id),
            timeout=AGENT_WS_TIMEOUT,
        )
    except asyncio.TimeoutError:
        log.warning('[WS] agente excedeu %.0fs', AGENT_WS_TIMEOUT)
        return 'A tarefa passou do tempo limite, Sir. Posso retomar de onde parou.'
    except Exception as exc:
        log.error('[WS] agente falhou: %s', exc)
        return None                      # cai na conversa, não na mensagem de erro
    finally:
        ouvinte.cancel()
        ponte_ativa.pop('ponte', None)

    texto = (resultado.final_text or '').strip()
    if not texto:
        texto = ('Terminei o que dava, Sir, mas não consegui formular a resposta. '
                 f'Motivo: {resultado.stopped_reason}.')

    # O texto final vai como token para o frontend tratar igual a qualquer
    # resposta — o orb e o histórico não precisam saber que veio do laço.
    try:
        await ws.send_json({'type': 'token', 'content': texto})
    except Exception:
        pass
    return texto


async def _speak_bg(text: str):
    try:
        from voice_v2.output import speak
        await speak(text)
    except Exception as e:
        log.debug('[TTS] %s', e)


# /health, /status, /ping, /ready e /capabilities: routes/health.py


# ── /network — informações para acesso mobile e remoto ────────────────────────
@app.get('/network', tags=['System'])
async def network_info():
    """
    Retorna IPs locais da máquina para acesso de celular/tablet na mesma rede.
    Acesse http://<IP_LOCAL>:8000 no celular conectado ao mesmo Wi-Fi.
    """
    import socket
    ips = {}

    # IPs de todas as interfaces
    try:
        hostname = socket.gethostname()
        ips['hostname'] = hostname
        # IP principal (rota padrão)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ips['lan_ip'] = s.getsockname()[0]
    except Exception:
        ips['lan_ip'] = '127.0.0.1'

    port = _cfg.port if hasattr(_cfg, 'port') else 8000
    lan_ip = ips.get('lan_ip', '127.0.0.1')
    tailscale_ip = os.getenv('JARVIS_TAILSCALE_IP', '')

    access_urls = {
        'localhost': f'http://localhost:{port}',
        'lan': f'http://{lan_ip}:{port}',
    }
    if tailscale_ip:
        access_urls['tailscale'] = f'http://{tailscale_ip}:{port}'

    return {
        'lan_ip': lan_ip,
        'port': port,
        'hostname': ips.get('hostname', ''),
        'tailscale_ip': tailscale_ip or None,
        'access_urls': access_urls,
        'instructions': {
            'same_wifi': f'No celular, abra: http://{lan_ip}:{port}',
            'pwa_install': 'No browser mobile, clique em "Adicionar à tela inicial"',
            'remote': 'Para acesso remoto, instale Tailscale (tailscale.com) — gratuito',
        },
        'websocket': f'ws://{lan_ip}:{port}/ws/jarvis',
    }


# ── Global error handlers ──────────────────────────────────────────────────────
@app.exception_handler(404)
async def not_found_handler(request: Request, exc):
    return JSONResponse(
        status_code=404,
        content={
            'error': 'Not Found',
            'message': f"Rota '{request.url.path}' não existe, Senhor.",
            'available_docs': '/docs',
            'capabilities': '/capabilities',
        },
    )


@app.exception_handler(500)
async def server_error_handler(request: Request, exc: Exception):
    req_id = request.headers.get("X-Request-ID", "unknown")
    log.error('[500] %s %s — req_id=%s — %s', request.method, request.url.path, req_id, exc)
    return JSONResponse(
        status_code=500,
        content={
            'error': 'Internal Server Error',
            'message': 'Erro interno, Senhor. Verifique os logs.',
            'request_id': req_id,
        },
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    req_id = request.headers.get("X-Request-ID", "unknown")
    # Navegador cancelou a resposta no meio (nova pergunta): nao e erro.
    if isinstance(exc, RuntimeError) and "No response returned" in str(exc):
        log.debug('[CLIENTE] %s %s cancelado pelo cliente', request.method, request.url.path)
        return JSONResponse(status_code=499, content={'error': 'cancelado pelo cliente'})
    log.error('[UNHANDLED] %s %s — req_id=%s — %s: %s',
              request.method, request.url.path, req_id, type(exc).__name__, exc)
    return JSONResponse(
        status_code=500,
        content={
            'error': str(exc),
            'status': 500,
            'request_id': req_id,
        },
    )


if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='0.0.0.0', port=8000)
