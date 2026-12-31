# Sexta-Feira v6 — Análise do projeto (Etapa 1)

Data: 2026-12-10 · Commit analisado: `44db668` (main, árvore limpa) · Só leitura: nenhum arquivo do projeto foi alterado.

> **Veredito: o projeto já está quebrado no frontend.** Pela regra da Etapa 1, a análise para aqui.
> Antes de qualquer feature v6 é preciso corrigir os itens da seção 1.

---

## 1. Bloqueadores (corrigir antes da v6)

| # | Problema | Evidência | Impacto |
|---|----------|-----------|---------|
| B1 | **`app.js` aborta na linha 199.** `document.getElementById('codeEl')` retorna `null` (o elemento saiu do `index.html` no commit `2e12639 refactor: modularize frontend`, mas o JS continuou usando). | Chrome headless: `Uncaught TypeError: Cannot set properties of null (setting 'innerHTML')  app.js:199`. Com log de acesso ligado, o navegador só baixa os arquivos estáticos: **nenhum** `/health`, `/status`, `/metrics` e **nenhuma** conexão WebSocket. | Tudo que vem depois da linha 199 não executa: `connectWS()`, `initSpeech()`, `requestAnimationFrame(loop)` (o orb não anima), polling de saúde e métricas, os 14 `addEventListener` (atalhos de teclado, arrastar e soltar), `runCmd`. **A interface fica parada.** |
| B2 | **O router `/voice` não monta numa instalação limpa.** `routes/voice.py` usa `UploadFile`/`Form`, que exigem `python-multipart`, e essa lib **não está** no `backend/requirements.txt`. O `main.py` engole o erro, porque o router é opcional. | Log: `Form data requires "python-multipart" to be installed`. As rotas `/voice/command`, `/voice/tts` e `/voice/status` não existem no app. | O push-to-talk do frontend (`POST /voice/command`) responde 404. |
| B3 | `POST /memory/consolidate` → 500. `MemoryLifecycle` é usado mas nunca é importado. | `NameError: name 'MemoryLifecycle' is not defined` (testado com TestClient). flake8 F821. | Endpoint quebrado. |
| B4 | **Injeção de comando** em `actions/reminder.py`: a mensagem do usuário é interpolada num comando executado com `shell=True` (Windows `schtasks`, Linux/macOS `echo … \| at`). | Leitura do código (linhas 40–66). | Um lembrete com texto como `"; rm -rf ~ #` executa no shell. É exatamente o módulo que a Fase 2 estende. |

Correções sugeridas (pequenas e localizadas, cada uma em seu commit):
- B1: proteger com `if (cEl) { … }` (ou devolver o `<pre id="codeEl">` / `#clinf` ao HTML). É uma mudança de 1 a 3 linhas.
- B2: adicionar `python-multipart` fixado no `requirements.txt`.
- B3: importar `MemoryLifecycle` do módulo certo ou remover o endpoint (preciso confirmar onde a classe vive; `grep` não a encontra em lugar nenhum do repo).
- B4: trocar `shell=True` por lista de argumentos e passar a mensagem via stdin/arquivo, ou substituir pelo scheduler da Fase 2.

### Problemas não bloqueantes (registrar, corrigir quando tocar no arquivo)
- **Console do navegador:** `manifest.json` 404 (o `index.html` aponta para `/static/manifest.json`, que não existe); `sw.js` 404 (o service worker não existe, mas o app tenta registrar); a **CSP do próprio backend** (`SecurityHeadersMiddleware`: `script-src 'self'`) **bloqueia o Mermaid do CDN** carregado no `index.html`, então diagramas não renderizam.
- **Rotas duplicadas** (o `main.py` e o `routes/health.py` definem as mesmas; vale a do router e a do `main.py` vira código morto): `/health`, `/status`, `/ping`, `/ready`, `/capabilities`, `/security/status`.
- `services/cache_improvements.py` não é UTF-8 → `SyntaxError` ao importar; impede o **mypy** de rodar no projeto inteiro. Ninguém importa esse arquivo (código morto).
- `agents/multi_agent_orchestrator.py:253-269`: código inalcançável depois de `return` (`run_id`/`t0` indefinidos). É inofensivo, mas é sobra de um merge.
- **Dependências que faltam no requirements** (as actions falham ao importar e o loader só loga): `pyautogui`, `pyperclip`, `GitPython`, `PyGithub`, `playwright`. Afetam `computer_control`, `computer_settings`, `git_clone`, `git_pr`, `screen_processor`, `send_message`, `web_control`.
- O módulo `cybersecurity/` declara o endpoint `/api/v1/cyber`, mas **não está montado** no `main.py` (o GET responde 404). VirusTotal e OTX não existem no código; AbuseIPDB aparece só como link em `routes/investigate.py`.
- Dois estilos de import convivem: `from backend.x` (32 arquivos) e `from x` (101 arquivos). Funciona porque o `main.py` coloca `backend/` no `sys.path` e o app sobe como `backend.main:app`. O risco é de módulo carregado duas vezes, com estado duplicado; o event bus, por exemplo, é importado como `backend.core.event_bus`.
- Versão inconsistente: o título da API diz 8.0, o header diz 9.0, `/health` diz 6.0, o README diz 10.0.
- `@app.on_event` está deprecado, assim como `datetime.utcnow()` (warnings nos testes).

