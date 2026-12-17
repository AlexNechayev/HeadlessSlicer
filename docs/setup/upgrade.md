# Upgrade

Two kinds of upgrade: the HeadlessSlicer app, and the pinned OrcaSlicer inside the slicer
image. Related: [install](install.md), [profiles](profiles.md),
[troubleshooting](troubleshooting.md).

All commands run in the repository checkout on the Docker host.

## 1. Back up the data volume first

Everything stateful is in the `/data` volume: `app.db` (settings, push subscriptions,
filament mapping), `profiles/`, `jobs/` and `vapid_private.pem`. Also keep `certs/ca/` safe
(see [https.md](https.md)). With the default named volume (compose project `headlessslicer`,
so the volume is `headlessslicer_hs-data`; check with `docker volume ls`):

```sh
make down
docker run --rm -v headlessslicer_hs-data:/data:ro -v "$PWD":/backup alpine \
  tar czf /backup/hs-data-$(date +%F).tgz -C /data .
make up
```

Stopping first gives a consistent SQLite file. If `HS_DATA_VOLUME` is a host path, just
`tar czf` that folder (as root) while the stack is down.

Restore (stack down, volume emptied or new):

```sh
docker run --rm -v headlessslicer_hs-data:/data -v "$PWD":/backup alpine \
  sh -c 'cd /data && tar xzf /backup/hs-data-YYYY-MM-DD.tgz && chown -R 10001:10001 /data'
```

## 2. Upgrade the app

```sh
git fetch --tags && git pull --ff-only     # or: git checkout <tag>
make images                                  # rebuild api, web, slicer
make up                                      # recreate the changed containers
make logs                                    # check for errors, Ctrl-C to leave
```

- **Migrations** run automatically when the api starts; each is applied in a transaction.
  The api **refuses to start** on a database whose schema is newer than the build knows, which is
  what you see after a rollback to an older version (below).
- Build settings such as `HS_ORCA_VERSION` only take effect after `make images`.
- The web app is a PWA with a service worker; after an upgrade, close and reopen the
  home-screen app (twice if it still shows the old version). A new origin or hostname would
  need a new install, but an upgrade does not change it.
- Check `https://print.lan/api/health` and run a slice.

## 3. Roll back the app

Migrations only go forward, so a rollback needs the backup from step 1:

```sh
make down
git checkout <previous-tag-or-commit>
# restore the data backup (section 1) if the new version had run migrations
make images && make up
```

If no migration was added between the two versions (compare
`backend/src/headlessslicer/db/migrations/`), no restore is needed.

## 4. Upgrade OrcaSlicer

The Orca version is pinned (and checksummed) so slices do not change under you. Keep the
desktop OrcaSlicer on the same version as the server; upgrade them together.

1. Find the release on https://github.com/OrcaSlicer/OrcaSlicer/releases and note the version
   (for example `2.5.0`), and the SHA-256 of both AppImages the Dockerfile fetches:
   `OrcaSlicer_Linux_AppImage_Ubuntu2404_V<version>.AppImage` (amd64) and
   `OrcaSlicer_Linux_AppImage_Ubuntu2404_aarch64_V<version>.AppImage` (arm64). The release API
   shows each asset's digest.
2. **Before changing anything**, make a reference slice with the current version: slice the same
   small model with the same profiles and write down the **print time** and **filament used**
   (mm and g) shown on the result.
3. In `slicer/Dockerfile` change the pinned values together:
   - `ARG ORCA_VERSION=` (stage 1 and stage 2, both),
   - `pinned_version=`,
   - both `pinned_sum=` lines (amd64 and arm64).

   For a quick experiment you can instead set `HS_ORCA_VERSION` and `HS_ORCA_SHA256` in `.env`
   (the checksum for your host's arch; `skip` disables the check, experiments only), but also set
   the defaults in `docker-compose.yml` and `.env.example` (`2.4.2` appears there) when you
   make the change permanent.
4. Rebuild: `make images`. The build runs the slicer self-test on the reference cube, so an
   Orca that cannot slice fails here.
5. Run the unit tests: `make test-slicer` (uses a fake `orca-slicer`, so it checks the worker,
   not the real CLI) and `make test-backend`.
6. `make up`, then re-import and activate your profiles ([profiles.md](profiles.md)): the api
   image carries a copy of the pinned Orca's vendor profiles, so inheritance is re-resolved
   against the new version. Review the diff of the import for unexpected changes, and check that
   the flattened profile still resolves without `unresolved_inheritance`.
7. Slice the reference model again and compare time and filament with step 2. Small
   differences can be legitimate; large ones (more than a few percent) need an explanation
   (changed default settings, a profile that Orca migrated). Slice it on the desktop with
   the same Orca version too if in doubt.
8. Only then print from it. Commit the Dockerfile change on a branch and merge it.

**If the CLI flags change.** The worker builds the `orca-slicer` command line in
`slicer/worker/`. If the new version rejects a flag, the self-test or a slice fails with the CLI's
message in the job's failure log. Compare `orca-slicer --help` of the new version
(`docker compose run --rm slicer orca-slicer --help`) with the worker's
arguments, adjust the worker, and extend `slicer/tests` accordingly. This is a code change, so
do it in a normal PR rather than on the host.

**Roll back Orca:** restore the previous values in `slicer/Dockerfile` (or `.env`), `make images
&& make up`, and activate the previous profile set again. The image of the previous version
is tagged `headlessslicer/slicer:orca-<version>`, so it may still be in the Docker cache.
