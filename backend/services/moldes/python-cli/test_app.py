import pytest

from app import main, processar


def test_processa_texto_normal():
    assert processar("olá mundo") == "OLÁ MUNDO"


def test_tira_espacos_das_pontas():
    assert processar("  oi  ") == "OI"


def test_texto_vazio_e_erro():
    with pytest.raises(ValueError):
        processar("   ")


def test_main_mostra_o_resultado(capsys):
    assert main(["abc"]) == 0
    assert capsys.readouterr().out.strip() == "ABC"


def test_main_com_erro_devolve_1(capsys):
    assert main([" "]) == 1
    assert "Erro" in capsys.readouterr().err
