"""O que a vaga pede, o que ele tem, a nota e os sinais de golpe. Tudo por regra."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from services.ferramentas import _norm

# nome na tela -> regex no texto sem acento. Os ambiguos (Go, REST) ficam em _EXATAS.
_TEC = {
    "Python": r"python", "FastAPI": r"fast ?api", "Django": r"django", "Flask": r"flask", "SQLAlchemy": r"sqlalchemy",
    "Celery": r"celery", "Pandas": r"pandas", "PostgreSQL": r"postgre(?:s|sql|ssql)?", "MySQL": r"mysql", "SQL Server": r"sql server",
    "Oracle": r"oracle", "SQLite": r"sqlite", "MongoDB": r"mongo(?:db)?", "Redis": r"redis", "SQL": r"sql",
    "Elasticsearch": r"elastic ?search", "RabbitMQ": r"rabbit ?mq", "Kafka": r"kafka", "Docker": r"docker",
    "Kubernetes": r"kubernetes|k8s", "Terraform": r"terraform", "Linux": r"linux", "Git": r"git", "GitHub Actions": r"github actions",
    "CI/CD": r"ci ?/ ?cd", "Jenkins": r"jenkins", "AWS": r"aws|amazon web services", "Azure": r"azure", "GCP": r"gcp|google cloud",
    "JWT": r"jwt", "OAuth": r"oauth\d?", "GraphQL": r"graphql", "Microsserviços": r"micros?servicos?|microservices?",
    "Java": r"java", "Spring": r"spring(?: boot)?", "Kotlin": r"kotlin", "C#": r"c#", ".NET": r"(?:asp)?\.net(?: core)?", "C++": r"c\+\+",
    "PHP": r"php", "Laravel": r"laravel", "Ruby": r"ruby", "Go": r"golang", "Rust": r"rust", "Scala": r"scala",
    "JavaScript": r"javascript", "TypeScript": r"typescript", "Node.js": r"node(?:\.?js)?", "NestJS": r"nest\.?js", "React": r"react(?:\.?js)?",
    "Next.js": r"next\.?js", "Angular": r"angular", "Vue": r"vue(?:\.?js)?", "HTML": r"html5?", "CSS": r"css3?", "Prisma": r"prisma",
    "Pytest": r"pytest", "Selenium": r"selenium", "Power BI": r"power ?bi", "Excel": r"excel", "Airflow": r"airflow", "Spark": r"spark",
    "Machine Learning": r"machine learning|aprendizado de maquina", "Scrum": r"scrum", "SAP": r"sap", "Salesforce": r"salesforce",
    "Flutter": r"flutter", "React Native": r"react native", "Figma": r"figma",
}
_COMPILADAS = {n: re.compile(rf"(?<![\w.#+])(?:{r})(?![\w#+])") for n, r in _TEC.items()}
_EXATAS = {"Go": re.compile(r"(?<![\w-])Go(?=\s*(?:[,/;()]|\be\b|\bou\b|$))"), "API REST": re.compile(r"\bREST(?:ful)?\b")}
# quem usa a da direita usa a da esquerda; o contrario nunca
_IMPLICA = {"Python": {"FastAPI", "Django", "Flask"}, "SQL": {"PostgreSQL", "MySQL", "SQL Server", "SQLite", "Oracle"},
            "JavaScript": {"TypeScript", "React", "Node.js", "NestJS", "Next.js", "Angular", "Vue"},
            "Node.js": {"NestJS"}, "React": {"Next.js"}}


def tecnologias(texto: str) -> list[str]:
    """Na ordem em que aparecem no texto."""
    achadas: dict[str, int] = {}
    t = _norm(texto)
    for nome, rx in _COMPILADAS.items():
        if (m := rx.search(t)):
            achadas[nome] = m.start()
    for nome, rx in _EXATAS.items():
        if nome not in achadas and (m := rx.search(texto)):
            achadas[nome] = m.start()
    return sorted(achadas, key=achadas.__getitem__)


def tem(tec: str, dele: set[str]) -> bool:
    return tec in dele or bool(_IMPLICA.get(tec, set()) & dele)


# ── Nivel, modalidade ────────────────────────────────────────────────────────

NIVEIS = {"estágio": r"estagi(?:o|ari[oa]s?)|intern(?:ship)?", "trainee": r"trainee", "júnior": r"junior|jr", "pleno": r"pleno|pl|mid[- ]?level",
          "sênior": r"senior|sr|especialista|tech lead|staff|principal"}
_NIVEL = {n: re.compile(rf"\b(?:{r})\b") for n, r in NIVEIS.items()}
_PERTO = r"(?:nivel|senioridade|desenvolvedor\w*(?:\(a\))?|dev|engenheir\w+(?: de software)?|programador\w*|analista|vaga|backend|back-end|python)"
_ORDEM = list(NIVEIS)


def niveis(titulo: str, texto: str = "") -> list[str]:
    """Do titulo; sem isso, do texto, mas so quando fala da vaga ("trabalhar com o time senior" nao conta)."""
    t = _norm(titulo)
    if (ns := [n for n, rx in _NIVEL.items() if rx.search(t)]):
        return ns
    t = _norm(texto)
    return [n for n, r in NIVEIS.items() if re.search(rf"\b{_PERTO}\W{{1,3}}(?:python |backend |back-end |da vaga\W{{1,3}})?(?:{r})\b", t)]


def modalidade(texto: str) -> str:
    t = _norm(texto)
    if re.search(r"\bhibrid[oa]\b", t):
        return "híbrido"
    if re.search(r"\b(?:nao (?:e|ha|temos|aceita\w*)|sem) (?:\w+ ){0,2}(?:remot[oa]|home ?office)\b", t):
        return "presencial"
    if re.search(r"\b(?:100% )?remot[oae]\b(?! (?:server|desktop|access))|\bhome[- ]?office\b|\bteletrabalho\b", t):
        return "remoto"
    return "presencial" if re.search(r"\bpresencial\b", t) else ""


# ── Golpe ────────────────────────────────────────────────────────────────────

_ALERTA = re.compile(r"\b(?:nao|nunca|jamais|nenhum\w*|sem (?:taxa|custo|cobranca)|gratuit\w*|desconfi\w+|cuidado|golpe\w*|denunci\w+|fraude\w*|atencao)\b")
_GOLPE = (
    ("pede dinheiro ao candidato", re.compile(
        r"\btaxa (?:de |da |para )?(?:inscricao|cadastro|matricula|contratacao|reserva|adesao|seguro|liberacao)|"
        r"\b(?:pagar?|pague|deposit[ae]r?|transfir\w*) (?:\w+ ){0,4}(?:pix|taxa|curso|treinamento|uniforme|kit|exame admissional)\b|\benvi[ae]r? (?:\w+ ){0,2}pix\b|"
        r"\bpagamento (?:de|da|do|via|por) (?:uma? )?(?:pix|taxa|curso|treinamento|uniforme|kit)\b|"
        r"\binvestimento inicial\b|\bcompr(?:e|ar) (?:o |seu |um )?kit\b|\bpix de r\$|\bvalor do (?:curso|treinamento|kit) (?:e|de) r\$")),
    ("pede dados bancários ou senha", re.compile(
        r"\b(?:envi\w+|inform\w+|mand\w+|pass\w+|precisamos|fornec\w+|foto)\b.{0,50}\b(?:dados bancarios|senha|cvv|numero do cartao|cartao de credito|codigo (?:do sms|de verificacao))\b")),
    ("promete ganho absurdo", re.compile(
        r"\bganh\w+ (?:ate |mais de )?r\$ ?[\d.,]+ (?:por|ao) dia\b|\b(?:lucro|ganho|renda)s? (?:extra )?(?:garantid[oa]|ilimitad[oa])s?\b|\bdinheiro facil\b|"
        r"\bfique rico\b|\btrabalh\w+ (?:so |apenas )?\d+ (?:hora|minuto)s? por dia\b.{0,60}r\$|\br\$ ?[\d.,]+ (?:por|ao) dia\b.{0,60}\bsem experiencia\b")),
)


def golpe(texto: str) -> str:
    """Motivo, ou ''. Frase que AVISA contra golpe ("nunca cobramos taxa") nao conta."""
    for frase in re.split(r"[.!?;]\s|[\n\r]+", texto):
        f = _norm(frase)
        if _ALERTA.search(f):
            continue
        for motivo, rx in _GOLPE:
            if rx.search(f):
                return motivo
    return ""


# ── Nota ─────────────────────────────────────────────────────────────────────

@dataclass
class Encaixe:
    nota: int | None                             # None: a pagina nao lista requisitos que eu reconheca
    tem: list[str] = field(default_factory=list)
    faltam: list[str] = field(default_factory=list)
    diferenciais: list[str] = field(default_factory=list)     # opcionais que ele nao tem
    motivo: str = ""
    fora: str = ""                               # fora do que ele procura



def mesma_cidade(local: str, cidades: list[str]) -> bool:
    t = _norm(local)
    return any(re.search(rf"\b{re.escape(_norm(c).split('/')[0].strip())}\b", t) for c in cidades if c.strip())


def calcular(vaga: dict, perfil, dele: set[str]) -> Encaixe:
    """70 pontos de requisitos, 15 de nivel, 15 de local. Tudo aparece no motivo."""
    pede, extra = vaga["requisitos"], vaga["desejaveis"]
    ok, falta = [r for r in pede if tem(r, dele)], [r for r in pede if not tem(r, dele)]
    e = Encaixe(None, ok, falta, [r for r in extra if not tem(r, dele)])

    ns = vaga["niveis"]
    if not ns or not perfil.niveis:
        p_nivel, d_nivel = 8, "nível não informado" if not ns else "seu nível não está no perfil"
    elif set(ns) & set(perfil.niveis):
        p_nivel, d_nivel = 15, f"nível {'/'.join(ns)} combina"
    else:
        p_nivel, d_nivel = 0, f"nível {'/'.join(ns)} fora do seu"
        e.fora = f"nível {'/'.join(ns)}"

    mod, local = vaga["modalidade"], vaga["local"]
    if mod and mod == "remoto" and "remoto" in perfil.modalidades:
        p_local, d_local = 15, "é remoto"
    elif local and perfil.cidades and mesma_cidade(local, perfil.cidades):
        p_local, d_local = 15, f"fica em {local}"
    elif not (perfil.cidades or perfil.modalidades) or not (mod or local):
        p_local, d_local = 8, "local não informado" if not (mod or local) else "seu local não está no perfil"
    elif mod == "remoto":
        p_local, d_local = 5, "é remoto, que não está no seu perfil"
    elif local and (perfil.cidades or "remoto" in perfil.modalidades):
        p_local, d_local = 0, f"{mod or 'local'} em {local}, longe do que o senhor procura"
        e.fora = e.fora or f"{mod or 'vaga'} em {local}"
    else:
        p_local, d_local = 8, f"{mod}, cidade não informada"
    if pede and dele:
        e.nota = round(70 * len(ok) / len(pede)) + p_nivel + p_local
        e.motivo = f"requisitos {len(ok)} de {len(pede)} ({round(70 * len(ok) / len(pede))}/70); {d_nivel} ({p_nivel}/15); {d_local} ({p_local}/15)"
    else:
        e.motivo = ("a página não lista tecnologias que eu reconheça" if not pede else "faltam as suas tecnologias no perfil") + f"; {d_nivel}; {d_local}"
    return e
