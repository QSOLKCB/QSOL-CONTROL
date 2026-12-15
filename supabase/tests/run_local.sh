#!/usr/bin/env bash
# Start a disposable loopback-only instance. Never use the hosted database.
set -eu
cd "$(dirname "$0")"
if ! command -v initdb >/dev/null; then
    export PATH="$(pg_config --bindir):$PATH"
fi
umask 077
temp=$(mktemp -d)
export PGHOST=127.0.0.1 PGDATA="$temp/data" PGDATABASE=postgres PGUSER=postgres
unset PGSERVICE PGHOSTADDR
PGPORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
export PGPORT
PGPASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe())')
export PGPASSWORD
printf '%s\n' "$PGPASSWORD" > "$temp/pass"
initdb --username=postgres --no-locale --encoding=UTF8 --auth=scram-sha-256 --pwfile="$temp/pass" > /dev/null
pg_ctl -l "$temp/postgres.log" -o "-c unix_socket_directories='' -c listen_addresses=127.0.0.1 -p $PGPORT" -w start
cleanup() {
    pg_ctl -m fast -w stop
    rm -rf -- "$temp"
}
trap cleanup EXIT
psql -X -v ON_ERROR_STOP=1 -f local.sql
