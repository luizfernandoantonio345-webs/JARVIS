#!/usr/bin/env python3
"""Gera o .vsix da extensão sem precisar do npm/vsce.

    python3 vscode-extension/empacotar.py
    code --install-extension vscode-extension/jarvis-vscode-<versão>.vsix

Um .vsix é um zip com o manifesto do VSIX e os arquivos dentro de extension/.
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

RAIZ = Path(__file__).resolve().parent
ARQUIVOS = ["package.json", "extension.js", "jarvis-api.js", "README.md",
            "media/chat.js", "media/chat.css", "media/jarvis.svg"]

TIPOS = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension=".json" ContentType="application/json"/>
<Default Extension=".js" ContentType="application/javascript"/>
<Default Extension=".css" ContentType="text/css"/>
<Default Extension=".svg" ContentType="image/svg+xml"/>
<Default Extension=".md" ContentType="text/markdown"/>
<Default Extension=".vsixmanifest" ContentType="text/xml"/>
</Types>
"""


def manifesto(pkg: dict) -> str:
    e = lambda k: escape(str(pkg.get(k, "")), {'"': "&quot;"})  # noqa: E731
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id="{e('name')}" Version="{e('version')}" Publisher="{e('publisher')}"/>
    <DisplayName>{e('displayName')}</DisplayName>
    <Description xml:space="preserve">{e('description')}</Description>
    <Tags></Tags>
    <Categories>{escape(",".join(pkg.get("categories", [])))}</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{escape(pkg['engines']['vscode'])}"/>
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace"/>
    </Properties>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code"/>
  </Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true"/>
  </Assets>
</PackageManifest>
"""


def main() -> Path:
    pkg = json.loads((RAIZ / "package.json").read_text(encoding="utf-8"))
    saida = RAIZ / f"{pkg['name']}-{pkg['version']}.vsix"
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", TIPOS)
        z.writestr("extension.vsixmanifest", manifesto(pkg))
        for rel in ARQUIVOS:
            z.write(RAIZ / rel, f"extension/{rel}")
    print(saida)
    return saida


if __name__ == "__main__":
    main()
