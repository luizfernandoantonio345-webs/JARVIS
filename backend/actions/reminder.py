"""Agenda lembretes persistentes via Windows Task Scheduler"""
import platform
import shlex
import subprocess
from datetime import datetime
from pathlib import Path

from backend.utils.env import env_flag

def reminder(parameters: dict, response=None, player=None) -> str:
    date_str = parameters.get("date", "")
    time_str = parameters.get("time", "")
    message = parameters.get("message", "Lembrete do JARVIS")

    if not date_str or not time_str:
        return "Data e hora são obrigatórias. Formato: data YYYY-MM-DD, hora HH:MM"

    try:
        # Valida data/hora
        dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
        formatted_time = dt.strftime("%H:%M")
        formatted_date = dt.strftime("%d/%m/%Y")

        if env_flag("JARVIS_TEST_MODE"):
            return f"Lembrete agendado para {formatted_date} às {formatted_time}: {message}"

        system = platform.system()

        if system == "Windows":
            # Cria script VBS para exibir popup. Em string VBS a aspa e escapada
            # dobrando; sem isso o texto do lembrete virava codigo VBS.
            vbs_path = Path.home() / f"jarvis_reminder_{dt.strftime('%Y%m%d_%H%M')}.vbs"
            vbs_message = _vbs_string(message)
            vbs_content = f'''
Set oShell = CreateObject("WScript.Shell")
oShell.Popup {vbs_message}, 30, "JARVIS - Lembrete", 64
'''
            vbs_path.write_text(vbs_content)

            # Registra no Task Scheduler (lista de argumentos, sem shell)
            task_name = f"JARVIS_Reminder_{dt.strftime('%Y%m%d_%H%M')}"
            result = subprocess.run(
                [
                    "schtasks", "/create", "/tn", task_name,
                    "/tr", f'wscript.exe "{vbs_path}"',
                    "/sc", "once", "/sd", dt.strftime("%m/%d/%Y"),
                    "/st", formatted_time, "/f",
                ],
                capture_output=True, text=True,
            )

            if result.returncode == 0:
                if player:
                    player.write_log(f"Lembrete agendado: {message} em {formatted_date} às {formatted_time}")
                return f"Lembrete agendado para {formatted_date} às {formatted_time}: {message}"
            else:
                return f"Erro ao criar lembrete: {result.stderr}"

        # macOS e Linux: o `at` le o script pela entrada padrao. A mensagem vai
        # entre aspas de shell (shlex.quote), nunca concatenada num comando.
        if system == "Darwin":
            apple_script = f"display notification {_applescript_string(message)} with title \"JARVIS\""
            job = f"osascript -e {shlex.quote(apple_script)}\n"
        else:
            job = f"notify-send JARVIS {shlex.quote(message)}\n"
        result = subprocess.run(
            ["at", formatted_time, dt.strftime("%Y-%m-%d")],
            input=job, capture_output=True, text=True,
        )
        if result.returncode != 0:
            return f"Erro ao criar lembrete: {result.stderr.strip()}"
        return f"Lembrete agendado para {formatted_date} às {formatted_time}: {message}"

    except ValueError:
        return "Formato de data/hora inválido. Use YYYY-MM-DD e HH:MM"
    except Exception as e:
        return f"Erro ao agendar lembrete: {e}"


def _vbs_string(text: str) -> str:
    """Literal de string VBScript: aspas dobradas, sem quebra de linha."""
    clean = " ".join(str(text).splitlines())
    return '"' + clean.replace('"', '""') + '"'


def _applescript_string(text: str) -> str:
    """Literal de string AppleScript com barra e aspas escapadas."""
    clean = " ".join(str(text).splitlines())
    return '"' + clean.replace("\\", "\\\\").replace('"', '\\"') + '"'
