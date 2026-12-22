# bottled-immich

[Immich](https://immich.app) for [Cloud in a Bottle](https://cloudinabottle.org): a self-hosted alternative to Google Photos. Back up your phone, search your library by content or face, and share albums.

It runs Immich's server and machine learning with their database in one container, and signs you in automatically.

## Using it

- **Web:** open the app. You're signed in as its administrator, with nothing to set up.
- **Phone:** install Immich's [mobile app](https://docs.immich.app/features/mobile-app), enter the app's address (`https://immich.<your domain>`) and tap "Sign in with Cloud in a Bottle". It opens your browser, where you may need to sign in to your instance. The mobile app has to be version 3 or later.
- **Sharing:** links you create in Immich open for anyone who has them. Set a password or an expiry date in the link's settings.

Smart search and face recognition start working once their models (about 2.6 GB) have downloaded, which begins with your first upload.

## Where your data is

| Data | Storage |
| --- | --- |
| Photos and videos, and Immich's nightly database dumps | archive (`photos/`) |
| Database | app data (`postgres-19/`) |
| Machine learning models, job queue | temporary |

**The archive isn't part of Cloud in a Bottle's bundled backups.** By default it's on your instance's own disk, so keep a second copy of your photos: connect the archive to S3 in the dashboard, or use the backup options in Immich's settings.

## Updating from a version before 1.0.0

The first start upgrades the database from Postgres 14 to 19 and Immich to version 4. It needs free disk space for a second copy of the database. You need version 3 or later of the mobile app afterwards.

- The old database stays in the app's data as `postgres-14.bak`. Once everything looks right, delete it. To go back instead, delete `postgres-19`, rename `postgres-14.bak` to `postgres`, and run the previous image, if your instance still has it (it can't be built from source any more). Anything added since the update won't be in it.
- If the upgrade fails, the app keeps showing "Immich is starting", the reason is in its logs, and your data is still in the old database.
- Photos stay where they were, in app data, which is included in backups. To move them to the archive, stop the app, move the `photos` folder from its app data to its archive folder, and start it: Immich updates its records.

## How it works

- `Dockerfile` adds Postgres 19 (with pgvector and VectorChord), Valkey and nginx to [imagegenius/immich](https://github.com/imagegenius/docker-immich), the single-container build that Immich's documentation links to.
- `rootfs/etc/s6-overlay/s6-rc.d/` defines the services. `prepare-app.sh` and `prepare-postgres.sh` run before them on every boot.
- `oidc_bridge.py` signs you in. Immich only supports single sign-on through OpenID Connect, so this is a minimal provider that vouches for whoever the router says is the owner. `setup_owner.py` uses it on first boot to create your account and skip the welcome screens.
- nginx is the only way in. Immich's API and share pages are public (`public_paths` in `cloudinabottle.toml`), because the mobile app and your guests don't have your Cloud in a Bottle session. Immich checks its own session or share key on every API call. The web app and sign-in stay owner-only.
- Password login is off. Other settings can be changed in Immich, except the ones set through `IMMICH_CONFIG_*`, which it shows as locked.

Sign-in works on your instance's primary domain only.

## Development

`cloudinabottle.toml` sets `prebuilt_image`, so Cloud in a Bottle pulls our signed prebuilt image (built by CI from each release tag) instead of building the Dockerfile. To fork and modify this app, comment out `prebuilt_image` so your instance builds from source.

`uv run pytest` builds the image and runs it behind the real Cloud in a Bottle router. It needs podman and, once, `uv run playwright install chromium`.

To update Immich, change the version and digest in the Dockerfile's `FROM`. When Immich's [`docker-compose.yml`](https://github.com/immich-app/immich/blob/main/docker/docker-compose.yml) moves to a newer Postgres image, match its pgvector and VectorChord versions.

## License

The packaging in this repository is under the [MIT license](LICENSE). Immich is under the [AGPL-3.0](https://github.com/immich-app/immich/blob/main/LICENSE), and the base image under the [GPL-3.0](https://github.com/imagegenius/docker-immich/blob/main/LICENSE).
