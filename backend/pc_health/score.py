"""
Health score 0-100 a partir do snapshot: comeca em 100 e cada problema tira
pontos. Cada desconto vem com o motivo e o que fazer, para a tela e a voz.
"""
from __future__ import annotations

from typing import Any

GRADES = ((85, "otimo"), (70, "bom"), (50, "atencao"), (0, "critico"))
_FALA = {"otimo": "ótima", "bom": "boa", "atencao": "pede atenção", "critico": "crítica"}


def _tier(value: float | None, tiers: list[tuple[float, int]]) -> int:
    if value is None:
        return 0
    for limit, points in tiers:
        if value >= limit:
            return points
    return 0


def health(snap: dict[str, Any], extras: dict[str, Any] | None = None) -> dict[str, Any]:
    extras = extras or {}
    issues: list[dict[str, Any]] = []

    def add(points: int, area: str, msg: str, tip: str) -> None:
        if points:
            issues.append({"area": area, "points": points, "message": msg, "tip": tip})

    cpu = snap["cpu"]["percent"]
    add(_tier(cpu, [(90, 25), (75, 15), (50, 5)]), "cpu", f"CPU em {cpu:.0f}%",
        "Veja os processos que mais consomem e feche o que não estiver usando.")

    ram = snap["ram"]["percent"]
    add(_tier(ram, [(90, 25), (80, 15), (70, 5)]), "ram", f"Memória em {ram:.0f}%",
        "Feche abas e programas pesados; reinicie apps que vazam memória.")

    if snap["swap"]["total"] and snap["swap"]["percent"] >= 50 and ram >= 80:
        add(5, "ram", f"Swap em {snap['swap']['percent']:.0f}%", "O sistema está usando o disco como memória.")

    sysdisk = next((d for d in snap["disks"] if d.get("system")), None)
    if sysdisk:
        free_pct = 100 - sysdisk["percent"]
        add(_tier(-free_pct, [(-5, 25), (-10, 15), (-15, 5)]), "disk",
            f"Disco do sistema com {free_pct:.0f}% livre", "Limpe os temporários e mova arquivos grandes.")

    temp = snap["cpu"].get("temp_c")
    add(_tier(temp, [(90, 20), (80, 10)]), "temp", f"CPU a {temp} graus" if temp else "",
        "Verifique a ventilação e a poeira.")

    bat = snap.get("battery")
    if bat and not bat["plugged"] and bat["percent"] < 15:
        add(5, "battery", f"Bateria em {bat['percent']:.0f}%", "Conecte o carregador.")

    temp_bytes = extras.get("temp_bytes")
    if temp_bytes and temp_bytes > 2 * 1024 ** 3:
        add(5, "temp_files", f"{temp_bytes / 1024 ** 3:.1f} GB em temporários", "Use a limpeza de temporários.")

    startup = extras.get("startup_enabled")
    if startup and startup > 15:
        add(5, "startup", f"{startup} programas na inicialização", "Desative os que não precisa ao ligar o PC.")

    score = max(0, 100 - sum(i["points"] for i in issues))
    grade = next(g for limit, g in GRADES if score >= limit)
    issues.sort(key=lambda i: i["points"], reverse=True)
    return {"score": score, "grade": grade, "issues": issues}


def speech(h: dict[str, Any], snap: dict[str, Any]) -> str:
    base = (f"Saúde do PC: {h['score']} de 100, {_FALA[h['grade']]}. "
            f"CPU em {snap['cpu']['percent']:.0f} por cento, memória em {snap['ram']['percent']:.0f} por cento.")
    if h["issues"]:
        top = h["issues"][0]
        return f"{base} Ponto principal: {top['message'][0].lower()}{top['message'][1:]}. {top['tip']}"
    return base + " Tudo em ordem, senhor."
