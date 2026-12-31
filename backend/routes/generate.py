"""O que a tela pede para gerar: codigo, testes, diagrama, explicacao, revisao e resumo."""
from __future__ import annotations

import json
import re
from pathlib import Path
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()

_LANG_EXTS = {
    'python': '.py', 'javascript': '.js', 'typescript': '.ts',
    'java': '.java', 'go': '.go', 'rust': '.rs', 'php': '.php',
    'ruby': '.rb', 'swift': '.swift', 'kotlin': '.kt', 'dart': '.dart',
    'c#': '.cs', 'csharp': '.cs', 'cpp': '.cpp', 'c': '.c',
    'shell': '.sh', 'bash': '.sh', 'powershell': '.ps1',
    'sql': '.sql', 'html': '.html', 'css': '.css', 'yaml': '.yaml',
}

_LANG_MAP_EXT = {v: k for k, v in _LANG_EXTS.items()}


def _call_llm(system: str, user: str, timeout: int = 180) -> str:
    """Geracao de codigo/documento: a instrucao vai como veio e a resposta
    pode ser longa (512 tokens cortava o codigo no meio)."""
    from ai.client import get_ai_client
    return get_ai_client().call([
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ], timeout=timeout, compactar=False, num_predict=2048)


def _detect_lang(code: str, hint: str = "") -> str:
    if hint:
        return hint.lower()
    if "def " in code and "import " in code:
        return "python"
    if "function " in code or "const " in code or "let " in code:
        return "javascript"
    if "public class" in code or "System.out" in code:
        return "java"
    if "func " in code and "package " in code:
        return "go"
    if "fn " in code and "let mut" in code:
        return "rust"
    return "python"


# ── Gerar código a partir de descrição ────────────────────────────────────
class GenerateCodeReq(BaseModel):
    description: str
    language: str = "python"
    framework: str = ""
    style: str = "clean"  # clean | minimal | documented | enterprise


@router.post("/code")
async def generate_code(req: GenerateCodeReq):
    lang_hint = f"Framework: {req.framework}. " if req.framework else ""
    sys_p = f"""Você é um engenheiro sênior. {lang_hint}
Gere código {req.language} de alta qualidade, estilo {req.style}.
Retorne APENAS o código funcional, sem explicações, sem markdown, sem blocos de código.
O código deve ser completo, bem estruturado e pronto para produção."""

    raw = _call_llm(sys_p, f"Implemente: {req.description}")

    # Strip markdown fences if LLM disobeyed
    raw = re.sub(r'```[\w]*\n?', '', raw).replace('```', '').strip()

    return {
        "voice_response": f"Código {req.language} gerado com sucesso, Senhor.",
        "display_type": "generated_code",
        "data": {
            "code": raw,
            "language": req.language,
            "description": req.description,
            "framework": req.framework,
        },
    }


# ── Gerar testes unitários ─────────────────────────────────────────────────
class GenerateTestsReq(BaseModel):
    code: str = ""
    file_path: str = ""
    language: str = ""
    framework: str = ""  # pytest | jest | junit | go test | etc.


@router.post("/tests")
async def generate_tests(req: GenerateTestsReq):
    code = req.code
    if not code and req.file_path:
        try:
            p = Path(req.file_path)
            if not p.exists():
                p = Path("backend") / req.file_path
            code = p.read_text(encoding="utf-8", errors="replace")[:4000]
        except Exception:
            return {"voice_response": "Não consegui ler o arquivo, Senhor.", "display_type": "text_result", "data": {}}

    if not code:
        return {"voice_response": "Forneça o código ou caminho do arquivo, Senhor.", "display_type": "text_result", "data": {}}

    lang = req.language or _detect_lang(code)
    fw_map = {"python": "pytest", "javascript": "jest", "typescript": "jest",
              "java": "junit", "go": "go test", "rust": "cargo test", "kotlin": "junit"}
    framework = req.framework or fw_map.get(lang, "xunit")

    sys_p = f"""Você é um especialista em testes de software ({framework}).
Gere uma suite de testes COMPLETA e PROFISSIONAL para o código fornecido.
Inclua: testes unitários, edge cases, erros esperados, mocks quando necessário.
Retorne APENAS o código de teste, sem markdown, pronto para executar."""

    raw = _call_llm(sys_p, f"Gere testes {framework} para:\n\n{code[:3000]}")
    raw = re.sub(r'```[\w]*\n?', '', raw).replace('```', '').strip()

    return {
        "voice_response": f"Suite de testes {framework} gerada, Senhor. Pronto para executar.",
        "display_type": "generated_code",
        "data": {
            "code": raw,
            "language": lang,
            "framework": framework,
            "type": "tests",
        },
    }


