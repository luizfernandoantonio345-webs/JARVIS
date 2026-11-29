from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
import asyncio, tempfile, time, uuid, os, logging
try:
    from backend.config import get_config
except ImportError:
    from config import get_config

router = APIRouter()
log = logging.getLogger("jarvis.tts")

EDGE_TIMEOUT_S = 4.0
_edge_falhou_em = 0.0
_piper = None
_PIPER_MODELO = os.path.join(os.path.dirname(__file__), "..", "..", "models", "piper", "pt_BR-faber-medium.onnx")


def _sintetizar_piper(texto: str) -> bytes | None:
    global _piper
    try:
        import io
        import wave
        if _piper is None:
            from piper import PiperVoice
            _piper = PiperVoice.load(_PIPER_MODELO)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            _piper.synthesize_wav(texto, w)
        return buf.getvalue()
    except Exception as e:
        log.error("[TTS] voz local (Piper) falhou: %s", e)
        return None


def _resposta_piper(texto: str) -> Response:
    dados = _sintetizar_piper(texto)
    if not dados:
        raise HTTPException(503, "Nenhuma voz disponivel (edge-tts fora do ar e Piper ausente)")
    return Response(content=dados, media_type="audio/wav",
                    headers={"Cache-Control": "no-cache", "X-JARVIS-TTS": "piper"})

async def sintetizar_wav(texto: str) -> bytes | None:
    """Voz para tocar SEM a janela (escuta local com a interface fechada):
    edge-tts (com prazo) decodificado para WAV, ou o Piper local."""
    global _edge_falhou_em
    texto = (texto or "").strip()[:500]
    if not texto:
        return None
    if time.time() - _edge_falhou_em >= 60:
        try:
            import edge_tts
            import io
            import wave
            import av
            try:
                from voice_v2.voice_profiles import parametros_de_fala
                vp = await parametros_de_fala(get_config().tts_profile)
            except Exception:
                cfg = get_config()
                vp = {"voice": cfg.tts_voice, "rate": cfg.tts_rate, "pitch": cfg.tts_pitch}
            mp3 = bytearray()

            async def _baixar():
                async for ch in edge_tts.Communicate(texto, vp["voice"], rate=vp["rate"], pitch=vp["pitch"]).stream():
                    if ch["type"] == "audio":
                        mp3.extend(ch["data"])
            await asyncio.wait_for(_baixar(), timeout=EDGE_TIMEOUT_S)
            with av.open(io.BytesIO(bytes(mp3))) as c:
                r = av.AudioResampler(format="s16", layout="mono", rate=24000)
                pcm = b"".join(bytes(f.planes[0])[: f.samples * 2]
                               for p in c.decode(c.streams.audio[0]) for f in r.resample(p))
            out = io.BytesIO()
            with wave.open(out, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(pcm)
            return out.getvalue()
        except Exception as e:
            _edge_falhou_em = time.time()
            log.warning("[TTS] edge-tts falhou na voz sem janela (%s) — usando Piper", e)
    return _sintetizar_piper(texto)


@router.get("/tts")
async def tts(
    text: str = Query(..., description="Texto para sintetizar"),
    lang: str = Query("pt"),
    profile: str | None = Query(None, description="Perfil de voz: jarvis, ultron, operacional, neutro"),
):
    """Voz JARVIS Iron Man - PT-BR, grave."""
    if not text or not text.strip():
        raise HTTPException(400, "text obrigatorio")

    cfg = get_config()
    text = text.strip()[:500]

    # O edge-tts e um servico online da Microsoft: travou varias vezes com
    # 20-40 s de espera e 500 -> JARVIS mudo. Prazo curto e voz local (Piper)
    # de reserva; depois de uma falha, 60 s direto no Piper.
    global _edge_falhou_em
    if time.time() - _edge_falhou_em < 60:
        return _resposta_piper(text)
    try:
        import edge_tts
    except ImportError:
        return _resposta_piper(text)

    try:
        path = os.path.join(tempfile.gettempdir(), f"jarvis_{uuid.uuid4().hex}.mp3")
        # Perfil de voz ("jarvis", "ultron", ...) com a voz validada contra a
        # lista real do servico. Cai na config antiga se o modulo nao existir.
        try:
            from voice_v2.voice_profiles import parametros_de_fala
            vp = await parametros_de_fala(profile or cfg.tts_profile)
        except Exception:
            vp = {"voice": cfg.tts_voice, "rate": cfg.tts_rate, "pitch": cfg.tts_pitch}
        comm = edge_tts.Communicate(text, vp["voice"], rate=vp["rate"], pitch=vp["pitch"])
        await asyncio.wait_for(comm.save(path), timeout=EDGE_TIMEOUT_S)

        if not os.path.exists(path) or os.path.getsize(path) < 100:
            raise Exception("Audio invalido ou muito pequeno")

        with open(path, "rb") as f:
            data = f.read()
        try:
            os.unlink(path)
        except Exception:
            pass

        try:
            from backend.observability.metrics import get_metrics
            get_metrics().inc("tts.requests")
            get_metrics().inc("tts.chars", len(text))
        except Exception:
            pass

        try:
            from backend.core.event_bus import get_event_bus
            asyncio.create_task(get_event_bus().emit("voice.tts", {"chars": len(text)}))
        except Exception:
            pass

        return Response(
            content=data,
            media_type="audio/mpeg",
            headers={"Cache-Control": "no-cache", "X-JARVIS-TTS": "ok", "X-Chars": str(len(text))}
        )
    except HTTPException:
        raise
    except Exception as e:
        _edge_falhou_em = time.time()
        log.warning("[TTS] edge-tts falhou (%s) — usando voz local", type(e).__name__ if isinstance(e, asyncio.TimeoutError) else e)
        return _resposta_piper(text)


@router.get("/profiles")
async def listar_perfis_de_voz():
    """
    Perfis disponíveis e quais deles funcionam nesta máquina.

    Para ouvir cada um:
        /tts-iron/tts?text=Sistemas%20operacionais&profile=jarvis
        /tts-iron/tts?text=Sistemas%20operacionais&profile=ultron
    """
    from voice_v2.voice_profiles import listar_perfis, listar_vozes, perfil, resolver_voz

    disponiveis = await listar_vozes()
    perfis = []
    for item in listar_perfis():
        p = perfil(item["nome"])
        item["voz_efetiva"] = await resolver_voz(p)
        item["voz_existe"] = (not disponiveis) or item["voz_efetiva"] in disponiveis
        item["preview"] = (
            f"/tts-iron/tts?text=Sistemas+operacionais,+senhor&profile={item['nome']}"
        )
        perfis.append(item)

    return {
        "perfis": perfis,
        "vozes_no_servico": len(disponiveis),
        "aviso": None if disponiveis else "Não foi possível listar as vozes (sem rede?).",
    }
