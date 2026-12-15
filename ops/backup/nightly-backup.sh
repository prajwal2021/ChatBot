#!/usr/bin/env bash
# Nightly backup of the TTU AI platform on tosmonline0001: the databases and data that can't be rebuilt.
#
#   databases   KB Curation, AgentScope, Numen        pg_dump -Fc, each checked with pg_restore --list
#   files       KB Curation's images and uploads, the chatbot traces and logs, each app's .env
#
# Left out on purpose: the Qdrant stores (rebuilt from KB Curation's published KB), Redis (sessions, 24 h), and other
# apps' databases (Compass's 33 GB scanner, RFI has its own backup container).
#
# Layout under $BACKUP_ROOT (default ~/backups, mode 700):
#   daily/YYYY-MM-DD/    kept 7 days
#   weekly/YYYY-MM-DD/   Sundays, kept 5 weeks   (hard links: no extra space)
#   monthly/YYYY-MM-DD/  the 1st, kept 6 months
#   last-status.json     what the last run did; backup.log  every run
#
# BACKUP_OFFSITE  optional rsync target (e.g. user@host:/path); the day's folder is copied there after the run.
#
# Install: copy to ~/bin/nightly-backup.sh and add to crontab:
#   30 3 * * * $HOME/bin/nightly-backup.sh >/dev/null 2>&1
# Restore a database: docker exec -i <container> pg_restore -U <user> -d <db> --clean --if-exists < daily/<day>/<db>.dump
set -uo pipefail
umask 077

ROOT="${BACKUP_ROOT:-$HOME/backups}"
DAY="$(date +%Y-%m-%d)"
DIR="$ROOT/daily/$DAY"
LOG="$ROOT/backup.log"
mkdir -p "$DIR" "$ROOT/weekly" "$ROOT/monthly"
chmod 700 "$ROOT"

exec 9>"$ROOT/.lock"
flock -n 9 || { echo "$(date -Is) another backup is running" >>"$LOG"; exit 1; }

errors=()
items=()
log() { echo "$(date -Is) $*" >>"$LOG"; }
size() { stat -c %s "$1" 2>/dev/null || echo 0; }

# one database: dump to .part, check it can be read back, then keep it
dump_db() {   # container database
  local c="$1" db="$2" out="$DIR/$2.dump"
  if ! docker exec "$c" sh -c "pg_dump -U \"\$POSTGRES_USER\" -Fc \"$db\"" >"$out.part" 2>>"$LOG"; then
    errors+=("$db: pg_dump failed"); rm -f "$out.part"; return
  fi
  if ! docker exec -i "$c" pg_restore --list <"$out.part" >/dev/null 2>>"$LOG"; then
    errors+=("$db: dump unreadable"); rm -f "$out.part"; return
  fi
  mv "$out.part" "$out"
  items+=("$db.dump $(size "$out")")
}

# a docker volume as a tar.gz, read-only, using an image that is already on the server
dump_volume() {   # volume name
  local v="$1" out="$DIR/$1.tar.gz"
  if docker run --rm -v "$v":/data:ro postgres:17-alpine tar -czf - -C /data . >"$out.part" 2>>"$LOG" && gzip -t "$out.part" 2>>"$LOG"; then
    mv "$out.part" "$out"; items+=("$v.tar.gz $(size "$out")")
  else
    errors+=("$v: volume archive failed"); rm -f "$out.part"
  fi
}

dump_files() {   # name path...
  local name="$1" out="$DIR/$1.tar.gz"; shift
  local have=()
  for p in "$@"; do [ -e "$p" ] && have+=("$p"); done
  if [ ${#have[@]} -eq 0 ]; then errors+=("$name: nothing found"); return; fi
  if tar -czf "$out.part" "${have[@]}" 2>>"$LOG"; then
    mv "$out.part" "$out"; items+=("$name.tar.gz $(size "$out")")
  else
    errors+=("$name: tar failed"); rm -f "$out.part"
  fi
}

log "start $DAY"
dump_db kb-curation-db-1 kb_curation
dump_db agentscope_db agentscope
dump_db numen-db-1 numen
dump_volume kb-curation_kb_data
dump_files chatbot-traces-logs /opt/chatbot/vectors/traces /opt/chatbot/vectors/logs
dump_files env-files /opt/chatbot/.env /opt/chatbot/vectors/.env /opt/chatbot/kb-curation/backend/.env /opt/agentscope/.env \
  "$HOME/numen/deploy/.env"

# weekly and monthly copies are hard links of today's files
[ "$(date +%u)" = 7 ] && cp -al "$DIR" "$ROOT/weekly/$DAY" 2>/dev/null
[ "$(date +%d)" = 01 ] && cp -al "$DIR" "$ROOT/monthly/$DAY" 2>/dev/null

prune() {   # folder keep
  ls -1d "$1"/????-??-?? 2>/dev/null | sort -r | tail -n +"$(($2 + 1))" | while read -r old; do rm -rf "$old"; done
}
prune "$ROOT/daily" 7
prune "$ROOT/weekly" 5
prune "$ROOT/monthly" 6

if [ -n "${BACKUP_OFFSITE:-}" ]; then
  rsync -a "$DIR" "$BACKUP_OFFSITE/" 2>>"$LOG" || errors+=("offsite copy failed")
fi

ok=true; [ ${#errors[@]} -gt 0 ] && ok=false
{
  printf '{"day": "%s", "finished": "%s", "ok": %s, "folder": "%s",\n "items": [' "$DAY" "$(date -Is)" "$ok" "$DIR"
  first=1; for i in "${items[@]}"; do [ $first = 1 ] || printf ', '; first=0; printf '{"file": "%s", "bytes": %s}' "${i% *}" "${i##* }"; done
  printf '],\n "errors": ['
  first=1; for e in "${errors[@]}"; do [ $first = 1 ] || printf ', '; first=0; printf '"%s"' "$e"; done
  printf ']}\n'
} >"$ROOT/last-status.json"
log "done ok=$ok items=${#items[@]} errors=${#errors[@]} ${errors[*]:-}"
$ok
