"""Que arquivo e este (pelo conteudo) e o que esta escrito nele.

Conteudo = {"paginas": [texto, ...], "tabelas": [...], "nota": aviso para o Senhor}
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

from extras._arquivos_soltos import ArquivoRuim, planilha
from services.ferramentas import _SEGREDO, _TEXTO

TEXTO = _TEXTO | {".tsv", ".jsx", ".tsx", ".java", ".c", ".h", ".cpp", ".cs", ".go", ".rs", ".php", ".rb", ".sh", ".bat", ".ps1",
                  ".kt", ".swift", ".xml", ".vue", ".rst"}
AUDIO = {".mp3", ".wav", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".flac", ".webm", ".weba", ".mp4"}
MAX_PAGINAS = 200
MAX_TEXTO = 200_000                              # o mesmo teto de base_pessoal.texto_de
MAX_PIXELS = 80_000_000
PAGINAS_OCR = 5
RUIM = "Não consegui abrir: o arquivo parece corrompido, senhor."
COM_SENHA = "Esse arquivo está protegido por senha. Salve uma cópia sem senha e me mande de novo, senhor."


def _env_int(nome: str, padrao: int) -> int:
    v = os.getenv(nome, "").strip()
    return int(v) if v.isdigit() and int(v) else padrao


# ── Tipo ─────────────────────────────────────────────────────────────────────

def tipo_de(p: Path, nome: str) -> str:
    """pdf | docx | xlsx | imagem | audio | csv | texto. ArquivoRuim explica a recusa."""
    ext = Path(nome).suffix.lower()
    if _SEGREDO.search(nome):
        raise ArquivoRuim("Esse arquivo parece guardar senha ou chave, então não vou ler, senhor.")
    with open(p, "rb") as f:
        ini = f.read(4096)
    if not ini:
        raise ArquivoRuim("Esse arquivo está vazio, senhor.")
    if b"%PDF-" in ini[:1024]:
        return "pdf"
    if ini[:4] == b"PK\x03\x04":
        return _tipo_office(p)
    if ini[:8] == bytes.fromhex("d0cf11e0a1b11ae1"):
        if "EncryptedPackage".encode("utf-16-le") in p.read_bytes():
            raise ArquivoRuim(COM_SENHA)
        raise ArquivoRuim("Esse é o formato antigo do Office. Salve como .docx ou .xlsx e me mande de novo, senhor.")
    if ini[:8] == b"\x89PNG\r\n\x1a\n" or ini[:3] == b"\xff\xd8\xff" or ini[:4] == b"GIF8" or \
            ini[:4] == b"RIFF" and ini[8:12] == b"WEBP" or ini[:2] == b"BM" and ext == ".bmp":
        return "imagem"
    if ini[4:8] == b"ftyp":
        if ini[8:12] in (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif"):
            raise ArquivoRuim("Não leio foto HEIC. No iPhone, escolha a foto pela Fototeca (ela vira JPG) ou mande um print, senhor.")
        if ini[8:11] == b"M4A" or ext in AUDIO:
            return "audio"
        raise ArquivoRuim("Vídeo eu ainda não leio, só áudio, senhor.")
    if ini[:4] == b"RIFF" and ini[8:12] == b"WAVE" or ini[:3] == b"ID3" or ini[:4] in (b"OggS", b"fLaC") or \
            ini[:4] == b"\x1a\x45\xdf\xa3" and ext in AUDIO or ini[0] == 0xFF and ini[1:2] and ini[1] & 0xE0 == 0xE0 and ext in AUDIO:
        return "audio"
    if ini[:2] == b"MZ" or ini[:4] == b"\x7fELF":
        raise ArquivoRuim("Isso é um programa, não um documento. Não vou abrir, senhor.")
    if ext in (".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp") or ext in AUDIO:
        raise ArquivoRuim(f"O nome diz {ext[1:].upper()}, mas o conteúdo não é. O arquivo parece corrompido, senhor.")
    if ext not in TEXTO:
        raise ArquivoRuim(f"Ainda não leio arquivo {ext or 'sem extensão'}. Leio PDF, Word, Excel, CSV, texto, foto e áudio, senhor.")
    if not _parece_texto(ini):
        raise ArquivoRuim(RUIM)
    return "csv" if ext in (".csv", ".tsv") else "texto"


def _tipo_office(p: Path) -> str:
    try:
        with zipfile.ZipFile(p) as z:
            partes = z.infolist()
            if any(i.flag_bits & 1 for i in partes):
                raise ArquivoRuim(COM_SENHA)
            if len(partes) > 5000 or sum(i.file_size for i in partes) > 300_000_000:
                raise ArquivoRuim("Esse arquivo fica grande demais depois de aberto; não vou ler, senhor.")
            nomes = {i.filename for i in partes}
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        raise ArquivoRuim(RUIM) from None
    if "word/document.xml" in nomes:
        return "docx"
    if "xl/workbook.xml" in nomes:
        return "xlsx"
    raise ArquivoRuim("Arquivo compactado eu não abro. Extraia e me mande o documento de dentro, senhor.")


def _parece_texto(b: bytes) -> bool:
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return True
    return b"\0" not in b and sum(c < 32 and c not in (9, 10, 12, 13, 27) for c in b) <= len(b) * 0.02


def decodificar(dados: bytes) -> str:
    """UTF-8, UTF-16 com marca ou, no CSV do Excel brasileiro, Windows-1252."""
    if dados[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return dados.decode("utf-16", "replace")
    try:
        return dados.decode("utf-8-sig")
    except UnicodeDecodeError:
        return dados.decode("cp1252", "replace")


# ── Ler ──────────────────────────────────────────────────────────────────────

def ler(p: Path, tipo: str) -> dict:
    try:
        return {"pdf": _pdf, "docx": _docx, "xlsx": _xlsx, "imagem": _imagem, "audio": _audio, "csv": _csv, "texto": _texto}[tipo](p)
    except (zipfile.BadZipFile, zlib.error, EOFError, KeyError, ValueError, IndexError, NotImplementedError, ET.ParseError):
        raise ArquivoRuim(RUIM) from None
    except subprocess.TimeoutExpired:
        raise ArquivoRuim("Esse arquivo demorou demais para abrir e eu parei, senhor.") from None


def _um(texto: str, vazio: str) -> dict:
    if not texto.strip():
        raise ArquivoRuim(vazio)
    nota = "É longo: li só o começo." if len(texto) >= MAX_TEXTO else ""
    return {"paginas": [texto[:MAX_TEXTO]], "tabelas": [], "nota": nota}


def _texto(p: Path) -> dict:
    with open(p, "rb") as f:
        return _um(decodificar(f.read(4 * MAX_TEXTO)), "Esse arquivo não tem texto, senhor.")


def _csv(p: Path) -> dict:
    texto = decodificar(p.read_bytes())
    tabelas = planilha.ler_csv(texto)
    if not tabelas:
        raise ArquivoRuim("Essa planilha está vazia, senhor.")
    return {"paginas": [], "tabelas": tabelas, "nota": _nota_tabelas(tabelas)}


def _xlsx(p: Path) -> dict:
    tabelas = planilha.ler_xlsx(p)
    if not any(t["linhas"] for t in tabelas):
        raise ArquivoRuim("Essa planilha está vazia, senhor.")
    return {"paginas": [], "tabelas": tabelas, "nota": _nota_tabelas(tabelas)}


def _nota_tabelas(tabelas: list[dict]) -> str:
    return f"É grande: li só as primeiras {planilha.fmt(planilha.MAX_LINHAS)} linhas." if any(t["cortada"] for t in tabelas) else ""


def _docx(p: Path) -> dict:
    from services.base_pessoal import texto_de
    with zipfile.ZipFile(p) as z:
        xml = planilha.ler_xml(z, "word/document.xml")
    if b"<![CDATA[" in xml:                      # o Word nunca escreve isso; "<<<<" ali travaria a leitura
        raise ArquivoRuim("Esse arquivo tem uma estrutura suspeita e não vou abrir, senhor.")
    ET.fromstring(xml)
    return _um(texto_de(p), "Esse documento não tem texto (talvez só imagens), senhor.")


def _pdf(p: Path) -> dict:
    from services.base_pessoal import texto_de
    if not shutil.which("pdftotext"):
        raise ArquivoRuim("Para ler PDF falta o pdftotext neste PC: sudo apt install poppler-utils, senhor.")
    texto = texto_de(p, MAX_PAGINAS)
    total, erro = _info_pdf(p)
    if not texto.strip():
        if "password" in erro.lower() or (b"/Encrypt" in p.read_bytes() and not total):
            raise ArquivoRuim(COM_SENHA)
        if erro and not total:
            raise ArquivoRuim(RUIM)
        return _pdf_digitalizado(p, total)
    paginas = [x.strip() for x in texto.split("\f")]
    while paginas and not paginas[-1]:
        paginas.pop()
    nota = f"É longo: li {len(paginas)} das {total} páginas." if total > len(paginas) and (
        len(texto) >= MAX_TEXTO or total > MAX_PAGINAS) else ""
    return {"paginas": paginas, "tabelas": [], "nota": nota, "total": total or len(paginas)}


def _info_pdf(p: Path) -> tuple[int, str]:
    """(paginas, erro) pelo pdfinfo, que vem junto do pdftotext."""
    try:
        r = subprocess.run(["pdfinfo", str(p)], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return 0, ""
    m = re.search(rb"Pages:\s+(\d+)", r.stdout)
    return (int(m.group(1)), "") if m else (0, r.stderr.decode("utf-8", "replace") or "sem páginas")


# ── Imagem ───────────────────────────────────────────────────────────────────

def _ocr(p: Path) -> str:
    """Texto da imagem pelo tesseract; '' se ele nao esta instalado."""
    if not shutil.which("tesseract"):
        return ""
    r = subprocess.run(["tesseract", "--list-langs"], capture_output=True, timeout=10)
    tem = (r.stdout + r.stderr).decode("utf-8", "replace").split()
    linguas = "+".join(x for x in ("por", "eng") if x in tem)
    r = subprocess.run(["tesseract", str(p), "stdout", *(["-l", linguas] if linguas else [])], capture_output=True, timeout=90)
    return r.stdout.decode("utf-8", "replace").replace("\f", "").strip()


def imagem_pronta(p: Path, destino: Path, lado: int) -> Path:
    """Copia em pe (a foto do celular vem deitada, com a rotacao anotada) e do tamanho certo."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return p
    try:
        with Image.open(p) as im:
            if im.width * im.height > MAX_PIXELS:
                raise ArquivoRuim("Essa imagem é grande demais, senhor.")
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((lado, lado))
            im.save(destino)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ArquivoRuim("Não consegui abrir: a imagem parece corrompida, senhor.") from None
    return destino


