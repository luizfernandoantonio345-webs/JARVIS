"""FLOOD do audit: limite maior para o Tailscale e um aviso por minuto."""
from middleware import audit


def _rajada(ip, n):
    audit._ip_requests.pop(ip, None)
    audit._flood_avisado.pop(ip, None)
    return [audit._detect_anomaly(ip, 200, "/status") for _ in range(n)]


def test_ip_externo_dispara_acima_de_60():
    avisos = [a for a in _rajada("203.0.113.9", 61) if a]
    assert len(avisos) == 1 and avisos[0].startswith("FLOOD")


def test_iphone_no_tailscale_nao_dispara_com_uso_normal():
    assert not any(_rajada("100.120.32.34", 120))


def test_tailscale_ainda_dispara_em_rajada_real():
    assert any(a and a.startswith("FLOOD") for a in _rajada("100.120.32.34", 301))


def test_um_aviso_por_minuto_nao_um_por_request():
    avisos = [a for a in _rajada("203.0.113.10", 150) if a]
    assert len(avisos) == 1


def test_localhost_nunca_dispara():
    assert not any(_rajada("127.0.0.1", 300))
