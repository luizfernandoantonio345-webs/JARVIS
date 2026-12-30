"""Partes do extra `navegador`: leitura segura, precos, paginas e formularios."""
import unicodedata


def liso(texto: str) -> str:
    """Minusculo e sem acento, mas do MESMO tamanho: a posicao vale no texto original."""
    return "".join((unicodedata.normalize("NFKD", c)[0].lower() or c)[:1] for c in texto)