---

## 2. Estrutura

```
JARVIS/
├── backend/            FastAPI, ~290 arquivos Python
│   ├── main.py         app, middlewares, WebSocket /ws/jarvis, montagem dos routers
│   ├── config.py       JarvisConfig (pydantic-settings), prefixo JARVIS_, singleton get_config()
│   ├── routes/         13 routers (lista na seção 3)
│   ├── core/           agent_loop, tool_registry, router semântico, safety, event_bus, encryption...
│   ├── agents/         19 módulos de agentes
│   ├── services/       35 serviços (chat, llm, rag, task_manager, message_bus, cache...)
│   ├── actions/        36 "actions" (auto-discovery por ACTION_NAME)
│   ├── voice_v2/       STT (faster-whisper), TTS (edge-tts), wake word, perfis de voz
│   ├── memory/         memória persistente + semântica (Chroma)
│   └── tests/          22 arquivos, 821 testes
├── frontend/           **vanilla JS, sem build**: index.html, app.js (3128 linhas), style.css, tts-voice.js
├── docs/               ADRs + guias
├── Dockerfile / docker-compose.yml   (ollama + jarvis; sem Redis)
└── *.bat               scripts de start/stop no Windows (venv311)
```

**Como sobe:**
- Backend: `python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000`. No Docker é o mesmo comando, mais o serviço `ollama`.
- Frontend: servido pelo próprio FastAPI (`/` → `index.html`, `/static` → `frontend/`). Não há Node, `package.json` nem bundler.

---

## 3. Backend

**Routers montados** (`main._mount_routers`; todos opcionais, exceto `health` e `chat`): `health` (/), `chat` (/chat), `agents` (/agents), `jarvis_tts` (/tts-iron), `memory` (/memory), `voice` (/voice, **não monta**, ver B2), `investigate`, `analyze`, `architect`, `generate`, `tasks`, `security`. São 93 rotas no total.

**WebSocket:** um único endpoint, `/ws/jarvis`, com `ConnectionManager` próprio (`main.py`) que faz `broadcast`. Carrega chat, estados do orb (`idle/thinking/speaking`), confirmações do laço de agente e alertas do Guardian. Existe também um `core/websocket_manager.py` separado.

**Banco:** **SQLite cru (`sqlite3`), sem ORM**, espalhado em vários arquivos: `data/jarvis_memory.db`, `memory.db`, `data/tasks.db`, `security.db`, `experience.db`. São 22 tabelas. Não há migrações.

**Redis:** não é usado. O `core/storage.py` tem um backend Redis abstrato que nada usa, e o compose não sobe Redis.

**Scheduler / jobs:** **não existe**. Nada de APScheduler, nada de cron interno. Há apenas `asyncio.create_task` pontuais e `threading.Timer` no `event_detector`. Os lembretes delegam ao agendador do SO (B4).

**Event bus:** existem dois, e nenhum serve como espinha dorsal.
- `core/event_bus.py` (43 linhas, pub/sub assíncrono em memória com histórico): só 2 emissores (`voice.tts`, `research.completed`) e nenhum assinante.
- `services/message_bus.py`: canais tipados entre agentes (TASK/RESULT/ERROR/...), usado pelo `agent_manager`.

