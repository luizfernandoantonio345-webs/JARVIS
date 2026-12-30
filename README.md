<div align="center">

# F.R.I.D.A.Y.

**Assistente pessoal de IA, local e em português**

Personal AI assistant — 100% local, offline-first, no cloud required.

<sub>Antes chamada de JARVIS. O repositório, as variáveis `JARVIS_*` e o serviço mantêm o nome antigo por compatibilidade.</sub>

[![Python](https://img.shields.io/badge/Python-3.11-blue?logo=python)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi)](https://fastapi.tiangolo.com)
[![Ollama](https://img.shields.io/badge/Ollama-local_LLM-black?logo=ollama)](https://ollama.com)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-1800%2B_passing-brightgreen)](#diagnostics)
[![VS Code](https://img.shields.io/badge/VS_Code-extension-007ACC?logo=visualstudiocode)](vscode-extension/README.md)

**1,800+ automated tests** · runs on a 6 GB GPU · voice, agents, RAG · VS Code extension · private remote access over Tailscale

<img src="docs/v6/img/clima.jpg" alt="Friday main screen: animated orb, weather, system and agent panels" width="100%">

<table>
<tr>
<td width="33%"><img src="docs/v6/img/escritorio.jpg" alt="3D office where each AI agent shows what it is doing"><br><sub><b>Agent office</b>: live activity of each agent in 3D</sub></td>
<td width="33%"><img src="docs/v6/img/globo.jpg" alt="3D globe with public data layers"><br><sub><b>Globe</b>: satellites, weather and public data layers</sub></td>
<td width="33%"><img src="docs/v6/img/meu-pc.jpg" alt="PC health page"><br><sub><b>My PC</b>: health score, processes, safe cleanup</sub></td>
</tr>
</table>

</div>

---

## What is Friday?

Friday is a fully local AI assistant inspired by Iron Man's F.R.I.D.A.Y. It runs entirely on your machine — no data leaves your computer, no subscriptions, no API keys required (unless you choose to enable them). It uses [Ollama](https://ollama.com) to run large language models locally and exposes a full API via FastAPI.

**Highlights:**
- Real-time chat via WebSocket with streaming tokens
- 12 specialized AI agents (Master Orchestrator, Dev, Architect, Debugger, Reviewer, Security, Planner, Executor, System, Project Manager, Critic, Memory)
- Voice input (STT via faster-whisper) and output (TTS via edge-tts)
- Wake word detection ("Hey Friday")
- Semantic memory with RAG (ChromaDB + sentence-transformers)
- Hardened security system (threat detection, IP blocking, token auth, audit log)
- Modern SPA frontend (no framework — pure HTML/CSS/JS)
- Auto model selection based on available RAM

---

## Requirements

| Requirement | Minimum | Tested on |
|-------------|---------|-----------|
| OS | Linux (Ubuntu 24.04+) or Windows 10/11 | Ubuntu 25.10 |
| Python | 3.11 | 3.12 |
| RAM | 8 GB | 32 GB |
| GPU | optional | 6 GB VRAM (fits up to 8B models in Q4) |
| Storage | 10 GB | — |
| [Ollama](https://ollama.com) | latest | latest |

**Models in use** (set in `.env`):

| Purpose | Variable | Model |
|---------|----------|-------|
| Chat / commands | `JARVIS_MODEL` | `qwen2.5:7b` |
| Fallback | `JARVIS_FALLBACK_MODEL` | `llama3.2` |
| Local programmer | — | `qwen2.5-coder:7b` |

---

## Quick Start (Linux)

```bash
# 1. Ollama + models
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:7b && ollama pull qwen2.5-coder:7b && ollama pull llama3.2

# 2. Python environment
git clone https://github.com/luizfernandoantonio345-webs/JARVIS.git && cd JARVIS
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r backend/requirements.txt

# 3. Configure
cp .env.example .env            # defaults work; set JARVIS_MODEL to a model from `ollama list`
.venv/bin/python check_jarvis.py

# 4. Run
./start.sh                      # Ctrl+C stops it and unloads the model from the GPU
```

Interface: `http://localhost:8000` · API docs: `http://localhost:8000/docs`

### Run as a service (starts with the desktop session)

```bash
./scripts/instalar_servico.sh   # installs jarvis.service + daily backup timer (systemd --user)
journalctl --user -u jarvis -f  # logs
```

### Phone access (Tailscale) and authentication

```bash
./scripts/configurar_tailscale.sh      # HTTPS on https://<pc>.<tailnet>.ts.net, tailnet only
.venv/bin/python scripts/seguranca.py  # creates JARVIS_SECRET_KEY, allows this PC, issues an iPhone token
systemctl --user restart jarvis
```

With `JARVIS_SECRET_KEY` set, every device except the PC itself (127.0.0.1) needs a token.
The access link is written to `~/.config/jarvis/tokens/<device>.txt`; open it once on the device
and the token stays in the browser. `scripts/seguranca.py --listar` / `--revogar <device>` manage tokens.

### VS Code extension

A small local extension (not on the Marketplace) puts Friday in the VS Code sidebar:
chat panel (same `/chat/stream` as the web UI, so memory, notebook and taught shortcuts work),
**Ctrl+Alt+J** on a selection to ask about that code (Control+Option+J on macOS), and a status bar
item showing whether Friday is up and which model is active.

```bash
python3 vscode-extension/empacotar.py                        # builds the .vsix (no npm needed)
code --install-extension vscode-extension/jarvis-vscode-*.vsix
```

**From another machine** (e.g. a Mac on the same Tailscale account): issue a token with
`scripts/seguranca.py <device>`, install the `.vsix` there and run
**Friday: Conectar com o link de acesso**, pasting the link from `~/.config/jarvis/tokens/<device>.txt`.
The address goes to settings and the token to the OS keychain, never to `settings.json`.
Details: [vscode-extension/README.md](vscode-extension/README.md).

### Privacy

- Everything runs on the local model; no cloud LLM key is set by default.
- Remote access is tailnet-only (`tailscale serve`, no Funnel) and needs a per-device token.
- A message containing a code block (` ``` ` or `~~~`) is **never** sent to the web search
  (DuckDuckGo), neither by the "current data" heuristic, nor by the retry when the model says it has
  no internet, nor by the agents' web tool.
- Revoke a lost device with `scripts/seguranca.py --revogar <device>`.

### Sandbox for generated code

```bash
./scripts/isolamento_bwrap.sh   # AppArmor profile so bubblewrap can cut network access (needs sudo)
```

Without it, Ubuntu 24.04+ blocks the network namespace when Friday runs as a service, and tests
of code written by the local programmer run with internet access.

### Windows

`start.bat` still works (`python -m venv venv311`, `venv311\Scripts\pip install -r backend\requirements.txt`),
but Linux is the maintained platform.

---

## Project Structure

```
JARVIS/
├── backend/                  # FastAPI application
│   ├── main.py               # Entry point, WebSocket, lifecycle
│   ├── config.py             # Centralized config via Pydantic
│   ├── agents/               # 12 specialized AI agents
│   │   ├── base_agent.py
│   │   ├── dev_agent.py
│   │   ├── architect_agent.py
│   │   ├── debugger_agent.py
│   │   ├── reviewer_agent.py
│   │   ├── security_agent.py
│   │   ├── planner_agent.py
│   │   ├── executor_agent.py
│   │   ├── system_agent.py
│   │   ├── project_manager_agent.py
│   │   ├── critic_agent.py
│   │   ├── memory_agent.py
│   │   └── master_orchestrator.py
│   ├── routes/               # 11 HTTP routers
│   │   ├── chat.py           # POST /chat, GET /chat/stream
│   │   ├── agents.py         # GET /agents/, POST /agents/{role}/run
│   │   ├── security.py       # /security/* (15+ endpoints)
│   │   ├── health.py         # GET /health, /status, /health/deep
│   │   ├── voice.py          # POST /voice/command
│   │   ├── memory.py         # GET /memory/search
│   │   ├── investigate.py    # POST /investigate/{type} (OSINT)
│   │   ├── analyze.py        # POST /analyze/code
│   │   ├── architect.py      # POST /architect
│   │   ├── generate.py       # POST /generate/*
│   │   └── tasks.py          # POST /tasks/run
│   ├── security/             # Hardened security layer
│   │   ├── auth_manager.py   # HMAC-SHA256 tokens, TTL, allowlist
│   │   ├── threat_detector.py# 11 attack pattern types
│   │   └── guardian.py       # Lockdown, scoring, device ban
│   ├── services/             # Business logic
│   │   ├── llm_service.py    # Ollama API + retry logic
│   │   ├── rag_service.py    # ChromaDB RAG
│   │   └── session_store.py  # SQLite conversation history
│   ├── voice_v2/             # Voice pipeline
│   │   ├── input.py          # STT via faster-whisper
│   │   ├── output.py         # TTS via edge-tts (4 fallback backends)
│   │   └── wake_word.py      # "Hey Friday" detection
│   ├── memory/               # Persistent + semantic memory
│   ├── middleware/           # Security headers, rate limiting, audit
│   └── tests/                # 1800+ passing tests (pytest)
├── frontend/
│   ├── index.html            # SPA structure
│   ├── app.js                # All JavaScript (~3000 lines)
│   └── style.css             # All CSS (~670 lines)
├── .env.example              # Configuration template
├── start.sh                  # Startup (Linux)
├── start.bat                 # Startup (Windows, legacy)
├── scripts/                  # service, Tailscale, tokens, sandbox, backup
├── vscode-extension/         # VS Code sidebar chat + ask about selection
├── deploy/linux/             # systemd units and desktop entries
├── stop_jarvis.bat           # Stop all Friday processes
├── check_jarvis.py           # Pre-flight diagnostics
└── docker-compose.yml        # Docker deployment
```

---

## Configuration

Copy `.env.example` to `.env` and adjust as needed. All variables are optional — the defaults work out of the box for local use.

| Variable | Default | Description |
|----------|---------|-------------|
| `JARVIS_MODEL` | *(required)* | Ollama model, must exist in `ollama list` |
| `JARVIS_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama endpoint |
| `JARVIS_VOICE_ENABLED` | `true` | Enable TTS voice output |
| `JARVIS_TTS_VOICE` | `pt-BR-AntonioNeural` | Edge-TTS voice |
| `JARVIS_LANG` | `pt-BR` | Interface language |
| `JARVIS_SECRET_KEY` | *(empty)* | Enables the Guardian (device tokens). Set it before exposing Friday beyond the PC |
| `JARVIS_API_KEY` | *(empty)* | Legacy single bearer key (superseded by the Guardian) |
| `JARVIS_SAFE_MODE` | `true` | Restrict high-risk shell operations |
| `JARVIS_SAFETY_LEVEL` | `trusted` | How much the agent loop may do without asking |
| `JARVIS_ESCALATE` | `auto` | `off` keeps everything local; `auto`/`advice` need a cloud key |
| `JARVIS_LOG_DIR` | `backend/logs` | Logs and audit trail (rotated) |

---

## Friday v6 (feature flags)

Tudo da v6 vem **desligado**: sem nenhuma flag, o app é a v5. Ligue no `.env` só o que quiser (`FEATURE_X=true` ou `JARVIS_FEATURE_X=true`) e reinicie. Detalhes em [docs/v6/CHANGELOG.md](docs/v6/CHANGELOG.md) e checklist em [docs/v6/REGRESSAO.md](docs/v6/REGRESSAO.md).

| Flag | O que liga | |
|------|-----------|---|
| `FEATURE_ORB` | Orb 3D de partículas no Início, reage ao estado e à voz | ![orb](docs/v6/img/orb.jpg) |
| `FEATURE_PRODUCTIVITY` | Tarefas, lembretes, hábitos, timers/pomodoro, copiados, rotinas por voz, gravação de tela | ![produtividade](docs/v6/img/produtividade.jpg) |
| `FEATURE_PC_HEALTH` | Meu PC: nota de saúde, métricas ao vivo, processos, limpeza de temporários, inicialização (sempre com simulação + confirmação) | ![meu pc](docs/v6/img/meu-pc.jpg) |
| `FEATURE_GLOBE` | Globo com dados públicos: terremotos, incêndios, desastres, voos, satélites, clima, rádios, lugares, CEP | ![globo](docs/v6/img/globo.jpg) |
| `FEATURE_OFFICE3D` | Escritório 3D: o que cada agente está fazendo agora | ![escritório](docs/v6/img/escritorio.jpg) |
| `FEATURE_CONNECTORS` | WhatsApp (Evolution API), e-mail, GitHub, Notion, pasta do PC, Context7, MCP; credenciais cifradas | ![conexões](docs/v6/img/conexoes.jpg) |
| `FEATURE_ACTIONS` | `POST /api/actions/{nome}` (Stream Deck, hotkey, celular) + widget de clima no Início | ![clima](docs/v6/img/clima.jpg) |

| Variável | Padrão | Para quê |
|----------|--------|----------|
| `JARVIS_V6_DB` | `backend/data/v6.db` | Banco SQLite da v6 |
| `JARVIS_ENCRYPTION_KEY` | *(vazio = `data/v6-secret.key`)* | Chave Fernet do cofre das conexões. Recomendado definir |
| `JARVIS_ACTIONS_TOKEN` | *(vazio = só deste PC)* | Token Bearer que só dispara atalhos (para o celular) |
| `JARVIS_RECORDINGS_DIR` | `~/Videos/JARVIS` | Pasta das gravações de tela |
| `JARVIS_FFMPEG` | `ffmpeg` do PATH | Binário do ffmpeg |
| `FIRMS_MAP_KEY` | *(vazio)* | Camada de incêndios (NASA FIRMS, grátis) |
| `MAPILLARY_TOKEN` | *(vazio)* | Fotos de rua (Mapillary, grátis) |
| `WINDY_WEBCAMS_KEY` | *(vazio)* | Webcams (Windy, grátis) |
| `OPENSKY_CLIENT_ID` / `OPENSKY_CLIENT_SECRET` | *(vazio)* | Voos com limite maior (opcional) |

Atalho físico, deste PC (sem token):

```bash
curl -X POST http://127.0.0.1:8000/api/actions/comando -H "X-Jarvis-Confirm: 1" \
     -H "Content-Type: application/json" -d '{"texto": "iniciar pomodoro"}'
```

Do celular, com `JARVIS_ACTIONS_TOKEN` definido: `Authorization: Bearer <token>`. `GET /api/actions` lista as ações (rotinas, `comando`, `falar`, `clima`).

---

## API Endpoints

| Method | Route | Description |
|--------|-------|-------------|
| WS | `/ws/jarvis?session_id=` | Real-time chat with streaming |
| GET | `/health` | Health check + Ollama status |
| GET | `/health/deep` | Deep check (Ollama, SQLite, disk, RAM) |
| GET | `/status` | Uptime, model, voice status |
| POST | `/chat` | Synchronous chat |
| GET | `/agents/` | List available agents |
| POST | `/agents/{role}/run` | Run a specific agent |
| POST | `/voice/command` | STT → LLM → TTS pipeline |
| POST | `/investigate/{type}` | OSINT (phone/ip/email/domain) |
| POST | `/analyze/code` | Code analysis (25+ languages) |
| POST | `/architect` | System architecture design |
| POST | `/generate/code` | Code generation |
| POST | `/tasks/run` | Async background task |
| GET | `/security/guardian` | Security status + score |
| GET | `/docs` | Swagger UI |

---

## Keyboard Shortcuts (Frontend)

| Shortcut | Action |
|----------|--------|
| `Space` | Toggle voice input |
| `1–4` | Show panels (code/map/data/protocols) |
| `Esc` | Close all panels |
| `Ctrl+K` | Focus chat input |
| `Ctrl+L` | Clear response panel |
| `Ctrl+R` | Reconnect WebSocket |
| `Ctrl+/` | Show shortcuts help |
| `F2` | OSINT investigation |
| `F3` | Code analysis |
| `F4` | Architecture design |
| `F5` | Code generation |
| `F6` | Summarize text |
| `F7` | Generate tests |
| `F8` | Mermaid diagram |
| `F9` | Keyboard shortcuts modal |

---

## AI Agents

Friday routes messages automatically to the most appropriate agent:

| Agent | Role | Trigger keywords |
|-------|------|-----------------|
| `dev` | Write clean code | "código", "implementar", "code", "write" |
| `architect` | System design + Mermaid diagrams | "arquitetura", "design", "architecture" |
| `debugger` | Root cause analysis + fixes | "erro", "bug", "debug", "fix" |
| `reviewer` | Structured code review | "revisar", "review", "feedback" |
| `security` | OWASP / pentest analysis | "segurança", "vulnerability", "pentest" |
| `planner` | Multi-step planning | "planejar", "plan", "steps" |
| `executor` | Shell command execution | "execute", "run", "executar" |
| `system` | CPU/RAM/disk monitoring | "sistema", "system", "monitor" |
| `project_manager` | Tracks project state and suggests the next action | automatic (session context) |
| `critic` | Scores each step's output and approves or requests a fix | automatic (after each step) |
| `memory` | Single writer for memory reads/writes, with audit log | automatic (internal) |
| `master orchestrator` | Routes each message to the right agent | automatic (every message) |

---

## Security

Friday includes a production-grade security layer:

- **11 attack pattern detectors**: SQLi, XSS, Path Traversal, CMD Injection, LDAP, XXE, SSRF, SSTI, NoSQL, Log4Shell, Prototype Pollution
- **Progressive auto-ban**: 5min → 1h → 24h → permanent
- **Token TTL and revocation**: HMAC-SHA256 signed tokens with expiry
- **IP allowlist** and **lockdown mode**
- **Chat routes** (`/chat`, `/chat/stream`, `/chat/process`): with a valid token the body is not
  pattern-scanned (asking about code with backticks, SQL or `rm -rf` used to auto-ban the owner's device);
  without a token it is still 401, and rate limit, honeypots, scanner UA and URL traversal still apply
- **Honeypot endpoints**: 20 trap paths
- **Alert deduplication**: prevents spam
- **Full audit log** with rotation

---

## Docker

```bash
docker-compose up -d
```

Requires Ollama running on the host. Edit `docker-compose.yml` to set `JARVIS_OLLAMA_URL` to your host IP.

---

## Diagnostics

Run the pre-flight check before deploying:

```bash
python check_jarvis.py
```

This verifies Python, dependencies, Ollama, SQLite, disk space, RAM, frontend files, and config.

---

## Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.11+ + FastAPI + Uvicorn |
| LLM | Ollama (local, offline) |
| Memory | SQLite (session history) + ChromaDB (semantic/RAG) |
| TTS | edge-tts (pt-BR-AntonioNeural) + 4 fallback backends |
| STT | faster-whisper (optional) |
| Frontend | Pure HTML/CSS/JS SPA (no framework) |
| Security | Custom HMAC-SHA256 auth + threat detection layer |

---

## How this project was built

This section exists because the answer matters more than it used to.

**The implementation code in this repository was written by AI coding agents, working from my specifications.** What is mine is the architecture, the design decisions, the component specs, the acceptance criteria, and the validation of everything the agents produced. I direct the agents, review what comes back, write the tests that decide whether it is correct, and reject what does not meet the criteria.

I state this plainly for two reasons. First, because anyone reading 44k lines of Python against a one-year professional track record deserves the accurate picture rather than a flattering one. Second, because specifying systems and directing coding agents is itself the skill I am building, and I would rather be judged on it honestly than on a claim I did not earn.

The engineering judgment you can evaluate here is in the decisions, not the keystrokes:

- **Cost-aware model routing** — `services/llm_service.py` scores the complexity of each request and routes it to a local model or an external API, so trivial prompts never hit a paid endpoint. Provider fallback chain with a circuit breaker and cooldown.
- **Risk gate before execution** — `core/safety_gate.py` classifies every action before it runs. Reads pass through; state-changing actions require confirmation; **an unmapped action defaults to medium risk rather than allowed**. That default is the decision that makes the difference between automation you can leave running and automation you have to supervise.
- **Relevance floor on retrieval** — the RAG layer enforces a minimum similarity threshold so weak matches are dropped instead of being injected into the prompt as bad context.
- **Graceful degradation** — every optional module is imported behind a guard. A missing dependency disables one capability instead of taking down the service.

---

## License

[MIT](LICENSE) — personal project, free to use and modify.

---

<div align="center">
Made with dedication. Powered by local AI.
</div>
