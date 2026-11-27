"""Contrato do backend com a interface: cabecalhos e rotas usadas no carregamento."""
from __future__ import annotations


class TestSecurityHeaders:
    def test_microfone_permitido_para_a_propria_origem(self, client):
        pp = client.get("/").headers.get("permissions-policy", "")
        assert "microphone=(self)" in pp

    def test_csp_libera_so_o_mermaid_no_cdn(self, client):
        csp = client.get("/").headers.get("content-security-policy", "")
        assert "https://cdn.jsdelivr.net/npm/mermaid@10/" in csp
        assert "https://cdn.jsdelivr.net " not in csp and "https://cdn.jsdelivr.net;" not in csp


class TestSecurityRoutesSemGuardian:
    """JARVIS_SECRET_KEY vazia (padrao local): o painel le estas rotas ao carregar."""

    def test_guardian_status_disabled_nao_500(self, client):
        r = client.get("/security/guardian")
        assert r.status_code == 200
        assert r.json()["status"] == "disabled"

    def test_security_status_disabled_nao_500(self, client):
        # /security/status e atendido pela rota de health (formato proprio);
        # o contrato que a interface usa e so: responde, nao 500.
        r = client.get("/security/status")
        assert r.status_code == 200
