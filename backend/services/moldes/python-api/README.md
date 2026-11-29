# API de anotações

API simples de anotações (dados em memória).

## Instalar

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

## Rodar

```bash
uvicorn main:app --reload
```

Documentação interativa: http://127.0.0.1:8000/docs

## Testes

```bash
pytest -q
```
