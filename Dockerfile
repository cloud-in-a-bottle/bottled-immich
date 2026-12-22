# Immich for Cloud in a Bottle: Immich server + machine learning, Postgres, Valkey, a small OIDC bridge for owner
# sign-in, and nginx in front, all supervised by the base image's s6-overlay.
FROM ghcr.io/imagegenius/immich:4.0.1@sha256:4aaec447532506e7f982897c64564e762a7648bcb5d52db03b000e2813d75b96

# Versions paired by Immich's own postgres image (ghcr.io/immich-app/postgres:19-vectorchord1.5.0). VectorChord 1.5.0
# comes from the same fork that image uses; the original project has no Postgres 19 build.
ARG PGVECTOR_VERSION=0.8.7
ARG VCHORD_VERSION=1.5.0
ARG VCHORD_SHA256_AMD64=ae2c40877942f4882c7ebb7ef02553e6f2c83d5800ae98bc8a9bdc92342edf9e
ARG VCHORD_SHA256_ARM64=53d31a55d7591131772fd930507e2cd95c6041a352fd2e37846cf50c76740751

RUN set -eux; \
    export DEBIAN_FRONTEND=noninteractive; \
    arch="$(dpkg --print-architecture)"; \
    case "$arch" in \
        amd64) vchord_sha="$VCHORD_SHA256_AMD64" ;; \
        arm64) vchord_sha="$VCHORD_SHA256_ARM64" ;; \
        *) echo "unsupported architecture: $arch" >&2; exit 1 ;; \
    esac; \
    . /etc/os-release; \
    curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/keyrings/pgdg.asc; \
    echo "deb [signed-by=/usr/share/keyrings/pgdg.asc] https://apt.postgresql.org/pub/repos/apt $VERSION_CODENAME-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list; \
    apt-get update; \
    # Keep the postgres packages from creating a database cluster inside the image.
    apt-get install -y --no-install-recommends postgresql-common; \
    echo "create_main_cluster = false" >> /etc/postgresql-common/createcluster.conf; \
    mkdir /tmp/debs; cd /tmp/debs; \
    curl -fsSL -o vchord.deb "https://github.com/pgsty/vchord/releases/download/${VCHORD_VERSION}/postgresql-19-vchord_${VCHORD_VERSION}-1_${arch}.deb"; \
    echo "$vchord_sha  vchord.deb" | sha256sum -c -; \
    apt-get install -y --no-install-recommends \
        nginx-light \
        valkey-server \
        postgresql-19 \
        "postgresql-19-pgvector=${PGVECTOR_VERSION}-*" \
        ./vchord.deb; \
    cd /; rm -rf /tmp/debs /etc/apt/sources.list.d/pgdg.list /etc/nginx/sites-enabled; \
    apt-get clean; rm -rf /var/lib/apt/lists/*

COPY rootfs/ /

# Everything internal listens on loopback only; nginx on :8080 is the one entry point. init-cloudinabottle adds the
# settings that depend on the instance (URLs, storage paths) and the OIDC client secret at boot.
ENV PUID=0 \
    PGID=0 \
    # Stop the container when a startup step fails, so the error is visible instead of a half-started app.
    S6_BEHAVIOUR_IF_STAGE2_FAILS=2 \
    DB_HOSTNAME=127.0.0.1 \
    DB_PORT=5432 \
    DB_USERNAME=immich \
    DB_PASSWORD=unused-loopback-trust-auth \
    DB_DATABASE_NAME=immich \
    REDIS_HOSTNAME=127.0.0.1 \
    REDIS_PORT=6379 \
    SERVER_HOST=127.0.0.1 \
    SERVER_PORT=2283 \
    MACHINE_LEARNING_HOST=127.0.0.1 \
    MACHINE_LEARNING_PORT=3003 \
    # The base image allows an 8 GB heap per node process, more than the app's whole memory limit.
    NODE_OPTIONS=--max-old-space-size=2048 \
    # The API is public, so never offer the unauthenticated "create the first admin" endpoint.
    IMMICH_ALLOW_SETUP=false \
    IMMICH_CONFIG_PASSWORD_LOGIN_ENABLED=false \
    IMMICH_CONFIG_NEW_VERSION_CHECK_ENABLED=false \
    IMMICH_CONFIG_OAUTH_ENABLED=true \
    IMMICH_CONFIG_OAUTH_AUTO_LAUNCH=true \
    IMMICH_CONFIG_OAUTH_AUTO_REGISTER=true \
    IMMICH_CONFIG_OAUTH_BUTTON_TEXT="Sign in with Cloud in a Bottle" \
    IMMICH_CONFIG_OAUTH_ISSUER_URL=http://127.0.0.1:9000/_oidc \
    IMMICH_CONFIG_OAUTH_ALLOW_INSECURE_REQUESTS=true \
    IMMICH_CONFIG_OAUTH_CLIENT_ID=immich \
    IMMICH_CONFIG_OAUTH_SIGNING_ALGORITHM=HS256

EXPOSE 8080
