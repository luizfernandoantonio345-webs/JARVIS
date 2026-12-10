"""
Comandos de voz da produtividade (frase inteira, ja normalizada: minusculas,
sem acento, sem 'jarvis,' no inicio). Ver features/commands.py.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta

from features.commands import Resposta, comando, dinamico, original

from . import recorder, routines, store

_NUM = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
    "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "quinze": 15,
    "vinte": 20, "vinte e cinco": 25, "trinta": 30, "quarenta": 40, "quarenta e cinco": 45,
    "cinquenta": 50, "sessenta": 60, "meia": 0.5,
}
NUM = r"(\d+(?:[.,]\d+)?|" + "|".join(sorted(_NUM, key=len, reverse=True)) + r")"
UNIDADE = r"(segundos?|minutos?|min|horas?|h)"


def numero(txt: str) -> float:
    txt = txt.strip()
    return _NUM[txt] if txt in _NUM else float(txt.replace(",", "."))


def segundos(qtd: str, unidade: str) -> float:
    n = numero(qtd)
    if unidade.startswith("seg"):
        return n
    if unidade.startswith("h"):
        return n * 3600
    return n * 60


def _falar_duracao(s: float) -> str:
    s = int(round(s))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    partes = []
    if h:
        partes.append(f"{h} hora{'s' if h > 1 else ''}")
    if m:
        partes.append(f"{m} minuto{'s' if m > 1 else ''}")
    if sec and not h:
        partes.append(f"{sec} segundo{'s' if sec > 1 else ''}")
    return " e ".join(partes) or "menos de um segundo"


def _changed(page: str) -> dict:
    return {"type": "productivity.changed", "page": page}


# ── timers ───────────────────────────────────────────────────────────────────
_VERBO_INICIAR = r"(?:(?:inicia|iniciar|comeca|comecar|cria|criar|liga|ligar|poe|por|coloca|colocar)\s+)?(?:um\s+)?"


@comando("timer_iniciar", "productivity",
         [_VERBO_INICIAR + r"timer de " + NUM + r" " + UNIDADE + r"(?: (?:para|pra) (.+))?"],
         ["iniciar timer de 5 minutos", "timer de dez minutos para o cafe"])
def _timer(m: re.Match, frase: str) -> Resposta:
    s = segundos(m.group(1), m.group(2))
    if not 0 < s <= 24 * 3600:
        return Resposta("O timer precisa ter entre 1 segundo e 24 horas, senhor.")
    label = original(m, 3).strip() or "Timer"
    label = label[0].upper() + label[1:]
    store.timer_start(s, label)
    return Resposta(f"Timer de {_falar_duracao(s)} iniciado.", _changed("timers"))


@comando("pomodoro", "productivity",
         [_VERBO_INICIAR + r"pomodoro"],
         ["comecar pomodoro", "iniciar pomodoro"])
def _pomodoro(m: re.Match, frase: str) -> Resposta:
    store.timer_start(25 * 60, "Pomodoro", kind="pomodoro")
    return Resposta("Pomodoro iniciado: 25 minutos de foco.", _changed("timers"))


@comando("timer_cancelar", "productivity",
         [r"(?:cancela|cancelar|para|parar|desliga|desligar)(?: o| os)? (?:timer|timers|pomodoro)"],
         ["cancelar timer", "parar pomodoro"])
def _cancelar(m: re.Match, frase: str) -> Resposta:
    n = store.timer_cancel()
    return Resposta("Timers cancelados." if n else "Não há timer ativo, senhor.", _changed("timers"))


@comando("timer_quanto_falta", "productivity",
         [r"quanto (?:tempo )?falta(?: (?:no|do|para o|pro) (?:timer|pomodoro))?"],
         ["quanto falta no timer"])
def _quanto_falta(m: re.Match, frase: str) -> Resposta:
    ativos = [t for t in store.timer_list() if t["status"] == "running"]
    if not ativos:
        return Resposta("Nenhum timer rodando, senhor.")
    t = min(ativos, key=lambda x: x["seconds_left"])
    return Resposta(f"Faltam {_falar_duracao(t['seconds_left'])} no {t['label'].lower()}.")


# ── lembretes ────────────────────────────────────────────────────────────────
_LEMBRA = r"(?:me )?(?:lembra|lembre|lembrar)(?:-me| me)? (?:de |que )?"


@comando("lembrete_em", "productivity",
         [_LEMBRA + r"(.+?) (?:em|daqui a|daqui) " + NUM + r" " + UNIDADE],
         ["me lembra de beber agua em 30 minutos", "me lembre de ligar pro joao daqui a 2 horas"])
def _lembrete_em(m: re.Match, frase: str) -> Resposta:
    s = segundos(m.group(2), m.group(3))
    texto = original(m, 1).strip()
    store.reminder_add(texto, time.time() + s)
    return Resposta(f"Certo. Vou lembrar de {texto} em {_falar_duracao(s)}.", _changed("reminders"))


@comando("lembrete_as", "productivity",
         [_LEMBRA + r"(.+?) (amanha )?as (\d{1,2})(?:[:h](\d{2}))?(?: ?h| horas?)?( amanha)?"],
         ["me lembra de pagar o boleto as 15h", "me lembre de treinar amanha as 7:30"])
def _lembrete_as(m: re.Match, frase: str) -> Resposta:
    texto = original(m, 1).strip()
    h, mi = int(m.group(3)), int(m.group(4) or 0)
    if h > 23 or mi > 59:
        return Resposta("Horário inválido, senhor.")
    agora = datetime.now()
    alvo = agora.replace(hour=h, minute=mi, second=0, microsecond=0)
    if m.group(2) or m.group(5):
        alvo += timedelta(days=1)
    elif alvo <= agora:
        alvo += timedelta(days=1)
    store.reminder_add(texto, alvo.timestamp())
    quando = "amanhã" if alvo.date() > agora.date() else "hoje"
    return Resposta(f"Lembrete de {texto} {quando} às {h:02d}:{mi:02d}.", _changed("reminders"))


# ── tarefas ──────────────────────────────────────────────────────────────────
@comando("tarefa_add", "productivity",
         [r"(?:adiciona|adicionar|anota|anotar|cria|criar|nova)(?: a| uma)? tarefa:? (.+)"],
         ["adicionar tarefa comprar pao", "nova tarefa revisar o contrato"])
def _tarefa_add(m: re.Match, frase: str) -> Resposta:
    titulo = original(m, 1).strip()
    t = store.todo_add(titulo[0].upper() + titulo[1:])
    return Resposta(f"Tarefa adicionada: {t['title']}.", _changed("todos"))


@comando("tarefa_listar", "productivity",
         [r"(?:quais (?:sao )?|lista |listar |le |ler )?(?:as )?minhas tarefas(?: pendentes)?",
          r"(?:o )?que (?:eu )?tenho (?:pra|para) fazer"],
         ["quais sao minhas tarefas", "o que eu tenho pra fazer"])
def _tarefa_listar(m: re.Match, frase: str) -> Resposta:
    pend = store.todo_list(include_done=False)
    if not pend:
        return Resposta("Nenhuma tarefa pendente, senhor.")
    nomes = "; ".join(t["title"] for t in pend[:5])
    extra = f" e mais {len(pend) - 5}" if len(pend) > 5 else ""
    return Resposta(f"Você tem {len(pend)} tarefa{'s' if len(pend) > 1 else ''}: {nomes}{extra}.",
                    {"type": "navigate", "page": "todos"})


# ── habitos ──────────────────────────────────────────────────────────────────
@comando("habito_marcar", "productivity",
         [r"(?:marca|marcar|registra|registrar|fiz)(?: o)? habito (.+)"],
         ["marcar habito leitura", "fiz o habito academia"])
def _habito(m: re.Match, frase: str) -> Resposta:
    nome = original(m, 1).strip()
    h = store.habit_find(nome)
    if not h:
        return Resposta(f"Não encontrei o hábito {nome}, senhor.")
    store.habit_check(h["id"])
    h = store.habit_get(h["id"]) or h
    return Resposta(f"{h['name']} marcado. Sequência de {h['streak']} dia{'s' if h['streak'] != 1 else ''}.",
                    _changed("habits"))


# ── gravacao de tela ─────────────────────────────────────────────────────────
@comando("gravar_iniciar", "productivity",
         [r"(?:comeca|comecar|inicia|iniciar|liga|ligar)(?: a)? gravacao(?: de tela| da tela)?",
          r"grava(?:r)? (?:a )?tela"],
         ["comecar gravacao de tela", "gravar a tela"])
def _gravar(m: re.Match, frase: str) -> Resposta:
    try:
        recorder.start()
    except RuntimeError as exc:
        return Resposta(f"Não consegui gravar: {exc}.")
    return Resposta("Gravando a tela.", _changed("recorder"))


@comando("gravar_parar", "productivity",
         [r"(?:para|parar|encerra|encerrar|termina|terminar)(?: a)? gravacao(?: de tela| da tela)?"],
         ["parar gravacao", "encerrar a gravacao de tela"])
def _parar_gravacao(m: re.Match, frase: str) -> Resposta:
    st = recorder.stop()
    if not st.get("stopped"):
        return Resposta("Não há gravação em andamento, senhor.")
    return Resposta("Gravação salva.", _changed("recorder"))


# ── rotinas ──────────────────────────────────────────────────────────────────
@comando("rotina_rodar", "productivity",
         [r"(?:roda|rodar|executa|executar|ativa|ativar)(?: a)? rotina (.+)"],
         ["executar rotina modo foco"])
def _rotina(m: re.Match, frase: str) -> Resposta:
    nome = original(m, 1).strip()
    r = store.routine_find(nome)
    if not r:
        return Resposta(f"Não encontrei a rotina {nome}, senhor.")
    res = routines.run(r)
    return Resposta(res["speech"], _changed("routines"))


def _gatilho_de_rotina(frase: str) -> Resposta | None:
    r = routines.match_trigger(frase)
    if r is None:
        return None
    res = routines.run(r)
    return Resposta(res["speech"], _changed("routines"), comando=f"rotina:{r['name']}")


dinamico("productivity", _gatilho_de_rotina)
