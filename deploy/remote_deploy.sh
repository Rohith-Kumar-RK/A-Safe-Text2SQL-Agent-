#!/usr/bin/env bash
# Runs ON THE SERVER, from ~/text2sql.  Usage:  APP_IMAGE=ghcr.io/owner/text2sql-agent:<sha> bash remote_deploy.sh
# Pulls the new image, restarts, waits for health, and rolls back to the last good image if it fails.
set -euo pipefail
cd "$(dirname "$0")"

: "${APP_IMAGE:?APP_IMAGE is required}"
COMPOSE="docker compose -f docker-compose.prod.yml"

set_image() {  # write APP_IMAGE into .env (keeps every other line)
  { grep -v '^APP_IMAGE=' .env || true; echo "APP_IMAGE=$1"; } > .env.tmp
  mv .env.tmp .env
  chmod 600 .env
}

# first deploy only: fetch the public Pagila SQL files (the Postgres volume loads them once)
if [ ! -f db/init/01_schema.sql ]; then
  echo ">> first deploy: downloading Pagila"
  bash db/setup.sh
fi

PREV=""
[ -f .last_good_image ] && PREV="$(cat .last_good_image)"

echo ">> deploying $APP_IMAGE (previous good: ${PREV:-none})"
set_image "$APP_IMAGE"
$COMPOSE pull app
$COMPOSE up -d --remove-orphans

echo ">> waiting for the app to report healthy"
for _ in $(seq 1 40); do
  status="$(docker inspect -f '{{.State.Health.Status}}' text2sql-app 2>/dev/null || echo starting)"
  if [ "$status" = "healthy" ]; then
    echo "$APP_IMAGE" > .last_good_image
    docker image prune -f >/dev/null
    echo ">> deploy OK"
    exit 0
  fi
  sleep 5
done

echo ">> deploy FAILED (status: $status). Last app logs:"
$COMPOSE logs --tail 60 app || true
if [ -n "$PREV" ]; then
  echo ">> rolling back to $PREV"
  set_image "$PREV"
  $COMPOSE up -d --remove-orphans
fi
exit 1
