#!/bin/sh
# ==============================================================================
# scripts/backup.prod.sh — Backup de Producción PostgreSQL (Fase 2 · VPS)
# ==============================================================================
# - Ejecutado dentro del contenedor `backup` (postgres:15-alpine).
# - NO modifica scripts/backup.sh (entorno local).
# - Genera dump comprimido custom (`pg_dump -Fc`) y valida integridad con
#   `pg_restore --list` inmediatamente después.
# - Nota Neo4j Community: `CALL dbms.backup()` es exclusivo de Neo4j Enterprise.
#   Para respaldar Neo4j Community en VPS usar cron en host con parada breve:
#     docker compose -f docker-compose.prod.yml stop neo4j
#     docker run --rm -v kognitoai_neo4j_data:/data -v kognitoai_backups_data:/backups \
#       neo4j:5.15-community neo4j-admin database dump neo4j --to-path=/backups
#     docker compose -f docker-compose.prod.yml start neo4j
# ==============================================================================
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
DATE="$(date +"%Y-%m-%d_%H-%M-%S")"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
PG_HOST="${POSTGRES_HOST:-db}"

log() {
    echo "[$(date +'%Y-%m-%d %H:%M:%S')] $*"
}

mkdir -p "$BACKUP_DIR"

DUMP_FILE="${BACKUP_DIR}/postgres_${DATE}.dump"
GLOBALS_FILE="${BACKUP_DIR}/globals_${DATE}.sql"

log "Iniciando backup de PostgreSQL (${POSTGRES_DB} en ${PG_HOST})..."

if pg_dump -U "$POSTGRES_USER" -h "$PG_HOST" -d "$POSTGRES_DB" -Fc -Z 6 -f "$DUMP_FILE"; then
    if pg_restore --list "$DUMP_FILE" >/dev/null 2>&1; then
        log "OK: ${DUMP_FILE} verificado ($(du -h "$DUMP_FILE" | cut -f1))"
    else
        log "ERROR: ${DUMP_FILE} falló validación pg_restore --list; eliminando archivo corrupto."
        rm -f "$DUMP_FILE"
        exit 1
    fi
else
    log "ERROR: pg_dump falló para ${POSTGRES_DB}"
    rm -f "$DUMP_FILE"
    exit 1
fi

if pg_dumpall -U "$POSTGRES_USER" -h "$PG_HOST" --globals-only > "$GLOBALS_FILE"; then
    log "OK: ${GLOBALS_FILE} ($(du -h "$GLOBALS_FILE" | cut -f1))"
else
    log "WARN: pg_dumpall --globals-only falló"
    rm -f "$GLOBALS_FILE"
fi

log "Aplicando rotación (> ${RETENTION_DAYS} días)..."
find "$BACKUP_DIR" -maxdepth 1 -type f \( -name "postgres_*.dump" -o -name "globals_*.sql" \) -mtime "+${RETENTION_DAYS}" -delete

COUNT="$(find "$BACKUP_DIR" -maxdepth 1 -type f | wc -l)"
log "Backup finalizado. Archivos en ${BACKUP_DIR}: ${COUNT}"
