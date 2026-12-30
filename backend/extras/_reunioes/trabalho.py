"""Fila das gravacoes: importar -> transcrever -> resumir -> nota.

O andamento fica no banco a cada pedaco. Se o servico reiniciar, continua do
ponto em que parou; se o Whisper ou o Ollama faltar, tenta de novo mais tarde.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import wave
from pathlib import Path

import numpy as np

import extras
from extras._reunioes import resumo
from extras._reunioes.gravador import BYTES_S, RESERVA, SR, cria_privado, livre
from extras._reunioes.resumo import Fala
from services.ferramentas import _norm

log = logging.getLogger("jarvis.reunioes")

JANELA_S = 40                  # pedaco do Whisper (~1 s na GPU): um comando de voz nao espera mais que isso
MINIMO_S = 25                  # depois daqui, corta no ponto mais silencioso
CALMA_S = 12.0                 # resumo so quando a conversa parou: o Ollama atende um por vez
CALMA_MAX_S = 180.0
MAX_FALHAS = 5
ESPERA_S = 300
ABERTOS = ("importando", "transcrevendo", "resumindo")
AUDIO = {".mp3", ".m4a", ".wav", ".ogg", ".oga", ".opus", ".flac", ".aac", ".wma", ".webm", ".amr",
         ".mp4", ".mkv", ".mov", ".avi", ".3gp"}

ultima_conversa = 0.0          # extras/reunioes marca a cada mensagem do Senhor
_trava = threading.Lock()
_thread: threading.Thread | None = None

_SQL = (
    "CREATE TABLE IF NOT EXISTS trabalhos (id INTEGER PRIMARY KEY AUTOINCREMENT, tipo TEXT, titulo TEXT, sessao TEXT, "
    "inicio REAL, estado TEXT, arquivo TEXT, origem TEXT DEFAULT '', bytes INTEGER DEFAULT 0, feito INTEGER DEFAULT 0, "
    "partes INTEGER DEFAULT 0, falhas INTEGER DEFAULT 0, tentar_em REAL DEFAULT 0, erro TEXT DEFAULT '', avisos TEXT DEFAULT '[]', "
    "nota TEXT DEFAULT '', tarefas TEXT DEFAULT '[]')",
    "CREATE TABLE IF NOT EXISTS falas (trabalho INTEGER, ini REAL, fim REAL, texto TEXT)",
    "CREATE TABLE IF NOT EXISTS partes (trabalho INTEGER, i INTEGER, dados TEXT, PRIMARY KEY (trabalho, i))",
)


def _banco():
    p = extras.pasta_dados() / "reunioes.db"
    if not p.exists():
        cria_privado_no_lugar(p)
    return extras.banco("reunioes", *_SQL)


def cria_privado_no_lugar(p: Path) -> None:
    """O banco guarda a transcricao ate a nota sair: tambem 0600."""
    try:
        os.close(os.open(p, os.O_CREAT | os.O_WRONLY, 0o600))
    except OSError as e:
        log.debug("[REUNIAO] banco: %s", e)


def pasta() -> Path:
    return extras.pasta_dados() / "reunioes"


def guardar_audio() -> bool:
    return os.getenv("JARVIS_REUNIOES_GUARDAR_AUDIO", "0").strip().lower() in ("1", "sim", "true")


# ── Banco ────────────────────────────────────────────────────────────────────

_COLUNAS = ("id", "tipo", "titulo", "sessao", "inicio", "estado", "arquivo", "origem", "bytes", "feito", "partes", "falhas",
            "tentar_em", "erro", "avisos", "nota", "tarefas")


def _ler(onde: str, *args) -> list[dict]:
    with _banco() as c:
        ls = [dict(zip(_COLUNAS, x)) for x in c.execute(f"SELECT {', '.join(_COLUNAS)} FROM trabalhos WHERE {onde}", args)]
    for t in ls:
        t["avisos"], t["tarefas"] = json.loads(t["avisos"]), json.loads(t["tarefas"])
    return ls


def novo(tipo: str, titulo: str, sessao: str, estado: str, arquivo: Path, origem: str = "") -> int:
    with _banco() as c:
        return c.execute("INSERT INTO trabalhos (tipo, titulo, sessao, inicio, estado, arquivo, origem) VALUES (?,?,?,?,?,?,?)",
                         (tipo, titulo, sessao, time.time(), estado, str(arquivo), origem)).lastrowid


def mudar(tid: int, se_estado: str = "", **campos) -> bool:
    """Atualiza; com `se_estado`, so se ninguem mudou o estado (apagaram no meio)."""
    campos = {k: json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v for k, v in campos.items()}
    sql = f"UPDATE trabalhos SET {', '.join(f'{k}=?' for k in campos)} WHERE id=?" + (" AND estado=?" if se_estado else "")
    with _banco() as c:
        return c.execute(sql, (*campos.values(), tid, *([se_estado] if se_estado else []))).rowcount > 0


def um(tid: int) -> dict | None:
    return next(iter(_ler("id=?", tid)), None)


def abertos() -> list[dict]:
    return _ler(f"estado IN ({','.join('?' * len(ABERTOS))}) ORDER BY id", *ABERTOS)


def ultimo(onde: str = "estado NOT IN ('apagado')") -> dict | None:
    return next(iter(_ler(f"{onde} ORDER BY id DESC LIMIT 1")), None)


def falas_de(tid: int) -> list[Fala]:
    with _banco() as c:
        return [Fala(*x) for x in c.execute("SELECT ini, fim, texto FROM falas WHERE trabalho=? ORDER BY ini", (tid,))]


def porcento(t: dict) -> int:
    if t["estado"] == "transcrevendo":
        return min(99, 100 * t["feito"] // t["bytes"]) if t["bytes"] else 0
    if t["estado"] == "resumindo" and t["partes"]:
        with _banco() as c:
            return 100 * c.execute("SELECT COUNT(*) FROM partes WHERE trabalho=?", (t["id"],)).fetchone()[0] // (t["partes"] + 1)
    return 0


def _unlink(p: Path) -> None:
    for _ in range(10):
        try:
            p.unlink(missing_ok=True)
            return
        except PermissionError:                  # Windows: a transcricao esta lendo este pedaco
            time.sleep(0.2)
    raise OSError(f"não consegui apagar {p.name}")


def apagar(tid: int) -> None:
    """Para o trabalho e apaga audio e transcricao parcial. A nota pronta fica."""
    t = um(tid)
    if not t:
        return
    if t["estado"] != "pronto":
        mudar(tid, estado="apagado")
        _limpar(tid)
    _unlink(Path(t["arquivo"]))


def _limpar(tid: int) -> None:
    with _banco() as c:
        c.execute("DELETE FROM falas WHERE trabalho=?", (tid,))
        c.execute("DELETE FROM partes WHERE trabalho=?", (tid,))


# ── Audio ────────────────────────────────────────────────────────────────────

def importar(origem: Path, destino: Path, limite_s: float) -> bool:
    """Qualquer audio ou video -> PCM. True = passou do limite e foi cortado."""
    import av
    cria_privado(destino)
    maximo, gravado = int(limite_s * BYTES_S), 0
    with av.open(str(origem)) as c, open(destino, "ab") as f:
        if not c.streams.audio:
            raise ValueError("o arquivo não tem som")
        r = av.AudioResampler(format="s16", layout="mono", rate=SR)
        for quadro in c.decode(c.streams.audio[0]):
            for q in r.resample(quadro):
                b = bytes(q.planes[0])[: q.samples * 2]
                f.write(b)
                gravado += len(b)
            if gravado >= maximo:
                return True
            if gravado % (BYTES_S * 60) < 8192 and livre(destino.parent) < RESERVA:
                raise OSError("falta espaço em disco")
    return False


def _pedaco(arquivo: Path, de: int, total: int) -> tuple[np.ndarray, int]:
    """O proximo pedaco e onde ele acaba (em bytes), cortado num silencio."""
    with open(arquivo, "rb") as f:
        f.seek(de)
        dados = f.read(min(JANELA_S * BYTES_S, total - de))
    dados = dados[: len(dados) // 2 * 2]
    x = np.frombuffer(dados, np.int16).astype(np.float32) / 32768
    if de + len(dados) < total and len(x) > MINIMO_S * SR:
        quadro = SR * 3 // 10
        cauda = x[MINIMO_S * SR:]
        energia = [float(np.mean(cauda[i:i + quadro] ** 2)) for i in range(0, len(cauda) - quadro + 1, quadro)]
        if energia:
            x = x[: MINIMO_S * SR + int(np.argmin(energia)) * quadro + quadro // 2]
    return x, de + len(x) * 2


class SemTranscritor(RuntimeError):
    pass


def transcrever(x: np.ndarray) -> list[Fala]:
    """Um pedaco -> falas com o tempo. Usa as pecas do stt_precise, e nao o
    transcrever(): aquele escreve o texto no log e recusa o pedaco inteiro por
    um trecho ruim."""
    from voice_v2 import stt_precise as st
    if len(x) < SR // 3 or float(np.abs(x).max()) < 1e-3:
        return []
    modelo = st._carregar()
    if modelo is None:
        raise SemTranscritor("o Whisper não carregou")
    limpo = st.preparar(x, True)[0]
    try:
        segs = list(st._rodar_whisper(modelo, limpo))
    except RuntimeError as e:
        if "CUDA" not in str(e) and "out of memory" not in str(e):
            raise
        segs = list(st._rodar_whisper(st._modelo_cpu(), limpo))
    saida = []
    for s in segs:
        r = st._avaliar([s])
        if r["accepted"]:
            saida.append(Fala(float(s.start), float(s.end), r["text"]))
    return saida


# O proprio aviso dela e o "para a gravacao" entram no audio; na nota so atrapalham.
_DELA = re.compile(r"(?:gravando\W+)?avise quem estiver com o senhor\W*|gravando\W*"
                   r"|(?:friday|jarvis)\W+(?:pode )?(?:par[ae]r?|encerr[ae]r?|termin[ae]r?)\b.{0,20}\bgravacao\W*")


# ── As etapas ────────────────────────────────────────────────────────────────

def _importar(t: dict) -> None:
    from extras import reunioes
    limite = reunioes.limite_s()
    try:
        cortou = importar(Path(t["origem"]), Path(t["arquivo"]), limite)
    except (OSError, ValueError) as e:           # os erros do av tambem sao ValueError/OSError
        _unlink(Path(t["arquivo"]))
        motivo = str(e) if type(e) in (OSError, ValueError) else "o arquivo não abriu como áudio"
        if mudar(t["id"], "importando", estado="erro", erro=motivo):
            extras.avisar(f"Não consegui transcrever {Path(t['origem']).name}, senhor: {motivo}.")
        return
    avisos = [f"Só as primeiras {resumo.relogio(limite)} do arquivo foram transcritas."] if cortou else []
    mudar(t["id"], "importando", estado="transcrevendo", bytes=Path(t["arquivo"]).stat().st_size, avisos=avisos)


def _transcrever(t: dict) -> None:
    arquivo, feito = Path(t["arquivo"]), t["feito"]
    while feito < t["bytes"] // 2 * 2:
        if (um(t["id"]) or {}).get("estado") != "transcrevendo":
            return
        x, ate = _pedaco(arquivo, feito, t["bytes"])
        if not len(x):
            break
        base = feito / BYTES_S
        novas = [(t["id"], base + f.ini, base + f.fim, f.texto) for f in transcrever(x) if not _DELA.fullmatch(_norm(f.texto))]
        with _banco() as c:                      # as falas e o ponto andam juntos: reiniciar nao repete nem pula
            if not c.execute("UPDATE trabalhos SET feito=?, falhas=0 WHERE id=? AND estado='transcrevendo'", (ate, t["id"])).rowcount:
                return
            c.executemany("INSERT INTO falas VALUES (?,?,?,?)", novas)
        feito = ate
        time.sleep(0.05)                         # deixa um comando de voz passar na frente
    if not falas_de(t["id"]):
        if mudar(t["id"], "transcrevendo", estado="vazio", feito=feito):
            extras.avisar("Não entendi nenhuma fala na gravação, senhor. "
                          + ("Não criei nota." if t["origem"] else "Guardei o áudio; diga “apaga a gravação” se não precisar dele."))
            if t["origem"]:
                _unlink(arquivo)
        return
    if mudar(t["id"], "transcrevendo", estado="resumindo", feito=feito) and (t["origem"] or not guardar_audio()):
        _unlink(arquivo)


def _calma() -> None:
    fim = time.monotonic() + CALMA_MAX_S
    while time.monotonic() - ultima_conversa < CALMA_S and time.monotonic() < fim:
        time.sleep(0.5)


def _resumir(t: dict, sem_modelo: bool = False) -> None:
    tid, falas = t["id"], falas_de(t["id"])
    uteis = resumo.limpas(falas)
    avisos = list(t["avisos"])
    r = None
    if not sem_modelo and uteis:
        grupos = resumo.partes(uteis)
        mudar(tid, partes=len(grupos))
        with _banco() as c:
            prontas = {i: json.loads(d) for i, d in c.execute("SELECT i, dados FROM partes WHERE trabalho=?", (tid,))}
        for i, g in enumerate(grupos):
            if i in prontas:
                continue
            _calma()
            if (um(tid) or {}).get("estado") != "resumindo":
                return
            prontas[i] = resumo.mapear(g, _nome_tipo(t))
            with _banco() as c:
                c.execute("INSERT OR REPLACE INTO partes VALUES (?,?,?)", (tid, i, json.dumps(prontas[i], ensure_ascii=False)))
        _calma()
        r = resumo.juntar([prontas[i] for i in range(len(grupos))], _nome_tipo(t))
        if r["falhas"]:
            avisos.append(f"Não consegui resumir {r['falhas']} de {r['partes']} partes; confira na transcrição.")
        if len(uteis) < len(falas):
            avisos.append(f"{len(falas) - len(uteis)} fala(s) com ordem para a assistente ficaram fora do resumo.")
    else:
        avisos.append("Sem resumo: o modelo local não respondeu. A transcrição está completa.")
    titulo = t["titulo"] or (r or {}).get("titulo") or ("Aula" if t["tipo"] == "aula" else "Reunião")
    if (um(tid) or {}).get("estado") != "resumindo":
        return
    nota = resumo.salvar(titulo, t["tipo"], t["inicio"],
                         resumo.nota_md(titulo, t["tipo"], t["inicio"], t["bytes"] / BYTES_S, r, falas, avisos))
    audio = Path(t["arquivo"])
    if not t["origem"] and guardar_audio() and audio.exists():
        audio = _guardar_wav(audio, nota.with_suffix(".wav"))
    tarefas = [resumo.tarefa_em_texto(x) for x in (r or {}).get("tarefas", [])]
    mudar(tid, estado="pronto", titulo=titulo, nota=str(nota), tarefas=tarefas, avisos=avisos, arquivo=str(audio), erro="")
    _limpar(tid)
    try:
        from services import base_pessoal
        base_pessoal._reindexar()
    except Exception as e:
        log.debug("[REUNIAO] indice: %s", e)
    from extras import reunioes
    reunioes.anunciar(um(tid))


def _nome_tipo(t: dict) -> str:
    return "aula" if t["tipo"] == "aula" else "reunião"


def _guardar_wav(pcm: Path, wav: Path) -> Path:
    cria_no = os.open(wav, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(cria_no, "wb") as saida, wave.open(saida, "wb") as w, open(pcm, "rb") as f:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        while (b := f.read(1 << 20)):
            w.writeframes(b)
    _unlink(pcm)
    return wav


# ── O trabalhador ────────────────────────────────────────────────────────────

_ETAPAS = {"importando": _importar, "transcrevendo": _transcrever, "resumindo": _resumir}


def _passo(t: dict) -> None:
    try:
        _ETAPAS[t["estado"]](t)
    except Exception as e:
        n = t["falhas"] + 1
        log.warning("[REUNIAO] %s falhou (%d): %s", t["estado"], n, type(e).__name__)
        if t["estado"] == "resumindo" and n >= MAX_FALHAS:
            mudar(t["id"], tentar_em=time.time() + ESPERA_S)
            _resumir(t, sem_modelo=True)         # a transcricao nao fica presa esperando o modelo
            return
        if n >= MAX_FALHAS:
            mudar(t["id"], t["estado"], estado="erro", erro=f"{type(e).__name__} ao transcrever", falhas=0)
            extras.avisar("Não consegui transcrever a gravação, senhor. O áudio está guardado; diga “continua a transcrição” para eu tentar de novo.")
            return
        mudar(t["id"], t["estado"], falhas=n, tentar_em=time.time() + ESPERA_S, erro=type(e).__name__)


def trabalhar() -> None:
    """Uma etapa por vez ate nao haver mais nada para fazer agora."""
    while (prontos := [t for t in abertos() if t["tentar_em"] <= time.time()]):
        _passo(prontos[0])


def acordar() -> None:
    """Liga o trabalhador, se nao estiver ligado."""
    global _thread
    with _trava:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_rodar, name="reunioes", daemon=True)
            _thread.start()


def _rodar() -> None:
    try:
        trabalhar()
    except Exception:
        log.exception("[REUNIAO] o trabalhador parou")


def retomar_interrompidas() -> list[float]:
    """Gravacoes cortadas por um reinicio: o que esta no disco vale. -> segundos de cada uma."""
    salvas = []
    for t in _ler("estado='gravando'"):
        p = Path(t["arquivo"])
        tam = p.stat().st_size if p.exists() else 0
        if tam < BYTES_S:
            mudar(t["id"], estado="apagado")
            _unlink(p)
            continue
        mudar(t["id"], estado="transcrevendo", bytes=tam, avisos=["A gravação foi interrompida por um reinício."])
        salvas.append(tam / BYTES_S)
    return salvas
