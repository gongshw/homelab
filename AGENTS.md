# Homelab

Portainer stack files (Docker Compose) for self-hosted services at `*.halfsugar.tech`.

## Two reverse proxies

| Proxy | Host ports | Admin UI | TLS | Network created |
|-------|-----------|----------|-----|----------------|
| **Traefik** (v3.6) — primary | 80, 443 | `traefik.halfsugar.tech` | Cloudflare DNS challenge via `CF_DNS_API_TOKEN` | `traefik_network` |
| Nginx Proxy Manager — legacy | none published | `nginx.halfsugar.tech` (proxied by NPM to its own `127.0.0.1:81`) | Let's Encrypt | `nginx_network` |

Both share both networks. Services routed by Traefik connect to `nginx_network` and `traefik_network` (declared `external: true`).

Traefik falls back to NPM for any `*.halfsugar.tech` hostname without a more specific
router (`traefik/config/fallback-npm.yaml`, priority 1), so a route can be moved from NPM
to Traefik by adding the label block below without touching DNS or certificates.

## Deployment order

1. `nginx.yaml` — creates `nginx_network`
2. `traefik.yaml` — needs `nginx_network`, creates `traefik_network`
3. Everything else

## Environment variables

Required at deploy time (set in Portainer or docker-compose env):
- `CONFIG_ROOT` — base path for service config data
- `MEDIA_ROOT` — media files (movies, TV, music)
- `UPLOAD_LOCATION` — Immich upload directory
- `CF_DNS_API_TOKEN` — Cloudflare API token for Traefik TLS
- `ACME_EMAIL` — Let's Encrypt registration email
- `WATCHTOWER_HTTP_API_TOKEN`, `WATCHTOWER_NOTIFICATION_URL`
- `LITELLM_MASTER_KEY`, `LITELLM_SALT_KEY`, `LITELLM_DB_PASSWORD` — LiteLLM
- `DUPLICATI_UI_PASSWORD` — Duplicati web UI password (stored as a Dockhand secret)
- `PVE_ETC_SRC`, `PVE_CLUSTER_SRC`, `STACK_DATA_SRC` — optional overrides for Duplicati's
  read-only source mounts. Defaults are the VM 101 virtiofs paths `/mnt/pve-etc`
  (directory mapping `pve-etc` → `/etc/pve` on the PVE host), `/mnt/pve-cluster`
  (`pve-cluster` → `/var/lib/pve-cluster`) and `/mnt/docker-compose-data-2`
  (the un-suffixed `/mnt/*` mounts are NFS from CT 100).

Immich uses `../stack.env` (relative to `portainer/` — sibling of repo root) for DB credentials and API keys. This file is **not in the repo**.

## User/group

Standard: `PUID=1005`, `PGID=1005`. Exceptions:
- `monitoring.yaml` — also sets `user: 1005:1005`
- `monitoring.yaml` → `uptime-kuma` — image ignores PUID/PGID (runs as root); `user: 1005:1005` is set instead, and its data dir must be owned by 1005:1005. v2 needs `UPTIME_KUMA_DB_TYPE=sqlite`; keep the data dir on the NFS export, not the virtiofs share (SQLite WAL needs POSIX locking)
- `quota99.yaml` — image ignores PUID/PGID (runs as root); `user: 1005:1005` is set instead. It needs `MINIMAX_API_KEY` (a MiniMax Token Plan `sk-cp-` key) and `DEEPSEEK_API_KEY`, both kept as Dockhand stack secrets and **not** in this repo
- `quota99.yaml` → `quota99-exporter` — the script lives in `portainer/quota99-exporter.py` and is mounted read-only at `/app/exporter.py` via `configs:`; the compose file only points at it
- `homepage.yaml` — PUID/PGID commented out
- `servarr.yaml` → `seerr` — image runs as the `node` user (UID 1000); no PUID/PGID, and its config dir must be owned by 1000:1000
- `open-webui.yaml` — image ignores PUID/PGID (runs as root); `WEBUI_SECRET_KEY_FILE` points into the data dir so sessions survive a container recreate

All services: `TZ=Asia/Shanghai`.

## Services

| File | Services |
|------|----------|
| `servarr.yaml` | radarr, sonarr, jackett, bazarr, seerr, flaresolverr, prowlarr, lidarr |
| `immich.yaml` | immich-server, immich-microservices, immich-machine-learning, immich-web, typesense, redis, database, immich-proxy |
| `monitoring.yaml` | prometheus, grafana, node-exporter, cadvisor, uptime-kuma |
| `quota99.yaml` | quota99-exporter |
| `quota99-exporter.py` | (script for `quota99.yaml` — mounted read-only at `/app/exporter.py`) |
| `litellm.yaml` | litellm, db (Postgres) |
| `aria2.yaml` | aria2-pro, ariang |
| `calibre.yaml` | calibre, calibre-web |
| `code-server.yaml` | code-server |
| `ddns-go.yaml` | ddns-go |
| `ddns-updater.yaml` | ddns-updater |
| `duplicati.yaml` | duplicati |
| `freshrss.yaml` | freshrss |
| `heimdall.yaml` | heimdall |
| `homepage.yaml` | homepage |
| `open-webui.yaml` | open-webui |
| `openlist.yaml` | openlist |
| `organizr.yaml` | organizr |
| `qbittorrent.yaml` | qbittorrent |
| `rsshub.yaml` | rsshub, browserless, redis |
| `termix.yaml` | termix |
| `transmission.yaml` | transmission |
| Infrastructure | `traefik.yaml`, `nginx.yaml`, `watchtower.yaml`, `dockhand.yaml` |

## Services NOT in this repo

Deployed outside Portainer or elsewhere: Authentik, Jellyfin, PhotoPrism, Nextcloud, Cockpit, OpenWRT, AdGuard Home, WireGuard, Ollama.

## Notes

- These are Portainer stack definitions (valid docker-compose). Paste YAML into Portainer's "Add Stack" UI. Networks are `external: true` — create them first.
- No `.gitignore`, no lockfiles, no CI/CD config. Plain YAML only, with one exception: a stack that
  ships a script keeps it next to its compose file as `<stack>-<service>.py`, referenced by
  `configs: <name>: file: ./<file>.py` (currently `quota99-exporter.py` → `quota99.yaml`).
- `watchtower` auto-updates all containers and sends notification reports.
- Most Traefik-routed services use labels for `traefik.enable=true`, `websecure` entrypoint, `letsencrypt` certresolver.
