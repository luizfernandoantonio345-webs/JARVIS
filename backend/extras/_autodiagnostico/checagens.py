"""As checagens: baratas, independentes e so de leitura."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from . import janelas, versao
from .base import ATENCAO, ERRO, OK, Checagem, Resultado, log

GB = 1024 ** 3
_TTS = Path(__file__).resolve().parents[2] / "data" / "tts"


def _modelo() -> Resultado:
    import requests
    from ai.client import ollama_url
    from routes.saude import modelo_carregado
    comando = "Rode: `systemctl status ollama` e, se estiver parado, `sudo systemctl start ollama`."
    try:
        modelo, gpu = modelo_carregado()
    except Exception:
        return Resultado(ERRO, "o Ollama não responde: fico sem o modelo local.", comando)
    if gpu is None:
        nomes = [m.get("name", "") for m in requests.get(f"{ollama_url()}/api/tags", timeout=(1, 2)).json().get("models", [])]
        if not any(n == modelo or n.split(":")[0] == modelo for n in nomes):
            return Resultado(ERRO, f"o modelo {modelo} não está instalado no Ollama.", f"Rode: `ollama pull {modelo}`.")
        return Resultado(ATENCAO, f"{modelo} está fora da memória: a próxima resposta vai demorar.",
                         "Posso carregar o modelo.", "modelo")
    if gpu < 99:
        return Resultado(ATENCAO, f"só {gpu}% do {modelo} está na placa de vídeo: respondo mais devagar.",
                         "Feche programas que usam a placa de vídeo e me peça para recarregar o modelo.", "modelo")
    return Resultado(OK, f"{modelo} inteiro na placa de vídeo.")


def _gpu() -> Resultado:
    from routes.saude import vram
    v = vram()
    if not v:
        return Resultado(OK, "sem placa NVIDIA para medir.")
    usado, total = v
    livre = total - usado
    if livre < 150:
        return Resultado(ERRO, f"placa de vídeo sem memória: {livre} MB livres de {total}.",
                         "Feche jogos, editores de vídeo ou abas pesadas; `nvidia-smi` mostra quem usa.")
    if usado / total >= 0.95:
        return Resultado(ATENCAO, f"memória da placa de vídeo quase cheia: {livre} MB livres.",
                         "Feche o que usa a placa de vídeo; `nvidia-smi` mostra quem é.")
    return Resultado(OK, f"{usado} de {total} MB em uso.")


def _voz() -> Resultado:
    from extras._voz_offline import reserva
    from routes import jarvis_tts as tts
    if not tts.sem_internet():
        return Resultado(OK, "a voz da internet está funcionando.")
    r = reserva.estado()
    if not r["disponivel"]:
        return Resultado(ERRO, f"estou sem voz: a da internet falhou e não há reserva ({r['falta']}).", "Confira a internet.")
    hz = r.get("tom_natural_hz")
    if not r["semitons"] and hz and hz < reserva.FEMININA_HZ:
        return Resultado(ERRO, "a voz da internet caiu e a reserva é masculina.",
                         "Ponha JARVIS_VOZ_RESERVA_SEMITONS=6 no .env e me reinicie.")
    return Resultado(ATENCAO, "a voz da internet falhou; falo com a de reserva.", "Confira a internet; eu tento de novo sozinha.")


def refazer_voz() -> bool:
    """A voz so e testada quando ela fala; aqui ela descobre sozinha que o servico voltou."""
    import asyncio
    from extras._voz_offline import reserva
    from routes import jarvis_tts as tts
    if not tts.sem_internet() or time.time() - tts._edge_falhou_em < 60 or not reserva.instalado("edge_tts"):
        return False
    try:
        asyncio.run(asyncio.wait_for(
            tts.mp3_da_internet("Certo.", {"voice": "pt-BR-FranciscaNeural", "rate": "+0%", "pitch": "+0Hz"}), 8))
        return True
    except Exception as e:
        log.debug("[DIAG] a voz da internet segue fora: %s", type(e).__name__)
        return False


def _microfone() -> Resultado:
    from extras import escuta_melhor
    from voice_v2.escuta_local import instancia
    if os.getenv("JARVIS_ESCUTA_LOCAL", "1") == "0" or os.getenv("JARVIS_NO_DESKTOP") == "1":
        return Resultado(OK, "a escuta deste PC está desligada na configuração.")
    e = instancia()
    if e is None or not e.ativo:
        return Resultado(ATENCAO, "a escuta deste PC não está ligada: \"Sexta-Feira\" depende da janela aberta.",
                         f"Se era para estar, reinicie: `{versao.reiniciar()}`.")
    viva = any(t.name == "escuta-local" and t.is_alive() for t in threading.enumerate())
    hist = list(getattr(e.seg, "hist", []))
    if not viva or not hist:
        return Resultado(ERRO, "o microfone não abriu ou parou de mandar som: não ouço \"Sexta-Feira\".",
                         f"Confira se ele está ligado e em Configurações > Som; depois `{versao.reiniciar()}`.")
    if len(hist) >= 50 and max(hist) < 1e-5:
        return Resultado(ERRO, "o microfone só manda silêncio: deve estar mudo.", "Tire do mudo em Configurações > Som > Entrada.")
    d = escuta_melhor.diagnostico()
    if d["frases"] >= escuta_melhor.MIN_MEDIDAS and d["confianca_10"] < 50:
        return Resultado(ATENCAO, f"entendo mal o que ouço: {d['confianca_10']}% de confiança nas últimas frases.", d["sugestao"])
    return Resultado(OK, "ouvindo neste PC." + (f" Entendo com {d['confianca']}% de confiança." if d["frases"] else ""))


def _disco() -> Resultado:
    from pc_health import metrics
    d = next((x for x in metrics.disks() if x["system"]), None)
    if not d:
        return Resultado(OK, "não há disco do sistema para medir aqui.")
    livre = d["free"] / GB
    texto = f"{livre:.1f} GB livres ({d['percent']:.0f}% cheio).".replace(".", ",", 1)
    if livre < 2 or d["percent"] >= 98:
        return Resultado(ERRO, "disco quase sem espaço: " + texto, "Diga \"limpa os temporários\" ou apague arquivos grandes.")
    if d["percent"] >= 90:
        return Resultado(ATENCAO, "disco enchendo: " + texto, "Diga \"limpa os temporários\".")
    return Resultado(OK, texto)


def limpar_cache(dias: float = 1.0) -> int:
    """Audios que ela mesma gerou e ja tocou; sao refeitos se precisar. Devolve bytes."""
    livres = 0
    for a in _TTS.glob("*.mp3") if _TTS.is_dir() else []:
        try:
            s = a.stat()
            if time.time() - s.st_mtime > dias * 86400:
                a.unlink()
                livres += s.st_size
        except OSError:
            continue
    return livres


def _extras() -> Resultado:
    import extras
    ruins = [x["nome"] for x in extras.estado() if x["falha"]]
    if ruins:
        return Resultado(ATENCAO, "recursos que deram erro desde que liguei: " + ", ".join(ruins[:5]) + ".",
                         "O motivo de cada um está em /x, no navegador deste PC.")
    return Resultado(OK, "todos os recursos carregaram.")


TODAS = [
    Checagem("modelo", "Modelo", _modelo, "o modelo voltou ao normal", 5),
    Checagem("gpu", "Placa de vídeo", _gpu, "a placa de vídeo tem memória livre de novo", 3),
    Checagem("voz", "Voz pela internet", _voz, "minha voz voltou ao normal", 2),
    Checagem("voz_dupla", "Voz duplicada", janelas.checar_voz_dupla, "não há mais voz duplicada", 2),
    Checagem("janelas", "Janelas", janelas.checar, "as janelas estão conectadas e atualizadas", 2),
    Checagem("microfone", "Captura do microfone", _microfone, "o microfone voltou", 3),
    Checagem("disco", "Espaço em disco", _disco, "o disco tem espaço de novo", 3),
    Checagem("versao", "Versão em execução", versao.checar, "já estou na versão que está no disco", 5),
    Checagem("copias", "Cópias do projeto", versao.checar_copias, "a cópia que roda é a mais nova", 6),
    Checagem("extras", "Recursos", _extras, "todos os recursos estão funcionando", 2),
]
