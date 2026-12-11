"""
config.py -- JARVIS OMEGA v6.0
Configuracao centralizada via pydantic-settings.
Todos os campos sobrescriveis via env JARVIS_<CAMPO>.
"""
from __future__ import annotations

import os
from pathlib import Path

# Load .env from project root
_root_dir = Path(__file__).parent.parent
_env_file = _root_dir / ".env"
# JARVIS_NO_DOTENV=1 (definido pelo conftest) isola os testes do .env real,
# que com override=True sobrescreveria as variaveis de teste.
if _env_file.exists() and os.getenv("JARVIS_NO_DOTENV") != "1":
    try:
        from dotenv import load_dotenv
        load_dotenv(_env_file, override=True)
    except ImportError:
        with open(_env_file) as _f:
            for _line in _f:
                _line = _line.strip()
                if _line and not _line.startswith("#") and "=" in _line:
                    _k, _, _v = _line.partition("=")
                    os.environ[_k.strip()] = _v.strip()

try:
    from pydantic_settings import BaseSettings, SettingsConfigDict
    _USE_PYDANTIC = True
except ImportError:
    from pydantic import BaseModel as BaseSettings  # type: ignore
    _USE_PYDANTIC = False

from pydantic import AliasChoices, Field


class JarvisConfig(BaseSettings):
    # LLM
    ollama_url:      str   = Field(default="http://127.0.0.1:11434")
    model:           str   = Field(default="qwen2:0.5b")
    local_model:     str   = Field(default="qwen2:0.5b")
    fallback_model:  str   = Field(default="tinyllama")
    embedding_model: str   = Field(default="nomic-embed-text")
    timeout:         int   = Field(default=90)
    max_retries:     int   = Field(default=2)

    # External APIs
    anthropic_api_key: str   = Field(default="")
    openai_api_key:    str   = Field(default="")
    claude_model:      str   = Field(default="claude-3-haiku-20240307")
    openai_model:      str   = Field(default="gpt-4o-mini")
    complex_threshold: float = Field(default=0.45)
    llm_api_timeout:   int   = Field(default=45)

    # Server
    host:    str = Field(default="0.0.0.0")
    port:    int = Field(default=8000)
    workers: int = Field(default=1)

    # Security
    # Comma-separated allowed origins, e.g. "http://localhost:8000,http://192.168.1.10:8000"
    # Set to "*" only for fully local/trusted setups.
    cors_origins: str = Field(default="http://localhost:8000,http://127.0.0.1:8000")
    # Bearer token required on every request. Empty string = no auth (local-only).
    api_key: str = Field(default="")
    # Secret key for AES-256 encryption and HMAC signing of tokens
    # Generate with: python -c "import secrets; print(secrets.token_hex(32))"
    secret_key: str = Field(default="")
    # Comma-separated IPs allowed to connect (empty = allow all local IPs)
    allow_ips: str = Field(default="")
    # Enable audit logging to logs/audit.jsonl
    audit_enabled: bool = Field(default=True)
    # Max message length in characters
    max_message_len: int = Field(default=8000)

    # TTS
    tts_voice:        str  = Field(default="pt-BR-AntonioNeural")
    tts_rate:         str  = Field(default="-12%")
    tts_pitch:        str  = Field(default="-15Hz")
    voice_enabled:    bool = Field(default=True)
    tts_profile:      str  = Field(default="jarvis")
    # onde a voz toca: "browser" (orb reage), "server" (alto-falante local)
    # ou "both" (ouve em dobro — so para depurar)
    tts_output:       str  = Field(default="browser")
    wake_word:        str  = Field(default="jarvis")
    voice_language:   str  = Field(default="pt-BR")
    voice_tts_engine: str  = Field(default="edge_tts")
    stm_model:        str  = Field(default="small")
    user_title:       str  = Field(default="Senhor")
    disable_voice:    bool = Field(default=False)

    # Abertura (routes/intro.py): trecho de musica do proprio usuario ao abrir
    # a janela e a saudacao falada no fim. O arquivo nao vem no projeto.
    intro_enabled:    bool  = Field(default=True)
    intro_arquivo:    str   = Field(default="")     # vazio: o 1o audio de data/intro/
    intro_segundos:   float = Field(default=15.0)
    intro_inicio:     float = Field(default=0.0)    # de onde comeca o trecho (s)
    intro_volume:     float = Field(default=0.8)
    intro_saudacao:   bool  = Field(default=True)

    # Paths
    data_dir:              str  = Field(default="data")
    memory_db:             str  = Field(default="data/jarvis_memory.db")
    memory_db_path:        Path = Field(default=Path("memory.db"))
    memory_max_size_mb:    int  = Field(default=500)
    memory_retain_days:    int  = Field(default=30)
    jarvis_jobs_dir:       Path = Field(default=Path("jobs"))
    jarvis_log_file:       Path = Field(default=Path("jarvis.jsonl"))  # relativo: dentro de JARVIS_LOG_DIR
    jarvis_reports_dir:    Path = Field(default=Path("reports"))
    jarvis_watch_dirs:     str  = Field(default="")

    # Modes
    test_mode:                    bool  = Field(default=False)
    debug:                        bool  = Field(default=False)
    log_level:                    str   = Field(default="INFO")
    safe_mode:                    bool  = Field(default=True)
    # off | trusted | strict — portão do laço de agente (ver core/agent_safety.py)
    safety_level:                 str   = Field(default="trusted")
    operational_mode:             str   = Field(default="assistant")
    risk_tolerance:               str   = Field(default="medium")
    confirmation_timeout_seconds: int   = Field(default=30)

    # Autonomy
    autonomy_enabled:                 bool  = Field(default=True)
    autonomy_max_actions_per_minute:  int   = Field(default=3)
    autonomy_safe_mode:               bool  = Field(default=True)
    idle_timeout_minutes:             float = Field(default=5.0)
    autonomy_v2_level:                int   = Field(default=0)

    # Night / Turbo
    night_mode_enabled:          bool  = Field(default=True)
    night_mode_start_hour:       int   = Field(default=23)
    night_mode_morning_hour:     int   = Field(default=7)
    turbo_mode_enabled:          bool  = Field(default=True)
    turbo_similarity_threshold:  float = Field(default=0.92)

    # Session & rate management
    max_sessions:         int  = Field(default=100)    # max concurrent sessions to keep in memory
    audit_rotate_days:    int  = Field(default=30)     # audit log rotation period in days
    rag_auto_index:       bool = Field(default=True)   # auto-index chat messages in RAG
    rate_limit_chat:      int  = Field(default=30)     # requests/min for /chat endpoint
    max_request_size_kb:  int  = Field(default=1024)   # max request body size in KB

    # RAM override (auto-detected if not set)
    total_ram_gb: float = Field(default=0.0)           # 0 = auto-detect; set via JARVIS_TOTAL_RAM_GB

    # ── v6: feature flags (todas desligadas = app identico a v5) ────────────
    # Aceitam FEATURE_X (nome curto) ou JARVIS_FEATURE_X (padrao do projeto).
    feature_orb:          bool = Field(default=False, validation_alias=AliasChoices("FEATURE_ORB", "JARVIS_FEATURE_ORB"))
    feature_productivity: bool = Field(default=False, validation_alias=AliasChoices("FEATURE_PRODUCTIVITY", "JARVIS_FEATURE_PRODUCTIVITY"))
    feature_pc_health:    bool = Field(default=False, validation_alias=AliasChoices("FEATURE_PC_HEALTH", "JARVIS_FEATURE_PC_HEALTH"))
    feature_globe:        bool = Field(default=False, validation_alias=AliasChoices("FEATURE_GLOBE", "JARVIS_FEATURE_GLOBE"))
    feature_office3d:     bool = Field(default=False, validation_alias=AliasChoices("FEATURE_OFFICE3D", "JARVIS_FEATURE_OFFICE3D"))
    feature_connectors:   bool = Field(default=False, validation_alias=AliasChoices("FEATURE_CONNECTORS", "JARVIS_FEATURE_CONNECTORS"))
    feature_actions:      bool = Field(default=False, validation_alias=AliasChoices("FEATURE_ACTIONS", "JARVIS_FEATURE_ACTIONS"))


if _USE_PYDANTIC:
    JarvisConfig.model_config = SettingsConfigDict(
        env_prefix="JARVIS_",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

try:
    JarvisConfig.model_rebuild()
except Exception:
    pass


# -- Singleton ----------------------------------------------------------------
_config: JarvisConfig | None = None


def get_config() -> JarvisConfig:
    global _config
    if _config is None:
        _config = JarvisConfig()
    return _config
