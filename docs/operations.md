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

## Private VPS

Use the same loopback-only Compose configuration on a VPS, with Tailscale Serve providing private HTTPS. Install Docker and Compose, copy the repository and restore or bootstrap data as an ordinary Docker-enabled user. If restoring under a different user, update `LOCAL_UID` and `LOCAL_GID` and arrange ownership of the restored runtime directory. Public ingress is not supported by this configuration.

## Build away from the VPS

Production does not run Node/Vite. Build on a stronger host with the **same CPU architecture**:

```bash
docker compose build
docker save making-progress-planner:1.0.0 making-progress-radicale:3.9.2 | gzip > /tmp/making-progress-images.tar.gz
# Transfer via your chosen secure copy mechanism.
gunzip -c /tmp/making-progress-images.tar.gz | docker load
```

On the VPS pull pinned Vikunja with `docker compose pull vikunja`, then `docker compose up -d --no-build`. For first bootstrap after loading images, use `MP_SKIP_BUILD=1 .venv/bin/python scripts/bootstrap.py` to skip custom builds. Python dependencies for bootstrap still need installing. Alternatively publish the two custom images in your own registry, change the explicit custom image tags, and pull. Never change upstream pins to `latest`.

## Consistent backups

Run from the repository, as the owner of runtime files:

```bash
.venv/bin/python scripts/backup.py --output /path/to/private/backups --keep 14
```

Writers stop briefly; the script archives runtime databases, attachments, calendar collections, metadata, all generated credentials, `.env`, deployment files. It restarts exactly the previously running services in `finally`. It does not blindly copy active SQLite files. Backup names include UTC timestamps, archive creation is private (umask 077), and only completed archives count toward retention. Retention applies only in the chosen backup directory. Check script exit status and Docker state after a failed backup; an interrupted host/power failure can leave services stopped. Keep the archive private: it includes secrets. Do not put the output directory inside `runtime`.

Copy each completed archive off the source disk using an existing encrypted SSH destination, removable encrypted disk, or other personally chosen storage. For example `rsync -a --chmod=F600 /private/backups/ your-backup-host:/private/making-progress/`. Same-disk retention alone does not protect against disk failure. This repository does not provision storage or a paid account.

Example crontab entry to install yourself, after checking paths and permissions:

```cron
17 3 * * * cd /absolute/path/productivity-system && .venv/bin/python scripts/backup.py --output /private/backups --keep 14 >> /private/backup-status.log 2>&1
```

Rotate the status log separately. Docker service logs already have 3 × 5 MB per service retention.

## Restore and portability

```bash
.venv/bin/python scripts/restore.py /private/backups/making-progress-TIMESTAMP.tar.gz /tmp/mp-restored
```

Restore **requires a nonexistent destination** and rejects unsafe tar paths, links, and devices. It never silently overwrites live data. For an isolated test, set a new `COMPOSE_PROJECT_NAME` and unused ports in the restored `.env`, set its `PUBLIC_ORIGIN` / `VIKUNJA_PUBLIC_URL` accordingly, and use `compose.yaml`. Images must already be loaded/pulled because the archive stores runtime/configuration, not application source or images. Start from that destination with `docker compose up -d --no-build`. Check task/calendar contents, note, authentication, and attachments. Shut down that isolated instance afterward.

For desktop → VPS migration: stop editing, create a final backup, securely copy repository + images (or pull images) + archive, restore into a new deployment directory, update UID/GID ownership and private URLs, start with Compose, verify both native sync and dashboard, then keep the old host stopped. Never operate two independent writable restores as if they were synchronized.

## Updates and credential rotation

Before an update, run a backup and record old image digests/custom image archives. Read upstream migration notes, deliberately change pins/locks, build/test in isolation, then deploy. A binary rollback may fail after a schema migration; restore the complete pre-update backup with the previous images into a new destination. This can discard changes made since the backup; do not simply point an old image at a migrated database.

Vikunja’s generated backend token expires after one year. Create a replacement in Vikunja **Settings → API Tokens** with the required task and project permissions. On the development machine, run `make vikunja-token-setup` and paste it into the hidden prompt. The command sends the token over SSH, verifies task and project reads, updates the VM's `.env`, and recreates only the planner. It restores the previous configuration if recreation or basic health checks fail. Read checks do not establish that create/update permissions work: verify those operations before revoking the previous token. If interrupted, a protected `.env.vikunja-token-previous` file on the VM may contain the previous configuration; resolve this privately before retrying. `runtime/planner/bootstrap-token.json` is an old bootstrap fallback and should not be reused after the old token is revoked. Keep tokens and configuration private.

Rotate machine read/write tokens with new random values ≥32 characters, update `.env`, recreate planner, and update the relevant MCP client environment. Changing a Radicale password also requires regenerating the matching bcrypt entry in `runtime/secrets/radicale.users`. Dashboard password changes require updating its bcrypt hash in `.env`. Native clients and browser credentials need updating after rotation.

## Resource measurements

Use `docker stats --no-stream` at idle and during a handful of agenda/task/session requests. Record host OS/kernel, RAM/CPU, image versions, test workload, and whether memory includes host/daemon overhead. See [actual measurements](validation.md). The 1 vCPU / 1 GB / 25 GB target is plausible but **not established on this host**. Reserve disk for attachments and image layers; check `docker system df` and backup disk usage. Build memory is separate from runtime memory. Swap can buffer brief spikes, but sustained swapping, OOM kills, slow calendar expansion, or growing attachment/backup pressure justify more RAM/disk. No additional worker processes are enabled.
