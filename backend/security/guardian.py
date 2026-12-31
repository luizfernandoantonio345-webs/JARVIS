"""
Sexta-Feira Guardian — Orquestrador de segurança e auto-defesa.

Conecta AuthManager + ThreatDetector e define a resposta automática:
  - Recebe eventos do ThreatDetector
  - Decide quando banir IPs (com duração progressiva)
  - Transmite alertas via WebSocket para o frontend
  - Mantém log de auditoria persistente
  - Expõe métricas de segurança para o dashboard
  - Modo lockdown: rejeita tudo exceto /health
  - Pontuação de segurança 0-100
  - Ban por dispositivo (revoga token + bloqueia IP)
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Callable, Optional

from .auth_manager import AuthManager
from .threat_detector import ThreatEvent, ThreatLevel, init_threat_detector

if TYPE_CHECKING:
    pass

log = logging.getLogger("jarvis.security.guardian")

# Rotas de conversa: o texto vai para o modelo, nao para shell nem SQL. Com
# token valido o corpo nao passa pela busca de padroes de ataque, que lia
# qualquer trecho de codigo (crase, SELECT ... FROM, ../, <script>) como
# injecao e banía o aparelho do proprio dono. Sem token continua 401, e
# limite de requisicoes, armadilhas e scanner valem igual.
_ROTAS_CONVERSA = frozenset({"/chat", "/chat/", "/chat/stream", "/chat/process",
                            "/x/arquivos_soltos/enviar"})     # arquivo dele pode ter SQL ou ../


class JarvisGuardian:
    """
    Ponto central de segurança da Sexta-Feira.
    Instancia auth + detector e coordena as respostas a ameaças.
    """

    def __init__(self, secret_key: str, tailscale_only: bool = False):
        self.auth = AuthManager(secret_key)
        self.detector = init_threat_detector(
            on_threat=self._handle_threat,
            tailscale_only=tailscale_only,
        )
        # Callbacks registrados pelo WebSocket broadcaster
        self._alert_callbacks: list[Callable] = []
        self._started_at = time.time()
        self._lockdown = False  # Modo lockdown — rejeita tudo exceto /health
        self._last_alert_time: dict[str, float] = {}  # dedup de alertas WS
        log.info("[GUARDIAN] Defesas da Sexta-Feira ativas.")

    # ── WebSocket alertas ──────────────────────────────────────────────────────

    def register_alert_callback(self, cb: Callable) -> None:
        """Registra callback para broadcast de alertas (chamado pelo WS)."""
        if cb not in self._alert_callbacks:
            self._alert_callbacks.append(cb)
        try:  # guarda o loop do servidor: broadcast() pode vir de outra thread
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            pass

    def broadcast(self, payload: dict) -> None:
        """Envia um aviso para a interface (WS). Seguro a partir de qualquer
        thread — a bancada de pentest roda os scans fora do event loop."""
        for cb in list(self._alert_callbacks):
            try:
                if asyncio.iscoroutinefunction(cb):
                    try:
                        asyncio.get_running_loop()
                        asyncio.create_task(cb(payload))
                    except RuntimeError:
                        loop = getattr(self, "_loop", None)
                        if loop and loop.is_running():
                            asyncio.run_coroutine_threadsafe(cb(payload), loop)
                else:
                    cb(payload)
            except Exception as e:
                log.debug("[GUARDIAN] Callback WS falhou: %s", e)

    def unregister_alert_callback(self, cb: Callable) -> None:
        self._alert_callbacks = [c for c in self._alert_callbacks if c != cb]

    # ── Lockdown ──────────────────────────────────────────────────────────────

    def enable_lockdown(self) -> None:
        self._lockdown = True
        log.critical("[GUARDIAN] LOCKDOWN ATIVADO — apenas /health permitido")

    def disable_lockdown(self) -> None:
        self._lockdown = False
        log.warning("[GUARDIAN] Lockdown desativado.")

    @property
    def is_lockdown(self) -> bool:
        return self._lockdown

    # ── Segurança ─────────────────────────────────────────────────────────────

    def security_score(self) -> int:
        """Pontuação de segurança 0-100 (100 = sem ameaças)."""
        stats = self.detector.stats()
        critical = stats.get("critical", 0)
        high = stats.get("high", 0)
        medium = stats.get("medium", 0)
        score = 100 - min(100, critical * 20 + high * 5 + medium * 2)
        return max(0, score)

    def ban_device(self, device_name: str, reason: str = "manual") -> bool:
        """Revoga token E bloqueia IP associado ao dispositivo."""
        tokens = self.auth.list_tokens()
        for t in tokens:
            if t["device_name"] == device_name:
                self.auth.revoke_token(device_name, reason)
                ip = t.get("ip_hint", "")
                if ip:
                    self.auth.block_ip(ip, f"Device banned: {device_name} — {reason}")
                return True
        return False

    # ── Middleware de requisição ───────────────────────────────────────────────

    def check_request(
        self,
        ip: str,
        path: str,
        method: str,
        body: str = "",
        user_agent: str = "",
        token: str = "",
    ) -> tuple[bool, int, str]:
        """
        Ponto único de verificação de segurança.
        Retorna (permitido, http_status, mensagem).
        """
        # 0. Lockdown mode
        if self._lockdown and not self._is_public_path(path):
            return False, 503, "Sistema em lockdown — apenas monitoramento disponível"

        # 0b. Allowlist check (bypass all auth)
        if self.auth.is_ip_allowlisted(ip):
            return True, 200, "allowlisted"

        # 1. IP bloqueado?
        blocked, reason = self.auth.is_ip_blocked(ip)
        if blocked:
            log.warning("[GUARDIAN] IP bloqueado tentou acesso: %s — %s", ip, reason)
            return False, 403, f"Acesso negado: {reason}"

        # 2. Rotas públicas (não exigem token)
        if self._is_public_path(path):
            ok, event = self.detector.inspect_request(
                ip=ip, path=path, method=method,
                body=body, user_agent=user_agent, auth_ok=True
            )
            if not ok and event:
                self._auto_ban(ip, event)
                return False, 429, event.detail
            return True, 200, ""

        # 3. Validar token
        token_ok, device_name = self.auth.validate_token(token, ip)
        corpo = "" if token_ok and path in _ROTAS_CONVERSA else body
        ok, event = self.detector.inspect_request(
            ip=ip, path=path, method=method,
            body=corpo, user_agent=user_agent, auth_ok=token_ok
        )

        if not token_ok:
            # inspect_request(auth_ok=False) acima já contou esta falha;
            # chamar record_auth_failure aqui contaria a mesma requisição duas vezes.
            failures = self.detector.get_auth_failures(ip)
            should_ban = failures >= self.detector.max_auth_failures
            if should_ban:
                self._auto_ban(ip, ThreatEvent(
                    ip=ip, threat_type="brute_force",
                    level=ThreatLevel.CRITICAL,
                    detail=f"Brute force: {failures} falhas de autenticação",
                    path=path,
                ))
                return False, 403, "IP banido por múltiplas tentativas inválidas"
            return False, 401, f"Token inválido (tentativa {failures}/{self.detector.max_auth_failures})"

        if not ok and event:
            self._auto_ban(ip, event)
            status = 429 if event.threat_type == "rate_limit_exceeded" else 403
            return False, status, event.detail

        return True, 200, device_name

    def check_ws(self, ip: str, token: str = "") -> tuple[bool, str]:
        """
        Verificação para WebSocket, que não passa pelo middleware HTTP.
        Mesmas regras do HTTP para rota protegida: lockdown, allowlist,
        IP bloqueado e token válido. Retorna (permitido, motivo).
        """
        if self._lockdown:
            return False, "Sistema em lockdown"
        if self.auth.is_ip_allowlisted(ip):
            return True, "allowlisted"
        blocked, reason = self.auth.is_ip_blocked(ip)
        if blocked:
            return False, f"Acesso negado: {reason}"
        token_ok, device_name = self.auth.validate_token(token, ip)
        if not token_ok:
            should_ban, failures = self.detector.record_auth_failure(ip, "/ws")
            if should_ban:
                self._auto_ban(ip, ThreatEvent(
                    ip=ip, threat_type="brute_force",
                    level=ThreatLevel.CRITICAL,
                    detail=f"Brute force WS: {failures} falhas de autenticação",
                    path="/ws",
                ))
            return False, "Token inválido"
        return True, device_name

    # ── Auto-ban ──────────────────────────────────────────────────────────────

    def _auto_ban(self, ip: str, event: ThreatEvent) -> None:
        """Bane IP com duração progressiva."""
        duration_secs = self.detector.get_ban_duration(ip)
        duration_mins = duration_secs // 60 if duration_secs > 0 else 0
        self.auth.block_ip(ip, event.detail, duration_minutes=duration_mins)
        log.critical(
            "[GUARDIAN] AUTO-BAN: %s por %dmin — %s",
            ip, duration_mins, event.detail
        )

    # ── Manipulador de ameaças ────────────────────────────────────────────────

    def _handle_threat(self, event: ThreatEvent) -> None:
        """Chamado pelo ThreatDetector quando detecta ameaça."""
        key = f"{event.ip}:{event.threat_type}"
        now = time.time()
        if now - self._last_alert_time.get(key, 0) < 15.0:
            return
        self._last_alert_time[key] = now
        payload = {
            "type": "security_alert",
            "level": event.level,
            "threat": event.threat_type,
            "ip": event.ip,
            "detail": event.detail,
            "path": event.path,
            "time": event.timestamp,
        }
        # Broadcast assíncrono para todos os clientes WS conectados
        self.broadcast(payload)

    # ── Dashboard ─────────────────────────────────────────────────────────────

    def security_status(self) -> dict:
        """Dados completos para o endpoint /security/status."""
        return {
            "status": "lockdown" if self._lockdown else "active",
            "uptime_seconds": int(time.time() - self._started_at),
            "security_score": self.security_score(),
            "lockdown": self._lockdown,
            "threat_stats": self.detector.stats(),
            "tokens": self.auth.list_tokens(),
            "blocked_ips": self.auth.list_blocked_ips(),
            "allowlisted_ips": self.auth.list_allowlisted_ips(),
            "recent_threats": self.detector.recent_events(limit=20),
            "honeypot_triggers": sum(
                1 for e in self.detector.events
                if e.threat_type == "honeypot_triggered"
            ),
        }

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _is_public_path(path: str) -> bool:
        """Rotas que não exigem token."""
        # "/" serve só o index.html estático; o token vem depois, do localStorage,
        # nas chamadas de API. Sem isso a interface dá 401 ao abrir sem ?auth=.
        if path == "/":
            return True
        public = (
            "/health", "/ping", "/sw.js", "/manifest.json",
            "/static/", "/favicon",
        )
        return any(path.startswith(p) for p in public)


# ── Singleton ──────────────────────────────────────────────────────────────────

_guardian: Optional[JarvisGuardian] = None


def get_guardian() -> JarvisGuardian:
    global _guardian
    if _guardian is None:
        raise RuntimeError("Guardian não inicializado — chame init_guardian() no startup")
    return _guardian


def init_guardian(secret_key: str, tailscale_only: bool = False) -> JarvisGuardian:
    global _guardian
    _guardian = JarvisGuardian(secret_key, tailscale_only=tailscale_only)
    return _guardian
