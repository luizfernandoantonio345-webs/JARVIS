"""Voice pipeline: audio bytes → STT → LLM → TTS."""
import asyncio
import logging
import os
import uuid
from pathlib import Path

log = logging.getLogger(__name__)

# Diretório para servir os arquivos TTS ao frontend
_TTS_DIR = Path(__file__).parent.parent / "data" / "tts"
_TTS_DIR.mkdir(parents=True, exist_ok=True)

# Limite de arquivos TTS armazenados (cleanup automático)
_TTS_MAX_FILES = 50


def _cleanup_tts_dir() -> None:
    """Remove arquivos TTS antigos se passar do limite."""
    try:
        files = sorted(_TTS_DIR.glob("*.mp3"), key=lambda f: f.stat().st_mtime)
        for f in files[:-_TTS_MAX_FILES]:
            f.unlink(missing_ok=True)
    except Exception:
        pass


async def process_audio_pipeline(
    audio_bytes: bytes,
    session_id: str = "voice",
    language: str = "pt",
) -> dict:
    """
    Pipeline completo de voz:
      1. Transcreve áudio → texto (STT)
      2. Envia texto ao orchestrator (LLM)
      3. Gera TTS e retorna URL servível ao frontend/mobile
    """
    import asyncio
    from voice_v2.output import generate_tts_file
    from voice_v2.stt_precise import transcrever

    # 1. STT — o mesmo caminho preciso da interface (Whisper com vocabulario,
    # filtro de ruido e de confianca). O antigo gravava 12 s e aceitava
    # qualquer coisa: "JARVIS, toca musica" virou "Ja, so ta a musica".
    stt = await asyncio.to_thread(transcrever, audio_bytes)
    transcript = stt.get("text") if stt.get("accepted") else None
    if not transcript:
        return {
            "status": "error",
            "response": "Não consegui entender o áudio, Senhor.",
            "transcript": None,
            "audio_url": None,
        }

    log.info("[PIPELINE] Transcrito: %s", transcript[:80])

    # 2. Comando de frase exata da v6 (se ligada), comando de PC (mesmo
    #    entendimento da interface) ou LLM via orchestrator
    response_text = None
    try:
        from features import any_enabled
        if any_enabled():
            from features.commands import tentar
            response_text = await asyncio.to_thread(tentar, transcript)
    except Exception:
        response_text = None
    if not response_text:
        from services.command_agent import try_command
        response_text = await asyncio.to_thread(try_command, transcript, session_id)
    try:
        if not response_text:
            from agents.master_orchestrator import get_orchestrator
            response_text = await get_orchestrator().execute(transcript, session_id)
    except Exception as e:
        log.warning("[PIPELINE] Orchestrator falhou: %s. Usando fallback LLM.", e)
        try:
            from ai.client import get_ai_client
            response_text = get_ai_client().call([
                {"role": "system", "content": "Você é JARVIS. Responda em português, brevemente."},
                {"role": "user",   "content": transcript},
            ])
        except Exception as e2:
            log.error("[PIPELINE] LLM fallback falhou: %s", e2)
            response_text = "Sistema indisponível, Senhor."

    # 3. TTS — salva em diretório servível e retorna URL relativa
    filename = f"tts_{uuid.uuid4().hex[:12]}.mp3"
    tts_file_path = str(_TTS_DIR / filename)
    local_path = await generate_tts_file(response_text, output_path=tts_file_path)

    audio_url = None
    if local_path and os.path.exists(local_path):
        audio_url = f"/voice/audio/{filename}"
        _cleanup_tts_dir()

    return {
        "status": "ok",
        "transcript": transcript,
        "response": response_text,
        "audio_url": audio_url,
        # Mantido por compatibilidade — mesmo valor que audio_url
        "audio_path": audio_url,
    }
