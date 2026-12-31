"""Duas janelas da Sexta-Feira no PC: so uma fala e executa o comando de voz."""
LOCAL = {"origin": "http://localhost:8000", "host": "localhost:8000"}


def test_so_a_janela_principal_recebe(client):
    import main
    with client.websocket_connect("/ws/jarvis", headers=LOCAL) as a:
        a.receive_json()
        with client.websocket_connect("/ws/jarvis", headers=LOCAL) as b:
            assert b.receive_json() == {"type": "voz", "principal": False}
            b.receive_json()                                  # saudacao
            assert client.post("/voice/ouvir").json()["janelas"] == 2
            assert a.receive_json() == {"type": "ouvir"}      # b nao recebe
            b.send_text('{"type": "assumir"}')                # o dono clicou em b
            assert b.receive_json() == {"type": "voz", "principal": True}
            assert a.receive_json() == {"type": "voz", "principal": False}
    assert main.manager.principal is None and not main.manager._mudas
