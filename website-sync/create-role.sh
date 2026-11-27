#!/bin/bash
#
# Creates psells_website, the role the website sync reads the business
# database as, or brings it up to date, in the running stack:
#
#     website-sync/create-role.sh
#
# Runs website-sync/role.sql as the database's owner, then lets the role log
# in with the password PSELLS_WEBSITE_PASSWORD: from the environment if it is
# set there, as for the sample stack's invented one, or else from .env. It
# reaches psql through the environment of the one command that needs it, read
# inside the container with \getenv, so it is never on a command line, in a
# file the container can read afterwards, or printed. Safe to run again; a
# changed password in .env replaces the old one. Run it again after any
# migration that makes products_view again, which drops the role's grants on
# it.
#
# For another project, such as the sample stack, set COMPOSE_PROJECT_NAME:
#
#     COMPOSE_PROJECT_NAME=psells-sample website-sync/create-role.sh

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

password="${PSELLS_WEBSITE_PASSWORD:-}"
if [ -z "$password" ] && [ -f "$PROJECT_DIR/.env" ]; then
    password=$(sed -n 's/^PSELLS_WEBSITE_PASSWORD=//p' "$PROJECT_DIR/.env")
fi
if [ -z "$password" ]; then
    cat >&2 <<'MESSAGE'
No PSELLS_WEBSITE_PASSWORD in .env. Add one:
    printf 'PSELLS_WEBSITE_PASSWORD=%s\n' "$(openssl rand -hex 24)" >> .env
MESSAGE
    exit 1
fi

{
    cat "$PROJECT_DIR/website-sync/role.sql"
    echo '\getenv website_password PSELLS_WEBSITE_PASSWORD'
    echo "ALTER ROLE psells_website LOGIN PASSWORD :'website_password';"
} | PSELLS_WEBSITE_PASSWORD="$password" docker compose --project-directory "$PROJECT_DIR" \
    exec -T -e PSELLS_WEBSITE_PASSWORD db \
    sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'

echo "psells_website can read the website columns of products_view and photos, and write website_sync_status, and nothing else"
