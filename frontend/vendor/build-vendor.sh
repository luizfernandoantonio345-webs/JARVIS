#!/usr/bin/env bash
# Regera frontend/vendor/modules/ a partir das versoes fixadas em package.json.
# Requer Node 18+. node_modules fica fora do git.
#
#   cd frontend/vendor && ./build-vendor.sh
#
# Saida: ES modules com code splitting. three.js vira um chunk compartilhado,
# entao a pagina do globo e a do escritorio nao baixam o three duas vezes, e
# nada disso entra na carga inicial do app (so com import() sob demanda).
set -euo pipefail
cd "$(dirname "$0")"
npm ci --no-audit --no-fund
rm -rf modules
npx esbuild src/three.js src/globe.js src/rosto.js \
  --bundle --splitting --format=esm --minify --target=es2020 \
  --legal-comments=linked --chunk-names=chunk-[hash] \
  --outdir=modules
cp node_modules/three/LICENSE modules/LICENSE-three.txt
cp node_modules/globe.gl/LICENSE modules/LICENSE-globe.gl.txt
cp node_modules/satellite.js/LICENSE.md modules/LICENSE-satellite.js.txt
# textura escura da Terra (imagem da NASA, dominio publico, distribuida pelo
# three-globe): o globo nao depende de CDN em tempo de execucao
cp node_modules/three-globe/example/img/earth-dark.jpg modules/earth-dark.jpg
cp node_modules/three-globe/LICENSE modules/LICENSE-three-globe.txt
ls -la modules
