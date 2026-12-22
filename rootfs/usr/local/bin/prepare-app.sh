#!/bin/bash
# Runs on every boot, before Immich and its services: picks the storage paths, prepares the database, and passes the
# settings that depend on this instance to the services through s6's container environment.
set -euo pipefail

log() { echo "[prepare-app] $*"; }

data_dir="${OPENHOST_APP_DATA_DIR:?}"
archive_dir="${OPENHOST_APP_ARCHIVE_DIR:?}"
temp_dir="${OPENHOST_APP_TEMP_DIR:?}"
pg_dir="$data_dir/postgres-19"
pg_bin=/usr/lib/postgresql/19/bin
router_url="${OPENHOST_ROUTER_PUBLIC_URL:-https://}"
public_url="${router_url%%://*}://${OPENHOST_APP_NAME:?}.${OPENHOST_ZONE_DOMAIN:?}"

setting() { printf '%s' "$2" > "/run/s6/container_environment/$1"; }

if [[ -e "$data_dir/postgres" || -e "$data_dir/photos" ]]; then
    log "FATAL: $data_dir holds data from a version of this app before 1.0.0, which this version can't read."
    log "Nothing was changed. Move the files somewhere safe or delete them, then start the app again."
    exit 1
fi

media_dir="$archive_dir/photos"
mkdir -p "$media_dir" "$temp_dir/ml-models" "$temp_dir/cache"
install -d -o valkey -g valkey "$temp_dir/valkey"
chown -R valkey:valkey "$temp_dir/valkey"
# Immich's /cache holds data it can download again.
rm -rf /cache
ln -s "$temp_dir/cache" /cache

setting IMMICH_MEDIA_LOCATION "$media_dir"
setting MACHINE_LEARNING_CACHE_FOLDER "$temp_dir/ml-models"
setting PUBLIC_URL "$public_url"
setting IMMICH_CONFIG_SERVER_EXTERNAL_DOMAIN "$public_url"
# Shared by Immich and the OIDC bridge, new on every boot and never written to the app's storage.
setting IMMICH_CONFIG_OAUTH_CLIENT_SECRET "$(head -c 32 /dev/urandom | base64 | tr -d '\n=+/')"
setting VALKEY_DATA_DIR "$temp_dir/valkey"
setting POSTGRES_DATA_DIR "$pg_dir"
log "url: $public_url, photos: $media_dir"

install -d -o postgres -g postgres /var/run/postgresql
if [[ ! -s "$pg_dir/PG_VERSION" ]]; then
    log "creating the database"
    # Built in a temporary folder and renamed when complete, so an interrupted first start begins again.
    rm -rf "$pg_dir.tmp"
    install -d -o postgres -g postgres -m 700 "$pg_dir.tmp"
    cd /tmp
    s6-setuidgid postgres "$pg_bin/initdb" -D "$pg_dir.tmp" --auth=trust --encoding=UTF8 --no-locale > /dev/null
    # Superuser, because Immich creates its extensions and dumps the whole server for its backups.
    s6-setuidgid postgres "$pg_bin/postgres" --single -D "$pg_dir.tmp" postgres > /dev/null <<'SQL'
CREATE ROLE immich LOGIN SUPERUSER
CREATE DATABASE immich OWNER immich
SQL
    mv -T "$pg_dir.tmp" "$pg_dir"
fi
chown -R postgres:postgres "$pg_dir"
install -o postgres -g postgres -m 600 /usr/local/lib/cloudinabottle/{postgresql,pg_hba}.conf "$pg_dir/"
