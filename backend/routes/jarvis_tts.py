from fastapi import APIRouter, HTTPException, Query
from collections import OrderedDict
from fastapi.responses import Response, StreamingResponse
import asyncio, time, os, logging
from config import get_config

router = APIRouter()
log = logging.getLogger("jarvis.tts")

# Prazo por travamento, nao pela duracao: uma resposta de 500 caracteres
# leva 4-10 s para baixar inteira, e o prazo fixo de 4 s jogava as falas
# longas na voz local (outra voz) e bloqueava o edge por 60 s.
EDGE_PRIMEIRO_S = 4.0   # ate o 1o pedaco: servico fora do ar
EDGE_PAUSA_S = 3.0      # entre pedacos: transmissao travada
EDGE_TOTAL_S = 30.0     # teto absoluto
_edge_falhou_em = 0.0
# Falas curtas que se repetem ("Volume em 30%.", "Pois nao, senhor."): sem rede.
CACHE_MAX, CACHE_TEXTO_MAX = 64, 160
_cache: "OrderedDict[tuple, bytes]" = OrderedDict()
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


def _chave(texto: str, vp: dict) -> tuple:
    return texto, vp["voice"], vp["rate"], vp["pitch"]


def _do_cache(texto: str, vp: dict) -> bytes | None:
    k = _chave(texto, vp)
    if k in _cache:
        _cache.move_to_end(k)
    return _cache.get(k)


def _para_o_cache(texto: str, vp: dict, mp3: bytes) -> None:
    if len(texto) > CACHE_TEXTO_MAX:
        return
    _cache[_chave(texto, vp)] = mp3
    while len(_cache) > CACHE_MAX:
        _cache.popitem(last=False)


async def _edge_pedacos(texto: str, vp: dict):
    """Pedacos do MP3 do edge-tts; TimeoutError se o servico nao responde ou trava."""
    import edge_tts
    fluxo = edge_tts.Communicate(texto, vp["voice"], rate=vp["rate"], pitch=vp["pitch"]).stream()
    total = 0
    inicio = time.monotonic()
    try:
        while True:
            prazo = min(EDGE_PAUSA_S if total else EDGE_PRIMEIRO_S,
                        EDGE_TOTAL_S - (time.monotonic() - inicio))
            if prazo <= 0:
                raise asyncio.TimeoutError()
            try:
                ch = await asyncio.wait_for(fluxo.__anext__(), timeout=prazo)
            except StopAsyncIteration:
                break
            if ch["type"] == "audio" and ch["data"]:
                total += len(ch["data"])
                yield ch["data"]
    finally:
        try:
            await fluxo.aclose()
        except Exception:
            pass
    if total < 100:
        raise ValueError("Audio invalido ou muito pequeno")


async def _edge_mp3(texto: str, vp: dict) -> bytes:
    """MP3 inteiro (do cache, se a fala ja foi sintetizada)."""
    pronto = _do_cache(texto, vp)
    if pronto:
        return pronto
    mp3 = b"".join([p async for p in _edge_pedacos(texto, vp)])
    _para_o_cache(texto, vp, mp3)
    return mp3


async def _edge_ao_vivo(texto: str, vp: dict) -> StreamingResponse:
    """MP3 enviado conforme chega. O 1o pedaco e esperado aqui: servico fora do
    ar ainda cai na voz local. Se travar depois, a conexao cai e a tela pede a
    frase de novo (que ai sai pela voz local)."""
    pedacos = _edge_pedacos(texto, vp)
    primeiro = await pedacos.__anext__()

    async def corpo():
        global _edge_falhou_em
        partes = [primeiro]
        yield primeiro
        try:
            async for p in pedacos:
                partes.append(p)
                yield p
        except Exception as e:
            _edge_falhou_em = time.time()
            log.warning("[TTS] edge-tts travou no meio da fala: %s", type(e).__name__)
            raise
        _para_o_cache(texto, vp, b"".join(partes))
    return StreamingResponse(corpo(), media_type="audio/mpeg",
                             # identity: senao o GZipMiddleware segura os pedacos (como no /chat/stream)
                             headers={"Cache-Control": "no-cache", "X-JARVIS-TTS": "ok", "X-Chars": str(len(texto)),
                                      "Content-Encoding": "identity"})


async def _perfil_de_voz(perfil: str | None) -> dict:
    cfg = get_config()
    try:
        from core.identidade import perfil_de_voz
        from voice_v2.voice_profiles import parametros_de_fala
        import extras
        return extras.voz(await parametros_de_fala(perfil or perfil_de_voz(cfg.tts_profile)))
    except Exception:
        return {"voice": cfg.tts_voice, "rate": cfg.tts_rate, "pitch": cfg.tts_pitch}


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
    import extras
    texto = extras.ao_falar((texto or "").strip())[:500]
    if not texto:
        return None
    if time.time() - _edge_falhou_em >= 60:
        try:
            import io
            import wave
            import av
            mp3 = await _edge_mp3(texto, await _perfil_de_voz(None))
            with av.open(io.BytesIO(mp3)) as c:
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
    stream: bool = Query(False, description="Envia o audio conforme e gerado"),
):
    """Voz Friday Iron Man - PT-BR, grave."""
    if not text or not text.strip():
        raise HTTPException(400, "text obrigatorio")

    import extras
    text = extras.ao_falar(text.strip().replace("FRIDAY", "Friday"))[:500]   # em maiusculas pode sair soletrado

    # O edge-tts e um servico online da Microsoft: travou varias vezes com
    # 20-40 s de espera e 500 -> Friday mudo. Prazo curto e voz local (Piper)
    # de reserva; depois de uma falha, 60 s direto no Piper.
    global _edge_falhou_em
    if time.time() - _edge_falhou_em < 60:
        return _resposta_piper(text)
    try:
        import edge_tts  # noqa: F401
    except ImportError:
        return _resposta_piper(text)

    try:
        # Perfil de voz ("jarvis", "ultron", ...) com a voz validada contra a
        # lista real do servico. Cai na config antiga se o modulo nao existir.
        vp = await _perfil_de_voz(profile)
        if stream and not _do_cache(text, vp):
            resposta = await _edge_ao_vivo(text, vp)
        else:
            resposta = Response(
                content=await _edge_mp3(text, vp),
                media_type="audio/mpeg",
                headers={"Cache-Control": "no-cache", "X-JARVIS-TTS": "ok", "X-Chars": str(len(text))}
            )

        try:
            from observability.metrics import get_metrics
            get_metrics().inc("tts.requests")
            get_metrics().inc("tts.chars", len(text))
        except Exception:
            pass

        try:
            from core.event_bus import get_event_bus
            asyncio.create_task(get_event_bus().emit("voice.tts", {"chars": len(text)}))
        except Exception:
            pass

        return resposta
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
