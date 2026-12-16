#!/usr/bin/env python3
import ipaddress, subprocess, urllib.request
from pathlib import Path

BASE = Path("/opt/docker/caddy")
OUT = BASE / "conf" / "cloudflare_ips.caddy"
URLS = ("https://www.cloudflare.com/ips-v4", "https://www.cloudflare.com/ips-v6")
USER_AGENT = "caddy-refresh/1.0"
ALWAYS = ["127.0.0.1/32", "::1/128"]

ranges = []
for u in URLS:
    req = urllib.request.Request(u, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        ranges += [l.strip() for l in r.read().decode().splitlines() if l.strip()]
for r in ranges:
    ipaddress.ip_network(r)
if len(ranges) < 10:
    raise SystemExit(f"suspiciously few ranges: {len(ranges)}")
ranges += ALWAYS

body = (
    "(cloudflare_only) {\n"
    f"    @not_cloudflare not remote_ip {' '.join(ranges)}\n"
    '    respond @not_cloudflare "This site is only reachable through Cloudflare" 403\n'
    "}\n"
)
if OUT.exists() and OUT.read_text() == body:
    raise SystemExit(0)

tmp = OUT.with_name(OUT.name + ".tmp")
tmp.write_text(body)
tmp.replace(OUT)

subprocess.run(
    [BASE / "reload"],
    cwd=BASE, check=False,
)
