"""
Prova das frases do dia a dia: o que a Sexta-Feira FARIA com cada frase.

frases.json traz frases como o Senhor fala e a acao certa. entendeu() passa a
frase pelo mesmo caminho da conversa (services/chat_service.etapas_rapidas) ate
descobrir quem atenderia e com quais dados, sem executar nada. Sem modelo:
roda no CI em segundos e aponta a frase que passou a ser entendida errado.

    python -m avaliacao.frases "me lembra de pagar a luz sexta às 9h"

Sempre com os bancos de teste (tests/conftest.py): alguns extras respondem na hora.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from unittest import mock

ARQUIVO = Path(__file__).resolve().parent / "frases.json"
AGORA = datetime(2027, 1, 13, 10, 0)            # "agora" da prova: quarta, 13/01/2027, 10h


class _Relogio(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(AGORA.year, AGORA.month, AGORA.day, AGORA.hour, AGORA.minute)


class _Achou(Exception):
    def __init__(self, acao: str, dados: dict | None = None):
        super().__init__(acao)
        self.acao, self.dados = acao, dict(dados or {})


def _limpo(dados: dict) -> dict:
    d = {k: v for k, v in dados.items() if k != "intent" and v not in (None, "") and (v is not False or k == "mudo")}
    if isinstance(d.get("quando"), (int, float)):
        d["quando"] = datetime.fromtimestamp(d["quando"]).strftime("%Y-%m-%dT%H:%M")
    return d


def entendeu(frase: str, sessao: str = "frases") -> dict:
    """{"acao": quem atenderia, ...dados}. Acoes: a intencao da regra ("lembrete_criar",
    "tocar"...), "v6:<comando>", "x:<extra>", "f:<ferramenta>", "ferramentas" (o modelo escolhe),
    "biblioteca", "internet" ou "conversa"."""
    import extras
    from features import commands as v6, enabled
    from services import agir, base_pessoal, biblioteca, chat_service as cs, command_agent as ca, info_tempo_real, internet, lembretes

    def regra(i):
        raise _Achou(i["intent"], i)

    def ferramenta(nome, args, *_, **__):
        raise _Achou(f"f:{nome}", args)

    ca._PENDENTE.pop(sessao, None)
    msg = cs._entrada(frase)
    vazio = Path(tempfile.mkdtemp(prefix="frases-")) / "lembretes.db"      # lembrete de outro teste muda a resposta
    with mock.patch.object(lembretes, "DB", vazio), mock.patch.dict(lembretes._disparado, clear=True), \
            mock.patch.object(lembretes, "datetime", _Relogio), mock.patch.object(ca, "datetime", _Relogio), \
            mock.patch.object(info_tempo_real, "datetime", _Relogio), \
            mock.patch.object(ca, "executar", regra), mock.patch.object(agir, "uma", ferramenta):
        try:
            msg = extras.traduzir(msg, sessao)
            for m, f in extras._cada("direto"):
                if f(cs._raw_query(msg), sessao):
                    return {"acao": f"x:{extras.nome(m)}"}
            if _memoria(cs._raw_query(msg), sessao):
                return {"acao": "memoria"}
            if (item := biblioteca.achar(cs._raw_query(msg))):
                return {"acao": "biblioteca", "id": item.id}
            if not agir.composto(msg):
                n = v6.normalizar(msg)
                for c in v6.registrados():
                    if c.nome not in v6.CEDIDOS and enabled(c.flag) and any(p.fullmatch(n) for p in c.padroes):
                        return {"acao": f"v6:{c.nome}"}
                i = ca.entender(msg, sessao, usar_llm=False)
                if i:
                    return {"acao": i["intent"], **_limpo(i)}
            for m, _ in extras.respondedores():
                serve = getattr(m, "serve", None)
                if serve and serve(cs._raw_query(msg), sessao):
                    return {"acao": f"x:{extras.nome(m)}"}
            if not agir.composto(msg) and base_pessoal.pessoal(cs._raw_query(msg)):
                return {"acao": "memoria"}
            if agir.composto(msg) or (agir.quer_acao(msg) and not internet.precisa_internet(msg)):
                return {"acao": "ferramentas"}
            return {"acao": "internet" if internet.precisa_internet(msg) else "conversa"}
        except _Achou as a:
            return {"acao": a.acao, **_limpo(a.dados)}
        finally:
            ca._PENDENTE.pop(sessao, None)
            shutil.rmtree(vazio.parent, ignore_errors=True)


def _memoria(msg: str, sessao: str) -> bool:
    from services import base_pessoal
    if not base_pessoal.ligado() or len(msg) > 500:
        return False
    nota = base_pessoal.pedido_de_nota(msg)
    if nota:
        raise _Achou("f:anotar_projeto", nota)
    return bool(base_pessoal.direto(msg))


def corrigir(caso: dict, r: dict) -> str:
    """"" quando a frase foi entendida certo; senao, o que esperava e o que veio.
    O caso so cita o que importa: {"f": frase, "acao": "tocar", "busca": "jazz"}.
    "acao" pode ser uma lista (qualquer uma serve)."""
    acoes = caso["acao"] if isinstance(caso["acao"], list) else [caso["acao"]]
    if r["acao"] not in acoes:
        return f"devia ser {' ou '.join(acoes)}, foi {r}"
    errados = {k: v for k, v in caso.items() if k not in ("f", "acao", "cat") and str(r.get(k, "")).lower() != str(v).lower()}
    return f"devia ter {errados}, foi {r}" if errados else ""


def casos() -> list[dict]:
    return json.loads(ARQUIVO.read_text(encoding="utf-8"))["casos"]


def preparar() -> None:
    """As frases de freela falam da Ana e do João: eles precisam existir (no banco de teste)."""
    if os.getenv("JARVIS_NO_DOTENV") != "1":
        raise RuntimeError("Só com os bancos de teste.")
    from extras._freelas import banco as b
    if not b.achar("ana", b.todos()):
        b.criar("Ana", "site", 150000, date(2027, 1, 20), "", [b.Parcela(150000, "", None)])
        b.criar("João", "app", 100000, date(2027, 2, 1), "", [b.Parcela(100000, "", None)])


def rodar(lista: list[dict] | None = None) -> list[tuple[dict, str]]:
    """As frases entendidas errado, com o motivo."""
    lista = casos() if lista is None else lista
    preparar()
    return [(c, m) for i, c in enumerate(lista) if (m := corrigir(c, entendeu(c["f"], f"frases-{i}")))]


if __name__ == "__main__":
    sys.path.insert(0, str(ARQUIVO.parents[1] / "tests"))
    import conftest  # noqa: F401  (bancos numa pasta temporaria: nunca os dados do Senhor)
    if sys.argv[1:]:
        for f in sys.argv[1:]:
            print(f, "->", entendeu(f))
    else:
        erros = rodar()
        print(f"{len(casos()) - len(erros)}/{len(casos())}")
        for c, m in erros:
            print("XX", c["f"], "->", m)