**Agentes:** há três noções que convivem, e isso importa para a Fase 5.
1. `services/agent_registry.py`: 8 agentes de papel (`dev, architect, security, debugger, planner, reviewer, executor, system`), usados em `/agents/{role}/run`.
2. `agents/master_orchestrator.py`: 11 "agentes" que são métodos (`time, math, system, file, computer, web, shell, code, memory, voice, chat`), escolhidos pelo `core/router.py` (regex → LLM → palavra-chave).
3. `agents/multi_agent_orchestrator.py`: Planner/Executor/**Critic/Memory** (`/agents/run`). Critic e Memory só existem aqui.

**Tools dos agentes (padrão a seguir na v6):** `core/tool_registry.py`, decorator `@tool(name, description, parameters, action_type, read_only)`. São 13 tools: `read_file, write_file, edit_file, list_dir, search_code, run_command, web_search, fetch_url, ask_stronger_model, recall, remember, remember_preference, search_knowledge`. Os módulos extras são carregados em `_load_extra_tool_modules()`, que é onde os módulos da v6 se registrariam. O laço é o `core/agent_loop.py` (function calling), com portão de risco em `core/agent_safety.py` (`JARVIS_SAFETY_LEVEL=off|trusted|strict`) e confirmação pela UI via WebSocket. Existe um segundo registro, `tools/registry.py` (intent → coroutine), mais antigo e paralelo.

**Voz:**
- STT: `faster-whisper` "small" no servidor (`voice_v2/input.py`) e `webkitSpeechRecognition` no navegador.
- TTS: `edge-tts` com perfis (`jarvis`, `jarvis_en`, `ultron`, ...). Toca no navegador (`tts-voice.js`, que alimenta o orb) ou no servidor (`JARVIS_TTS_OUTPUT`).
- Wake word: `voice_v2/wake_word.py`, por energia + Whisper.

**Gatilhos de voz/texto atuais** (os comandos novos não podem colidir com estes):

| Onde | Gatilhos |
|------|----------|
| Wake word (`wake_word.py`) | `hey jarvis`, `jarvis`, `ei jarvis`, `oi jarvis`, `ok jarvis`, `activate jarvis` |
| `CMDS` no frontend, **casamento por substring** (`cmd.includes(key)`) | `mostrar codigo/mapa/dados/protocolos/tudo`, `show code/map/data/protocols/all`, `fechar`, `hide`, `alerta`, `alert`, `normal`, `analise`, `analyze` |
| `detectIntent` no frontend | listas de OSINT (`localizar`, `rastrear`, `investigar`...), análise de código e arquiteto (`criar um sistema`, `criar app de`...) |
| `core/router.py`, regex de alta confiança | `que horas são`, `que dia é hoje`, `data de hoje`, `uso da cpu`, `espaço em disco`, `quanto (de) ram/memória...`, `quanto é N op N` |
| `core/intent_classifier.py` | `reminder`: `lembra, lembrete, agenda, alarme, avisa` |
| `core/agent_bridge.py` | saudações (`oi`, `bom dia`, `boa tarde`...) não acionam o laço de agente |
| `agents/improvements.py` | `bom dia` → resposta fixa |

⚠ **Colisões previsíveis com o pedido da v6:**
- `"bom dia"` como gatilho de rotina colide com a saudação (agent_bridge e improvements).
- O substring `"normal"` (CMDS) dispara dentro de qualquer frase que contenha "normal".
- `"analise"` dispara dentro de `"análise do PC"`.
- `"mostrar mapa"` já existe, e "mostra terremotos" ou "mostrar globo" fica perto demais.
- O Plano precisa definir regras de precedência e palavras exatas.

---

## 4. Frontend

- **Não é React + TypeScript.** É HTML + JS vanilla num único `app.js` com 3128 linhas e variáveis globais, sem módulos (exceto `tts-voice.js`, que é ES module). Não tem roteamento, gerenciador de estado nem bundler.
- **Layout:** fundo com 4 canvases (`c-stars`, `c-rings`, `c-orb`, `c-fx`). Há 4 painéis flutuantes (`showW(0..3)`: código/conversa, mapa/eventos, dados, protocolos/agentes), um painel "rich" (OSINT/código/arquiteto), um modal de memória, um painel de configurações, um modal de atalhos (F9) e toasts. **Não existe sidebar/menu de navegação.**
- **Orb: já existe** em Canvas 2D (`drawOrb`): partículas com rastro, ondas, gradientes. Reage ao microfone (`AnalyserNode`) e ao **nível real do TTS** (`JarvisTTS.nivelTTS()`). Tem estados `speaking` e `alertMode`. Não há estados explícitos idle/ouvindo/pensando no orb, e não há WebGL nem three.js.
- **Cliente de API:** `fetch(\`${API_URL}/...\`)` com `_authHeaders()` (token em `localStorage.jarvis_token`), mais SSE em `/chat/stream` e WebSocket `/ws/jarvis` com backoff.
- **Atalhos já ocupados:** `Ctrl+K` (foca o chat), `Ctrl+L`, `Ctrl+R`, `Ctrl+/`, `Espaço` (voz), `Esc`, `A` (alerta), `0`–`4` (painéis), `F1`–`F5`, `F9`, setas.
- **Tamanho:** não há build, então não há "bundle". Os assets servidos somam ~282 KB (app.js 170 KB, style.css 72 KB, index.html 26 KB, tts-voice.js 5 KB), ou **~68 KB com gzip** (JS+CSS+HTML), mais o Mermaid via CDN (bloqueado pela CSP) e 2 PNGs (115 KB).

---

## 5. Infra, testes e qualidade

| Item | Resultado |
|------|-----------|
| Testes (`pytest backend/tests`, como no CI, num venv isolado fora do repo) | **821 coletados: 796 passaram, 25 skipped, 0 falhas** (26 s). Os skips são ambientais (Ollama/RAG/intent_classifier indisponíveis). |
| Cobertura | **26%** (o CI exige ≥ 20%). |
| flake8, erros graves (`E9,F63,F7,F82`, igual ao CI) | 10: **3× F821 nome indefinido** (B3 e o código morto do multi_agent) e 7× F824 (`global` inútil). Não bloqueia o CI (`\|\| true`). |
| flake8 completo | 181 imports sem uso (F401), 15 variáveis sem uso, 49 W391, 1 `except:` nu. |
| mypy | **não roda**: aborta em `services/cache_improvements.py` (arquivo não-UTF-8). Não bloqueia o CI (`\|\| true`). |
| Testes de frontend / lint JS / typecheck TS | **não existem**. `node --check` passa nos dois JS (sintaxe ok). |
| App sobe? | O backend sobe em ~2 s e `/ping` e `/health` respondem 200. O frontend carrega mas **para no B1**. |
| `.env` | Não existe no repo (está no `.gitignore`). Há **dois `.env.example` divergentes**: o da raiz (atual) e o `backend/.env.example` (antigo, com `D:/JAVIS`, `phi:latest`, pyttsx3). |
| Docker | `ollama` + `jarvis`, volumes para data/logs/memory, healthcheck em `/ping`. `ffmpeg` já instalado na imagem. |
| Remoto | Tailscale apenas documentado (`JARVIS_TAILSCALE_IP` usado em `/network`). |

Observação: o `requirements.txt` puxa `sentence-transformers` e com ele o **torch com CUDA (~6 GB no venv)**. A instalação limpa levou mais de 40 minutos aqui. Vale considerar torch-CPU ou deixar isso num requirements opcional.

---

## 6. Tabela de sobreposição (features pedidas × código atual)

| Fase | Feature | Status | Onde / o que falta |
|------|---------|--------|--------------------|
| base | Feature flags + `/api/features` | **EXISTE PARCIAL** | `config.py` já é pydantic-settings central (prefixo `JARVIS_`). Faltam os campos de flag e o endpoint. Atenção: as flags pedidas (`FEATURE_ORB`...) não seguem o prefixo `JARVIS_`; dá para aceitar os dois nomes via `validation_alias`. |
| base | Cache com TTL para APIs externas | **EXISTE PARCIAL** | `services/cache_service.py` (LRU+TTL, só para chat), `turbo_cache.py`, `core/circuit_breaker.py`. Não há cache genérico para HTTP externo. Redis não é usado. |
| base | Criptografia de credenciais | **EXISTE** | `core/encryption.py` (Fernet: `EncryptedString`, `EncryptedConfig`) e `security/auth_manager.py`. |
| 1 | Orb reativo | **EXISTE PARCIAL** | `drawOrb` em Canvas 2D: reage ao microfone e ao TTS real. Faltam os estados explícitos ouvindo/pensando e a versão 3D. O Canvas 2D atual **já é o fallback sem WebGL**. |
| 1 | Sidebar/menu | **NÃO EXISTE** | Só há painéis flutuantes e um painel de configurações. |
| 1 | Busca global Ctrl+K | **NÃO EXISTE** (e o atalho **está ocupado**: Ctrl+K foca o chat) | |
| 2 | Rotinas | **NÃO EXISTE** | `behavior/suggestion_engine.py` só sugere "rotina" em texto. |
| 2 | Hábitos | **NÃO EXISTE** | |
| 2 | Timers / Pomodoro | **NÃO EXISTE** | |
| 2 | Lembretes | **EXISTE PARCIAL (e inseguro)** | `actions/reminder.py` delega ao agendador do SO, sem persistência, sem listagem, sem recorrência, com injeção de shell (B4). O intent `reminder` já está no `intent_classifier`. |
| 2 | Copiados (clipboard) | **NÃO EXISTE** | `pyperclip` só aparece em `computer_control` (que nem importa). |
| 2 | Gravar tela | **NÃO EXISTE** | O `ffmpeg` já está no Dockerfile. |
| 2 | Scheduler | **NÃO EXISTE** | Será preciso introduzir um (APScheduler é o candidato natural; a regra permite, já que não há nenhum). |
| 2 | "Tarefas" no menu | **AMBÍGUO** | `/tasks` já existe, mas é a **fila de jobs em background**, não uma lista de afazeres. Decisão sua. |
| 3 | Métricas do PC | **EXISTE PARCIAL** | `/metrics`, `/system/info`, `/disk`, `/processes` (psutil), `actions/system_monitor.py`, `observability/system_metrics.py`, regex de voz de CPU/disco/RAM. Faltam health score, push por WS, temporários, apps de inicialização, encerrar processo com confirmação. |
| 4 | Globo e camadas | **NÃO EXISTE** | O clima via Open-Meteo existe como action (`actions/weather_report.py`) e pode virar a base do proxy. O "mapa" atual (`buildMap`) é decorativo. |
| 5 | Escritório 3D | **NÃO EXISTE** | Base: as 3 noções de agentes (seção 3), `core/event_bus.py` (mínimo, sem uso) e `services/message_bus.py`. **Falta uma fonte única de "quais agentes existem e o que estão fazendo"**, e essa é uma decisão de arquitetura (ver Plano). |
| 6 | WhatsApp | **EXISTE PARCIAL (frágil)** | `actions/send_message.py` abre web.whatsapp e digita com `pyautogui`. Não lê mensagens e não importa (sem pyautogui). |
| 6 | E-mail IMAP/SMTP | **NÃO EXISTE** | |
| 6 | GitHub | **EXISTE PARCIAL** | `actions/github_analyze.py`, `actions/git_pr.py` (precisa de PyGithub, que não está instalado). |
| 6 | Notion | **NÃO EXISTE** | |
| 6 | Arquivos do PC | **EXISTE PARCIAL** | As tools `read_file/list_dir/...` já são restritas a `workspace_root()`. Falta escolher a pasta pela UI. |
| 6 | Context7 / MCP personalizado | **NÃO EXISTE** | |
| 7 | `POST /api/actions/{nome}` | **NÃO EXISTE** | A auth já existe (`JARVIS_API_KEY` Bearer e Guardian HMAC). |
| 7 | Widget de clima | **EXISTE PARCIAL** | Lógica Open-Meteo em `actions/weather_report.py` (só texto, sem cache, URL montada sem encoding da cidade). |
| — | Módulo cyber (AbuseIPDB/VT/OTX/SAST/ATT&CK) | **EXISTE PARCIAL** | Só prompts/experts e link do AbuseIPDB. `cybersecurity/` não está montado. Fora do escopo da v6, apenas registrado. |

---

## 7. Divergências entre o pedido e o projeto (precisam de decisão sua)

1. **Stack do frontend.** O pedido assume React + TS + `React.lazy` + react-three-fiber + bundle. O projeto é vanilla JS sem build. As opções:
   - (a) **Introduzir Vite + React + TS** só para as páginas novas (mini-app montado em `/v6` ou em ilhas), sem reescrever o `app.js`. Exige Node no build/Docker. É uma mudança de arquitetura.
   - (b) **Ficar no vanilla**: páginas novas como ES modules carregados sob demanda com `import()` dinâmico, three.js/globe.gl via import map apenas quando a página abre. Não exige build, mas a CSP precisa liberar a origem escolhida (ou as libs ficam vendorizadas em `frontend/vendor/`).
   - (c) Migrar o frontend inteiro para React. Tem o maior risco de regressão e contraria a regra "nada de quebrar".
2. **Qual registro de agentes é "o real"** para o Escritório 3D e para registrar as tools novas. A recomendação inicial é: tools no `core/tool_registry.py` (o laço moderno), e o escritório lendo um registro unificado que descreve as 3 fontes.
3. **"Tarefas"**: a fila de jobs existente ou uma nova lista de afazeres?
4. **Prefixo das flags**: `FEATURE_ORB` (como pedido) ou `JARVIS_FEATURE_ORB` (padrão do projeto). Dá para aceitar os dois.
