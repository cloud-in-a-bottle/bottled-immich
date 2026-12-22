#!/bin/bash
# Creates the Postgres 19 database in <data dir>/postgres-19, or upgrades the Postgres 14 one that app versions before
# 1.0.0 kept in <data dir>/postgres. The new database is built in a .tmp folder and renamed when complete, so an
# interrupted run starts over from the original, which only loses its vector indexes (Immich rebuilds those).
set -euo pipefail

log() { echo "[prepare-postgres] $*"; }

data_dir="$1"
new="$data_dir/postgres-19"
staged="$new.tmp"
old="$data_dir/postgres"
old_bin=/usr/lib/postgresql/14/bin
new_bin=/usr/lib/postgresql/19/bin
work=/tmp/prepare-postgres

as_postgres() { (cd "$work" && s6-setuidgid postgres "$@"); }

init_cluster() {
    install -d -o postgres -g postgres -m 700 "$staged"
    # Same encoding, locale and checksums as the Postgres 14 clusters, which pg_upgrade requires.
    as_postgres "$new_bin/initdb" -D "$staged" --auth=trust --data-checksums --encoding=UTF8 --no-locale > /dev/null
}

create_database() {
    as_postgres "$new_bin/pg_ctl" -D "$staged" -w -l "$work/new.log" -o "-k $work -c listen_addresses=" start > /dev/null
    # Superuser, because Immich creates its extensions and dumps the whole server for its backups.
    as_postgres psql -X -q -h "$work" -d postgres -v ON_ERROR_STOP=1 \
        -c "CREATE ROLE immich LOGIN SUPERUSER" -c "CREATE DATABASE immich OWNER immich"
    as_postgres "$new_bin/pg_ctl" -D "$staged" -w -m fast stop > /dev/null
}

# Follows major-upgrade.sh in Immich's postgres image (github.com/immich-app/base-images): vector indexes can't be
# carried across, so their extensions are dropped and Immich rebuilds the indexes when it starts.
upgrade_from_14() {
    local options="-c shared_preload_libraries=vchord.so" database
    chown -R postgres:postgres "$old"
    rm -f "$old/postmaster.pid"
    as_postgres "$old_bin/pg_ctl" -D "$old" -w -l "$work/old.log" -o "-k $work -c listen_addresses= $options" start \
        > /dev/null || { cat "$work/old.log"; return 1; }
    for database in $(as_postgres psql -X -At -h "$work" -d postgres \
        -c "SELECT datname FROM pg_database WHERE datallowconn"); do
        as_postgres psql -X -q -h "$work" -d "$database" -v ON_ERROR_STOP=1 \
            -c "DROP EXTENSION IF EXISTS vectors" -c "DROP EXTENSION IF EXISTS vchord CASCADE"
    done
    as_postgres "$old_bin/pg_ctl" -D "$old" -w -m fast stop > /dev/null
    if ! as_postgres "$new_bin/pg_upgrade" --copy --old-bindir="$old_bin" --new-bindir="$new_bin" \
        --old-datadir="$old" --new-datadir="$staged" --old-options="$options" --socketdir="$work" \
        > "$work/pg_upgrade.log" 2>&1; then
        cat "$work/pg_upgrade.log"
        find "$staged/pg_upgrade_output.d" -type f -name '*.txt' -exec tail -n 20 {} + || true
        return 1
    fi
}

rm -rf "$work"
install -d -o postgres -g postgres -m 700 "$work"
install -d -o postgres -g postgres /var/run/postgresql

if [[ ! -s "$new/PG_VERSION" ]]; then
    rm -rf "$staged"
    init_cluster
    if [[ -s "$old/PG_VERSION" ]]; then
        log "upgrading the database from Postgres 14 to 19"
        upgrade_from_14 || {
            log "FATAL: the upgrade failed. The original database is still in $old."
            # Never go on to start Immich on an empty database.
            exec sleep infinity
        }
        mv -T "$staged" "$new"
        log "upgrade done"
    else
        create_database
        mv -T "$staged" "$new"
        log "created the database"
    fi
fi
# Keep the pre-upgrade database as a way back; the README says when it can go.
if [[ -s "$old/PG_VERSION" ]]; then mv -T "$old" "$old-14.bak"; fi

chown -R postgres:postgres "$new"
chmod 700 "$new"
install -o postgres -g postgres -m 600 /usr/local/lib/cloudinabottle/postgresql.conf "$new/postgresql.conf"
install -o postgres -g postgres -m 600 /usr/local/lib/cloudinabottle/pg_hba.conf "$new/pg_hba.conf"
