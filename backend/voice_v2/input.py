"""STT input — transcrição de áudio via Whisper (faster-whisper ou openai-whisper)."""
import asyncio
import logging
import os
import tempfile

log = logging.getLogger(__name__)

_whisper_model = None
_whisper_type: str | None = None  # 'faster' | 'openai'


def _preparar_cuda() -> bool:
    """Carrega cuBLAS/cuDNN dos pacotes nvidia-* do venv (sem tocar no sistema)."""
    import ctypes
    import glob
    import site
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() < 1:
            return False
    except Exception:
        return False
    # So cuBLAS/cuBLASLt e cuDNN. NUNCA libnvblas: ela intercepta o BLAS da
    # CPU do processo inteiro e derrubou o backend (segfault) no primeiro
    # calculo de embeddings.
    libs = []
    for base in site.getsitepackages():
        libs += sorted(glob.glob(os.path.join(base, "nvidia", "cublas", "lib", "libcublasLt.so.*")))
        libs += sorted(glob.glob(os.path.join(base, "nvidia", "cublas", "lib", "libcublas.so.*")))
        libs += sorted(glob.glob(os.path.join(base, "nvidia", "cudnn", "lib", "libcudnn*.so.*")))
    libs = [l for l in libs if "nvblas" not in l]
    if not libs:
        return False
    # cudnn tem dependencias entre as libs: carrega em ordem ate estabilizar.
    pendentes = libs
    for _ in range(3):
        falhou = []
        for lib in pendentes:
            try:
                ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
            except OSError:
                falhou.append(lib)
        if not falhou:
            break
        pendentes = falhou
    return True


def _testar_gpu(m) -> None:
    import numpy as np
    t = np.arange(16000, dtype=np.float32) / 16000
    list(m.transcribe((0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), language="pt", beam_size=5)[0])


def _load_whisper():
    """Carrega o modelo Whisper (lazy, singleton)."""
    global _whisper_model, _whisper_type
    if _whisper_model is not None:
        return _whisper_model

    # Prefere faster-whisper: GPU (0,2 s/comando, ~400 MB de VRAM) e, se nao
    # houver CUDA ou memoria, CPU (1,6 s). medium/turbo nao cabem na GPU de
    # 6 GB junto com o LLM (testado: OOM).
    try:
        from faster_whisper import WhisperModel
        model_dir = os.path.join(os.path.dirname(__file__), "..", "..", "models", "whisper")
        tentativas = [("cuda", "int8_float16"), ("cpu", "int8")]
        if os.getenv("JARVIS_STT_DEVICE", "auto") == "cpu" or not _preparar_cuda():
            tentativas = tentativas[1:]
        for device, compute in tentativas:
            try:
                m = WhisperModel(
                    "small",
                    device=device,
                    compute_type=compute,
                    # start.sh limita OMP a 2 threads; o CTranslate2 herdava (3 s).
                    cpu_threads=min(8, os.cpu_count() or 4),
                    download_root=model_dir,
                )
                if device == "cuda":
                    _testar_gpu(m)  # OOM aparece so na 1a inferencia
                _whisper_model = m
                _whisper_type = "faster"
                log.info("[STT] faster-whisper 'small' carregado (%s/%s)", device, compute)
                return _whisper_model
            except Exception as e:
                log.warning("[STT] whisper em %s indisponivel: %s", device, e)
        return None
    except ImportError:
        pass
    except Exception as e:
        log.warning("[STT] faster-whisper falhou ao carregar: %s", e)

    # Fallback: openai-whisper
    try:
        import whisper
        _whisper_model = whisper.load_model("small")
        _whisper_type = "openai"
        log.info("[STT] openai-whisper 'small' carregado")
        return _whisper_model
    except ImportError:
        log.warning("[STT] Whisper não instalado. Execute: pip install faster-whisper")
        return None
    except Exception as e:
        log.warning("[STT] openai-whisper falhou ao carregar: %s", e)
        return None


def transcribe(audio_bytes: bytes, language: str = "pt") -> str | None:
    """Transcreve bytes de áudio para texto. Retorna None se STT indisponível."""
    model = _load_whisper()
    if model is None:
        return None

    tmp = tempfile.mktemp(suffix=".wav")
    try:
        with open(tmp, "wb") as f:
            f.write(audio_bytes)

        if _whisper_type == "faster":
            segments, _info = model.transcribe(
                tmp,
                language=language,
                beam_size=5,
                vad_filter=True,
            )
            text = " ".join(seg.text for seg in segments).strip()
        else:
            result = model.transcribe(tmp, language=language)
            text = result.get("text", "").strip()

        if text:
            log.info("[STT] Transcrito: %s", text[:120])
            return text
        return None
    except Exception as e:
        log.warning("[STT] Erro na transcrição: %s", e)
        return None
    finally:
        try:
            os.unlink(tmp)
        except Exception:
            pass


async def transcribe_async(audio_bytes: bytes, language: str = "pt") -> str | None:
    """Versão assíncrona de transcribe (executa em thread pool)."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, transcribe, audio_bytes, language)
