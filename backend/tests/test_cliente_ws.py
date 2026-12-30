"""O cliente de WebSocket dos testes nao pode perder mensagem (ver conftest)."""
import queue
import threading

from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient


def test_mensagem_na_janela_entre_conferir_e_esperar(monkeypatch):
    """Forca a corrida: o servidor ve a fila vazia e a mensagem chega em seguida."""
    app = FastAPI()

    @app.websocket("/eco")
    async def eco(ws: WebSocket):
        await ws.accept()
        await ws.send_text(await ws.receive_text())

    class Fila(queue.Queue):
        chegou, vista = threading.Event(), threading.Event()

        def empty(self):
            vazia = super().empty()
            if vazia and not self.vista.is_set():
                self.vista.set()
                self.chegou.wait(5)      # a mensagem entra bem aqui
            return vazia

        def put(self, *a, **k):
            self.vista.wait(5)
            super().put(*a, **k)

    from starlette import testclient
    sessao = testclient.WebSocketTestSession
    enviar, iniciar = sessao.send, sessao.__init__

    def novo_init(self, *a, **k):
        iniciar(self, *a, **k)
        self._receive_queue = Fila()

    def novo_send(self, msg):
        enviar(self, msg)                # ainda sem evento: ninguem e avisado
        Fila.chegou.set()
    monkeypatch.setattr(sessao, "__init__", novo_init)
    monkeypatch.setattr(sessao, "send", novo_send)

    ok = []

    def conversa():
        with TestClient(app).websocket_connect("/eco") as ws:
            ws.send_text("oi")
            ok.append(ws.receive_text())
    t = threading.Thread(target=conversa, daemon=True)
    t.start()
    t.join(8)
    assert ok == ["oi"], "o cliente ficou preso esperando"
