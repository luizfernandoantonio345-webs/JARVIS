"""Testes da guarda de saída do modelo local (core/resposta_guard.py).

Requisito central: ZERO falso positivo. Texto são (IP válido, versão, número
normal, prosa) passa intacto; só o inequivocamente inválido é corrigido.
"""
from core.resposta_guard import sanitizar


def test_ip_impossivel_e_removido():
    assert "[endereço inválido]" in sanitizar("Vou escanear o endereço 192.761.0.1 agora.")
    assert "[endereço inválido]" in sanitizar("alvo 300.1.1.1")


def test_ip_impossivel_grudado_em_palavra_e_no_fim_da_frase():
    # Caso real da alucinação do 7B: IP inventado colado numa palavra + ponto final.
    out = sanitizar("Vou executar o NIMAPE no endereço Levin192.761.0.1.")
    assert "192.761.0.1" not in out and "[endereço inválido]" in out


def test_ip_valido_com_ponto_final_passa_intacto():
    assert sanitizar("Conecte em 192.168.0.1.") == "Conecte em 192.168.0.1."
    assert sanitizar("O gateway é 192.168.0.1, senhor.") == "O gateway é 192.168.0.1, senhor."


def test_ip_valido_passa_intacto():
    for ip in ("192.168.0.1", "10.0.0.108", "255.255.255.0", "8.8.8.8", "127.0.0.1"):
        assert ip in sanitizar(f"O alvo é {ip}, senhor.")


def test_nao_estraga_versao_nem_numeros_normais():
    # não é IPv4 (menos/mais de 4 grupos): deve passar intacto
    assert sanitizar("versão 2.0.3") == "versão 2.0.3"
    assert sanitizar("pi vale 3.14159") == "pi vale 3.14159"
    assert sanitizar("coordenada 12.34.56.78.90") == "coordenada 12.34.56.78.90"


def test_colapsa_repeticao_em_loop():
    out = sanitizar("status status status status status do sistema")
    assert out.lower().count("status") == 1
    assert "do sistema" in out


def test_repeticao_curta_nao_colapsa():
    # "muito muito bom" (2x) é ênfase legítima, não loop
    assert sanitizar("muito muito bom") == "muito muito bom"


def test_entrada_vazia_ou_nao_string():
    assert sanitizar("") == ""
    assert sanitizar(None) is None


def test_idempotente():
    t = "Vou acionar o nmap no 192.168.0.1, senhor."
    assert sanitizar(sanitizar(t)) == sanitizar(t)