# ── Gerar diagrama Mermaid ─────────────────────────────────────────────────
class GenerateDiagramReq(BaseModel):
    description: str
    type: str = "auto"  # flowchart | sequence | class | erd | gantt | mindmap | auto


@router.post("/diagram")
async def generate_diagram(req: GenerateDiagramReq):
    dtype = req.type
    if dtype == "auto":
        d = req.description.lower()
        if any(w in d for w in ["fluxo", "processo", "flow", "etapas"]):
            dtype = "flowchart"
        elif any(w in d for w in ["classe", "class", "herança", "objeto"]):
            dtype = "classDiagram"
        elif any(w in d for w in ["sequência", "api", "request", "response", "chamada"]):
            dtype = "sequenceDiagram"
        elif any(w in d for w in ["banco", "tabela", "entidade", "erd", "database", "schema"]):
            dtype = "erDiagram"
        elif any(w in d for w in ["gantt", "cronograma", "prazo", "sprint"]):
            dtype = "gantt"
        elif any(w in d for w in ["mente", "mapa", "mind"]):
            dtype = "mindmap"
        else:
            dtype = "flowchart"

    sys_p = f"""Você é um especialista em diagramas Mermaid.
Gere um diagrama {dtype} COMPLETO e PROFISSIONAL para o que foi descrito.
Retorne APENAS o código Mermaid válido, sem markdown fences, sem explicações.
O diagrama deve começar com '{dtype}' e ser completamente funcional."""

    raw = _call_llm(sys_p, f"Crie diagrama Mermaid para: {req.description}")
    raw = re.sub(r'```(?:mermaid)?\n?', '', raw).replace('```', '').strip()

    # Ensure starts with diagram type
    if not raw.startswith(dtype) and not any(raw.startswith(t) for t in ["flowchart", "sequenceDiagram", "classDiagram", "erDiagram", "gantt", "mindmap"]):
        raw = f"{dtype} TD\n{raw}"

    return {
        "voice_response": f"Diagrama {dtype} gerado com sucesso, Senhor. Renderizando no painel.",
        "display_type": "mermaid_diagram",
        "data": {
            "mermaid": raw,
            "type": dtype,
            "description": req.description,
        },
    }


# ── Explicar conceito / código ────────────────────────────────────────────
class ExplainReq(BaseModel):
    topic: str = ""
    code: str = ""
    level: str = "intermediate"  # beginner | intermediate | senior | expert
    language: str = "pt-BR"


@router.post("/explain")
async def explain_concept(req: ExplainReq):
    content = req.code if req.code else req.topic
    if not content:
        return {"voice_response": "Especifique o que quer explicado, Senhor.", "display_type": "text_result", "data": {}}

    is_code = bool(req.code)
    level_map = {
        "beginner": "Explique como se fosse para alguém que nunca programou. Use analogias simples.",
        "intermediate": "Explique para um desenvolvedor júnior. Balance teoria e prática.",
        "senior": "Explique para um sênior. Foque em trade-offs, performance e arquitetura.",
        "expert": "Explique em nível de especialista. Detalhes de implementação, edge cases, internos do sistema.",
    }

    sys_p = f"""Você é um professor de tecnologia sênior e mentor excepcional.
{level_map.get(req.level, level_map['intermediate'])}
Retorne JSON: {{"summary": "<1-2 frases>", "explanation": "<explicação principal>", "key_concepts": ["<conceito 1>", ...], "examples": ["<exemplo 1>", ...], "common_mistakes": ["<erro comum>", ...], "further_reading": ["<recurso 1>", ...]}}
Responda em {req.language}. Sem markdown, JSON válido."""

    user_msg = f"Explique {'este código' if is_code else 'este conceito'}: {content[:2000]}"
    raw = _call_llm(sys_p, user_msg)
    raw = re.sub(r'```[\w]*\n?', '', raw).replace('```', '').strip()

    try:
        data = json.loads(raw)
    except Exception:
        data = {"summary": content[:100], "explanation": raw[:500], "key_concepts": [], "examples": [], "common_mistakes": [], "further_reading": []}

    summary = data.get("summary", "")
    return {
        "voice_response": f"Explicação pronta, Senhor. {summary[:120]}",
        "display_type": "explanation",
        "data": {**data, "level": req.level, "type": "code_explanation" if is_code else "concept_explanation"},
    }


# ── Code review ───────────────────────────────────────────────────────────
class ReviewReq(BaseModel):
    code: str
    language: str = ""
    pr_context: str = ""  # descrição do PR / contexto da mudança
    focus: list[str] = []  # ["security", "performance", "readability", "testing"]


