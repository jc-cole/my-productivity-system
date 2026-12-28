# Development and deployment workflow

The desktop runs Vite and a reloading planner beside isolated Vikunja and Radicale containers. `make dev` generates separate configuration, credentials, and persistent data under `.dev/`; it never copies production credentials. Edit frontend or backend source and the running dev servers reload. Dependency, Dockerfile, Compose, or environment changes require restarting or rebuilding. `make dev-down` stops the containers without removing their data.

| Command | Purpose |
|---|---|
| `make help` | List commands |
| `make dev` / `make dev-down` | Start / stop the isolated development stack |
| `make test` | Backend tests, frontend type check/build, Compose validation |
| `make test-full` | Additional disposable live integration, restore, and release rollback checks |
| `make build` | Check CPU architecture and build production images locally |
| `make deploy` | Test, build, stage and verify a production release |
| `make rollback` | Restore and verify the previous compatible release |
| `make status` | Release, container health/image IDs, resource use and Tailscale status |
| `make logs SERVICE=planner` | Follow logs; omit the service for all application logs |
| `make backup` | Stop writers briefly, create a consistent backup, download and verify it |
| `make tunnel-setup`, `tunnel-status`, `tunnel-logs`, `tunnel-restart`, `tunnel-test` | Manage the private MCP tunnel |
| `make tunnel-writes-enable`, `tunnel-writes-disable` | Provision or revoke the scoped ChatGPT write credential |
| `make vikunja-token-setup` | Securely rotate the planner's Vikunja token through a hidden prompt |

## How deployment works

Copy `.deploy.json.example` to the ignored `.deploy.json` if defaults need changing. It selects the SSH host, deployment directory, local backup directory, release retention (at least two), and health timeout. The workflow keeps SSH host-key verification enabled. Tests and image builds run locally with Docker's cache. The deployer detects source changes during the build, records the Git commit and whether the working tree is dirty, and works with uncommitted changes.

An SSH-held `flock` prevents overlapping managed deploys, rollbacks, and backups. Docker image layers and effective runtime configuration are compared with running images; identical images are reused even when Docker versions give their metadata different IDs. Changed images receive unique temporary transfer tags, are saved, compressed, and loaded over SSH while the existing stack runs; the loaded layers and runtime configuration are checked before use. Only an explicit allowlist of non-secret configuration and scripts is staged. The production `.env`, runtime mounts, and tunnel credentials are never copied from the desktop or overwritten. Compose is validated with the existing production environment without printing it. The deployment rejects missing configuration names, project changes, non-loopback ports, and changes to existing persistent runtime bind mounts.

Each release stores its image IDs, timestamp, Git information, configuration digest, migration compatibility marker, and matching configuration under the VM's private `.releases/` directory. The first run saves the existing running configuration and image IDs as a baseline and takes a consistent backup. Compose recreates services whose configuration or image actually changed. Radicale's config file changes force its recreation; tunnel adapter or service changes update only the non-secret files under `/opt/making-progress-tunnel` and restart that systemd service. The key files under `/etc/making-progress-tunnel` are untouched. The tunnel has a separate Python environment: changed MCP code is import-checked there before deployment, but new tunnel-specific Python dependencies are not installed automatically; update that environment separately before deploying code that needs them. A no-change deployment skips service recreation and leaves the previous rollback target intact.

The VM checks container health and loopback bindings, planner authentication and read access, calendar completeness, upstream connectivity, and tunnel readiness. Duvet separately checks the three existing Tailscale HTTPS endpoints. A network or upstream outage is reported separately from a local application failure; it does not automatically trigger image rollback. An externally unreachable endpoint after local success yields a nonzero result but leaves the locally healthy release in place. Use `make status` and retry the network check.

## State changes, rollback and recovery

The workflow compares the upstream image IDs, `backend/mp/store.py`, `requirements.lock`, Radicale configuration and `deploy/state-version`. Changes to these markers trigger a consistent pre-deployment backup and disable automatic image-only rollback. A change elsewhere can still migrate data: the developer must increment `deploy/state-version` or explicitly run `make deploy STATE_CHANGE=1` for any such change. This policy cannot automatically recognize every migration. Restoring an older image does not reverse a database migration; recovering data requires an explicit restore into a **new** directory and may lose changes since the backup.

For compatible releases, `make rollback` restores the previous images and configuration, including the non-secret tunnel files, and verifies local health. It never restores an older database. Current and previous releases are retained, together with up to the configured number of releases; only obsolete release directories and specifically named release image tags are removed. No Docker system or volume prune is used.

An interrupted or unverified application phase leaves `.releases/pending.json` and blocks subsequent managed changes. Inspect that file and `make status`; determine whether the old or new containers are running, check backups and schema compatibility, and resolve the issue before clearing the marker. Do not restore a backup over the live directory. `make backup` archives the current/previous release configuration when present, but not image layers or the separately stored OpenAI runtime key. See [operations](operations.md#restore-and-portability) for an isolated restore. Backups contain application credentials and personal data; protect them and keep an off-host copy.

Useful diagnostics: `make status`, `make logs SERVICE=planner`, `make tunnel-status`, and `make tunnel-test`. The deployment's SSH account needs Docker access and passwordless sudo for updating an installed tunnel service. No registry, scheduler, DNS, Tailscale settings, or public ingress is changed.