def _imagem(p: Path) -> dict:
    copia = p.with_name(p.stem + ".ocr.png")
    try:
        texto = _ocr(imagem_pronta(p, copia, 3000))
    finally:
        copia.unlink(missing_ok=True)
    nota = "" if shutil.which("tesseract") else "Para ler o texto de fotos falta o tesseract: sudo apt install tesseract-ocr tesseract-ocr-por."
    return {"paginas": [texto[:MAX_TEXTO]] if texto else [], "tabelas": [], "nota": nota}


def _pdf_digitalizado(p: Path, total: int) -> dict:
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        raise ArquivoRuim("Esse PDF é digitalizado (só imagem). Para ler falta o tesseract: "
                          "sudo apt install tesseract-ocr tesseract-ocr-por, senhor.")
    base = p.with_name(p.stem + ".pag")
    paginas = []
    try:
        subprocess.run(["pdftoppm", "-r", "200", "-scale-to", "2400", "-l", str(PAGINAS_OCR), "-gray", "-png", str(p), str(base)],
                       capture_output=True, timeout=90)
        paginas = [_ocr(f) for f in sorted(p.parent.glob(base.name + "-*.png"))]
    finally:
        for f in p.parent.glob(base.name + "-*.png"):
            f.unlink(missing_ok=True)
    if not any(paginas):
        raise ArquivoRuim("Esse PDF não tem texto que eu consiga ler, senhor.")
    nota = "É digitalizado: li o texto das imagens, pode haver erro." + (
        f" Li {len(paginas)} das {total} páginas." if total > len(paginas) else "")
    return {"paginas": paginas, "tabelas": [], "nota": nota, "total": total or len(paginas)}


