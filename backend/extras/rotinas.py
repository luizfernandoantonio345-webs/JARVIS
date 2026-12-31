"""Rotinas criadas falando: na hora marcada a Sexta-Feira EXECUTA (o lembrete so avisa).

    "todo dia util as 8h, abre o VS Code e me diz a agenda"
    "quando eu ligar o PC, abre o Spotify"
    "quais sao as minhas rotinas?" / "pausa a rotina das 8h" / "retoma a rotina das 8h"
    "roda a rotina da manha agora" / "muda a rotina das 8h para 9h" / "apaga a rotina das 8h"
    "quando eu falar bom dia, ..." e atalho: vai para services/habilidades.py

Cada pedido passa pela conversa normal, numa sessao propria. O que exige "sim"
nao roda sozinho: ela pergunta na hora. Entender: _rotinas/fala.py; guardar e
hora certa: _rotinas/guarda.py; executar: _rotinas/fazer.py. JARVIS_ROTINAS=0 desliga.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import time

import extras
from extras._rotinas import fala, fazer, guarda
from services import ferramentas as fx

log = logging.getLogger("jarvis.extras.rotinas")

NOME = "rotinas"
PASSO = "Rodando a rotina"
_NUNCA = r"(?!)"                       # ferramenta so para o "sim": o modelo nunca a recebe
PASSO_S = 10
_esperando: dict = {}                  # o que uma rotina perguntou: {"chamadas", "ate", "desde"}


def ligado() -> bool:
    return os.getenv("JARVIS_ROTINAS", "1") != "0"


# ── Criar ────────────────────────────────────────────────────────────────────

def _criar(lida: fala.Lida, sessao: str) -> str:
    if lida.erro:
        return lida.erro
    ps = lida.pedidos
    if any(fx._SIGILO.search(p) for p in ps):
        return "Não guardo senha em rotina, senhor. Não salvei nada."
    if any(re.search(r"\brotinas?\b", t := fala.plano(p)) and not re.match(r"(?:me |qual)", t) or fala.ler(p) or fala.atalho(p) for p in ps):
        return "Uma rotina não pode criar nem mexer em outra rotina, senhor. Não salvei nada."
    for p in ps:
        if not fala.eh_lembrete(p) and (q := fazer.incompleto(p)):
            return f"Falta um detalhe em “{p}”: {q[0].lower()}{q[1:]} Diga a rotina de novo já com isso."
    existentes = guarda.todas()
    if len(existentes) >= guarda.MAX_ROTINAS:
        return f"O senhor já tem {guarda.MAX_ROTINAS} rotinas, que é o limite. Apague uma antes."
    nova = guarda.Rotina(0, lida.nome, lida.gatilho, lida.hora, lida.dias, ps)
    if any((r.gatilho, r.hora, r.dias, r.pedidos) == (nova.gatilho, nova.hora, nova.dias, ps) for r in existentes):
        return "Essa rotina já existe, senhor."
    lista = ps[0] if len(ps) == 1 else "; ".join(f"{n}) {p}" for n, p in enumerate(ps, 1))
    quando = nova.quando[0].upper() + nova.quando[1:]
    aviso = ""
    if (com_sim := [p for p in ps if fazer.precisa_sim(p)]):
        aviso = f" Atenção: “{com_sim[0]}” não faço sozinha; na hora eu pergunto antes."
    pergunta = f"Entendi: {quando[0].lower()}{quando[1:]}, vou executar: {lista}.{aviso} Posso salvar a rotina, senhor?"
    if not sessao.startswith("prova-"):
        extras.confirmar(sessao, "rotina_salvar", {"nome": lida.nome, "gatilho": lida.gatilho, "hora": lida.hora,
                                                   "dias": lida.dias, "pedidos": ps}, pergunta)
    return pergunta


_TXT = {"type": "string"}
_IDS = {"ids": {"type": "array", "items": {"type": "integer"}}}


@fx.ferramenta("rotina_salvar", "Salva uma rotina.", {"nome": _TXT, "gatilho": _TXT, "hora": _TXT, "dias": _TXT, "pedidos": {"type": "array"}},
               acao=True, rotulo="Salvando a rotina", obrigatorios=("gatilho", "pedidos"), quando=_NUNCA, confirma=True)
def _salvar(gatilho: str, pedidos: list, nome: str = "", hora: str = "", dias: str = "") -> fx.Resultado:
    if len(guarda.todas()) >= guarda.MAX_ROTINAS:
        return fx.Resultado(False, f"Não salvei: o limite é de {guarda.MAX_ROTINAS} rotinas.")
    r = guarda.uma(guarda.criar(nome, gatilho, hora, dias, pedidos))
    if not r:
        return fx.Resultado(False, "Não consegui salvar a rotina, senhor.")
    return fx.Resultado(True, f"Rotina salva, senhor: {r.quando}, {'; '.join(r.pedidos)}.", desfazer=lambda: guarda.gravar(r.id, apagada=1))


# ── Cuidar das que existem ───────────────────────────────────────────────────

def _nomes(rs: list[guarda.Rotina]) -> str:
    return f"a rotina {rs[0].chamada}" if len(rs) == 1 else f"{len(rs)} rotinas"


def _varias(ids: list[int]) -> list[guarda.Rotina]:
    return [r for r in guarda.todas() if r.id in ids]


@fx.ferramenta("rotina_apagar", "Apaga rotinas.", _IDS, acao=True, rotulo="Apagando a rotina", obrigatorios=("ids",), quando=_NUNCA, confirma=True)
def _apagar(ids: list) -> fx.Resultado:
    rs = _varias(ids)
    if not rs:
        return fx.Resultado(False, "Essa rotina já não existe, senhor.")
    for r in rs:
        guarda.gravar(r.id, apagada=1)
    return fx.Resultado(True, f"Apaguei {_nomes(rs)}, senhor.",
                        desfazer=lambda: [guarda.gravar(r.id, apagada=0, desde=guarda.relogio()) for r in rs])


def _voltar(antes: guarda.Rotina) -> None:
    guarda.gravar(antes.id, ativa=int(antes.ativa), hora=antes.hora, dias=antes.dias, desde=guarda.relogio())


@fx.ferramenta("rotina_ativar", "Pausa ou retoma rotinas.", {**_IDS, "ativa": {"type": "boolean"}}, acao=True, rotulo="Mudando a rotina",
               obrigatorios=("ids",), quando=_NUNCA)
def _ativar(ids: list, ativa: bool = False) -> fx.Resultado:
    rs = [r for r in _varias(ids) if r.ativa != ativa]
    if not rs:
        return fx.Resultado(True, f"Já está {'ativa' if ativa else 'pausada'}, senhor.")
    for r in rs:
        guarda.gravar(r.id, ativa=int(ativa), falhas=0, desde=guarda.relogio())
    fim = f" Para voltar, diga: retoma a rotina {rs[0].chamada}." if not ativa and len(rs) == 1 else ""
    return fx.Resultado(True, f"{'Retomei' if ativa else 'Pausei'} {_nomes(rs)}, senhor.{fim}", desfazer=lambda: [_voltar(r) for r in rs])


@fx.ferramenta("rotina_mudar", "Muda o horário de uma rotina.", {"id": {"type": "integer"}, "hora": _TXT, "dias": _TXT}, acao=True,
               rotulo="Mudando a rotina", obrigatorios=("id",), quando=_NUNCA)
def _mudar(id: int, hora: str = "", dias: str = "") -> fx.Resultado:
    antes = guarda.uma(id)
    if not antes:
        return fx.Resultado(False, "Essa rotina já não existe, senhor.")
    agora = guarda.relogio()
    guarda.gravar(id, hora=hora or antes.hora, dias=dias or antes.dias, desde=agora)
    guarda.soltar_perdida(id, agora)
    return fx.Resultado(True, f"Mudei, senhor: a rotina {antes.chamada} agora é {guarda.uma(id).quando}.", desfazer=lambda: _voltar(antes))


@fx.ferramenta("rotina_pedido", "Executa um pedido de rotina já aprovado.", {"pedido": _TXT}, acao=True, rotulo="Executando",
               obrigatorios=("pedido",), quando=_NUNCA, confirma=True)
def _pedido(pedido: str) -> fx.Resultado:
    f = fazer.pedir(pedido, f"{fazer.SESSAO}sim-{int(time.time() * 1000)}", aprovado=True)
    return fx.Resultado(f.ok, f.card or f.texto, f.texto)


_PERIODOS = {"manha": range(5, 12), "tarde": range(12, 18), "noite": range(18, 24), "madrugada": range(0, 5)}
_TODAS = "todas"


def _achar(ref: str, rs: list[guarda.Rotina]) -> list[guarda.Rotina]:
    """"das 8h", "da manha", "do VS Code", "de ligar o PC" -> as rotinas."""
    ref = re.sub(r"^(?:d[aeo]s?|que|chamada|numero) ", "", ref.strip(" ,.\"“”"))
    if ref == _TODAS or not ref and len(rs) == 1:
        return rs
    if not ref:
        return []
    if (iguais := [r for r in rs if r.nome and fala.plano(r.nome) == ref]):
        return iguais
    if re.match(r"(?:quando )?(?:eu )?ligar\b|(?:o )?(?:pc|computador)$", ref):
        return [r for r in rs if r.gatilho == "ligar"]
    if ref in ("meio-dia", "meio dia") or re.match(r"\d{1,2}\b|\d{1,2}[h:]", ref) or re.fullmatch(fala._N + r"(?: .+)?", ref):
        try:
            h = fala.hora_de(ref)
        except fala.HoraInvalida:
            return []
        achou = [r for r in rs if r.hora == h]
        if not achou and int(h[:2]) < 12 and not re.search(r"manha|madrugada", ref):
            achou = [r for r in rs if r.hora == f"{int(h[:2]) + 12}{h[2:]}"]      # "a das 8" que e a das 20h
        return achou
    if ref in _PERIODOS:
        return [r for r in rs if r.hora and int(r.hora[:2]) in _PERIODOS[ref]]
    palavras = [w for w in re.findall(r"\w+", ref) if len(w) > 1 and w not in ("de", "do", "da", "os", "as", "que")]
    return [r for r in rs if palavras and all(re.search(rf"\b{w}", fala.plano(" ".join([r.nome, *r.pedidos]))) for w in palavras)]


_ALVO = r"(?:(?:a|as|minha|minhas|essa|esta|todas) )*rotinas?\b ?(.*)$"
_LISTAR = re.compile(r"(?:(?:me )?(?:quais|que|lista|liste|listar|mostra|mostre|diz|diga|fala|ve|ver) (?:sao )?(?:(?:as|todas|minhas) )*rotinas"
                     r"(?: (?:que )?(?:eu )?(?:tenho|ativas|salvas|pausadas|criei|voce (?:tem|faz|roda)))*|minhas rotinas|rotinas)")
_ACAO = (("pausar", re.compile(rf"(?:paus[ae]r?|suspend[ea]r?|desativ[ae]r?|deslig(?:a|ar|ue)|par[ae]r?(?: com)?|interromp[ea]r?) {_ALVO}")),
         ("retomar", re.compile(rf"(?:retom[ae]r?|reativ[ae]r?|ativ[ae]r?|volt[ae]r?(?: com)?|continu[ae]r?|religa|despaus[ae]r?) {_ALVO}")),
         ("apagar", re.compile(rf"(?:apag(?:a|ar|ue)|exclu[aei]r?|delet[ae]r?|remov[ae]r?|cancel[ae]r?|tir[ae]r?|esquec[ea]r?) {_ALVO}")),
         ("rodar", re.compile(rf"(?:rod[ae]r?|execut[ae]r?|fa(?:z|ca|zer)|dispar[ae]r?|inici[ae]r?|comec[ae]r?) {_ALVO}")),
         ("ver", re.compile(rf"(?:o que (?:faz|tem n[ao])|qual e|como (?:foi|esta)|mostra|detalha) {_ALVO}")))
_AGORA = re.compile(r" ?(?:agora(?: mesmo)?|ja|de novo)$")
_MUDA = re.compile(r"(?:mud[ae]r?|troc(?:a|ar|que)|alter[ae]r?|pass[ae]r?|ajust[ae]r?) (?:o horario d)?(?:a )?(?:minha )?rotina ?(.*?) (?:para|pra|pras|pro) (.+)$")
_RODA_ID = re.compile(r"rotina (\d+) agora")


def _qual(ref: str) -> tuple[list[guarda.Rotina], str]:
    rs = guarda.todas()
    if not rs:
        return [], "O senhor não tem nenhuma rotina salva."
    achou = _achar(ref, rs)
    if len(achou) == 1 or ref == _TODAS:
        return achou, ""
    nomes = "; ".join(f"a {r.chamada}, {', '.join(r.pedidos)}" for r in (achou or rs)[:6])
    return [], f"{'Qual delas' if achou or not ref else 'Não achei essa rotina'}, senhor? Tenho: {nomes}."


def _acao(t: str) -> tuple[str, str] | None:
    for nome, regra in _ACAO:
        if (m := regra.fullmatch(t)):
            ref = _AGORA.sub("", m.group(1)) if nome in ("rodar", "retomar") else m.group(1)
            if len(ref.split()) <= 7:
                return nome, _TODAS if not ref and re.search(r"\btodas\b", t) else ref
    return None


_ESTADO = {"ok": "funcionou", "falha": "falhou", "perdida": "se perdeu com o PC desligado", "interrompida": "ficou pela metade",
           "esperando": "ficou esperando o seu sim", "rodando": "está rodando"}


def _descrever(r: guarda.Rotina) -> str:
    u = guarda.ultima(r.id)
    return f"{r.quando}: {'; '.join(r.pedidos)}{'' if r.ativa else ' (pausada)'}" + (f" (última vez: {_ESTADO.get(u[1], u[1])})" if u else "")


def _listar() -> tuple[str, str] | None:
    rs = guarda.todas()
    if not rs:
        from services import lembretes as lb
        if any(d for _, _, d in lb._ativos()):
            return None                            # chama de rotina os lembretes que repetem: lembretes.py responde
        return ("O senhor ainda não tem rotinas. Para criar, diga por exemplo: todo dia útil às 8h, abre o VS Code e me diz a agenda.",) * 2
    n = f"{len(rs)} rotina{'s' if len(rs) > 1 else ''}"
    card = f"{n}:\n" + "\n".join(f"- {r.nome + ', ' if r.nome else ''}{_descrever(r)}" for r in rs)
    curta = "; ".join(f"{r.quando}, {', '.join(r.pedidos)}{'' if r.ativa else ', pausada'}" for r in rs[:4])
    return card, f"O senhor tem {n}: {curta}." + (" O resto está na tela." if len(rs) > 4 else "")


def _mudanca(m: re.Match, sessao: str) -> str | None:
    novo = m.group(2)
    d = fala.dias_de(novo)
    h = re.search(fala.HORA, re.sub(r"^(?:as )?(?=\d)", "as ", novo))
    if not d and not h:
        return None
    rs, erro = _qual(m.group(1))
    if erro:
        return erro
    if rs[0].gatilho == "ligar":
        return "Essa roda quando o senhor liga o PC, não tem horário. Apague e crie outra com a hora, senhor."
    try:
        hora = fala.hora_de(h.group(0), d[1] if d else "") if h else ""
    except fala.HoraInvalida:
        return "Esse horário não existe, senhor. Não mudei nada."
    return _uma("rotina_mudar", {"id": rs[0].id, "hora": hora, "dias": d[0] if d else ""}, sessao)[0]


def _uma(nome: str, args: dict, sessao: str) -> tuple[str, str]:
    from services import agir
    return agir.uma(nome, args, sessao, simular=sessao.startswith("prova-"))


def _cuidar(t: str, sessao: str) -> tuple[str, str] | None:
    if _LISTAR.fullmatch(t):
        return _listar()
    if (m := _MUDA.fullmatch(t)):
        r = _mudanca(m, sessao)
        return (r, r) if r else None
    a = _acao(t)
    if not a:
        return None
    nome, ref = a
    rs, erro = _qual(ref)
    if erro:
        return (erro, erro) if nome != "ver" or _achar(ref, guarda.todas()) else None
    ids = [r.id for r in rs]
    if nome in ("pausar", "retomar"):
        return _uma("rotina_ativar", {"ids": ids, "ativa": nome == "retomar"}, sessao)
    if nome == "ver":
        r = _descrever(rs[0])
        return (f"{r[0].upper()}{r[1:]}.",) * 2
    if nome == "apagar":
        q = f"Posso apagar {_nomes(rs)} ({'; '.join(rs[0].pedidos) if len(rs) == 1 else 'todas'}), senhor?"
        return (q, q) if sessao.startswith("prova-") else extras.confirmar(sessao, "rotina_apagar", {"ids": ids}, q)
    return ("Uma rotina por vez, senhor. Qual devo rodar?",) * 2 if len(rs) > 1 else None       # uma so: traduzir ja mandou para responder()


# ── O "sim" ao que uma rotina perguntou ──────────────────────────────────────

def _guardar_pergunta(chamadas: list, dito: str) -> None:
    from services import agir
    agora = time.time()
    # troca, nao soma: o "sim" vale para a pergunta que ele acabou de ouvir.
    # A voz ainda leva um tempo ate chegar na pergunta
    _esperando.update(chamadas=list(chamadas), desde=agora, ate=agora + agir.CONFIRMA_S + len(dito) / 12)


def _resposta_ao_aviso(pergunta: str, sessao: str) -> tuple[str, str] | None:
    from services import agir, command_agent as ca
    if not _esperando:
        return None
    outra = ca._PENDENTE.get(sessao)
    if outra and outra["ate"] - ca._PENDENTE_TTL > _esperando["desde"]:
        return None                               # ela perguntou outra coisa depois: o "sim" e daquela
    if agir.ultima_pergunta(sessao) not in ("rotina", ""):
        _esperando.clear()                        # a ultima pergunta foi outra
        return None
    espera = dict(_esperando)
    _esperando.clear()                            # mudou de assunto: o "sim" de depois nao vale
    if time.time() > espera["ate"]:
        return None
    agir._pendentes[sessao] = espera
    return agir.responder_confirmacao(pergunta, sessao)


# ── Ganchos ──────────────────────────────────────────────────────────────────

def _plano(pergunta: str) -> str:
    return fala.plano(fala.limpar(pergunta)[0])


def traduzir(pergunta: str, sessao: str) -> str | None:
    """"roda a rotina da manha" -> "rotina 3 agora": rodar demora, e quem demora e responder()."""
    if len(pergunta) > 120 or "otina" not in pergunta or sessao.startswith(("prova-", fazer.SESSAO)):
        return None
    a = _acao(_plano(pergunta))
    if a and a[0] == "rodar" and a[1] != _TODAS and len(rs := _qual(a[1])[0]) == 1:
        return f"rotina {rs[0].id} agora"
    return None


def direto(pergunta: str, sessao: str) -> tuple[str, str] | None:
    if len(pergunta) > fala.MAX_FRASE:
        return None
    dentro = sessao.startswith(fazer.SESSAO)
    if not dentro and not sessao.startswith("prova-") and (r := _resposta_ao_aviso(pergunta, sessao)):
        return r
    if not fala.VALE_OLHAR.search(fala.plano(pergunta)):
        return None
    t = _plano(pergunta)
    if "rotina" in t:
        if dentro and (_acao(t) or _MUDA.fullmatch(t) or fala._CRIA_ROTINA.match(t)):
            return ("Uma rotina não mexe em outra rotina, senhor.",) * 2
        if (r := _cuidar(t, sessao)):
            return r
    if dentro:
        return None
    if (frase := fala.atalho(pergunta)):
        from services import habilidades
        r = "Entendi, mas não gravo atalho na prova." if sessao.startswith("prova-") else habilidades.comando(frase)
        return (r or "Os atalhos por frase estão desligados, senhor (JARVIS_CONHECIMENTO).",) * 2
    lida = fala.ler(pergunta)
    return (_criar(lida, sessao),) * 2 if lida else None


def serve(pergunta: str, sessao: str) -> bool:
    return bool(_RODA_ID.fullmatch(pergunta)) and not sessao.startswith(("prova-", fazer.SESSAO))


def responder(pergunta: str, sessao: str) -> tuple[str, str] | None:
    r = guarda.uma(int(_RODA_ID.fullmatch(pergunta).group(1)))
    if not r:
        return None
    if fazer._um_por_vez.locked():
        return ("Já estou rodando uma rotina, senhor. Peça de novo em um instante.",) * 2
    rel = fazer.rodar(r, f"manual {int(guarda.relogio() * 1000)}", manual=True)
    if rel.esperando:
        from services import agir
        agir._pendentes[sessao] = {"chamadas": rel.esperando, "ate": time.time() + agir.CONFIRMA_S}
    return rel.card, rel.fala


# ── Na hora certa ────────────────────────────────────────────────────────────

def _avisar_perdidas(rs: list[guarda.Rotina], como: str) -> None:
    if rs:
        nomes = "; ".join(f"{r.chamada} ({', '.join(r.pedidos)})" for r in rs[:5])
        extras.avisar(f"Senhor, {como} {'a rotina' if len(rs) == 1 else 'as rotinas'} {nomes}. Não executei depois da hora; se quiser, peça para rodar agora.")


def _rodar_e_contar(lista: list[tuple[guarda.Rotina, str]]) -> None:
    for r, dia in lista:
        try:
            rel = fazer.rodar(r, dia)
        except Exception as e:
            log.exception("[ROTINA] %s", r.id)
            guarda.registrar(r.id, dia, "falha", type(e).__name__)
            continue
        if rel.esperando:
            _guardar_pergunta(rel.esperando, rel.fala)
        if rel.fala:
            extras.avisar(rel.fala)


def conferir_hora(agora: float | None = None) -> list[tuple[guarda.Rotina, str]]:
    """Uma volta do laco: avisa as perdidas e devolve as que sao para rodar."""
    rodar, perdidas = guarda.devidas(agora)
    _avisar_perdidas(perdidas, "perdi, com o PC desligado ou dormindo,")
    return rodar


def sessao_grafica() -> bool:
    if os.getenv("JARVIS_NO_DESKTOP") == "1":
        return False
    return not sys.platform.startswith("linux") or bool(os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))


def ligado_em() -> float:
    try:
        import psutil
        return psutil.boot_time()
    except Exception:
        return guarda.relogio()


async def laco() -> None:
    tarefas: set = set()

    def soltar(lista):
        if lista:                                 # numa thread: rotina longa nao atrasa a conferencia da hora
            t = asyncio.create_task(asyncio.to_thread(_rodar_e_contar, lista))
            tarefas.add(t)
            t.add_done_callback(tarefas.discard)
    _avisar_metade(await asyncio.to_thread(guarda.interrompidas))
    comeco, falta_ligar = time.monotonic(), True
    while True:
        try:
            if falta_ligar and sessao_grafica():
                falta_ligar = False
                soltar(await asyncio.to_thread(guarda.ao_ligar, ligado_em()))
            elif time.monotonic() - comeco > guarda.JANELA_S:
                falta_ligar = False
            soltar(await asyncio.to_thread(conferir_hora))
        except Exception as e:
            log.warning("[ROTINA] falha ao conferir a hora: %s", e)
        await asyncio.sleep(PASSO_S)


def _avisar_metade(rs: list[guarda.Rotina]) -> None:
    if rs:
        extras.avisar(f"Senhor, fui desligada no meio da rotina {rs[0].chamada}. Parte dela pode não ter sido feita.")
