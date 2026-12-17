# Firewall
Host networking for the server: UFW for filtering, Docker rules appended to UFW's `after.rules`, and one NAT redirect script run from cron. The [README](README.md) covers the stacks themselves.

## UFW rules
These are the user rules as printed by `ufw show added`. `eth0` is the public interface and `wg0` is WireGuard.

| Rule | Port | Interface | Comment |
| --- | --- | --- | --- |
| allow in | 22/tcp | any | SSH |
| allow in | 80/tcp | eth0 | Caddy |
| allow in | 443/tcp | eth0 | Caddy |
| allow in | 5000/tcp | eth0 | Trojan |
| allow in | 1000:2000/tcp | eth0 | Free list |
| allow in | 56000/udp | any | Turnable (test) |
| allow in | 57000/udp | any | Turnable (prod) |
| allow from 172.16.0.0/12 | 443/tcp | any | Caddy (docker) |
| route allow | wg0 to eth0 | | VPN clients to the internet |
| route allow | eth0 to wg0 | | Replies and return traffic |

The Docker rule lets containers reach Caddy on the host's port 443 through their bridge networks, since the `eth0` rule does not cover them.

## Docker and UFW
Docker publishes ports by writing its own iptables rules, which skip UFW's input chains. The block between `# BEGIN UFW AND DOCKER` and `# END UFW AND DOCKER` in `/etc/ufw/after.rules` closes that gap by filtering `DOCKER-USER`, the chain Docker evaluates first for forwarded traffic:

```
# BEGIN UFW AND DOCKER
*filter
:ufw-user-forward - [0:0]
:ufw-docker-logging-deny - [0:0]
:DOCKER-USER - [0:0]
-A DOCKER-USER -j ufw-user-forward

-A DOCKER-USER -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
-A DOCKER-USER -m conntrack --ctstate INVALID -j DROP
-A DOCKER-USER -i docker0 -o docker0 -j ACCEPT

-A DOCKER-USER -j RETURN -s 10.0.0.0/8
-A DOCKER-USER -j RETURN -s 172.16.0.0/12
-A DOCKER-USER -j RETURN -s 192.168.0.0/16

-A DOCKER-USER -m conntrack --ctstate NEW -d 10.0.0.0/8     -j ufw-docker-logging-deny
-A DOCKER-USER -m conntrack --ctstate NEW -d 172.16.0.0/12  -j ufw-docker-logging-deny
-A DOCKER-USER -m conntrack --ctstate NEW -d 192.168.0.0/16 -j ufw-docker-logging-deny

-A DOCKER-USER -j RETURN

-A ufw-docker-logging-deny -m limit --limit 3/min --limit-burst 10 -j LOG --log-prefix "[UFW DOCKER BLOCK] "
-A ufw-docker-logging-deny -j DROP
COMMIT
# END UFW AND DOCKER
```

In order, the chain does this:

1. Hands the packet to `ufw-user-forward` first, so any `ufw route allow` rule wins.
2. Passes established and related traffic, drops invalid packets, and accepts container to container traffic on `docker0`.
3. Passes anything coming from a private range (10/8, 172.16/12, 192.168/16), which covers containers and WireGuard peers.
4. Logs and drops new connections from anywhere else that are headed for a container address. Published container ports are therefore not reachable from the internet, and the log lines carry the `[UFW DOCKER BLOCK]` prefix, limited to 3 per minute.
5. Returns for everything else, so non-container forwarding is left to UFW.

Reload after editing the file:

```bash
ufw reload
```

## VPN eth1 redirect
[vpn-redirect](vpn-redirect) sends TCP port 443 traffic aimed at the addresses of `eth1` to port 8443 on the same host. Traffic for other interfaces is not touched.

It runs once at boot through an `@reboot` entry in root's crontab, see [Cron jobs](README.md#cron-jobs), and does this:

1. Takes a lock, so two runs cannot overlap.
2. Waits up to 120 seconds for `eth1` to get a global IPv4 address, and exits with an error if it never does.
3. Creates the `VPN_REDIRECT` chain in the `nat` table if needed, adds a `DNAT` rule to `:8443` for each address that lacks one, and deletes rules for addresses `eth1` no longer has. The chain is never flushed, so the redirect has no gap.
4. Jumps to the chain from the top of `PREROUTING` (outside traffic) and `OUTPUT` (traffic from the host itself), only if the jump is not already there.

The script is safe to run again, for example after the address on `eth1` changes. It adds only what is missing and leaves a single jump in each hook. Check the result with:

```bash
iptables -t nat -S VPN_REDIRECT
```

The redirect happens in `nat`, before filtering, so UFW sees the packet as port 8443. No UFW rule opens 8443.