# ── Audio ────────────────────────────────────────────────────────────────────

def _segundos(p: Path) -> float:
    """Duracao pelo cabecalho; 0 = ele nao diz (gravacao do navegador)."""
    try:
        import av
        with av.open(str(p)) as c:
            if not c.streams.audio:
                raise ArquivoRuim("Esse arquivo não tem som, senhor.")
            return (c.duration or 0) / 1_000_000
    except ImportError:
        return 0
    except (OSError, ValueError):                # av.error.* herda das duas
        raise ArquivoRuim("Não consegui abrir: o áudio parece corrompido, senhor.") from None


def _audio(p: Path) -> dict:
    limite = _env_int("JARVIS_ARQUIVO_AUDIO_MIN", 60)
    dur = _segundos(p)
    if dur > limite * 60:
        raise ArquivoRuim(f"Esse áudio tem {int(dur // 60)} minutos e eu leio até {limite}, senhor.")
    try:
        from voice_v2.stt_precise import transcrever
        # guardar=False: nao vira clipe de treino. Tirar ruido de audio longo gasta memoria demais.
        r = transcrever(p.read_bytes(), denoise=dur < 180, guardar=False)
    except ImportError:
        raise ArquivoRuim("Para ouvir áudio falta o Whisper (faster-whisper) neste PC, senhor.") from None
    except Exception:
        raise ArquivoRuim("Não consegui ouvir esse áudio, senhor.") from None
    if r.get("reason") == "stt_indisponivel":
        raise ArquivoRuim("O Whisper não está disponível agora para ouvir o áudio, senhor.")
    texto = (r.get("text") or "").strip()
    # os filtros sao de comando curto: "obrigado por assistir" no fim de uma aula nao e invencao
    if not texto or len(texto) < 200 and r.get("reason") in ("alucinacao", "eco_do_prompt", "sem_fala"):
        raise ArquivoRuim("Não ouvi fala nesse áudio, senhor.")
    nota = "" if r.get("accepted", True) else "O áudio está ruim: a transcrição pode ter erro."
    return {**_um(re.sub(r"(?<=[.!?]) (?=\S)", "\n", texto), RUIM), "nota": nota}
