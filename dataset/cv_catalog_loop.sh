#!/bin/zsh
# Incremental CV over the catalog/shelf universe while images download.
# Each pass: rebuild the manifest from images on disk, run the stage-cached
# vision pipeline (already-processed images are cache hits, only new ones
# cost inference). Exits after one final pass once both the sitemap harvest
# and the image pull report complete. STOP file halts between passes.
set -u
cd "$(dirname "$0")/.."

while true; do
  [ -f dataset/STOP ] && { echo "STOP file — exiting CV loop"; exit 1; }
  # capture completion BEFORE building the manifest: if everything was
  # already complete when this pass's manifest was built, the pass is final
  final=no
  if grep -q complete dataset/pull_catalog_images_status.txt 2>/dev/null \
     && grep -q complete dataset/shelf_status.txt 2>/dev/null; then
    final=yes
  fi
  .venv-vision/bin/python dataset/build_catalog_manifest.py
  .venv-vision/bin/python -m vision.cli run \
      --manifest dataset/out/cv_manifest_catalog.jsonl \
      --out vision_data/rows/rows_catalog.parquet
  if [ "$final" = yes ]; then
    echo "harvest+pull complete and final CV pass done"
    break
  fi
  sleep 120
done
