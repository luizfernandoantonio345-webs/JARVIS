"""
Estado do escritorio: quem sao os agentes e o que cada um esta fazendo.

Agentes sao descobertos dinamicamente:
  - services/agent_registry (dev, architect, security, ...: o que estiver registrado);
  - "jarvis" (o laco de agente com ferramentas) e "orchestrator" (multiagente);
  - qualquer nome novo que aparecer no barramento entra na hora.

Eventos "agent.activity" do core/event_bus viram estados:
  start/thinking/tool_result -> pensando; tool_call -> trabalhando (ferramenta);
  confirm_required/verification_required -> aguardando voce;
  escalating/escalated -> reuniao; done -> livre; error -> erro.
Mensagens do orquestrador ("▶ Executing [dev]: ...", "Critic: ...") tambem
acendem o agente citado.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any

IDLE_AFTER_S = 90          # sem notícia por esse tempo, volta a "livre"
ACTIVITY_MAX = 300

KIND_TO_STATUS = {
    "start": "thinking", "thinking": "thinking", "tool_result": "thinking", "progress": "working",
    "tool_call": "working", "confirm_required": "waiting", "verification_required": "waiting",
    "escalating": "meeting", "escalated": "meeting", "done": "idle", "unverified": "idle", "error": "error",
}
STATUS_PT = {"idle": "livre", "thinking": "pensando", "working": "trabalhando", "waiting": "aguardando você",
             "meeting": "em reunião", "error": "com erro"}

_BUILTIN = {
    "jarvis": ("Sexta-Feira", "Laço principal: entende o pedido e usa as ferramentas do sistema."),
    "orchestrator": ("Orquestrador", "Divide objetivos grandes entre os agentes e revisa o resultado."),
}
_NOMES = {"dev": "Desenvolvedor", "architect": "Arquiteto", "security": "Segurança", "debugger": "Depurador",
          "planner": "Planejador", "reviewer": "Revisor", "executor": "Executor", "system": "Sistema"}
_EXEC = re.compile(r"Executing \[([\w.-]+)\]:?\s*(.*)")
_CRITIC = re.compile(r"Critic: approved=(\w+)")


@dataclass
class AgentState:
    id: str
    nome: str
    descricao: str = ""
    status: str = "idle"
    tarefa: str | None = None
    ferramenta: str | None = None
    desde: float = field(default_factory=time.time)
    ultimo: float | None = None
    concluidas: int = 0
    erros: int = 0
    ferramentas_usadas: int = 0

    def view(self) -> dict[str, Any]:
        return {**asdict(self), "status_pt": STATUS_PT.get(self.status, self.status)}


class Office:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.agents: dict[str, AgentState] = {}
        self.activity: deque[dict[str, Any]] = deque(maxlen=ACTIVITY_MAX)
        self.discover()

    def discover(self) -> None:
        found: dict[str, tuple[str, str]] = dict(_BUILTIN)
        try:
            from services.agent_registry import agent_info
            for a in agent_info():
                role = str(a.get("role") or a.get("name") or "").strip().lower()
                if role:
                    found.setdefault(role, (_NOMES.get(role, a.get("name") or role.title()),
                                            str(a.get("description") or "")))
        except Exception:
            pass  # registro indisponivel: ficam os embutidos + os vistos no barramento
        with self._lock:
            for aid, (nome, desc) in found.items():
                if aid not in self.agents:
                    self.agents[aid] = AgentState(aid, nome, desc)

    def _get(self, aid: str) -> AgentState:
        aid = re.sub(r"[^\w.-]", "", aid.lower())[:40] or "desconhecido"
        if aid not in self.agents:
            self.agents[aid] = AgentState(aid, _NOMES.get(aid, aid.title()), "descoberto pela atividade")
        return self.agents[aid]

    def _set(self, a: AgentState, status: str, now: float) -> None:
        if a.status != status:
            a.desde = now
        a.status = status
        a.ultimo = now

    def apply(self, ev: dict[str, Any], now: float | None = None) -> list[dict[str, Any]]:
        """Aplica um evento agent.activity; devolve os agentes que mudaram (para publicar)."""
        now = now or time.time()
        if not isinstance(ev, dict) or not ev.get("agent"):
            return []
        kind = str(ev.get("kind") or "")
        goal = str(ev.get("goal") or "")[:200] or None
        raw = ev.get("data")
        data: dict[str, Any] = raw if isinstance(raw, dict) else {}
        changed: list[AgentState] = []
        with self._lock:
            a = self._get(str(ev["agent"]))
            status = KIND_TO_STATUS.get(kind, a.status)
            if kind == "start":
                a.tarefa, a.ferramenta = goal, None
            if kind == "tool_call":
                a.ferramenta = str(data.get("name") or data.get("tool") or "ferramenta")[:60]
                a.ferramentas_usadas += 1
            elif kind in ("tool_result", "thinking"):
                a.ferramenta = None
            if kind == "done":
                a.concluidas += 1
                a.ferramenta = None
            if kind == "error":
                a.erros += 1
            if a.id == "orchestrator" and kind == "progress" and goal:
                m = _EXEC.search(goal)
                if m:
                    worker = self._get(m.group(1))
                    worker.tarefa = m.group(2)[:200] or worker.tarefa
                    self._set(worker, "working", now)
                    changed.append(worker)
                c = _CRITIC.search(goal)
                if c:
                    rev = self._get("reviewer")
                    self._set(rev, "idle" if c.group(1) == "True" else "working", now)
                    changed.append(rev)
                g = re.search(r"goal=(.*?)(?: \| run_id=|$)", goal)
                if g:
                    a.tarefa = g.group(1)[:200]
                if goal.startswith("✅"):
                    status = "idle"
                    a.concluidas += 1
            elif a.tarefa is None and goal:
                a.tarefa = goal
            self._set(a, status, now)
            changed.append(a)
            self.activity.append({"ts": now, "agent": a.id, "kind": kind, "texto": (goal or "")[:160],
                                  "ferramenta": a.ferramenta, "status": a.status})
            return [x.view() for x in {x.id: x for x in changed}.values()]

    def decay(self, now: float | None = None) -> list[dict[str, Any]]:
        """Quem ficou sem noticia volta a 'livre' (evento perdido nao deixa ninguem preso)."""
        now = now or time.time()
        out = []
        with self._lock:
            for a in self.agents.values():
                if a.status not in ("idle", "waiting") and a.ultimo and now - a.ultimo > IDLE_AFTER_S:
                    self._set(a, "idle", now)
                    a.ferramenta = None
                    out.append(a.view())
        return out

    def roster(self) -> list[dict[str, Any]]:
        with self._lock:
            return [a.view() for a in sorted(self.agents.values(), key=lambda x: (x.id not in _BUILTIN, x.id))]

    def detail(self, aid: str, limit: int = 30) -> dict[str, Any] | None:
        with self._lock:
            a = self.agents.get(aid)
            if a is None:
                return None
            acts = [x for x in self.activity if x["agent"] == aid][-limit:]
            return {**a.view(), "atividade": list(reversed(acts))}

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return list(reversed(list(self.activity)[-limit:]))


office = Office()
