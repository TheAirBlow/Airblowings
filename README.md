# Airblowings
Docker Compose stacks for my self-hosted infrastructure. Each folder is its own compose project. Apps bind to `127.0.0.1` on a fixed port, and Caddy on the host network proxies to them from the internet.

## Layout
| Folder | What it runs | Host port |
| --- | --- | --- |
| [caddy](caddy/docker-compose.yml) | Caddy with the Cloudflare DNS and IP modules, host network | 80, 443 |
| [databases](databases/docker-compose.yml) | PostgreSQL 17 and MongoDB 8, shared by every other stack | 5432, 27017 |
| [frostbite](frostbite/docker-compose.yml) | Frostbite panel, web frontend and optional agents | 8000 |
| [vaultwarden](vaultwarden/docker-compose.yml) | Vaultwarden on PostgreSQL, plus a notifier for emergency access alerts | 8001 |
| [grafana](grafana/docker-compose.yml) | Grafana on PostgreSQL, Prometheus provisioned as a data source | 8002 |
| [nextcloud](nextcloud/docker-compose.yaml) | Nextcloud with SQLite used as a cloak for VPN infra | 8003 |
| [monitoring](monitoring/docker-compose.yml) | Prometheus, Alertmanager, Pushgateway, and various exporters | 8004 (Pushgateway) |
| [telegram](telegram/docker-compose.yml) | Local Telegram Bot API server and a streaming proxy in front of it | 8005 |
| [peaksync](peaksync/docker-compose.yml) | [PeakSync](https://github.com/theairblow/PeakSync) YouTube Music bot | none |
| [youtify](youtify/docker-compose.yml) | [YouTify](https://github.com/TheAirBlow/YouTify) Discord bot | none |
| [backup](backup/backup) | Encrypted backups to a Telegram group | none |

## Conventions
- Each stack keeps its state in `./data` next to its compose file. `data/` and `.env` are git-ignored.
- Secrets live in a per-stack `.env` that compose reads. Nothing secret is committed.
- Stacks reach the databases through the host gateway and wait for PostgreSQL with a `wait-for-db` service before starting.
- Published ports are bound to `127.0.0.1` except the two databases.

## Setup
1. Install Docker with the compose plugin.
2. Clone to `/opt/docker`, which is where the backup script and the cron examples expect it.

   ```bash
   git clone --recurse-submodules https://github.com/TheAirBlow/Airblowings /opt/docker
   ```

3. Run `./setup` to create `.venv` with the dependencies of the management scripts ([dbctl](databases/dbctl), [backup](backup/backup) and [fetchips](caddy/fetchips) run through it).

4. Start the databases first, since most stacks depend on them, and create a database and user per app with [dbctl](#dbctl):

   ```bash
   cd databases && ./dbctl up
   ./dbctl add-user pg vaultwarden vaultwarden rw
   ```

5. For every other stack, write its `.env` with the variables its compose file references, then `docker compose up -d`.
6. Install the [cron jobs](#cron-jobs) and set up the [firewall](FIREWALL.md).

## Cron jobs
Everything scheduled on the host lives in root's crontab (`crontab -e`):

```
0 0 * * * /opt/docker/caddy/fetchips 2>&1 | logger -t fetchips
0 0 * * * /opt/docker/backup/backup 2>&1 | logger -t backup
@reboot /opt/docker/vpn-redirect 2>&1 | logger -t vpn-redirect
```

| Job | When | What it does |
| --- | --- | --- |
| [fetchips](caddy/fetchips) | daily | Refreshes Cloudflare's IP ranges, see [Caddy](#caddy) |
| [backup](backup/backup) | daily | Encrypted backup to Telegram, see [Backups](#backups) |
| [vpn-redirect](vpn-redirect) | on boot | Redirects HTTPS on `eth1` to port 8443, see [FIREWALL.md](FIREWALL.md) |

Output goes to the journal through `logger`, so read it with `journalctl -t <tag>`.

## dbctl
[dbctl](databases/dbctl) is the admin helper for the shared databases. It runs through the shared `.venv` and reads the admin credentials from `databases/.env`. Set `DBCTL_HOST` if the databases are not on `127.0.0.1`.

```bash
./dbctl up | down | ps | logs         # manage the stack
./dbctl psql | mongo                  # admin shells
./dbctl list-dbs pg                   # also: list-users, show-grants
./dbctl add-user mongo alice appdb rw # whole database, level ro | rw | owner
./dbctl grant pg "appdb.users:alice:ro;appdb.orders:alice:rw"
./dbctl passwd pg alice
./dbctl drop-user pg alice appdb
```

Grant specs look like `<db>.<table>:<user>:<level>`, where the table can be `*` for the whole database and the level is `ro`, `rw`, `owner` or `none` (revoke). Missing users and databases are created, and a generated password is printed once along with ready-made connection URLs. Run `./dbctl -h` for the full list.

## Updates
Every image is pinned as `tag@sha256:digest`, including the `FROM` lines of the Dockerfiles in this repository. [Renovate](renovate.json) opens the bumps and waits 7 days after an upstream release before it merges one. The frostbite stack and the submodule checkouts are left alone, update those by hand.

- Minor, patch and digest bumps merge themselves after the wait.
- Major bumps, the databases and Nextcloud stay as pull requests for you to merge.
- ghcr.io, quay.io and gcr.io publish no tag timestamps, so the wait cannot apply to them.

## Caddy
The Caddyfile and site snippets live in `caddy/conf`, which is git-ignored. Build the image and reload after changes:

```bash
cd caddy && docker compose up -d --build
./reload
```

[fetchips](caddy/fetchips) downloads Cloudflare's IP ranges into `conf/cloudflare_ips.caddy` as a `cloudflare_only` snippet, which sites import to reject traffic that skips Cloudflare. It reloads Caddy only when the ranges change, so a daily run is enough.

## Backups
[backup](backup/backup) streams `files`, `postgres` and `mongo` jobs through zstd and age, splits them into parts and posts them as albums to a Telegram group through the local Bot API proxy. Nothing is written to disk. It needs `zstd` and `age` on the host and a `backup/.env` with:

| Variable | Meaning |
| --- | --- |
| `BOT_TOKEN`, `CHAT_ID` | Bot and group to post to |
| `AGE_RECIPIENT` | age public key, comma-separated for several |
| `THREAD_ID` | Optional forum topic |
| `API_URL` | Bot API address, default `http://127.0.0.1:8005` |
| `PART_SIZE` | Upload part size, default `1900m` |
| `EXCLUDE` | Extra comma-separated paths to skip, relative to the repo root |

```bash
backup/backup                  # every job
backup/backup postgres         # one job
backup/backup -f some.tar.gz   # send an extra file
backup/backup list             # files the files job would include
backup/backup restore DIR      # restore the newest archives from a folder
```

Failed jobs are retried after 5 minutes, 15 minutes and an hour, then reported in the chat. Restoring asks for the private age key, checks every archive first and asks before anything is overwritten.

## Alerts
Prometheus evaluates [rules.yml](monitoring/rules.yml) (service probes, containers, PostgreSQL, MongoDB, the monitoring stack itself and the host) and sends firing alerts to Alertmanager, which posts them to Telegram through the local Bot API proxy ([alertmanager.yml](monitoring/alertmanager.yml)). Before starting it, set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `monitoring/.env`. Reload after editing rules or the receiver:

```bash
cd monitoring && docker compose up -d alertmanager
docker compose kill -s HUP prometheus alertmanager
```

## Pushgateway auth
Users are managed by hand in `monitoring/pushgateway-web.yml`, which is git-ignored and holds bcrypt hashes in Pushgateway's `basic_auth_users` format. Prometheus logs in as `prometheus`, so that user needs an entry, and `PUSHGATEWAY_PASSWORD` in `monitoring/.env` must be its plaintext password.

## Telegram Bot API proxy
The [proxy](telegram/proxy/proxy.py) sits in front of the local Bot API server and streams file downloads and large uploads instead of storing them. It also adds `uploadDocument`, which uploads a file and returns its `file_id` without posting it. The backup script and the Vaultwarden notifier both talk to it on port 8005. It needs `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` in `telegram/.env`.

## Vaultwarden notifier
The [notifier](vaultwarden/notifier/notifier.py) polls the Vaultwarden database and sends a Telegram message when someone requests emergency access, when access is granted and when a request disappears. It repeats pending requests every 24 hours and warns if it loses the database. Check the wiring with:

```bash
docker compose exec notifier python /app/notifier.py --test
```
