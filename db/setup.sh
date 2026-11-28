#!/usr/bin/env bash
# Download public Pagila dataset (DVD rental store) -> auto-loaded by Docker on first start.
set -euo pipefail
BASE=https://raw.githubusercontent.com/devrimgunduz/pagila/master
cd "$(dirname "$0")/init"
curl -fsSL "$BASE/pagila-schema.sql" -o 01_schema.sql
curl -fsSL "$BASE/pagila-data.sql"   -o 02_data.sql
echo "Done. Now: docker compose up -d"
