#!/bin/bash
# Runs on every boot, before Immich and its services: picks the storage paths, prepares the database, and passes the
# settings that depend on this instance to the services through s6's container environment.
set -euo pipefail

log() { echo "[prepare-app] $*"; }

data_dir="${OPENHOST_APP_DATA_DIR:?}"
archive_dir="${OPENHOST_APP_ARCHIVE_DIR:?}"
temp_dir="${OPENHOST_APP_TEMP_DIR:?}"
router_url="${OPENHOST_ROUTER_PUBLIC_URL:-https://}"
public_url="${router_url%%://*}://${OPENHOST_APP_NAME:?}.${OPENHOST_ZONE_DOMAIN:?}"

setting() { printf '%s' "$2" > "/run/s6/container_environment/$1"; }

# Versions before 1.0.0 kept photos in app data. Those installs stay there; new ones use the archive tier.
if [[ -d "$data_dir/photos" ]]; then
    media_dir="$data_dir/photos"
else
    media_dir="$archive_dir/photos"
fi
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
setting POSTGRES_DATA_DIR "$data_dir/postgres-19"
log "url: $public_url, photos: $media_dir"

# Left by versions before 1.0.0: an OIDC signing key, a config file with a fixed client secret, an unused folder.
rm -f "$data_dir/oidc/signing-key.pem" "$data_dir/config/system.json"
rmdir "$data_dir/oidc" "$data_dir/config" "$data_dir/secrets" 2>/dev/null || true

/usr/local/bin/prepare-postgres.sh "$data_dir"
