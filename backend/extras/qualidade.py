"""Painel de qualidade: como ela está indo, com números reais e o tamanho da amostra.

"como você está indo?", "você melhorou essa semana?", "onde você mais erra?" e o
painel na tela. As medidas estão em _qualidade/medidas.py; a prova semanal com
50 perguntas reais do Senhor, em _qualidade/prova.py. Tudo fica neste PC.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time

from fastapi import APIRouter, Depends
from pydantic import BaseModel

import extras
from extras import so_deste_pc
from extras._qualidade import medidas as md, prova
from services.ferramentas import _norm

log = logging.getLogger("jarvis.extras.qualidade")
PASSO = "Escolhendo perguntas do caderno"
SEM_CADERNO = "Meu caderno está desligado, senhor, então não tenho números. Para ligar, ponha JARVIS_CADERNO=1 no arquivo .env."


def _n(n: int, um: str, varios: str) -> str:
    return f"{n} {um if n == 1 else varios}"


def _caderno_ligado() -> bool:
    from services import caderno
    return caderno.ligado()


# ── Respostas ────────────────────────────────────────────────────────────────

def _avaliacao(a: dict) -> str:
    if not a["avaliadas"]:
        return "o senhor não avaliou nenhuma resposta"
    t = f"o senhor avaliou {_n(a['avaliadas'], 'resposta', 'respostas')}: {_n(a['certas'], 'certa', 'certas')} e {_n(a['erradas'], 'errada', 'erradas')}"
    return t if a["avaliadas"] < md.MIN_TAXA else f"{t} ({round(100 * a['certas'] / a['avaliadas'])}% de acerto)"


def _como() -> tuple[str, str]:
    if not _caderno_ligado():
        return SEM_CADERNO, SEM_CADERNO
    a, antes = md.duas_semanas()
    p = prova.resumo()
    dicas = md.fazer(a, p)
    if not a["conversas"] and not a["acoes"]["total"]:
        r = "Não tenho conversas nem ações registradas nos últimos 7 dias, senhor."
        return r, r
    aval = _avaliacao(a)
    linhas = [f"Nos últimos 7 dias, senhor, tivemos {_n(a['conversas'], 'conversa', 'conversas')} (na semana anterior, {antes['conversas']}):",
              f"- {aval[:1].upper() + aval[1:]}."]
    for t, nome in md.TIPOS.items():
        x = a["tempos"][t]
        if x["n"]:
            linhas.append(f"- {nome}: metade em até {md.segundos(x['mediana'])}" + (f", 1 em cada 10 passa de {md.segundos(x['p90'])}" if x["p90"] else "")
                          + f" ({_n(x['n'], 'resposta', 'respostas')}).")
    ac = a["acoes"]
    if ac["total"]:
        linhas.append(f"- Ações: {ac['falhas']} de {ac['total']} não {'deu' if ac['falhas'] == 1 else 'deram'} certo"
                      + (f". Motivo mais comum: {ac['motivos'][0][0]}" if ac["falhas"] else "") + ".")
    linhas.append(f"- Aprendi {_n(a['correcoes'], 'correção', 'correções')}; em {_n(a['duvidas']['pesquisou'] + a['duvidas']['sem_certeza'], 'resposta', 'respostas')} eu não tinha certeza e avisei.")
    if a["microfone"]["n"]:
        linhas.append(f"- Microfone: {a['microfone']['confianca']}% de confiança em {_n(a['microfone']['n'], 'frase', 'frases')}.")
    if p["ultima"]:
        linhas.append(f"- {prova.texto(p)}")
    if dicas:
        linhas.append(f"\nO que fazer: {dicas[0]}")
    m = a["tempos"]["modelo"]
    fala = f"Nos últimos 7 dias, {aval}, senhor."
    if m["n"]:
        fala += f" O modelo responde em {md.segundos(m['mediana'])}, na metade das vezes."
    if ac["falhas"]:
        fala += f" {ac['falhas']} de {ac['total']} ações falharam."
    return "\n".join(linhas), f"{fala} {dicas[0] if dicas else ''}".strip()


def _melhorou() -> tuple[str, str]:
    if not _caderno_ligado():
        return SEM_CADERNO, SEM_CADERNO
    comp = md.comparar(*md.duas_semanas())
    p = prova.resumo()
    if p["anterior"]:
        u, a = p["ultima"], p["anterior"]
        comp.append({"sinal": md.sinal_taxa(u["certas"], u["conferidas"], a["certas"], a["conferidas"]), "nome": "prova das suas perguntas",
                     "texto": f"{u['certas']} certas de {u['conferidas']}; antes, {a['certas']} de {a['conferidas']}"})
    sobe, desce = ([c["nome"] for c in comp if c["sinal"] == s] for s in (1, -1))
    if sobe or desce:
        partes = ([f"melhorei em {_e(sobe)}"] if sobe else []) + ([f"piorei em {_e(desce)}"] if desce else [])
        cab = f"Em relação à semana anterior, {' e '.join(partes)}, senhor."
    elif any(c["sinal"] == 0 for c in comp):
        cab = "Estou no mesmo nível da semana anterior, senhor: nenhuma diferença que eu possa afirmar."
    else:
        cab = "Ainda não dá para afirmar, senhor: há poucos casos nas duas semanas para comparar."
    marca = {1: "melhorou", -1: "piorou", 0: "igual", None: "poucos casos"}
    return cab + "\n" + "\n".join(f"- {c['nome'][:1].upper() + c['nome'][1:]} ({marca[c['sinal']]}): {c['texto']}." for c in comp), cab


def _e(nomes: list[str]) -> str:
    return nomes[0] if len(nomes) == 1 else f"{', '.join(nomes[:-1])} e {nomes[-1]}"


def _onde_erra() -> tuple[str, str]:
    if not _caderno_ligado():
        return SEM_CADERNO, SEM_CADERNO
    agora = time.time() + 1
    a, dias = md.medir(agora - md.SEMANA_S, agora), 7
    if sum(a["falhas"].values()) + a["acoes"]["falhas"] < 5:
        a, dias = md.medir(agora - 4 * md.SEMANA_S, agora), 28
    ac = a["acoes"]
    tipos = {t: n for t, n in a["falhas_por_tipo"].items() if t in md.TIPOS}
    casos = sorted(((n, md.FALHAS[k]) for k, n in a["falhas"].items() if n), reverse=True)
    if not casos and not ac["falhas"]:
        r = f"Não tenho nenhum erro registrado nos últimos {dias} dias, em {_n(a['conversas'], 'conversa', 'conversas')}, senhor. "
        r += "Se eu errar, diga “isso está errado”, que eu conto."
        return r, r
    linhas, resumo = [], []
    if casos:
        linhas += [f"- {n} {nome}" for n, nome in casos]
        resumo.append(f"{casos[0][0]} {casos[0][1]}")
    if tipos:
        t = max(tipos, key=tipos.get)
        linhas.append(f"- O caminho com mais erros é “{md.TIPOS[t].lower()}”: {tipos[t]} em {_n(a['tempos'][t]['n'], 'resposta', 'respostas')}")
    if ac["falhas"]:
        linhas.append(f"- {_n(ac['falhas'], 'ação falhou', 'ações falharam')} de {ac['total']}: " + ", ".join(f"{x.lower()} ({n})" for x, n in ac["onde"])
                      + ". Por quê: " + ", ".join(f"{x} ({n})" for x, n in ac["motivos"]))
        resumo.append(f"{_n(ac['falhas'], 'ação', 'ações')} que não {'deu' if ac['falhas'] == 1 else 'deram'} certo, mais em “{ac['onde'][0][0].lower()}”")
    dicas = md.fazer(a, prova.resumo())
    cab = f"Nos últimos {dias} dias, senhor, meus erros foram: {_e(resumo)}."
    return f"{cab}\n" + "\n".join(linhas) + (f"\n\nO que fazer: {dicas[0]}" if dicas else ""), f"{cab} {dicas[0] if dicas else ''}".strip()


# ── Prova das 50 ─────────────────────────────────────────────────────────────

def _na_tela(tipo_msg: str, sessao: str) -> bool:
    from features.hub import hub
    laco = extras._loop
    if sessao.startswith("prova-") or not hub.subscribers("ui") or not laco or not laco.is_running():
        return False
    asyncio.run_coroutine_threadsafe(hub.publish("ui", tipo_msg, {}), laco)
    return True


def _abrir(sessao: str) -> tuple[str, str]:
    if _na_tela("qualidade.abrir", sessao):
        return ("Painel de qualidade na tela, senhor.",) * 2
    return _como()                               # sem tela para abrir: conta


def _abrir_prova(sessao: str) -> tuple[str, str]:
    r = prova.resumo()
    if not r["valendo"] and not r["revisar"]:
        return ("A prova ainda está vazia, senhor. Diga “monta minha prova”.",) * 2
    txt = f"A prova tem {_n(r['valendo'], 'pergunta valendo', 'perguntas valendo')} e {r['revisar']} para o senhor conferir."
    onde = " Está na tela." if _na_tela("qualidade.prova", sessao) else " Abra o painel de qualidade neste PC para conferir."
    return (txt + onde,) * 2


def _montar(sessao: str) -> tuple[str, str]:
    if not _caderno_ligado():
        return SEM_CADERNO, SEM_CADERNO
    if sessao.startswith("prova-"):
        return ("(simulado) montaria a prova.",) * 2
    r = prova.montar()
    total = r["valendo"] + r["revisar"]
    if not total:
        return ("Ainda não achei no caderno perguntas que sirvam, senhor: preciso de perguntas de conhecimento, sem nada pessoal e com resposta que não muda. "
                "Converse mais comigo e peça de novo.",) * 2
    txt = f"Prova com {_n(total, 'pergunta sua', 'perguntas suas')}, senhor" + (f" ({_n(r['novas'], 'nova', 'novas')})" if r["novas"] != total else "") + "."
    if total < prova.TAMANHO:
        txt += f" Queria {prova.TAMANHO}, mas o caderno só tem essas que servem; peça de novo daqui a alguns dias."
    if r["revisar"]:
        onde = "na tela" if _na_tela("qualidade.prova", sessao) else "no painel de qualidade, neste PC"
        txt += f" Confira {_n(r['revisar'], 'resposta', 'respostas')} {onde}: só vale nota a que o senhor aprovar."
    return txt, txt


def _rodar_agora(sessao: str) -> tuple[str, str]:
    r = prova.resumo()
    if r["valendo"] < prova.MINIMO:
        return (f"Preciso de pelo menos {prova.MINIMO} perguntas aprovadas e tenho {r['valendo']}, senhor. "
                + ("Diga “abre minha prova” para conferir as respostas." if r["revisar"] else "Diga “monta minha prova”."),) * 2
    if sessao.startswith("prova-"):
        return ("(simulado) rodaria a prova.",) * 2
    if r["rodando"]:
        return ("A prova já está rodando, senhor. Aviso quando terminar.",) * 2
    threading.Thread(target=_rodar_e_avisar, name="prova-das-50", daemon=True).start()
    return (f"Começando a prova com {r['valendo']} perguntas, senhor. Leva alguns minutos, e eu aviso quando terminar.",) * 2


def _rodar_e_avisar() -> None:
    try:
        feita = prova.rodar()
    except Exception as e:
        log.warning("[QUALIDADE] prova: %s", e)
        extras.avisar("A prova não valeu, senhor: o modelo parou de responder no meio.")
        return
    if feita:
        prova.aviso_pendente()                   # contada agora: não repete na notificação
        extras.avisar(prova.texto())


def _como_foi() -> tuple[str, str]:
    r = prova.resumo()
    txt = prova.texto(r) or ("A prova ainda não rodou, senhor. "
                             + ("Ela roda uma vez por semana, de madrugada, com o PC parado." if r["valendo"] >= prova.MINIMO else "Diga “monta minha prova”."))
    return txt, txt


# ── Conversa ─────────────────────────────────────────────────────────────────

_VC = r"(?:voce|vc|tu)"
_CHAMA = r"(?:(?:ei|hey|ok|oi) )?(?:(?:friday|jarvis)[,:!]? )?(?:(?:e|entao),? )?(?:(?:me )?(?:diz|diga|fala|conta) )?"
_FIM = r"(?:,? (?:senhora|friday|jarvis|por favor))?"
_QUANDO = r"(?: (?:n?ess[ea]s?|n?est[ea]s?|na|nos)(?: ultim[oa]s?)? (?:semana|dias))?"
_FRASES = tuple((re.compile(_CHAMA + p + _FIM), f) for p, f in (
    (rf"(?:como (?:e que )?{_VC} (?:esta|ta|anda|vem|tem) (?:indo|se saindo)|como (?:esta|ta|anda) (?:o )?(?:seu|teu) desempenho){_QUANDO}", lambda s: _como()),
    (rf"(?:sera que )?{_VC} (?:(?:ja )?(?:melhorou|piorou|evoluiu)|(?:esta|ta|anda|vem) (?:melhorando|piorando|evoluindo)|(?:melhorou|piorou) ou (?:melhorou|piorou)){_QUANDO}",
     lambda s: _melhorou()),
    (rf"(?:(?:onde|em que|no que|aonde) (?:e que )?{_VC} (?:mais )?(?:erra|errou|falha|falhou)(?: mais)?|o que {_VC} mais (?:erra|errou)|"
     rf"quais (?:sao|foram) (?:os )?(?:seus|teus) (?:maiores |piores )?erros){_QUANDO}", lambda s: _onde_erra()),
    (r"(?:abr[ae]|abrir|mostr[ae]|mostrar|quero ver|exib[ae])(?: me)?(?: [oa])? (?:(?:seu |teu )?painel (?:de|da) (?:sua )?qualidade|(?:seu|teu) desempenho|sua qualidade)"
     r"(?: na tela)?", _abrir),
    (r"(?:abr[ae]|abrir|mostr[ae]) (?:a )?(?:minha prova|prova das (?:50|cinquenta))", _abrir_prova),
    (r"(?:rod[ae]|rodar) (?:a )?(?:minha prova|prova das (?:50|cinquenta))(?: agora)?", _rodar_agora),
    (rf"(?:como foi a (?:sua prova|prova das (?:50|cinquenta))|como {_VC} foi na (?:sua |minha )?prova(?: das (?:50|cinquenta))?)", lambda s: _como_foi()),
))
_MONTA = re.compile(rf"{_CHAMA}(?:mont[ae]|montar|complet[ae]|completar) (?:a )?(?:minha prova|prova das (?:50|cinquenta)){_FIM}")


def _limpa(pergunta: str) -> str:
    return re.sub(r"\s+", " ", _norm(pergunta)).strip(" .,!?") if len(pergunta) <= 90 else ""


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    t = _limpa(pergunta)
    return next((f(sessao or "") for p, f in _FRASES if p.fullmatch(t)), None) if t else None


def serve(pergunta: str, sessao: str = "") -> bool:
    return bool(_MONTA.fullmatch(_limpa(pergunta)))


def responder(pergunta: str, sessao: str = "") -> tuple[str, str] | None:
    return _montar(sessao or "") if serve(pergunta) else None


# ── Fundo ────────────────────────────────────────────────────────────────────

def _semanal_ligada() -> bool:
    return os.getenv("JARVIS_PROVA_SEMANAL", "1").strip().lower() not in ("0", "false", "off", "nao", "não")


def ronda() -> None:
    """A cada 10 min: guarda os números do microfone, roda a prova na hora dela e avisa de manhã."""
    md.colher_microfone()
    if _semanal_ligada() and prova.na_hora() and prova.ocioso():
        inicio = time.time()

        def voltou() -> bool:
            mesa = prova._parado_na_mesa()
            return prova.ultima_conversa() > inicio or (mesa is not None and mesa < 60)
        prova.rodar(voltou)
    elif 8 <= time.localtime().tm_hour < 22 and (txt := prova.aviso_pendente()):
        from services import notificacoes
        notificacoes.enviar_em_segundo_plano("Sexta-Feira: piorei na prova da semana", txt)


async def laco() -> None:
    while True:
        await asyncio.sleep(600)
        try:
            await asyncio.to_thread(ronda)
        except Exception as e:
            log.warning("[QUALIDADE] ronda: %s", e)


# ── Tela (/x/qualidade) ──────────────────────────────────────────────────────

router = APIRouter()
_PC = [Depends(so_deste_pc)]


@router.get("")
def painel() -> dict:
    """Só números e categorias: abre também no celular."""
    a, antes = md.duas_semanas()
    p = prova.resumo()
    return {"caderno": _caderno_ligado(), "atual": a, "anterior": antes, "comparacao": md.comparar(a, antes), "semanas": md.serie(),
            "rodadas": prova.rodadas(md.SEMANAS), "prova": p, "fazer": md.fazer(a, p), "tipos": md.TIPOS, "falhas": md.FALHAS}


@router.get("/prova", dependencies=_PC)
def ver_prova() -> dict:
    return {"itens": prova.itens(), "piorou": prova.mudancas()["piorou"], **prova.resumo()}


class Decisao(BaseModel):
    certa: str | None = None                     # None = tirar da prova


@router.post("/prova/{ident}", dependencies=_PC)
def decidir(ident: int, d: Decisao) -> dict:
    erro = prova.decidir(ident, d.certa)
    return {"ok": not erro, "texto": erro or ("Tirei da prova." if d.certa is None else "Guardado. Esta vale nota.")}
