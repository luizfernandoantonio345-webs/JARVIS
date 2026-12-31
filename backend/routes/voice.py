"""Rotas de voz — STT + TTS via voice_v2."""
import logging
import os
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

_TTS_DIR = Path(__file__).parent.parent / "data" / "tts"

log = logging.getLogger(__name__)
router = APIRouter(tags=["Voice"])


@router.post("/command")
async def voice_command(
    request: Request,
    audio: UploadFile = File(..., description="Arquivo de áudio (wav/mp3/webm)"),
    session_id: str = Form("voice"),
    language: str = Form("pt"),
):
    """
    Pipeline de voz completo:
      1. Recebe áudio do cliente
      2. Transcreve com Whisper (STT)
      3. Processa com orchestrator (LLM)
      4. Gera resposta em áudio (TTS)
      5. Retorna JSON com transcript, response e audio_path
    """
    if not audio.content_type or "audio" not in audio.content_type:
        # Aceita webm/ogg/mp4 também (gravação de navegador)
        allowed_ext = {".wav", ".mp3", ".webm", ".ogg", ".m4a", ".mp4"}
        ext = os.path.splitext(audio.filename or "")[1].lower()
        if ext not in allowed_ext:
            raise HTTPException(400, f"Formato não suportado: {audio.content_type}")

    try:
        content = await audio.read()
    except Exception as e:
        raise HTTPException(500, f"Erro lendo áudio: {e}")

    if len(content) < 100:
        raise HTTPException(400, "Arquivo de áudio muito pequeno ou vazio")

    from services import permissoes
    permissoes.marcar_origem(session_id, permissoes.veio_do_pc(request))
    log.info("[VOICE] Comando recebido: %dB session=%s lang=%s", len(content), session_id, language)

    try:
        from voice_v2.pipeline import process_audio_pipeline
        result = await process_audio_pipeline(content, session_id=session_id, language=language)
    except Exception as e:
        log.error("[VOICE] Pipeline falhou: %s", e)
        raise HTTPException(500, f"Erro no pipeline de voz: {e}")

    return result


def _do_pc(request: Request) -> bool:
    from services.permissoes import veio_do_pc
    return veio_do_pc(request)


def _retomar_escuta_local() -> None:
    """A janela terminou de gravar (Super+J): a escuta local volta em 1,5 s."""
    try:
        import time
        from voice_v2.escuta_local import instancia
        if instancia():
            instancia().pausado_ate = time.time() + 1.5
    except Exception:
        pass


