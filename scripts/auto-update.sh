#!/usr/bin/env bash
#
# Atualiza a stack quando uma nova imagem é publicada no GHCR.
#
# Substitui o watchtower, cuja imagem (1.7.1, de 2023) negocia a API Docker
# 1.25 e é recusada por daemons novos (Docker 29 exige no mínimo 1.44).
#
# Crontab sugerido (de 5 em 5 minutos):
#   */5 * * * * /mnt/dockerfiles/financeiro/scripts/auto-update.sh >> /var/log/financeiro-auto-update.log 2>&1
#
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-/mnt/dockerfiles/financeiro}"
IMAGE="${IMAGE:-ghcr.io/rogeriothe/financeiro:latest}"
SERVICES="${SERVICES:-web telegram-bot}"
HEALTH_URL="${HEALTH_URL:-http://localhost:8000/login/}"
LOCK_FILE="${LOCK_FILE:-/tmp/financeiro-auto-update.lock}"
HEALTH_RETRIES="${HEALTH_RETRIES:-30}"
HEALTH_DELAY="${HEALTH_DELAY:-3}"

log() {
    printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

# Uma execução por vez: o cron dispara a cada 5 min e um deploy pode passar disso.
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    log "outra execução em andamento; saindo."
    exit 0
fi

cd "$PROJECT_DIR"

image_id() {
    docker image inspect "$IMAGE" --format '{{.Id}}' 2>/dev/null || echo "none"
}

before="$(image_id)"
# shellcheck disable=SC2086
docker compose pull --quiet $SERVICES
after="$(image_id)"

if [ "$before" = "$after" ]; then
    exit 0
fi

log "imagem nova detectada: ${before} -> ${after}"

# As migrations rodam num container descartável, com a imagem nova, antes de
# trocar os containers em serviço: assim o banco nunca fica atrás do código.
log "aplicando migrations..."
docker compose run --rm web uv run python src/manage.py migrate --noinput

log "recriando containers..."
# shellcheck disable=SC2086
docker compose up -d $SERVICES

healthy=0
for _ in $(seq 1 "$HEALTH_RETRIES"); do
    code="$(curl -s -o /dev/null -w '%{http_code}' "$HEALTH_URL" || true)"
    if [ "$code" = "200" ]; then
        healthy=1
        break
    fi
    sleep "$HEALTH_DELAY"
done

if [ "$healthy" -ne 1 ]; then
    # O nginx resolve o upstream por request (resolver + variável no proxy_pass),
    # então isto não deveria acontecer. Se acontecer, reiniciar destrava.
    log "AVISO: sem resposta 200 após o deploy; reiniciando o nginx."
    docker compose restart nginx
    for _ in $(seq 1 "$HEALTH_RETRIES"); do
        code="$(curl -s -o /dev/null -w '%{http_code}' "$HEALTH_URL" || true)"
        if [ "$code" = "200" ]; then
            healthy=1
            break
        fi
        sleep "$HEALTH_DELAY"
    done
fi

if [ "$healthy" -ne 1 ]; then
    log "ERRO: aplicação não respondeu 200 em ${HEALTH_URL} (último código: ${code:-vazio})."
    exit 1
fi

docker image prune -f >/dev/null
log "deploy concluído."