@router.post("/review")
async def code_review(req: ReviewReq):
    lang = req.language or _detect_lang(req.code)
    focus_hint = f"Foco especial em: {', '.join(req.focus)}." if req.focus else ""
    pr_hint = f"Contexto do PR: {req.pr_context}." if req.pr_context else ""

    sys_p = f"""Você é um tech lead sênior fazendo code review rigoroso.
{focus_hint} {pr_hint}
Revise como se fosse aprovar/rejeitar um PR em produção de alto impacto.
Retorne JSON: {{"verdict": "approve|request_changes|needs_discussion", "score": <0-100>, "blocking_issues": [{{"line": <n>, "severity": "critical|major|minor", "issue": "<problema>", "suggestion": "<sugestão>"}}], "non_blocking": [{{"type": "style|optimization|readability", "note": "<nota>"}}], "praise": ["<ponto positivo>"], "overall_feedback": "<parágrafo de feedback geral>"}}
Sem markdown, JSON válido."""

    raw = _call_llm(sys_p, f"Revise este {lang}:\n\n{req.code[:3000]}")
    raw = re.sub(r'```[\w]*\n?', '', raw).replace('```', '').strip()

    try:
        data = json.loads(raw)
    except Exception:
        data = {"verdict": "needs_discussion", "score": 70, "blocking_issues": [], "non_blocking": [], "praise": [], "overall_feedback": raw[:300]}

    verdict = data.get("verdict", "needs_discussion")
    score = data.get("score", 0)
    blocking = len(data.get("blocking_issues", []))
    verdict_voice = {"approve": "APROVADO", "request_changes": "SOLICITA MUDANÇAS", "needs_discussion": "PRECISA DISCUSSÃO"}.get(verdict, verdict)

    return {
        "voice_response": f"Code review concluído, Senhor. Veredicto: {verdict_voice}. Score: {score}/100. {blocking} issue{'s' if blocking != 1 else ''} bloqueante{'s' if blocking != 1 else ''}.",
        "display_type": "code_review",
        "data": {**data, "language": lang, "type": "review"},
    }


# ── Resumir texto / código / documento ────────────────────────────────────
class SummarizeReq(BaseModel):
    text: str = ""
    file_path: str = ""
    length: str = "medium"  # brief | medium | detailed
    format: str = "bullets"  # bullets | paragraph | structured


@router.post("/summarize")
async def summarize_text(req: SummarizeReq):
    content = req.text
    if not content and req.file_path:
        try:
            p = Path(req.file_path)
            if not p.exists():
                p = Path("backend") / req.file_path
            content = p.read_text(encoding="utf-8", errors="replace")[:6000]
        except Exception:
            pass

    if not content:
        return {"voice_response": "Forneça texto ou caminho para resumir, Senhor.", "display_type": "text_result", "data": {}}

    length_map = {
        "brief": "Máximo 3 bullet points ou 2 frases. Extremamente conciso.",
        "medium": "5-8 bullet points ou 1 parágrafo. Balance detail e brevidade.",
        "detailed": "10+ pontos ou 3 parágrafos. Capture todos os pontos importantes.",
    }

    format_map = {
        "bullets": "Formato: lista de bullet points com •",
        "paragraph": "Formato: parágrafos contínuos",
        "structured": "Formato: JSON com {\"tldr\": \"...\", \"key_points\": [...], \"action_items\": [...], \"conclusion\": \"...\"}",
    }

    sys_p = f"""Você é um especialista em síntese de informação.
{length_map.get(req.length, length_map['medium'])}
{format_map.get(req.format, format_map['bullets'])}
{'Retorne apenas o JSON, sem markdown.' if req.format == 'structured' else 'Retorne apenas o resumo, sem prefixos ou explicações.'}"""

    raw = _call_llm(sys_p, f"Resuma:\n\n{content[:5000]}")

    if req.format == "structured":
        raw_clean = re.sub(r'```[\w]*\n?', '', raw).replace('```', '').strip()
        try:
            data = json.loads(raw_clean)
        except Exception:
            data = {"tldr": raw_clean[:150], "key_points": [raw_clean], "action_items": [], "conclusion": ""}
        return {
            "voice_response": f"Resumo estruturado pronto, Senhor. {data.get('tldr', '')[:120]}",
            "display_type": "structured_summary",
            "data": {**data, "format": req.format, "length": req.length},
        }

    return {
        "voice_response": f"Resumo pronto, Senhor. {raw[:120]}{'…' if len(raw) > 120 else ''}",
        "display_type": "text_result",
        "data": {"summary": raw, "format": req.format, "length": req.length, "original_length": len(content)},
    }
