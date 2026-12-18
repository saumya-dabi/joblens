#!/usr/bin/env bash
# Assemble the app deploy folder (DR-033): this folder's api/ + vercel.json + requirements.txt, the
# joblens package, its static files again under public/ (served by the CDN), and the query embedding model (dereferenced: Vercel uploads files, not the HF cache's symlinks).
# Usage, from the repo root:  deploy/vercel/app/build.sh OUT_DIR [MODELS_DIR]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:?usage: build.sh OUT_DIR [MODELS_DIR]}"
models="${2:-models}"
[ -d "$models/models--Qdrant--bge-small-en-v1.5-onnx-Q" ] || { echo "no bge-small model under $models (run joblens embed once)" >&2; exit 1; }
rm -rf "$out"; mkdir -p "$out"
cp -r "$here/api" "$here/vercel.json" "$here/requirements.txt" "$out/"
rsync -a --exclude '__pycache__' --exclude '*.pyc' joblens "$out/"
# DR-049: the analytics release tag (joblens.analytics._release) is the deployed commit, not "dev"
( git rev-parse --short HEAD 2>/dev/null || echo unknown ) | tr -d '\n' > "$out/joblens/RELEASE"
# Static files go to the CDN too (public/static): a page's CSS, JS, fonts and icons then never start a function, so a
# page view is one function call instead of about ten, most of them cold starts (measured 2026-12-05).
mkdir -p "$out/public"
cp -r joblens/web/static "$out/public/static"
mkdir -p "$out/models"
cp -rL "$models/models--Qdrant--bge-small-en-v1.5-onnx-Q" "$out/models/"
find "$out/models" -name '*.lock' -delete
du -sh "$out" "$out/models"
