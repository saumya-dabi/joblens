#!/usr/bin/env bash
# Assemble the catalog preview's deploy folder (DR-032): this folder's api/ + vercel.json + requirements.txt, the
# joblens package, and the query embedding model (dereferenced: Vercel uploads files, not the HF cache's symlinks).
# Usage, from the repo root:  deploy/vercel/catalog-preview/build.sh OUT_DIR [MODELS_DIR]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:?usage: build.sh OUT_DIR [MODELS_DIR]}"
models="${2:-models}"
[ -d "$models/models--Qdrant--bge-small-en-v1.5-onnx-Q" ] || { echo "no bge-small model under $models (run joblens embed once)" >&2; exit 1; }
rm -rf "$out"; mkdir -p "$out"
cp -r "$here/api" "$here/vercel.json" "$here/requirements.txt" "$out/"
rsync -a --exclude '__pycache__' --exclude '*.pyc' joblens "$out/"
mkdir -p "$out/models"
cp -rL "$models/models--Qdrant--bge-small-en-v1.5-onnx-Q" "$out/models/"
find "$out/models" -name '*.lock' -delete
du -sh "$out" "$out/models"