@router.post("/transcribe")
async def voice_transcribe(request: Request, audio: UploadFile = File(..., description="WAV 16 kHz mono (ou webm/ogg)"),
                           esperando: str = Form("0", description="1 = fala esperada (bipe/botao)"),
                           previa: str = Form("0", description="1 = a pessoa ainda pode continuar falando"),
                           conversa: str = Form("0", description="1 = dita sem o nome, logo depois de uma resposta"),
                           ultima: str = Form("", description="o que a Sexta-Feira acabou de falar")):
    """So transcreve (Whisper local + reducao de ruido + filtro de confianca).

    Usado pela interface depois do "Sexta-Feira": o texto volta para o navegador,
    que envia ao /chat/stream como se tivesse sido digitado.

    previa=1: chamado durante a pausa. Com `encerrar_ms`, a tela pode encerrar
    a gravacao com essa pausa em vez da pausa inteira.
    """
    import asyncio
    dados = await audio.read()
    if len(dados) < 1000:
        raise HTTPException(400, "Audio vazio")
    if len(dados) > 4_000_000:  # ~2 min de WAV 16 kHz: comando de voz nao chega perto
        raise HTTPException(413, "Audio grande demais")
    from voice_v2.stt_precise import rapido, transcrever
    if previa == "1" and not rapido():
        return {"accepted": False, "text": "", "reason": "previa_indisponivel"}
    try:
        res = await asyncio.to_thread(transcrever, dados, True, esperando == "1")
        if previa == "1":
            from voice_v2.escuta_local import PAUSA_FIM_S, pausa_para
            pausa = pausa_para(res, esperando == "1")
            if pausa < PAUSA_FIM_S:
                res["encerrar_ms"] = int(pausa * 1000)
        if conversa == "1" and res.get("accepted"):
            # celular: la quem ouve e a pagina, mas a regra e a mesma da escuta do PC
            from extras import conversa_continua as cc
            fim = cc.encerra(res["text"])
            res = {**res, "encerra": fim, "dirigida": cc.recusa(res["text"], ultima[:600]) if fim else
                   (res.get("confidence") or 0) >= cc.CONF_MIN and cc.dirigida(res["text"], ultima[:600])}
        if _do_pc(request) and res.get("accepted"):
            from extras import voz_do_dono as vd
            if previa != "1":
                res = await asyncio.to_thread(vd.conferir_gravacao, dados, res)
            elif vd.cadastrado() and vd.sensivel(res.get("text") or ""):
                # um "sim" so vale conferido na gravacao inteira: a tela transcreve de novo
                return {"accepted": False, "text": "", "reason": "previa_indisponivel"}
        return res
    except Exception as e:
        log.error("[VOICE] transcricao falhou: %s", e)
        raise HTTPException(500, f"Falha na transcricao: {e}")
    finally:
        # So a janela do PC pausa a escuta do PC: a escuta continua do iPhone
        # manda trechos o tempo todo e deixaria o PC surdo.
        # Na previa a janela ainda grava: quem retoma e o /voice/retomar.
        if previa != "1" and _do_pc(request):
            _retomar_escuta_local()


@router.post("/retomar")
async def voice_retomar(request: Request):
    """A janela aproveitou a previa e parou de gravar: a escuta do PC volta."""
    if _do_pc(request):
        _retomar_escuta_local()
    return {"ok": True}


@router.get("/tts")
async def tts_generate(text: str, voice: str | None = None):
    """
    Gera áudio TTS para o texto e retorna o arquivo MP3.
    Útil para o frontend tocar a resposta via <audio>.
    """
    if not text or not text.strip():
        raise HTTPException(400, "Texto vazio")

    try:
        from voice_v2.output import generate_tts_file
        import edge_tts

        cfg_voice = voice
        if not cfg_voice:
            try:
                from config import get_config
                cfg_voice = get_config().tts_voice
            except Exception:
                cfg_voice = "en-GB-RyanNeural"

        path = await generate_tts_file(text)
        if path is None:
            raise HTTPException(503, "TTS indisponível — edge-tts não instalado")

        return FileResponse(
            path,
            media_type="audio/mpeg",
            filename="jarvis_tts.mp3",
            background=None,
        )
    except HTTPException:
        raise
    except Exception as e:
        log.error("[VOICE/TTS] Erro: %s", e)
        raise HTTPException(500, f"Erro TTS: {e}")


@router.get("/audio/{filename}", summary="Serve arquivo TTS gerado pelo pipeline")
async def serve_tts_audio(filename: str):
    """
    Serve arquivos MP3 gerados pelo pipeline de voz.
    Permite que o frontend (incluindo mobile) reproduza a resposta em áudio.
    """
    if not filename.endswith(".mp3") or "/" in filename or "\\" in filename:
        raise HTTPException(400, "Nome de arquivo inválido")

    path = _TTS_DIR / filename
    if not path.exists():
        raise HTTPException(404, "Arquivo de áudio não encontrado ou expirado")

    return FileResponse(str(path), media_type="audio/mpeg", filename=filename)


@router.get("/status")
async def voice_status():
    """Retorna disponibilidade de TTS e STT."""
    try:
        from voice_v2.resilient_loader import load_voice_safe
        info = load_voice_safe()
    except Exception as e:
        info = {"mode": "none", "error": str(e)}
    return info
