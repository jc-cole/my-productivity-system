# Deployment and operations

## Private desktop and Tailscale

Default Compose publishes only loopback ports 8080 (dashboard), 8081 (Vikunja), 8082 (Radicale). Use an SSH tunnel or install Tailscale separately. The host must stay awake. No script configures your network or scheduler.

With the Tailscale client installed and HTTPS enabled for your tailnet, review the current [Serve docs](https://tailscale.com/docs/features/tailscale-serve). Example private HTTPS endpoints on three ports:

```bash
tailscale serve --bg --https=443 http://127.0.0.1:8080
tailscale serve --bg --https=8443 http://127.0.0.1:8081
tailscale serve --bg --https=9443 http://127.0.0.1:8082
tailscale serve status
```

Set `PUBLIC_ORIGIN=https://your-host.your-tailnet.ts.net`, `VIKUNJA_PUBLIC_URL=https://your-host.your-tailnet.ts.net:8443` in `.env`, and run `docker compose up -d`. Use `https://your-host.your-tailnet.ts.net:9443` for native CalDAV clients, with Tailscale running on those devices. Serve provides TLS, while application authentication stays enabled. Do not use Funnel for this private deployment. Test actual CalDAV sync after setting up the device VPN. Loopback dashboard writes will require the configured HTTPS origin afterward. HTTPS URLs include the chosen port except default 443.

## VPS

Do this only when ready to deploy. No DNS or public ingress was configured during implementation.

1. Use a supported Linux host and install Docker/Compose. Copy the repository and restore or bootstrap empty data. Use an ordinary Docker-enabled user; bootstrap records UID/GID for correct bind-mount ownership. Do not run bootstrap as root. If restoring under a different user, update `LOCAL_UID/GID` and have an administrator change ownership of the restored runtime directory to that user.
2. Supply real `DASHBOARD_DOMAIN`, `TASKS_DOMAIN`, `CALENDAR_DOMAIN`, `TLS_EMAIL`, `PUBLIC_ORIGIN=https://<dashboard domain>`, `VIKUNJA_PUBLIC_URL=https://<tasks domain>` in `.env`. Configure DNS yourself. Never leave example domains in an actual deployment.
3. Allow only intended SSH administration and TCP 80/443. Docker port publishing can bypass some firewall frontends: inspect actual rules and `docker compose ... ps`.
4. Start with the override:

```bash
docker compose -f compose.yaml -f compose.vps.yaml config --quiet
docker compose -f compose.yaml -f compose.vps.yaml up -d
```

The override replaces all desktop port mappings and mounts the TLS Caddyfile. Caddy obtains/renews certificates and retains them in `runtime/caddy`. Native CalDAV endpoints receive their own Basic authentication, without browser redirect middleware. Browser dashboard also requires its own credentials. Use the override for subsequent operations. Optional static personal website configuration is commented out in `deploy/Caddyfile.vps`; add your own content and mount only when explicitly desired.

A fresh VPS may be bootstrapped with temporary loopback defaults first, then switch to domain settings and the override. When bootstrapping after switching, keep public domain DNS ready; account/calendar initialization uses internal URLs and does not depend on public TLS.

## Build away from the VPS

Production does not run Node/Vite. Build on a stronger host with the **same CPU architecture**:

```bash
docker compose build
docker save making-progress-planner:1.0.0 making-progress-radicale:3.9.2 | gzip > /tmp/making-progress-images.tar.gz
# Transfer via your chosen secure copy mechanism.
gunzip -c /tmp/making-progress-images.tar.gz | docker load
```

On the VPS pull pinned Vikunja and Caddy with `docker compose pull vikunja caddy`, then `docker compose up -d --no-build`. For first bootstrap after loading images, use `MP_SKIP_BUILD=1 .venv/bin/python scripts/bootstrap.py` to skip custom builds. Python dependencies for bootstrap still need installing. Alternatively publish the two custom images in your own registry, change the explicit custom image tags, and pull. Never change upstream pins to `latest`.

## Consistent backups

Run from the repository, as the owner of runtime files:

```bash
.venv/bin/python scripts/backup.py --output /path/to/private/backups --keep 14
# VPS: add --vps
```

Writers stop briefly; the script archives runtime databases, attachments, calendar collections, metadata, all generated credentials, `.env`, deployment files, and Caddy state. It restarts exactly the previously running services in `finally`. It does not blindly copy active SQLite files. Backup names include UTC timestamps, archive creation is private (umask 077), and only completed archives count toward retention. Retention applies only in the chosen backup directory. Check script exit status and Docker state after a failed backup; an interrupted host/power failure can leave services stopped. Keep the archive private: it includes secrets. Do not put the output directory inside `runtime`.

Copy each completed archive off the source disk using an existing encrypted SSH destination, removable encrypted disk, or other personally chosen storage. For example `rsync -a --chmod=F600 /private/backups/ your-backup-host:/private/making-progress/`. Same-disk retention alone does not protect against disk failure. This repository does not provision storage or a paid account.

Example crontab entry to install yourself, after checking paths and permissions:

```cron
17 3 * * * cd /absolute/path/productivity-system && .venv/bin/python scripts/backup.py --output /private/backups --keep 14 >> /private/backup-status.log 2>&1
```

Use `--vps` if deployed with that override. Rotate the status log separately. Docker service logs already have 3 × 5 MB per service retention.

## Restore and portability

```bash
.venv/bin/python scripts/restore.py /private/backups/making-progress-TIMESTAMP.tar.gz /tmp/mp-restored
```

Restore **requires a nonexistent destination** and rejects unsafe tar paths, links, and devices. It never silently overwrites live data. For an isolated test, set a new `COMPOSE_PROJECT_NAME` and unused ports in the restored `.env`, set its `PUBLIC_ORIGIN` / `VIKUNJA_PUBLIC_URL` accordingly, and use desktop `compose.yaml` only. Images must already be loaded/pulled because the archive stores runtime/configuration, not application source or images. Start from that destination with `docker compose up -d --no-build`. Check task/calendar contents, note, authentication, and attachments. Shut down that isolated instance afterward.

For desktop → VPS migration: stop editing, create a final backup, securely copy repository + images (or pull images) + archive, restore into a new deployment directory, update UID/GID ownership/domain settings, start with VPS override, verify both native sync and dashboard, then keep the old host stopped. Never operate two independent writable restores as if they were synchronized.

## Updates and credential rotation

Before an update, run a backup and record old image digests/custom image archives. Read upstream migration notes, deliberately change pins/locks, build/test in isolation, then deploy. A binary rollback may fail after a schema migration; restore the complete pre-update backup with the previous images into a new destination. This can discard changes made since the backup; do not simply point an old image at a migrated database.

Vikunja’s generated backend token expires after one year. Rotate before expiry in Vikunja **Settings → API Tokens**, creating a named token with tasks `read_all/read_one/create/update` and projects `read_all/read_one`. Copy it to `VIKUNJA_TOKEN` in `.env`, recreate planner, verify reads/writes, then revoke the old token and remove/update `runtime/planner/bootstrap-token.json`. That fallback file exists only for interrupted bootstrap recovery. To rebootstrap a token automatically after revocation, clear `VIKUNJA_TOKEN` and remove the fallback file deliberately, then rerun bootstrap. Keep the account password in first-login.json in sync if it was changed, or use manual rotation instead. Never print tokens into logs.

Rotate machine read/write tokens with new random values ≥32 characters, update `.env`, recreate planner, and update the relevant MCP client environment. Changing a Radicale password also requires regenerating the matching bcrypt entry in `runtime/secrets/radicale.users`. Dashboard password changes require updating its bcrypt hash in `.env`. Native clients and browser credentials need updating after rotation.

## Resource measurements

Use `docker stats --no-stream` at idle and during a handful of agenda/task/session requests. Record host OS/kernel, RAM/CPU, image versions, test workload, and whether memory includes host/daemon overhead. See [actual measurements](validation.md). The 1 vCPU / 1 GB / 25 GB target is plausible but **not established on this host**. Reserve disk for attachments and image layers; check `docker system df` and backup disk usage. Build memory is separate from runtime memory. Swap can buffer brief spikes, but sustained swapping, OOM kills, slow calendar expansion, or growing attachment/backup pressure justify more RAM/disk. No additional worker processes are enabled.
