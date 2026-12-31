"""
Especificações de hardware do PC do dono — sem root, degrada com elegância.

Lê disco físico (modelo/marca, SSD ou HDD), CPU, RAM, GPU e rede. Usa
ferramentas padrão do Linux (lsblk, /proc, nvidia-smi); o que faltar, pula.
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess

log = logging.getLogger("jarvis.hardware")


def _rodar(cmd: list[str], segundos: int = 8) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=segundos).stdout
    except Exception as e:
        log.debug("[HW] %s falhou: %s", cmd[0], e)
        return ""


def discos_fisicos() -> list[dict]:
    """Discos físicos reais (ignora loop/ram): modelo, marca, SSD/HDD, tamanho."""
    saida = _rodar(["lsblk", "-b", "-d", "-n", "-o", "NAME,MODEL,SIZE,ROTA,TRAN"])
    discos = []
    for linha in saida.splitlines():
        p = linha.split(None, 4)
        if len(p) < 4:
            continue
        nome = p[0]
        if nome.startswith(("loop", "ram", "sr")):
            continue
        # campos podem faltar; reconstrói pela direita
        campos = linha.split()
        tran = campos[-1] if campos[-1] in ("nvme", "sata", "usb", "ata", "scsi") else ""
        rota = ""
        for c in campos:
            if c in ("0", "1"):
                rota = c
        tamanho = next((int(c) for c in reversed(campos) if c.isdigit() and len(c) > 6), 0)
        modelo = " ".join(campos[1:campos.index(str(tamanho))]) if str(tamanho) in campos else ""
        disco = {
            "nome": nome,
            "modelo": modelo.strip() or "desconhecido",
            "tamanho_gb": round(tamanho / 1e9, 1) if tamanho else 0.0,
            "tipo": "HDD" if rota == "1" else "SSD",
            "conexao": tran.upper() or "?",
        }
        t = _temperatura(nome)
        if t is not None:
            disco["temperatura_c"] = t
        discos.append(disco)
    return discos


def _temperatura(nome: str) -> float | None:
    """Temperatura via smartctl, se instalado (precisa de permissão; senão None)."""
    if not shutil.which("smartctl"):
        return None
    out = _rodar(["smartctl", "-A", f"/dev/{nome}"])
    m = re.search(r"Temperature.*?(\d{2,3})", out) or re.search(r"Current Temperature:\s*(\d{2,3})", out)
    return float(m.group(1)) if m else None


def cpu() -> dict:
    info: dict = {}
    try:
        txt = open("/proc/cpuinfo").read()
        m = re.search(r"model name\s*:\s*(.+)", txt)
        info["modelo"] = m.group(1).strip() if m else "desconhecido"
        info["threads"] = txt.count("processor\t")
        nucleos = set(re.findall(r"core id\s*:\s*(\d+)", txt))
        info["nucleos"] = len(nucleos) or None
    except Exception:
        pass
    try:
        import psutil
        freq = psutil.cpu_freq()
        if freq:
            info["mhz_max"] = round(freq.max)
        info["uso_percent"] = psutil.cpu_percent(interval=0.1)
    except Exception:
        pass
    return info


def memoria() -> dict:
    try:
        import psutil
        m = psutil.virtual_memory()
        s = psutil.swap_memory()
        return {"total_gb": round(m.total / 1024**3, 1), "usada_gb": round(m.used / 1024**3, 1),
                "livre_gb": round(m.available / 1024**3, 1), "percent": m.percent,
                "swap_gb": round(s.total / 1024**3, 1)}
    except Exception:
        return {}


def gpu() -> list[dict]:
    if shutil.which("nvidia-smi"):
        out = _rodar(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,temperature.gpu",
                      "--format=csv,noheader,nounits"])
        gpus = []
        for linha in out.splitlines():
            p = [x.strip() for x in linha.split(",")]
            if len(p) >= 4:
                gpus.append({"nome": p[0], "vram_total_mb": _num(p[1]), "vram_usada_mb": _num(p[2]),
                             "temperatura_c": _num(p[3])})
        if gpus:
            return gpus
    # fallback: lspci
    out = _rodar(["lspci"])
    return [{"nome": l.split(":", 2)[-1].strip()} for l in out.splitlines()
            if re.search(r"VGA|3D|Display", l)]


def _num(s: str) -> float | None:
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def rede() -> list[dict]:
    try:
        import psutil
        out = []
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
        import socket
        for nome, lista in addrs.items():
            if nome == "lo":
                continue
            ip = next((a.address for a in lista if a.family == socket.AF_INET), "")
            mac = next((a.address for a in lista if getattr(a, "family", None) == psutil.AF_LINK), "")
            ativa = nome in stats and stats[nome].isup
            if ip or ativa:
                out.append({"interface": nome, "ip": ip, "mac": mac, "ativa": ativa})
        return out
    except Exception:
        return []


def especificacoes() -> dict:
    """Tudo junto, para a rota /system/specs e o comando de voz."""
    return {"cpu": cpu(), "memoria": memoria(), "discos": discos_fisicos(),
            "gpu": gpu(), "rede": rede()}


def resumo_falado(specs: dict | None = None) -> str:
    """Texto curto para a Sexta-Feira falar."""
    s = especificacoes() if specs is None else specs
    partes = []
    c = s.get("cpu", {})
    if c.get("modelo"):
        n = f", {c['nucleos']} núcleos" if c.get("nucleos") else ""
        partes.append(f"processador {c['modelo']}{n}")
    m = s.get("memoria", {})
    if m.get("total_gb"):
        partes.append(f"{m['total_gb']:.0f} GB de RAM")
    for d in s.get("discos", []):
        partes.append(f"disco {d['tipo']} {d['modelo']} de {d['tamanho_gb']:.0f} GB")
    for g in s.get("gpu", []):
        vram = f" com {g['vram_total_mb']/1024:.0f} GB" if g.get("vram_total_mb") else ""
        partes.append(f"placa de vídeo {g['nome']}{vram}")
    return "Senhor, este PC tem " + "; ".join(partes) + "." if partes else "Não consegui ler as especificações, senhor."
