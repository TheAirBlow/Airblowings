#!/usr/bin/env python3
"""Generates the Grafana dashboards in dashboards/ (Grafana v2 format) from scratch, stdlib only.

    python3 grafana/build_dashboards.py && cd grafana && docker compose restart main

The Frostbite panels are adapted from the generator in the Frostbite repo.
"""
import copy
import json
import re
from pathlib import Path

OUT = Path(__file__).parent / "dashboards"


# --- Frostbite ---------------------------------------------------------------------------------------------------

def frostbite_classic():
    """Panels of the Frostbite dashboard, adapted from the generator in the Frostbite repo."""

    DS = {"type": "prometheus", "uid": "prometheus"}
    NODE = 'node=~"$node"'
    DAEMON = 'node=~"$node",daemon=~"$daemon"'

    # one colour per meaning, so the same thing looks the same on every panel
    DOWN, UP, GOOD, WARN, BAD, MUTED = "#4C9AFF", "#F5A623", "#3FB27F", "#E8A33D", "#E5534B", "#8A94A6"
    STATUS = {"active": GOOD, "on_hold": "#7AA2F7", "limited": WARN, "expired": BAD, "disabled": MUTED}

    _id = 0
    def nid():
        nonlocal _id
        _id += 1
        return _id

    def tgt(expr, legend="", ref="A", instant=False, fmt=None):
        t = {"datasource": DS, "expr": expr, "legendFormat": legend, "refId": ref, "editorMode": "code"}
        if instant:
            t["instant"], t["range"] = True, False
        if fmt:
            t["format"] = fmt
        return t

    def targets(items, instant=False, fmt=None):
        out = []
        for i, it in enumerate(items):
            if isinstance(it, str):
                it = (it, "")
            out.append(tgt(it[0], it[1], chr(65 + i), instant, fmt))
        return out

    def thresholds(steps):
        """steps: [(value or None, colour)]"""
        return {"mode": "absolute", "steps": [{"value": v, "color": c} for v, c in steps]}

    def by_name(regex, props):
        return {"matcher": {"id": "byRegexp", "options": regex}, "properties": props}

    def color_override(regex, colour):
        return by_name(regex, [{"id": "color", "value": {"mode": "fixed", "fixedColor": colour}}])

    def base(kind, title, items, w, h, unit=None, desc=None, instant=False, fmt=None):
        p = {
            "id": nid(), "type": kind, "title": title, "datasource": DS,
            "targets": targets(items, instant, fmt), "gridPos": {"w": w, "h": h, "x": 0, "y": 0},
            "fieldConfig": {"defaults": {}, "overrides": []}, "options": {},
        }
        if desc:
            p["description"] = desc
        if unit:
            p["fieldConfig"]["defaults"]["unit"] = unit
        return p

    def timeseries(title, items, unit=None, w=12, h=8, stack=False, desc=None, lo=None, hi=None, fill=12, overrides=(),
                   table_legend=False, bars=False, decimals=None, thresholds_=None, points=False, line=1.5, step=False):
        p = base("timeseries", title, items, w, h, unit, desc)
        d = p["fieldConfig"]["defaults"]
        d["custom"] = {
            "drawStyle": "bars" if bars else "line", "lineInterpolation": "stepAfter" if step else "smooth", "lineWidth": line,
            "fillOpacity": fill, "showPoints": "always" if points else "never", "pointSize": 4, "spanNulls": False,
            "stacking": {"mode": "normal" if stack else "none", "group": "A"},
            "axisBorderShow": False, "gradientMode": "opacity" if fill else "none",
        }
        if lo is not None:
            d["min"] = lo
        if hi is not None:
            d["max"] = hi
        if decimals is not None:
            d["decimals"] = decimals
        if thresholds_:
            d["thresholds"] = thresholds(thresholds_)
            d["custom"]["thresholdsStyle"] = {"mode": "dashed"}
        p["fieldConfig"]["overrides"] = list(overrides)
        p["options"] = {
            "legend": {"displayMode": "table" if table_legend else "list", "placement": "bottom", "showLegend": True,
                       "calcs": ["lastNotNull", "max"] if table_legend else []},
            "tooltip": {"mode": "multi", "sort": "desc"},
        }
        return p

    def stat(title, expr, unit=None, w=4, h=4, steps=None, desc=None, mappings=None, decimals=None, instant=False,
             text="auto", spark=True, color="value", reduce="lastNotNull", fixed=None):
        p = base("stat", title, [expr], w, h, unit, desc, instant)
        d = p["fieldConfig"]["defaults"]
        d["thresholds"] = thresholds(steps or [(None, "#5794F2")])
        d["color"] = {"mode": "fixed", "fixedColor": fixed} if fixed else {"mode": "thresholds"}
        if mappings:
            d["mappings"] = mappings
        if decimals is not None:
            d["decimals"] = decimals
        d["noValue"] = "–"
        p["options"] = {
            "reduceOptions": {"calcs": [reduce], "fields": "", "values": False}, "textMode": text, "colorMode": color,
            "graphMode": "area" if spark and not instant else "none", "justifyMode": "auto", "orientation": "auto",
        }
        return p

    def gauge(title, expr, unit="percentunit", w=4, h=6, lo=0, hi=1, steps=None, desc=None, instant=True):
        p = base("gauge", title, [expr], w, h, unit, desc, instant)
        d = p["fieldConfig"]["defaults"]
        d["min"], d["max"] = lo, hi
        d["thresholds"] = thresholds(steps or [(None, GOOD), (0.7, WARN), (0.9, BAD)])
        d["color"] = {"mode": "thresholds"}
        p["options"] = {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "showThresholdLabels": False, "showThresholdMarkers": True}
        return p

    def bargauge(title, items, unit=None, w=8, h=8, lo=0, hi=None, steps=None, desc=None, mode="gradient", horizontal=True,
                 overrides=(), colour=None, decimals=None):
        p = base("bargauge", title, items, w, h, unit, desc, instant=True)
        d = p["fieldConfig"]["defaults"]
        d["min"] = lo
        if hi is not None:
            d["max"] = hi
        d["thresholds"] = thresholds(steps or [(None, "#5794F2")])
        d["color"] = {"mode": "fixed", "fixedColor": colour} if colour else ({"mode": "thresholds"} if steps else {"mode": "palette-classic"})
        if decimals is not None:
            d["decimals"] = decimals
        d["noValue"] = "0"
        p["fieldConfig"]["overrides"] = list(overrides)
        p["options"] = {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "displayMode": mode,
            "orientation": "horizontal" if horizontal else "vertical", "showUnfilled": True, "valueMode": "color", "namePlacement": "auto",
            "minVizHeight": 12, "minVizWidth": 8, "sizing": "auto",
        }
        return p

    def pie(title, items, unit=None, w=6, h=8, desc=None, overrides=(), donut=True):
        p = base("piechart", title, items, w, h, unit, desc, instant=True)
        p["fieldConfig"]["defaults"]["color"] = {"mode": "palette-classic"}
        p["fieldConfig"]["defaults"]["noValue"] = "0"
        p["fieldConfig"]["overrides"] = list(overrides)
        p["options"] = {
            "pieType": "donut" if donut else "pie", "displayLabels": ["percent"], "tooltip": {"mode": "single", "sort": "none"},
            "legend": {"displayMode": "table", "placement": "right", "showLegend": True, "values": ["value"]},
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
        }
        return p

    def table(title, items, w=24, h=9, hide=(), rename=None, units=None, sort=None, desc=None, order=None, extra=(), mappings=None):
        """items: instant queries that share the same label set; they are merged into one row per series."""
        p = base("table", title, items, w, h, None, desc, instant=True, fmt="table")
        exclude = {"Time": True, "__name__": True, "job": True, "instance": True}
        for k in hide:
            exclude[k] = True
        organize = {"id": "organize", "options": {"excludeByName": exclude, "renameByName": rename or {}, "indexByName": {n: i for i, n in enumerate(order or [])}}}
        p["transformations"] = [{"id": "merge", "options": {}}, organize, *extra]
        overrides = []
        for name, unit in (units or {}).items():
            overrides.append({"matcher": {"id": "byName", "options": name}, "properties": [{"id": "unit", "value": unit}]})
        for name, props in (mappings or {}).items():
            overrides.append({"matcher": {"id": "byName", "options": name}, "properties": props})
        p["fieldConfig"]["overrides"] = overrides
        p["fieldConfig"]["defaults"]["custom"] = {"align": "auto", "cellOptions": {"type": "auto"}, "filterable": True}
        p["options"] = {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}}
        if sort:
            p["options"]["sortBy"] = [{"displayName": sort[0], "desc": sort[1]}]
        return p

    def cell_color(mapping):
        """a value mapping that tints a table cell: {value: (text, colour)}"""
        return [
            {"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}},
            {"id": "mappings", "value": [{"type": "value", "options": {str(k): {"text": t, "color": c, "index": i} for i, (k, (t, c)) in enumerate(mapping.items())}}]},
        ]

    def timeline(title, items, w=24, h=7, desc=None, mappings=None):
        p = base("state-timeline", title, items, w, h, None, desc)
        p["fieldConfig"]["defaults"].update({
            "custom": {"fillOpacity": 80, "lineWidth": 0}, "color": {"mode": "thresholds"},
            "mappings": mappings or [{"type": "value", "options": {"0": {"text": "down", "color": BAD, "index": 0}, "1": {"text": "up", "color": GOOD, "index": 1}}}],
            "thresholds": thresholds([(None, BAD), (1, GOOD)]),
        })
        p["options"] = {"mergeValues": True, "showValue": "never", "alignValue": "center", "rowHeight": 0.8, "legend": {"showLegend": False},
                        "tooltip": {"mode": "single", "sort": "none"}}
        return p

    def heatmap(title, expr, unit="s", w=12, h=8, desc=None):
        p = base("heatmap", title, [(expr, "{{le}}")], w, h, None, desc, fmt="heatmap")
        p["targets"][0]["format"] = "heatmap"
        p["fieldConfig"]["defaults"]["custom"] = {"scaleDistribution": {"type": "linear"}}
        p["options"] = {
            "calculate": False, "color": {"mode": "scheme", "scheme": "Turbo", "fill": "dark-orange", "scale": "exponential", "exponent": 0.5, "steps": 64, "reverse": False},
            "yAxis": {"axisPlacement": "left", "unit": unit}, "cellGap": 1, "legend": {"show": True},
            "tooltip": {"mode": "single", "yHistogram": True, "showColorScale": True}, "rowsFrame": {"layout": "auto"}, "filterValues": {"le": 1e-9},
        }
        return p

    def text(title, md, w=24, h=3):
        p = base("text", title, [], w, h)
        p["targets"] = []
        p["options"] = {"mode": "markdown", "content": md}
        p["transparent"] = True
        return p

    def quantiles(metric, by="", flt="", qs=(0.5, 0.95, 0.99)):
        """histogram_quantile targets for a histogram metric"""
        group = f"le, {by}" if by else "le"
        sel = f"{{{flt}}}" if flt else ""
        legend = f" {{{{{by}}}}}" if by else ""
        return [(f"histogram_quantile({q}, sum by ({group}) (rate({metric}_bucket{sel}[$__rate_interval])))", f"p{int(q * 100)}{legend}") for q in qs]

    def seconds_overrides(*names):
        return []

    # ---------------------------------------------------------------------------------------------------------------------

    rows = []  # (title, collapsed, [panels])

    def row(title, collapsed, panels):
        rows.append((title, collapsed, [p for p in panels if p is not None]))

    def skip(n=1):
        """consumes ids of panels that are no longer built, so the ids of the kept ones stay stable"""
        nonlocal _id
        _id += n

    UP_MAP = [{"type": "value", "options": {"0": {"text": "DOWN", "color": BAD, "index": 0}, "1": {"text": "UP", "color": GOOD, "index": 1}}}]
    YESNO = [{"type": "value", "options": {"0": {"text": "no", "color": MUTED, "index": 0}, "1": {"text": "yes", "color": GOOD, "index": 1}}}]
    STATUS_OVR = [color_override(k, v) for k, v in STATUS.items()]

    # ----- overview ------------------------------------------------------------------------------------------------------
    row("Overview", False, [
        stat("Panel", 'max(up{job="frostbite"})', mappings=UP_MAP, steps=[(None, BAD), (1, GOOD)], spark=False, desc="Whether Prometheus can scrape the panel.", instant=True),
        stat("Panel uptime", "time() - frostbite_start_time_seconds", "s", steps=[(None, WARN), (300, GOOD)], spark=False, instant=True),
        stat("Version", "frostbite_build_info", w=4, text="name", fixed="#7AA2F7", spark=False, instant=True, color="none")
            | {"targets": [tgt("frostbite_build_info", "{{version}} · {{revision}}", instant=True)]},
        stat("Users", "frostbite_users_count", fixed="#7AA2F7"),
        stat("Online now", "frostbite_online_users", fixed=GOOD, desc="Users with a live connection right now, as reported by the daemons."),
        stat("Active users", 'frostbite_users{status="active"}', fixed=GOOD),
        stat("Daemons online", "sum(frostbite_daemon_up and on(daemon_id) frostbite_daemon_enabled == 1) or vector(0)", steps=[(None, BAD), (1, GOOD)],
             desc="Enabled daemons with an open link."),
        stat("Daemons offline", "count(frostbite_daemon_up == 0 and on(daemon_id) frostbite_daemon_enabled == 1) or vector(0)", steps=[(None, GOOD), (1, BAD)]),
        stat("Download now", 'sum(rate(frostbite_traffic_billed_bytes_total{direction="down"}[$__rate_interval])) or vector(0)', "Bps", fixed=DOWN,
             desc="Billed traffic towards users, after each node's multiplier."),
        stat("Upload now", 'sum(rate(frostbite_traffic_billed_bytes_total{direction="up"}[$__rate_interval])) or vector(0)', "Bps", fixed=UP),
        stat("Traffic, last 24 h", 'sum(frostbite_node_traffic_window_bytes{window="24h"})', "bytes", fixed="#7AA2F7", instant=True,
             desc="Read from the hourly traffic table, so it is right even right after a restart."),
        stat("Alerts firing", 'count(ALERTS{alertstate="firing"}) or vector(0)', steps=[(None, GOOD), (1, BAD)], instant=True),
        timeseries("Throughput", [('sum(rate(frostbite_traffic_billed_bytes_total{direction="down"}[$__rate_interval]))', "download"),
                                  ('sum(rate(frostbite_traffic_billed_bytes_total{direction="up"}[$__rate_interval]))', "upload")], "Bps", w=12,
                   overrides=[color_override("download", DOWN), color_override("upload", UP)], table_legend=True,
                   desc="Billed traffic over every node. Counted from usage reports, so it starts when the panel does."),
        timeseries("People and daemons", [("frostbite_online_users", "online users"), ("frostbite_users_seen{within=\"1h\"}", "seen in the last hour"),
                                          ("sum(frostbite_daemon_up)", "daemons online")], w=12, table_legend=True,
                   desc="'Online users' is live from the daemons. 'Seen in the last hour' counts users whose traffic was booked."),
    ])

    # ----- users ---------------------------------------------------------------------------------------------------------
    USER_JOIN = "* on(user) group_left(status, plan, owner) frostbite_user_info"
    def user_series(metric, extra=""):
        return f"({metric} {USER_JOIN})" + extra

    row("Users", False, [
        pie("By status", ["sum by (status) (frostbite_users)"], w=6, overrides=STATUS_OVR),
        timeseries("Users over time", [("frostbite_users", "{{status}}")], w=12, stack=True, overrides=STATUS_OVR, fill=40, desc="Growth, and what happens to users as they hit limits or expire."),
        bargauge("Expiring soon", [('frostbite_users_expiring{within="1d"}', "within 1 day"), ('frostbite_users_expiring{within="3d"}', "within 3 days"),
                                   ('frostbite_users_expiring{within="7d"}', "within 7 days"), ('frostbite_users_expiring{within="30d"}', "within 30 days")],
                 w=6, steps=[(None, GOOD), (1, WARN), (10, BAD)], desc="Cumulative: a user ending tomorrow is in every row."),
        stat("Blocked", "frostbite_users_blocked", steps=[(None, GOOD), (1, WARN)], desc="Cut off for using more addresses than their limit allows."),
        stat("Over their limit", "frostbite_users_over_limit", steps=[(None, GOOD), (1, WARN)], desc="At or over the traffic limit. They become 'limited' on the next enforcement pass."),
        stat("Never connected", "frostbite_users_never_seen", fixed=MUTED),
        stat("Unlimited traffic", "frostbite_users_unlimited_traffic", fixed="#7AA2F7"),
        stat("Without expiry", "frostbite_users_without_expiry", fixed="#7AA2F7"),
        stat("Linked to Telegram", "frostbite_users_with_telegram", fixed="#7AA2F7"),
        bargauge("How much of their limit users used", [("frostbite_users_by_usage", "{{usage}}")], w=8, h=7,
                 overrides=[color_override("<10%", GOOD), color_override("10-50%", GOOD), color_override("50-80%", "#9BC53D"), color_override("80-95%", WARN),
                            color_override("95-100%", "#E8743B"), color_override(">=100%", BAD)], desc="Only users that have a traffic limit."),
        timeseries("Activity", [('frostbite_users_seen{within="3m"}', "last 3 minutes"), ('frostbite_users_seen{within="1h"}', "last hour"),
                                ('frostbite_users_seen{within="24h"}', "last 24 hours"), ('frostbite_users_seen{within="7d"}', "last 7 days")], w=8, h=7,
                   desc="Users whose traffic was booked within each window."),
        bargauge("New users", [('frostbite_users_created{within="24h"}', "last 24 hours"), ('frostbite_users_created{within="7d"}', "last 7 days"),
                               ('frostbite_users_created{within="30d"}', "last 30 days")], w=8, h=7, colour="#7AA2F7"),
        pie("Plans", ["sum by (plan) (frostbite_users_by_plan)"], w=6),
        pie("Owners", ["sum by (owner) (frostbite_owner_users)"], w=6, desc="Who created the users: admins and resellers."),
        pie("Reset schedule", ["sum by (strategy) (frostbite_users_by_reset_strategy)"], w=6),
        bargauge("Squads", [("frostbite_squad_users", "{{squad}}")], w=6, colour="#7AA2F7"),
        pie("Client apps", ["sum by (client) (frostbite_users_by_client)"], w=6, desc="From the user agent of each user's last subscription fetch."),
        pie("Device platforms", ["sum by (platform) (frostbite_devices_by_platform)"], w=6),
        timeseries("Subscription fetches by users", [('frostbite_users_subscription_fetched{within="5m"}', "last 5 minutes"), ('frostbite_users_subscription_fetched{within="1h"}', "last hour"),
                                                      ('frostbite_users_subscription_fetched{within="24h"}', "last 24 hours")], w=6),
        stat("Devices registered", "frostbite_devices", fixed="#7AA2F7", desc="Users with a device limit register each client the first time it fetches."),
        stat("With device limit", "frostbite_users_with_device_limit", fixed="#7AA2F7"),
        stat("With address limit", "frostbite_users_with_ip_limit", fixed="#7AA2F7"),
        stat("Never fetched sub", "frostbite_users_subscription_never_fetched", fixed=MUTED, desc="Nobody opened their subscription link yet."),
        stat("Online addresses", "frostbite_online_user_addresses", fixed=GOOD, desc="Distinct source addresses over all online users."),
        stat("Tags in use", "count(frostbite_users_by_tag) or vector(0)", fixed="#7AA2F7"),
        table("Heaviest users this period",
              [("topk(20, " + user_series("frostbite_user_traffic_used_bytes") + ")", ""),
               (user_series("frostbite_user_traffic_limit_bytes") + " and on(user) topk(20, frostbite_user_traffic_used_bytes)", ""),
               (user_series("frostbite_user_traffic_used_bytes / (frostbite_user_traffic_limit_bytes > 0)") + " and on(user) topk(20, frostbite_user_traffic_used_bytes)", ""),
               (user_series("(frostbite_user_expire_timestamp_seconds - time())") + " and on(user) topk(20, frostbite_user_traffic_used_bytes)", "")],
              w=12, h=10, hide=["Value #E"], rename={"Value #A": "Used", "Value #B": "Limit", "Value #C": "Of limit", "Value #D": "Expires in", "user": "User", "status": "Status", "plan": "Plan", "owner": "Owner"},
              units={"Used": "bytes", "Limit": "bytes", "Of limit": "percentunit", "Expires in": "s"}, sort=("Used", True),
              order=["User", "Status", "Plan", "Owner", "Used", "Limit", "Of limit", "Expires in"],
              mappings={"Status": cell_color({k: (k, v) for k, v in STATUS.items()})},
              desc="Needs per-user metrics (on by default). Traffic this period resets according to each user's schedule."),
        skip(),
        table("Connected right now",
              [(user_series("frostbite_user_online_addresses"), ""), (user_series("frostbite_user_traffic_used_bytes") + " and on(user) frostbite_user_online_addresses", "")],
              w=12, h=9, rename={"Value #A": "Addresses", "Value #B": "Used", "user": "User", "status": "Status", "plan": "Plan", "owner": "Owner"}, units={"Used": "bytes"},
              sort=("Addresses", True), order=["User", "Status", "Plan", "Owner", "Addresses", "Used"]),
        skip(),
    ])

    # ----- traffic -------------------------------------------------------------------------------------------------------
    BILLED = "frostbite_traffic_billed_bytes_total"
    row("Traffic", False, [
        timeseries("Download by node", [(f'sum by (node) (rate({BILLED}{{{NODE},direction="down"}}[$__rate_interval]))', "{{node}}")], "Bps", w=12, stack=True, fill=35, table_legend=True),
        timeseries("Upload by node", [(f'sum by (node) (rate({BILLED}{{{NODE},direction="up"}}[$__rate_interval]))', "{{node}}")], "Bps", w=12, stack=True, fill=35, table_legend=True),
        stat("Last hour", f'sum(frostbite_node_traffic_window_bytes{{{NODE},window="1h"}})', "bytes", fixed="#7AA2F7", instant=True),
        stat("Last 24 hours", f'sum(frostbite_node_traffic_window_bytes{{{NODE},window="24h"}})', "bytes", fixed="#7AA2F7", instant=True),
        stat("Last 7 days", f'sum(frostbite_node_traffic_window_bytes{{{NODE},window="7d"}})', "bytes", fixed="#7AA2F7", instant=True),
        stat("Last 30 days", f'sum(frostbite_node_traffic_window_bytes{{{NODE},window="30d"}})', "bytes", fixed="#7AA2F7", instant=True),
        stat("All recorded", f'sum(frostbite_node_traffic_window_bytes{{{NODE},window="all"}})', "bytes", fixed="#7AA2F7", instant=True,
             desc="Everything in the hourly table, which is kept for 400 days."),
        stat("Download share, 24 h", f'sum(frostbite_node_traffic_window_bytes{{{NODE},window="24h",direction="down"}}) / clamp_min(sum(frostbite_node_traffic_window_bytes{{{NODE},window="24h"}}), 1)',
             "percentunit", fixed=DOWN, instant=True),
        pie("Traffic by node, 7 days", [(f'sum by (node) (frostbite_node_traffic_window_bytes{{{NODE},window="7d"}})', "{{node}}")], "bytes", w=6),
        bargauge("Traffic by node", [(f'sum by (node) (frostbite_node_traffic_window_bytes{{{NODE},window="24h"}})', "{{node}} · 24 h"),
                                     (f'sum by (node) (frostbite_node_traffic_window_bytes{{{NODE},window="30d"}})', "{{node}} · 30 d")], "bytes", w=9, h=8),
        bargauge("Node traffic limit used", [(f'frostbite_node_traffic_used_bytes_total{{{NODE}}} / (frostbite_node_traffic_limit_bytes{{{NODE}}} > 0)', "{{node}}")], "percentunit", w=9, h=8, hi=1,
                 steps=[(None, GOOD), (0.7, WARN), (0.9, BAD)], desc="Nodes with a traffic limit only. Counts raw traffic, before the multiplier."),
        timeseries("Rolling 24 hour traffic", [(f'sum(increase({BILLED}{{{NODE},direction="down"}}[1d]))', "download"), (f'sum(increase({BILLED}{{{NODE},direction="up"}}[1d]))', "upload")],
                   "bytes", w=12, overrides=[color_override("download", DOWN), color_override("upload", UP)],
                   desc="Traffic of the 24 hours before each point, from the panel's own counters."),
        timeseries("Raw and billed throughput", [(f'sum(rate(frostbite_traffic_raw_bytes_total{{{NODE}}}[$__rate_interval]))', "raw (as reported)"),
                                                 (f'sum(rate({BILLED}{{{NODE}}}[$__rate_interval]))', "billed (after multiplier)")], "Bps", w=12,
                   desc="They differ when a node has a multiplier other than 1, or when usage belongs to users that no longer exist."),
        timeseries("Heaviest users", [("topk(10, sum by (user) (rate(frostbite_user_traffic_lifetime_bytes_total[$__rate_interval])))", "{{user}}")], "Bps", w=12, table_legend=True,
                   desc="Per-user throughput. Needs per-user metrics, and resolves to the scrape interval."),
        timeseries("Users hitting limits", [("sum(increase(frostbite_traffic_limit_hits_total[$__rate_interval]))", "usage reports at or over the limit"),
                                            ('sum(increase(frostbite_ip_limit_blocks_total[$__rate_interval]))', "address limit blocks"),
                                            ('sum(increase(frostbite_quota_user_changes_total{change="users limited"}[$__rate_interval]))', "users limited"),
                                            ('sum(increase(frostbite_quota_user_changes_total{change="users expired"}[$__rate_interval]))', "users expired"),
                                            ('sum(increase(frostbite_quota_user_changes_total{change="traffic reset"}[$__rate_interval]))', "traffic resets")], w=12, bars=True, fill=60, line=0),
        table("Nodes",
              [(f'frostbite_node_info{{{NODE}}}', ""),
               (f'frostbite_node_enabled{{{NODE}}}', ""),
               (f'frostbite_node_traffic_multiplier{{{NODE}}}', ""),
               (f'sum by (node_id, node) (frostbite_node_traffic_window_bytes{{{NODE},window="24h",direction="down"}})', ""),
               (f'sum by (node_id, node) (frostbite_node_traffic_window_bytes{{{NODE},window="24h",direction="up"}})', ""),
               (f'frostbite_node_active_users{{{NODE},window="24h"}}', ""),
               (f'frostbite_node_traffic_used_bytes_total{{{NODE}}}', ""),
               (f'frostbite_node_traffic_limit_bytes{{{NODE}}}', "")],
              w=24, h=7, hide=["window", "Value #A"],
              rename={"Value #B": "Enabled", "Value #C": "Multiplier", "Value #D": "Down 24 h", "Value #E": "Up 24 h", "Value #F": "Users 24 h", "Value #G": "Raw total", "Value #H": "Limit",
                      "node": "Node", "node_id": "ID", "address": "Address", "country": "Country", "tags": "Tags"},
              units={"Down 24 h": "bytes", "Up 24 h": "bytes", "Raw total": "bytes", "Limit": "bytes"},
              order=["Node", "Address", "Country", "Tags", "Enabled", "Multiplier", "Down 24 h", "Up 24 h", "Users 24 h", "Raw total", "Limit"],
              mappings={"Enabled": cell_color({"0": ("no", MUTED), "1": ("yes", GOOD)})}, sort=("Down 24 h", True)),
        table("Most traffic ever", [("topk(20, " + user_series("frostbite_user_traffic_lifetime_bytes_total") + ")", "")], w=12, h=9,
              rename={"Value": "Lifetime", "user": "User", "status": "Status", "plan": "Plan", "owner": "Owner"}, units={"Lifetime": "bytes"}, sort=("Lifetime", True),
              order=["User", "Status", "Plan", "Owner", "Lifetime"], mappings={"Status": cell_color({k: (k, v) for k, v in STATUS.items()})}),
        bargauge("Traffic by owner", [("sort_desc(frostbite_owner_users_traffic_used_bytes)", "{{owner}}")], "bytes", w=12, h=9, colour="#7AA2F7",
                 desc="Traffic used this period by the users of each administrator."),
    ])

    # ----- nodes and daemons ---------------------------------------------------------------------------------------------
    DAEMON_LEGEND = "{{node}} · {{daemon}}"
    row("Nodes and daemons", False, [
        timeline("Daemon link", [(f'frostbite_daemon_up{{{DAEMON}}}', DAEMON_LEGEND)], w=24, h=7,
                 desc="Green while the daemon has an open link to the panel. A daemon that is disabled shows as down."),
        table("Daemons",
              [(f'frostbite_daemon_info{{{DAEMON}}}', ""),
               (f'frostbite_daemon_up{{{DAEMON}}}', ""),
               (f'frostbite_daemon_enabled{{{DAEMON}}}', ""),
               (f'frostbite_daemon_in_sync{{{DAEMON}}}', ""),
               (f'frostbite_daemon_applied_revision{{{DAEMON}}}', ""),
               (f'frostbite_daemon_desired_revision{{{DAEMON}}}', ""),
               (f'frostbite_daemon_enabled_inbounds{{{DAEMON}}}', ""),
               (f'frostbite_daemon_online_users{{{DAEMON}}}', ""),
               (f'frostbite_daemon_connected_since_timestamp_seconds{{{DAEMON}}} * 1000', ""),
               (f'frostbite_daemon_last_seen_timestamp_seconds{{{DAEMON}}} * 1000', "")],
              w=24, h=9, hide=["Value #A", "daemon_id", "node_id", "log_level"],
              rename={"Value #B": "Link", "Value #C": "Enabled", "Value #D": "In sync", "Value #E": "Applied", "Value #F": "Wanted", "Value #G": "Inbounds", "Value #H": "Users",
                      "Value #I": "Connected since", "Value #J": "Last seen", "node": "Node", "daemon": "Daemon", "kind": "Kind", "core_version": "Core", "agent_version": "Agent",
                      "hostname": "Host", "os": "OS", "arch": "Arch", "kernel": "Kernel"},
              units={}, order=["Node", "Daemon", "Kind", "Link", "In sync", "Enabled", "Core", "Agent", "Applied", "Wanted", "Inbounds", "Users", "Host", "OS", "Arch", "Kernel", "Connected since", "Last seen"],
              mappings={"Link": cell_color({"0": ("down", BAD), "1": ("up", GOOD)}), "In sync": cell_color({"0": ("no", WARN), "1": ("yes", GOOD)}),
                        "Enabled": cell_color({"0": ("no", MUTED), "1": ("yes", GOOD)}),
                        "Connected since": [{"id": "unit", "value": "dateTimeFromNow"}], "Last seen": [{"id": "unit", "value": "dateTimeFromNow"}]},
              sort=("Node", False),
              desc="'Connected since' and 'Last seen' are relative to now; 'In sync' means the daemon runs the revision the panel wants and reported no error."),
        skip(),
        skip(),
        skip(),
        skip(),
        timeseries("Users per daemon", [(f'frostbite_daemon_online_users{{{DAEMON}}}', DAEMON_LEGEND)], w=12, stack=True, fill=30),
        timeseries("Addresses per daemon", [(f'frostbite_daemon_online_addresses{{{DAEMON}}}', DAEMON_LEGEND)], w=12, stack=True, fill=30),
        skip(),
        timeseries("CPU", [(f'frostbite_host_cpu_ratio{{{DAEMON}}}', DAEMON_LEGEND)], "percentunit", w=8, lo=0, hi=1, thresholds_=[(None, "green"), (0.9, "red")]),
        timeseries("Memory", [(f'frostbite_host_memory_used_bytes{{{DAEMON}}} / frostbite_host_memory_total_bytes{{{DAEMON}}}', DAEMON_LEGEND)], "percentunit", w=8, lo=0, hi=1,
                   thresholds_=[(None, "green"), (0.92, "red")], desc="Used memory excludes reclaimable cache."),
        timeseries("Disk used", [(f'frostbite_host_disk_used_bytes{{{DAEMON}}} / frostbite_host_disk_total_bytes{{{DAEMON}}}', DAEMON_LEGEND)], "percentunit", w=8, lo=0, hi=1,
                   thresholds_=[(None, "green"), (0.9, "red")], desc="The root filesystem."),
        timeseries("Network out", [(f'frostbite_host_network_up_bytes_per_second{{{DAEMON}}}', DAEMON_LEGEND)], "Bps", w=8,
                   desc="Every non loopback interface, so traffic through docker bridges can be counted twice."),
        timeseries("Network in", [(f'frostbite_host_network_down_bytes_per_second{{{DAEMON}}}', DAEMON_LEGEND)], "Bps", w=8),
        timeseries("Packets", [(f'frostbite_host_network_up_packets_per_second{{{DAEMON}}}', "{{node}} · {{daemon}} out"), (f'frostbite_host_network_down_packets_per_second{{{DAEMON}}}', "{{node}} · {{daemon}} in")], "pps", w=8),
        timeseries("Load average", [(f'frostbite_host_load1{{{DAEMON}}}', "{{node}} · {{daemon}} 1m"), (f'frostbite_host_load5{{{DAEMON}}}', "{{node}} · {{daemon}} 5m"), (f'frostbite_host_load15{{{DAEMON}}}', "{{node}} · {{daemon}} 15m")], w=8),
        timeseries("Swap", [(f'frostbite_host_swap_used_bytes{{{DAEMON}}}', DAEMON_LEGEND)], "bytes", w=8, desc="Empty on hosts without swap."),
        timeseries("Disk throughput", [(f'frostbite_host_disk_read_bytes_per_second{{{DAEMON}}}', "{{node}} · {{daemon}} read"), (f'frostbite_host_disk_write_bytes_per_second{{{DAEMON}}}', "{{node}} · {{daemon}} write")], "Bps", w=8),
        timeseries("TCP connections", [(f'frostbite_host_tcp_connections{{{DAEMON}}}', "{{node}} · {{daemon}} established"), (f'frostbite_host_tcp_time_wait{{{DAEMON}}}', "{{node}} · {{daemon}} time-wait")], w=8),
        timeseries("Sockets", [(f'frostbite_host_tcp_sockets_in_use{{{DAEMON}}}', "{{node}} · {{daemon}} tcp"), (f'frostbite_host_udp_sockets_in_use{{{DAEMON}}}', "{{node}} · {{daemon}} udp")], w=8),
        timeseries("Network errors and drops", [(f'frostbite_host_network_errors_per_second{{{DAEMON}}}', DAEMON_LEGEND)], "ops", w=8, desc="Errors and drops per second, summed over interfaces."),
        timeseries("File descriptors", [(f'frostbite_host_open_files{{{DAEMON}}} / frostbite_host_max_open_files{{{DAEMON}}}', DAEMON_LEGEND)], "percentunit", w=8, lo=0, hi=1,
                   thresholds_=[(None, "green"), (0.8, "red")], desc="Allocated system wide, against the kernel limit."),
        timeseries("Processes", [(f'frostbite_host_processes{{{DAEMON}}}', DAEMON_LEGEND)], w=8),
        bargauge("Host uptime", [(f'frostbite_host_uptime_seconds{{{DAEMON}}}', DAEMON_LEGEND)], "s", w=8, colour="#7AA2F7"),
        timeseries("Daemon goroutines", [(f'frostbite_agent_goroutines{{{DAEMON}}}', DAEMON_LEGEND)], w=8, desc="Of the daemon program itself, not the core it drives."),
        timeseries("Daemon heap", [(f'frostbite_agent_heap_bytes{{{DAEMON}}}', DAEMON_LEGEND)], "bytes", w=8),
        bargauge("Daemon uptime", [(f'frostbite_agent_uptime_seconds{{{DAEMON}}}', DAEMON_LEGEND)], "s", w=8, colour="#7AA2F7"),
        timeseries("Report age", [(f'frostbite_host_sample_age_seconds{{{DAEMON}}}', DAEMON_LEGEND)], "s", w=12, thresholds_=[(None, "green"), (60, "red")],
                   desc="Seconds since the daemon last sent its health. Should stay under 15."),
        timeseries("Daemon link traffic", [('sum(rate(frostbite_link_received_bytes_total[$__rate_interval]))', "from daemons"), ('sum(rate(frostbite_link_sent_bytes_total[$__rate_interval]))', "to daemons")], "Bps", w=12),
        skip(),
        skip(),
    ])

    # ----- configuration -------------------------------------------------------------------------------------------------
    skip(22 + 15 + 14 + 24 + 25)

    row("Panel process", True, [
        stat("Goroutines", "go_goroutines{job=\"frostbite\"}", fixed="#7AA2F7"),
        stat("Memory (RSS)", "frostbite_process_resident_memory_bytes", "bytes", fixed="#7AA2F7"),
        stat("Heap in use", "go_memstats_heap_inuse_bytes{job=\"frostbite\"}", "bytes", fixed="#7AA2F7"),
        stat("Open files", "frostbite_process_open_fds", fixed="#7AA2F7"),
        stat("Threads", "go_threads{job=\"frostbite\"}", fixed="#7AA2F7"),
        stat("Go", "frostbite_build_info", text="name", fixed=MUTED, spark=False, instant=True, color="none") | {"targets": [tgt("frostbite_build_info", "{{go_version}} {{goos}}/{{goarch}}", instant=True)]},
        timeseries("Memory", [("frostbite_process_resident_memory_bytes", "resident"), ("go_memstats_heap_inuse_bytes{job=\"frostbite\"}", "heap in use"), ("go_memstats_stack_inuse_bytes{job=\"frostbite\"}", "stacks"),
                              ("go_memstats_sys_bytes{job=\"frostbite\"}", "obtained from the system")], "bytes", w=8),
        timeseries("CPU", [("rate(frostbite_process_cpu_seconds_total[$__rate_interval])", "cores used")], w=8, desc="1 means one full core."),
        timeseries("Goroutines and threads", [("go_goroutines{job=\"frostbite\"}", "goroutines"), ("go_threads{job=\"frostbite\"}", "threads")], w=8),
        timeseries("Garbage collection", [("rate(go_gc_duration_seconds_count{job=\"frostbite\"}[$__rate_interval])", "cycles per second")], w=8),
        timeseries("GC pause", [("rate(go_gc_duration_seconds_sum{job=\"frostbite\"}[$__rate_interval]) / rate(go_gc_duration_seconds_count{job=\"frostbite\"}[$__rate_interval])", "average"), ("go_gc_duration_seconds{job=\"frostbite\",quantile=\"1\"}", "longest so far")], "s", w=8),
        timeseries("Allocation rate", [("rate(go_memstats_alloc_bytes_total{job=\"frostbite\"}[$__rate_interval])", "allocated")], "Bps", w=8),
        timeseries("File descriptors", [("frostbite_process_open_fds", "open"), ("frostbite_process_max_fds", "limit")], w=8),
        timeseries("Network of the panel process", [("rate(frostbite_process_network_receive_bytes_total[$__rate_interval])", "received"), ("rate(frostbite_process_network_transmit_bytes_total[$__rate_interval])", "sent")], "Bps", w=8),
        timeseries("Scrape time", [('scrape_duration_seconds{job="frostbite"}', "scrape")], "s", w=4, desc="How long Prometheus waits for /metrics. Mostly the database queries, which are cached for 10 seconds."),
        timeseries("Series exposed", [('scrape_samples_scraped{job="frostbite"}', "series")], w=4, desc="Grows with users when per-user metrics are on, and with nodes and inbounds."),
    ])

    # ----- panel host ----------------------------------------------------------------------------------------------------
    skip(13 + 11)

    # ---------------------------------------------------------------------------------------------------------------------

    def layout(panels, y0):
        """flows panels left to right, wrapping at 24 columns, and returns the next free y"""
        x, y, tallest = 0, y0, 0
        for p in panels:
            w, h = p["gridPos"]["w"], p["gridPos"]["h"]
            if x + w > 24:
                x, y, tallest = 0, y + tallest, 0
            p["gridPos"] = {"x": x, "y": y, "w": w, "h": h}
            x += w
            tallest = max(tallest, h)
        return y + tallest

    out, y = [], 0
    for title, collapsed, panels in rows:
        r = {"id": nid(), "type": "row", "title": title, "collapsed": collapsed, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}
        end = layout(panels, y + 1)
        if collapsed:
            r["panels"] = panels
            out.append(r)
            y += 1
        else:
            out.append(r)
            out.extend(panels)
            y = end

    def var_query(name, label, query, include_all=True):
        return {
            "name": name, "label": label, "type": "query", "datasource": DS, "multi": True, "includeAll": include_all, "allValue": ".*",
            "current": {"selected": True, "text": ["All"], "value": ["$__all"]}, "refresh": 2, "sort": 1,
            "query": {"query": query, "refId": "var"}, "definition": query, "regex": "", "skipUrlSync": False,
        }

    dashboard = {
        "uid": "frostbite", "title": "Frostbite", "tags": ["frostbite", "vpn"], "timezone": "browser", "editable": True, "graphTooltip": 1,
        "schemaVersion": 39, "version": 1, "refresh": "30s", "time": {"from": "now-6h", "to": "now"}, "timepicker": {"refresh_intervals": ["10s", "30s", "1m", "5m", "15m", "1h"]},
        "fiscalYearStartMonth": 0, "liveNow": False, "weekStart": "monday",
        "annotations": {"list": [{
            "builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True, "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard",
        }, {
            "datasource": DS, "enable": True, "iconColor": "#E5534B", "name": "Daemon reconnects", "expr": 'increase(frostbite_link_connections_total[1m]) > 0',
            "titleFormat": "{{kind}} daemon connected", "step": "1m", "hide": True,
        }]},
        "templating": {"list": [
            var_query("node", "Node", "label_values(frostbite_node_info, node)"),
            var_query("daemon", "Daemon", 'label_values(frostbite_daemon_info{node=~"$node"}, daemon)'),
        ]},
        "links": [{"title": "Prometheus", "type": "link", "url": "http://127.0.0.1:9090", "targetBlank": True, "icon": "external link"}],
        "panels": out,
    }

    return dashboard


# --- Airblowings and Antimom -------------------------------------------------------------------------------------

DS = {"type": "prometheus", "uid": "prometheus"}
RI = "$__rate_interval"

PROJECT = "container_label_com_docker_compose_project"
SERVICE = "container_label_com_docker_compose_service"
CONTAINERS = f'{SERVICE}!~"|wait-for-db"'
FS = 'fstype!~"tmpfs|overlay|squashfs|ramfs|devtmpfs|nsfs|fuse.*"'

GREEN, YELLOW, ORANGE, RED = "green", "yellow", "orange", "red"


def steps(*pairs):
    """steps((GREEN, None), (YELLOW, 70), (RED, 90))"""
    return [{"color": c, "value": v} for c, v in pairs]


def app(expr, agg="sum"):
    """Aggregates a per-container expression under a readable name ('frostbite / backend', 'grafana')."""
    inner = f"{agg} by ({PROJECT}, {SERVICE}) ({expr})"
    joined = f'label_join({inner}, "app", " / ", "{PROJECT}", "{SERVICE}")'
    return f'label_replace({joined}, "app", "$1", "app", "(.+) / main")'


class Dashboard:
    def __init__(self, uid, title, tags, time_from="now-6h"):
        self.uid, self.title, self.tags, self.time_from = uid, title, tags, time_from
        self.panels, self.y, self.x, self.row_h, self.next_id = [], 0, 0, 0, 1

    def row(self, title):
        self._wrap_up()
        self.panels.append({
            "id": self._id(), "type": "row", "title": title, "collapsed": False,
            "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y}, "panels": [],
        })
        self.y += 1

    def add(self, panel, w, h):
        if self.x + w > 24:
            self._wrap_up()
        panel["id"] = self._id()
        panel["gridPos"] = {"h": h, "w": w, "x": self.x, "y": self.y}
        self.panels.append(panel)
        self.x += w
        self.row_h = max(self.row_h, h)

    def _wrap_up(self):
        if self.x:
            self.y += self.row_h
        self.x, self.row_h = 0, 0

    def _id(self):
        self.next_id += 1
        return self.next_id - 1

    def build(self):
        self._wrap_up()
        return {
            "uid": self.uid, "title": self.title, "tags": self.tags,
            "timezone": "browser", "editable": True, "graphTooltip": 1,
            "schemaVersion": 39, "version": 1, "refresh": "30s",
            "time": {"from": self.time_from, "to": "now"},
            "timepicker": {"refresh_intervals": ["15s", "30s", "1m", "5m", "15m"]},
            "fiscalYearStartMonth": 0, "liveNow": False, "weekStart": "monday",
            "annotations": {"list": []}, "templating": {"list": []},
            "links": [{
                "type": "dashboards", "title": "Dashboards", "tags": ["airblowings"],
                "asDropdown": True, "includeVars": False, "keepTime": True,
            }],
            "panels": self.panels,
        }


def targets(queries, instant=False, fmt=None):
    out = []
    for i, q in enumerate(queries):
        expr, legend = q if isinstance(q, tuple) else (q, "")
        t = {"refId": chr(65 + i), "datasource": DS, "expr": expr,
             "legendFormat": legend, "editorMode": "code"}
        if instant:
            t.update(instant=True, range=False)
        else:
            t["range"] = True
        if fmt:
            t["format"] = fmt
        out.append(t)
    return out


def panel(kind, title, queries, unit="short", desc="", defaults=None, overrides=None,
          options=None, instant=False, fmt=None, transformations=None, interval=None):
    d = {"unit": unit, "noValue": "No data",
         "color": {"mode": "palette-classic"},
         "thresholds": {"mode": "absolute", "steps": steps((GREEN, None))}}
    d.update(defaults or {})
    p = {
        "type": kind, "title": title, "description": desc, "datasource": DS,
        "targets": targets(queries, instant, fmt),
        "fieldConfig": {"defaults": d, "overrides": overrides or []},
        "options": options or {},
    }
    if transformations:
        p["transformations"] = transformations
    if interval:
        p["interval"] = interval
    return p


def stat(title, expr, unit="short", desc="", color=GREEN, thresholds=None, graph=True,
         mappings=None, decimals=None, max_points=None):
    defaults = {"color": {"mode": "thresholds" if thresholds else "fixed", "fixedColor": color},
                "mappings": mappings or [], "noValue": "-"}
    if thresholds:
        defaults["thresholds"] = {"mode": "absolute", "steps": thresholds}
    if decimals is not None:
        defaults["decimals"] = decimals
    p = panel("stat", title, [expr], unit, desc, defaults, options={
        "colorMode": "value", "graphMode": "area" if graph else "none", "justifyMode": "auto",
        "textMode": "auto", "wideLayout": True,
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
    })
    if max_points:
        p["maxDataPoints"] = max_points
    return p


def gauge(title, expr, thresholds, unit="percentunit", desc="", vmin=0, vmax=1):
    defaults = {"color": {"mode": "thresholds"}, "min": vmin, "max": vmax,
                "thresholds": {"mode": "absolute", "steps": thresholds}}
    return panel("gauge", title, [expr], unit, desc, defaults, options={
        "showThresholdLabels": False, "showThresholdMarkers": True,
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
    })


def timeseries(title, queries, unit="short", desc="", stack=False, fill=10, vmax=None,
               bars=False, thresholds=None, colors=None, negative=(), interval=None, legend_calcs=()):
    custom = {
        "drawStyle": "bars" if bars else "line", "lineWidth": 1 if bars else 2,
        "fillOpacity": 70 if bars else fill, "gradientMode": "none" if bars else "opacity",
        "lineInterpolation": "smooth", "showPoints": "never", "spanNulls": False,
        "axisSoftMin": 0, "barAlignment": 1 if bars else 0,
        "stacking": {"mode": "normal" if stack or bars else "none", "group": "A"},
        "thresholdsStyle": {"mode": "line" if thresholds else "off"},
    }
    defaults = {"custom": custom, "min": 0, "noValue": "0"}
    if vmax is not None:
        defaults["max"] = vmax
    if thresholds:
        defaults["thresholds"] = {"mode": "absolute", "steps": thresholds}
    overrides = []
    for name, color in (colors or {}).items():
        overrides.append({"matcher": {"id": "byName", "options": name},
                          "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": color}}]})
    for name in negative:
        overrides.append({"matcher": {"id": "byName", "options": name},
                          "properties": [{"id": "custom.transform", "value": "negative-Y"}]})
    if negative:
        defaults.pop("min")
    return panel("timeseries", title, queries, unit, desc, defaults, overrides, options={
        "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True,
                   "calcs": list(legend_calcs)},
        "tooltip": {"mode": "multi", "sort": "desc"},
    }, interval=interval)


def bargauge(title, queries, unit="short", desc="", thresholds=None, vmin=0, vmax=None, mappings=None):
    defaults = {"min": vmin, "mappings": mappings or [],
                "color": {"mode": "thresholds" if thresholds else "palette-classic"}}
    if vmax is not None:
        defaults["max"] = vmax
    if thresholds:
        defaults["thresholds"] = {"mode": "absolute", "steps": thresholds}
    return panel("bargauge", title, queries, unit, desc, defaults, instant=True, options={
        "displayMode": "gradient", "orientation": "horizontal", "valueMode": "color",
        "showUnfilled": True, "minVizHeight": 16,
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
    })


def piechart(title, queries, unit="short", desc=""):
    return panel("piechart", title, queries, unit, desc, instant=True, options={
        "pieType": "donut", "displayLabels": ["percent"],
        "legend": {"displayMode": "table", "placement": "right", "showLegend": True,
                   "values": ["value"]},
        "tooltip": {"mode": "single"},
        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
    })


UP_DOWN = [{"type": "value", "options": {
    "0": {"text": "Down", "color": RED, "index": 0},
    "1": {"text": "Up", "color": GREEN, "index": 1}}}]


def state_timeline(title, queries, desc=""):
    defaults = {"color": {"mode": "thresholds"}, "mappings": UP_DOWN, "noValue": "No data",
                "thresholds": {"mode": "absolute", "steps": steps((RED, None), (GREEN, 1))},
                "custom": {"fillOpacity": 75, "lineWidth": 0}}
    return panel("state-timeline", title, queries, "short", desc, defaults, options={
        "mergeValues": True, "showValue": "never", "alignValue": "center", "rowHeight": 0.85,
        "legend": {"showLegend": False}, "tooltip": {"mode": "single"},
    }, interval="1m")


def table(title, queries, desc="", transformations=None, overrides=None):
    return panel("table", title, queries, "short", desc, {"custom": {"align": "auto", "cellOptions": {"type": "auto"}}},
                 overrides, options={"showHeader": True, "cellHeight": "sm"},
                 instant=True, fmt="table", transformations=transformations)


def value_map(mapping):
    return [{"type": "value", "options": {k: {"text": v, "index": i} for i, (k, v) in enumerate(mapping.items())}}]


def override(field, **props):
    return {"matcher": {"id": "byName", "options": field},
            "properties": [{"id": k, "value": v} for k, v in props.items()]}


def overview():
    d = Dashboard("airblowings", "Airblowings", ["airblowings"])

    d.row("Status")
    d.add(state_timeline("Services", [
        ("max by (service) (probe_success)", "{{service}}"),
        ("max(pg_up)", "PostgreSQL"),
        ("max(mongodb_up)", "MongoDB"),
        ('max(up{job="frostbite"})', "Frostbite panel"),
    ], "Whether each service answers its health check"), 10, 7)
    d.add(stat("Alerts firing", 'count(ALERTS{alertstate="firing"}) or vector(0)',
               desc="Alerts that are active right now", graph=False,
               thresholds=steps((GREEN, None), (ORANGE, 1), (RED, 3))), 3, 7)
    d.add(stat("Host uptime", "time() - max(node_boot_time_seconds)", "s", graph=False, color="blue"), 5, 7)
    d.add(stat("Containers running",
               f'count(group by ({PROJECT}, {SERVICE}) (container_last_seen{{{CONTAINERS}}} > time() - 60))',
               graph=False, color="blue"), 3, 7)
    d.add(stat("Disk used", 'max(1 - node_filesystem_avail_bytes{mountpoint="/",' + FS + '} '
               '/ node_filesystem_size_bytes{mountpoint="/",' + FS + '})', "percentunit", graph=False,
               thresholds=steps((GREEN, None), (YELLOW, 0.75), (RED, 0.9))), 3, 7)
    d.add(table("Active alerts", ['ALERTS{alertstate="firing"}'], "Everything that is currently firing",
                transformations=[{"id": "organize", "options": {
                    "includeByName": {"alertname": True, "severity": True, "service": True},
                    "indexByName": {"alertname": 0, "service": 1, "severity": 2},
                    "renameByName": {"alertname": "Alert", "severity": "Severity", "service": "Service"}}}],
                overrides=[override("Severity", mappings=value_map({"critical": "Critical", "warning": "Warning"}),
                                    **{"custom.cellOptions": {"type": "color-text"}},
                                    color={"mode": "thresholds"}),
                           override("Alert", mappings=value_map({
                               "ServiceDown": "Service is down", "ServiceSlow": "Service is slow",
                               "ContainerRestarting": "Container is crash-looping",
                               "ContainerOomKilled": "Container ran out of memory",
                               "ContainerMemoryNearLimit": "Container near memory limit",
                               "PostgresDown": "PostgreSQL is down",
                               "PostgresConnectionsHigh": "PostgreSQL connections high",
                               "PostgresDeadlocks": "PostgreSQL deadlocks",
                               "PostgresLongTransaction": "PostgreSQL long transaction",
                               "MongoDown": "MongoDB is down", "MongoConnectionsHigh": "MongoDB connections high",
                               "ScrapeTargetDown": "Metrics source unreachable",
                               "AlertmanagerNotificationsFailing": "Alert delivery failing",
                               "PrometheusRuleFailures": "Alert rules failing",
                               "HostRebooted": "Host rebooted", "HighCpu": "High CPU",
                               "HighMemory": "High memory", "DiskAlmostFull": "Disk almost full",
                               "DiskFillingUp": "Disk filling up"}))]), 24, 6)
    d.add(timeseries("Response time", [("max by (service) (probe_duration_seconds)", "{{service}}")], "s",
                     "How long each health check takes", fill=5), 24, 7)

    d.row("Host")
    cpu = '100 - avg(rate(node_cpu_seconds_total{mode="idle"}[' + RI + '])) * 100'
    d.add(gauge("CPU", f"({cpu}) / 100", steps((GREEN, None), (YELLOW, 0.7), (RED, 0.9))), 4, 6)
    d.add(gauge("Memory", "1 - max(node_memory_MemAvailable_bytes) / max(node_memory_MemTotal_bytes)",
                steps((GREEN, None), (YELLOW, 0.75), (RED, 0.9))), 4, 6)
    d.add(gauge("Swap", "1 - max(node_memory_SwapFree_bytes) / clamp_min(max(node_memory_SwapTotal_bytes), 1)",
                steps((GREEN, None), (YELLOW, 0.3), (RED, 0.7))), 4, 6)
    d.add(gauge("Load (5 min)", 'max(node_load5) / count(count by (cpu) (node_cpu_seconds_total{mode="idle"}))',
                steps((GREEN, None), (YELLOW, 0.8), (RED, 1.2)), "percentunit", "Load average relative to the CPU core count", 0, 2), 4, 6)
    d.add(bargauge("Disk space used", [
        ('1 - node_filesystem_avail_bytes{' + FS + '} / node_filesystem_size_bytes{' + FS + '}', "{{mountpoint}}")],
        "percentunit", thresholds=steps((GREEN, None), (YELLOW, 0.75), (RED, 0.9)), vmax=1), 8, 6)
    d.add(timeseries("CPU usage", [
        (f'avg by (mode) (rate(node_cpu_seconds_total{{mode=~"user|system|iowait|steal"}}[{RI}]))', "{{mode}}")],
        "percentunit", stack=True, vmax=1, desc="Share of total CPU time by kind of work",
        colors={"user": "blue", "system": "orange", "iowait": "red", "steal": "purple"}), 12, 8)
    d.add(timeseries("Memory", [
        ("max(node_memory_MemTotal_bytes - node_memory_MemFree_bytes - node_memory_Buffers_bytes - node_memory_Cached_bytes - node_memory_SReclaimable_bytes)", "Used"),
        ("max(node_memory_Buffers_bytes + node_memory_Cached_bytes + node_memory_SReclaimable_bytes)", "Cache"),
        ("max(node_memory_MemFree_bytes)", "Free")],
        "bytes", stack=True, fill=40, colors={"Used": "blue", "Cache": "orange", "Free": "green"}), 12, 8)
    nic = 'device!~"lo|veth.*|docker.*|br-.*|virbr.*"'
    d.add(timeseries("Network traffic", [
        (f"sum(rate(node_network_receive_bytes_total{{{nic}}}[{RI}]))", "Received"),
        (f"sum(rate(node_network_transmit_bytes_total{{{nic}}}[{RI}]))", "Sent")],
        "Bps", negative=("Sent",), colors={"Received": "green", "Sent": "blue"},
        desc="Sent traffic is drawn below the axis"), 8, 8)
    disk = 'device!~"loop.*|ram.*|zram.*|dm-.*"'
    d.add(timeseries("Disk throughput", [
        (f"sum(rate(node_disk_read_bytes_total{{{disk}}}[{RI}]))", "Read"),
        (f"sum(rate(node_disk_written_bytes_total{{{disk}}}[{RI}]))", "Write")],
        "Bps", negative=("Write",), colors={"Read": "green", "Write": "orange"},
        desc="Writes are drawn below the axis"), 8, 8)
    d.add(timeseries("Load average", [
        ("max(node_load1)", "1 min"), ("max(node_load5)", "5 min"), ("max(node_load15)", "15 min")],
        fill=0), 8, 8)

    d.row("Containers")
    d.add(timeseries("CPU by container", [
        (app(f'rate(container_cpu_usage_seconds_total{{{CONTAINERS}}}[{RI}])'), "{{app}}")],
        "short", "CPU cores in use", stack=True), 12, 8)
    d.add(timeseries("Memory by container", [
        (app(f'container_memory_working_set_bytes{{{CONTAINERS}}}'), "{{app}}")],
        "bytes", stack=True), 12, 8)
    d.add(timeseries("Network in", [
        (app(f'rate(container_network_receive_bytes_total{{{CONTAINERS}}}[{RI}])'), "{{app}}")],
        "Bps", fill=5), 12, 7)
    d.add(timeseries("Network out", [
        (app(f'rate(container_network_transmit_bytes_total{{{CONTAINERS}}}[{RI}])'), "{{app}}")],
        "Bps", fill=5), 12, 7)
    d.add(bargauge("Container uptime", [
        (app(f'time() - container_start_time_seconds{{{CONTAINERS}}}', "min"), "{{app}}")],
        "s", "Time since each container last started"), 12, 8)
    d.add(bargauge("Restarts in this period", [
        (app(f'changes(container_start_time_seconds{{{CONTAINERS}}}[$__range])'), "{{app}}")],
        "short", "A container that restarts on its own shows up here",
        thresholds=steps((GREEN, None), (YELLOW, 1), (RED, 3))), 12, 8)

    d.row("PostgreSQL")
    dbs = 'datname!~"template.*"'
    d.add(stat("Connections", "sum(pg_stat_activity_count)", graph=True, color="blue"), 4, 5)
    d.add(gauge("Connection limit used", "sum(pg_stat_activity_count) / max(pg_settings_max_connections)",
                steps((GREEN, None), (YELLOW, 0.6), (RED, 0.8))), 4, 5)
    d.add(gauge("Cache hit ratio", "sum(rate(pg_stat_database_blks_hit[5m])) / clamp_min(sum(rate(pg_stat_database_blks_hit[5m])) + sum(rate(pg_stat_database_blks_read[5m])), 1e-9)",
                steps((RED, None), (YELLOW, 0.9), (GREEN, 0.97)), desc="Reads served from memory instead of disk", vmin=0, vmax=1), 4, 5)
    d.add(stat("Total database size", f"sum(pg_database_size_bytes{{{dbs}}})", "bytes", color="blue"), 4, 5)
    d.add(bargauge("Database size", [(f"pg_database_size_bytes{{{dbs}}}", "{{datname}}")], "bytes"), 8, 5)
    d.add(timeseries("Connections by database", [
        ('sum by (datname) (pg_stat_activity_count{datname!=""})', "{{datname}}")], stack=True), 8, 8)
    d.add(timeseries("Connections by state", [
        ("sum by (state) (pg_stat_activity_count)", "{{state}}")],
        desc="Many 'idle in transaction' connections point at stuck clients",
        colors={"active": "green", "idle": "blue", "idle in transaction": "red"}), 8, 8)
    d.add(timeseries("Transactions per second", [
        (f"sum(rate(pg_stat_database_xact_commit{{{dbs}}}[{RI}]))", "Committed"),
        (f"sum(rate(pg_stat_database_xact_rollback{{{dbs}}}[{RI}]))", "Rolled back")],
        "ops", colors={"Committed": "green", "Rolled back": "red"}), 8, 8)
    d.add(timeseries("Row operations", [
        (f"sum(rate(pg_stat_database_tup_fetched{{{dbs}}}[{RI}]))", "Read"),
        (f"sum(rate(pg_stat_database_tup_inserted{{{dbs}}}[{RI}]))", "Inserted"),
        (f"sum(rate(pg_stat_database_tup_updated{{{dbs}}}[{RI}]))", "Updated"),
        (f"sum(rate(pg_stat_database_tup_deleted{{{dbs}}}[{RI}]))", "Deleted")], "ops"), 8, 8)
    d.add(timeseries("Longest open transaction", [
        ('max(pg_stat_activity_max_tx_duration{state=~"active|idle in transaction"})', "Longest")],
        "s", fill=10, thresholds=steps((GREEN, None), (RED, 1800))), 8, 8)

    d.row("MongoDB")
    d.add(stat("Connections", 'sum(mongodb_ss_connections{conn_type="current"})', color="blue"), 4, 5)
    d.add(stat("Uptime", "max(mongodb_ss_uptime)", "s", graph=False, color="blue"), 4, 5)
    d.add(stat("Memory in use", "max(mongodb_ss_mem_resident) * 1024 * 1024", "bytes", color="blue"), 4, 5)
    d.add(bargauge("Data size by database", [
        ('mongodb_dbstats_dataSize{database!~"admin|config|local"}', "{{database}}")], "bytes"), 12, 5)
    d.add(timeseries("Operations per second", [
        (f"sum by (legacy_op_type) (rate(mongodb_ss_opcounters[{RI}]))", "{{legacy_op_type}}")], "ops", stack=True), 12, 8)
    d.add(timeseries("Network traffic", [
        (f"sum(rate(mongodb_ss_network_bytesIn[{RI}]))", "Received"),
        (f"sum(rate(mongodb_ss_network_bytesOut[{RI}]))", "Sent")],
        "Bps", negative=("Sent",), colors={"Received": "green", "Sent": "blue"}), 12, 8)

    d.row("Monitoring")
    d.add(table("Metrics sources", ['max by (job) (up{job!~"blackbox.*"})'],
                "Everything Prometheus collects data from", transformations=[{"id": "organize", "options": {
                    "excludeByName": {"Time": True},
                    "renameByName": {"job": "Source", "Value": "Status"}}}],
                overrides=[
                    override("Status", mappings=UP_DOWN, **{"custom.cellOptions": {"type": "color-text"}},
                             color={"mode": "thresholds"},
                             thresholds={"mode": "absolute", "steps": steps((RED, None), (GREEN, 1))}),
                    override("Source", mappings=value_map({
                        "prometheus": "Prometheus", "alertmanager": "Alertmanager", "node": "Host",
                        "cadvisor": "Containers", "postgres": "PostgreSQL", "mongodb": "MongoDB",
                        "pushgateway": "Pushgateway", "frostbite": "Frostbite"}))]), 8, 8)
    d.add(timeseries("Alerts over time", [
        ('count by (severity) (ALERTS{alertstate="firing"})', "{{severity}}")], bars=True, interval="5m",
        colors={"critical": "red", "warning": "orange"}), 8, 8)
    d.add(timeseries("Telegram notifications", [
        ('sum(increase(alertmanager_notifications_total{integration="telegram"}[$__interval]))', "Sent"),
        ('sum(increase(alertmanager_notifications_failed_total{integration="telegram"}[$__interval]))', "Failed")],
        bars=True, interval="5m", colors={"Sent": "green", "Failed": "red"}), 8, 8)
    d.add(stat("Metrics storage", "max(prometheus_tsdb_storage_blocks_bytes)", "bytes", color="blue"), 6, 5)
    d.add(stat("Active series", "max(prometheus_tsdb_head_series)", color="blue"), 6, 5)
    d.add(stat("Scrape targets up", 'count(up{job!~"blackbox.*"} == 1)', color="green"), 6, 5)
    d.add(stat("Scrape targets down", 'count(up{job!~"blackbox.*"} == 0) or vector(0)',
               thresholds=steps((GREEN, None), (RED, 1))), 6, 5)
    return d.build()


def antimom():
    d = Dashboard("antimom", "Antimom", ["airblowings"], time_from="now-7d")
    main, safe = 'max(antimom_actions{target="main"})', 'max(antimom_actions{target="safe"})'
    d.row("Overview")
    d.add(stat("Main", main, desc="Times switched to Main, all time", color="blue"), 4, 5)
    d.add(stat("Safe", safe, desc="Times switched to Safe, all time", color="green"), 4, 5)
    d.add(stat("Total switches", f"{main} + {safe}", color="purple"), 4, 5)
    d.add(stat("Last switch", 'time() - max(push_time_seconds{job="antimom"})', "s",
               desc="Time since the laptop last reported", graph=False, color="orange", max_points=2000), 4, 5)
    d.add(piechart("Main vs Safe", [
        ('round(sum(increase(antimom_actions{target="main"}[$__range])))', "Main"),
        ('round(sum(increase(antimom_actions{target="safe"}[$__range])))', "Safe")],
        desc="Share of switches in the selected period"), 8, 5)
    colors = {"Main": "blue", "Safe": "green"}
    d.row("Activity")
    d.add(timeseries("Switches per day", [
        ('round(sum(increase(antimom_actions{target="main"}[$__interval] offset -$__interval)))', "Main"),
        ('round(sum(increase(antimom_actions{target="safe"}[$__interval] offset -$__interval)))', "Safe")],
        bars=True, interval="1d", colors=colors, legend_calcs=("sum",)), 12, 8)
    d.add(timeseries("Switches per hour", [
        ('round(sum(increase(antimom_actions{target="main"}[$__interval] offset -$__interval)))', "Main"),
        ('round(sum(increase(antimom_actions{target="safe"}[$__interval] offset -$__interval)))', "Safe")],
        bars=True, interval="1h", colors=colors, legend_calcs=("sum",)), 12, 8)
    d.add(timeseries("Total over time", [(main, "Main"), (safe, "Safe")],
                     desc="Running count of switches", colors=colors, fill=15), 24, 8)
    return d.build()


# --- Tidying and conversion to the v2 format ---------------------------------------------------------------------

PLUGIN_VERSION = "13.2.3"
DEFAULT_INTERVALS = ["15s", "30s", "1m", "5m", "15m"]

REMOVE_SECTIONS = {
    "Configuration", "Configuration pushes and automation", "Notifications and bot",
    "Panel API and subscriptions", "Database", "Panel host", "Backups",
}
REMOVE_PANELS = {
    "Expiring within 14 days", "Blocked for too many addresses", "Configuration errors",
    "Revisions behind", "Reconnects", "Refused daemon connections",
    "Certificates, days left", "Certificates", "Host health",
}


# ---------- classic -> sections ----------
def sections(d):
    out, cur = [], None
    for p in d["panels"]:
        if p["type"] == "row":
            cur = {"title": p["title"], "collapsed": bool(p.get("collapsed")), "panels": []}
            cur["panels"].extend(copy.deepcopy(p.get("panels", [])))
            out.append(cur)
        else:
            if cur is None:
                cur = {"title": None, "collapsed": False, "panels": []}
                out.append(cur)
            cur["panels"].append(p)
    return out


def repack(panels):
    """Closes vertical gaps, keeping each band's x/w."""
    bands = {}
    for p in panels:
        bands.setdefault(p["gridPos"]["y"], []).append(p)
    y = 0
    for key in sorted(bands):
        row = sorted(bands[key], key=lambda p: p["gridPos"]["x"])
        h = max(p["gridPos"]["h"] for p in row)
        for p in row:
            p["gridPos"]["y"] = y
        y += h


def place(sec, bands):
    """bands: [[(title, w, h), ...], ...] in display order."""
    by_title = {p["title"]: p for p in sec["panels"]}
    ordered, y = [], 0
    for band in bands:
        x, hmax = 0, 0
        for title, w, h in band:
            p = by_title.pop(title)
            p["gridPos"] = {"x": x, "y": y, "w": w, "h": h}
            ordered.append(p)
            x += w
            hmax = max(hmax, h)
        assert x == 24, (sec["title"], band, x)
        y += hmax
    assert not by_title, by_title.keys()
    sec["panels"] = ordered


# ---------- tidy ----------
TABLE_ROWS = {
    "Nodes": 3, "Daemons": 5, "Most traffic ever": 5, "Heaviest users this period": 6,
    "Connected right now": 6, "Active alerts": 4, "Metrics sources": 8,
}


def table_height(rows):
    """Grid units that fit the panel title, a header and `rows` rows."""
    return -(-(100 + 36 * rows) // 38)


def tidy_panel(p):
    t, o = p["type"], p.setdefault("options", {})
    fc = p.setdefault("fieldConfig", {"defaults": {}, "overrides": []})
    if "legend" in o:
        o["legend"]["displayMode"] = "list"
    if t == "piechart":
        o["pieType"] = "pie"
        o["legend"] = {"displayMode": "list", "placement": "bottom", "showLegend": True, "values": ["value"]}
        fc["defaults"]["noValue"] = "No data"
        q = p["targets"][0]
        if not q.get("legendFormat"):
            m = re.match(r"\s*(?:sum|max|min)\s+by\s*\(\s*(\w+)\s*\)", q["expr"])
            if m:
                q["legendFormat"] = "{{%s}}" % m.group(1)
    if t == "stat":
        o["text"] = {"valueSize": 24 if p["title"] == "Version" else 48}
        p.setdefault("maxDataPoints", 1500)
    if t == "table":
        p["gridPos"]["h"] = table_height(TABLE_ROWS.get(p["title"], 5))
    if p["title"] == "Traffic by owner":
        fc["defaults"]["displayName"] = "${__field.labels.owner}"
    if t == "gauge":
        o["text"] = {"valueSize": 40}
    if t == "bargauge":
        o["text"] = {"titleSize": 16, "valueSize": 24}
        if o.get("orientation", "horizontal") == "horizontal":
            o["namePlacement"] = "left"


def key_join(by):
    return {"id": "joinByField", "options": {"byField": by, "mode": "outer"}}


def organize(include, rename, order, desc_sort=None):
    return {"id": "organize", "options": {
        "includeByName": {k: True for k in include},
        "renameByName": rename,
        "indexByName": {n: i for i, n in enumerate(order)},
    }}


def tidy_frostbite(d):
    secs = [s for s in sections(d) if s["title"] not in REMOVE_SECTIONS]
    for s in secs:
        s["panels"] = [p for p in s["panels"] if p["title"] not in REMOVE_PANELS]

    for s in secs:
        by = {p["title"]: p for p in s["panels"]}

        if s["title"] == "Users":
            place(s, [
                [("By status", 6, 8), ("Users over time", 12, 8), ("Expiring soon", 6, 8)],
                [("Blocked", 4, 4), ("Over their limit", 4, 4), ("Never connected", 4, 4),
                 ("Unlimited traffic", 4, 4), ("Without expiry", 4, 4), ("Linked to Telegram", 4, 4)],
                [("How much of their limit users used", 8, 7), ("Activity", 8, 7), ("New users", 8, 7)],
                [("Plans", 6, 8), ("Owners", 6, 8), ("Reset schedule", 6, 8), ("Squads", 6, 8)],
                [("Client apps", 6, 8), ("Device platforms", 6, 8), ("Subscription fetches by users", 12, 8)],
                [("Devices registered", 4, 4), ("With device limit", 4, 4), ("With address limit", 4, 4),
                 ("Never fetched sub", 4, 4), ("Online addresses", 4, 4), ("Tags in use", 4, 4)],
                [("Heaviest users this period", 12, 10), ("Connected right now", 12, 10)],
            ])
            heavy, online = by["Heaviest users this period"], by["Connected right now"]
            top = "topk(20, frostbite_user_traffic_used_bytes)"
            heavy["targets"][1]["expr"] = f"max by (user) (frostbite_user_traffic_limit_bytes and on(user) {top})"
            heavy["targets"][2]["expr"] = f"max by (user) (frostbite_user_traffic_used_bytes / (frostbite_user_traffic_limit_bytes > 0) and on(user) {top})"
            heavy["targets"][3]["expr"] = f"max by (user) ((frostbite_user_expire_timestamp_seconds - time()) and on(user) {top})"
            heavy["transformations"] = [key_join("user"), organize(
                ["user", "status", "plan", "owner", "Value #A", "Value #B", "Value #C", "Value #D"],
                {"Value #A": "Used", "Value #B": "Limit", "Value #C": "Of limit", "Value #D": "Expires in",
                 "user": "User", "status": "Status", "plan": "Plan", "owner": "Owner"},
                ["user", "status", "plan", "owner", "Value #A", "Value #B", "Value #C", "Value #D"])]
            online["targets"][1]["expr"] = "max by (user) (frostbite_user_traffic_used_bytes and on(user) frostbite_user_online_addresses)"
            online["transformations"] = [key_join("user"), organize(
                ["user", "status", "plan", "owner", "Value #A", "Value #B"],
                {"Value #A": "Addresses", "Value #B": "Used", "user": "User", "status": "Status",
                 "plan": "Plan", "owner": "Owner"},
                ["user", "status", "plan", "owner", "Value #A", "Value #B"])]

        elif s["title"] == "Traffic":
            nodes = by["Nodes"]
            nodes["gridPos"]["h"] = 10
            by["Most traffic ever"]["gridPos"]["h"] = 7
            by["Traffic by owner"]["gridPos"]["h"] = 8
            nodes["targets"][1]["expr"] = 'max by (node_id) (frostbite_node_enabled{node=~"$node"})'
            nodes["targets"][2]["expr"] = 'max by (node_id) (frostbite_node_traffic_multiplier{node=~"$node"})'
            nodes["targets"][3]["expr"] = 'sum by (node_id) (frostbite_node_traffic_window_bytes{node=~"$node",window="24h",direction="down"})'
            nodes["targets"][4]["expr"] = 'sum by (node_id) (frostbite_node_traffic_window_bytes{node=~"$node",window="24h",direction="up"})'
            nodes["targets"][5]["expr"] = 'max by (node_id) (frostbite_node_active_users{node=~"$node",window="24h"})'
            nodes["targets"][6]["expr"] = 'max by (node_id) (frostbite_node_traffic_used_bytes_total{node=~"$node"})'
            nodes["targets"][7]["expr"] = 'max by (node_id) (frostbite_node_traffic_limit_bytes{node=~"$node"})'
            nodes["transformations"] = [key_join("node_id"), organize(
                ["node", "address", "country", "tags", "Value #B", "Value #C", "Value #D", "Value #E",
                 "Value #F", "Value #G", "Value #H"],
                {"Value #B": "Enabled", "Value #C": "Multiplier", "Value #D": "Down 24 h", "Value #E": "Up 24 h",
                 "Value #F": "Users 24 h", "Value #G": "Raw total", "Value #H": "Limit", "node": "Node",
                 "address": "Address", "country": "Country", "tags": "Tags"},
                ["node", "address", "country", "tags", "Value #B", "Value #C", "Value #D", "Value #E",
                 "Value #F", "Value #G", "Value #H"])]
            repack(s["panels"])

        elif s["title"] == "Nodes and daemons":
            daemons = by["Daemons"]
            daemons["gridPos"]["h"] = 10
            letters = "BCDEFGHIJ"
            for t in daemons["targets"][1:]:
                mult = " * 1000" if t["expr"].endswith(" * 1000") else ""
                t["expr"] = f"max by (daemon_id) ({t['expr'].replace(' * 1000', '')}){mult}"
            daemons["transformations"] = [key_join("daemon_id"), organize(
                ["node", "daemon", "kind", "core_version", "agent_version", "hostname", "os", "arch", "kernel"]
                + [f"Value #{c}" for c in letters],
                {"Value #B": "Link", "Value #C": "Enabled", "Value #D": "In sync", "Value #E": "Applied",
                 "Value #F": "Wanted", "Value #G": "Inbounds", "Value #H": "Users",
                 "Value #I": "Connected since", "Value #J": "Last seen", "node": "Node", "daemon": "Daemon",
                 "kind": "Kind", "core_version": "Core", "agent_version": "Agent", "hostname": "Host",
                 "os": "OS", "arch": "Arch", "kernel": "Kernel"},
                ["node", "daemon", "kind", "Value #B", "Value #D", "Value #C", "core_version", "agent_version",
                 "Value #E", "Value #F", "Value #G", "Value #H", "hostname", "os", "arch", "kernel",
                 "Value #I", "Value #J"])]
            repack(s["panels"])

        else:
            repack(s["panels"])

    d["tags"] = sorted(set(d.get("tags", [])) | {"airblowings"})
    d["links"] = []
    return secs


# ---------- generic ----------
def finish(d, secs):
    d["time"] = {"from": "now-24h", "to": "now"}
    d["refresh"] = "30s"
    for s in secs:
        for p in s["panels"]:
            tidy_panel(p)
        repack(s["panels"])
    return secs


# ---------- sections -> v2 ----------
def v2_panel(p):
    ds_default = (p.get("datasource") or {}).get("uid", "prometheus")
    queries = []
    for t in p.get("targets", []):
        ds = (t.get("datasource") or {}).get("uid", ds_default)
        spec = {k: v for k, v in t.items() if k not in ("refId", "datasource", "hide")}
        queries.append({"kind": "PanelQuery", "spec": {
            "refId": t["refId"], "hidden": bool(t.get("hide", False)),
            "query": {"kind": "DataQuery", "group": "prometheus", "version": "v0",
                      "datasource": {"name": ds}, "spec": spec}}})
    qopts = {}
    for k in ("interval", "maxDataPoints", "timeFrom", "timeShift", "hideTimeOverride", "cacheTimeout"):
        if p.get(k) not in (None, ""):
            qopts[k] = p[k]
    trans = []
    for x in p.get("transformations", []):
        spec = {"options": x.get("options", {})}
        for k in ("disabled", "filter", "topic"):
            if k in x:
                spec[k] = x[k]
        trans.append({"kind": "Transformation", "group": x["id"], "spec": spec})
    spec = {
        "id": p["id"], "title": p["title"], "description": p.get("description", ""), "links": [],
        "data": {"kind": "QueryGroup", "spec": {"queries": queries, "transformations": trans, "queryOptions": qopts}},
        "vizConfig": {"kind": "VizConfig", "group": p["type"], "version": PLUGIN_VERSION,
                      "spec": {"options": p["options"], "fieldConfig": p["fieldConfig"]}},
    }
    if p.get("transparent"):
        spec["transparent"] = True
    return {"kind": "Panel", "spec": spec}


def v2_variable(v):
    refresh = {0: "never", 1: "onDashboardLoad", 2: "onTimeRangeChanged"}[v.get("refresh", 0)]
    sort = {0: "disabled", 1: "alphabeticalAsc", 2: "alphabeticalDesc", 3: "numericalAsc",
            4: "numericalDesc", 5: "alphabeticalCaseInsensitiveAsc", 6: "alphabeticalCaseInsensitiveDesc"}[v.get("sort", 0)]
    cur = v.get("current", {})
    return {"kind": "QueryVariable", "spec": {
        "name": v["name"], "label": v.get("label", ""), "hide": "dontHide", "skipUrlSync": False,
        "refresh": refresh, "sort": sort, "regex": v.get("regex", ""), "options": [],
        "multi": v.get("multi", False), "includeAll": v.get("includeAll", False),
        "allValue": v.get("allValue", ""), "definition": v.get("definition", ""),
        "current": {"text": cur.get("text", ""), "value": cur.get("value", "")},
        "query": {"kind": "DataQuery", "group": "prometheus", "version": "v0",
                  "datasource": {"name": v["datasource"]["uid"]}, "spec": v["query"]}}}


def v2_annotation(a):
    if a.get("builtIn"):
        return {"kind": "AnnotationQuery", "spec": {
            "builtIn": True, "enable": a["enable"], "hide": a.get("hide", False),
            "iconColor": a["iconColor"], "name": a["name"],
            "query": {"kind": "DataQuery", "group": "grafana", "version": "v0",
                      "datasource": {"name": "-- Grafana --"}, "spec": {}}}}
    spec = {k: a[k] for k in ("expr", "step", "titleFormat") if k in a}
    return {"kind": "AnnotationQuery", "spec": {
        "builtIn": False, "enable": a["enable"], "hide": a.get("hide", False),
        "iconColor": a["iconColor"], "name": a["name"],
        "query": {"kind": "DataQuery", "group": "prometheus", "version": "v0",
                  "datasource": {"name": a["datasource"]["uid"]}, "spec": spec}}}


def v2_link(l):
    return {"type": l["type"], "title": l["title"], "icon": l.get("icon", "external link"),
            "tooltip": l.get("tooltip", ""), "url": l.get("url", ""), "tags": l.get("tags", []),
            "asDropdown": l.get("asDropdown", False), "targetBlank": l.get("targetBlank", False),
            "includeVars": l.get("includeVars", False), "keepTime": l.get("keepTime", False)}


def zero_base_steps(node):
    """v2 threshold steps need numbers, so the -Infinity base step becomes 0."""
    if isinstance(node, dict):
        if isinstance(node.get("steps"), list):
            for st in node["steps"]:
                if isinstance(st, dict) and "color" in st and st.get("value") is None:
                    st["value"] = 0
        for v in node.values():
            zero_base_steps(v)
    elif isinstance(node, list):
        for v in node:
            zero_base_steps(v)


def to_v2(d, secs):
    elements, rows = {}, []
    for s in secs:
        items = []
        for p in s["panels"]:
            name = f"panel-{p['id']}"
            assert name not in elements, name
            elements[name] = v2_panel(p)
            g = p["gridPos"]
            items.append({"kind": "GridLayoutItem", "spec": {
                "element": {"kind": "ElementReference", "name": name},
                "x": g["x"], "y": g["y"], "width": g["w"], "height": g["h"]}})
        rows.append({"kind": "RowsLayoutRow", "spec": {
            "title": s["title"], "collapse": s["collapsed"],
            "layout": {"kind": "GridLayout", "spec": {"items": items}}}})
    link = {"type": "dashboards", "title": "Dashboards", "tags": ["airblowings"], "asDropdown": True,
            "icon": "external link", "tooltip": "", "url": "", "includeVars": False, "keepTime": True,
            "targetBlank": False}
    spec = {
        "title": d["title"], "tags": d["tags"], "editable": True, "liveNow": False, "preload": False,
        "cursorSync": {0: "Off", 1: "Crosshair", 2: "Tooltip"}[d.get("graphTooltip", 0)],
        "annotations": [v2_annotation(a) for a in d["annotations"]["list"]],
        "variables": [v2_variable(v) for v in d["templating"]["list"]],
        "links": [link],
        "timeSettings": {
            "from": d["time"]["from"], "to": d["time"]["to"], "timezone": d.get("timezone", "browser"),
            "autoRefresh": d["refresh"],
            "autoRefreshIntervals": d.get("timepicker", {}).get("refresh_intervals", DEFAULT_INTERVALS),
            "fiscalYearStartMonth": 0, "hideTimepicker": False, "weekStart": "monday"},
        "elements": elements,
        "layout": {"kind": "RowsLayout", "spec": {"rows": rows}},
    }
    return {"apiVersion": "dashboard.grafana.app/v2", "kind": "Dashboard",
            "metadata": {"name": d["uid"], "namespace": "default"}, "spec": spec}


def main():
    classic = {"airblowings": overview(), "antimom": antimom(), "frostbite": frostbite_classic()}
    OUT.mkdir(exist_ok=True)
    for name, d in classic.items():
        secs = tidy_frostbite(d) if name == "frostbite" else sections(d)
        finish(d, secs)
        if name == "antimom":
            grid = {"Main": (0, 0, 9, 4), "Safe": (9, 0, 9, 4), "Total switches": (0, 4, 9, 4),
                    "Last switch": (9, 4, 9, 4), "Main vs Safe": (18, 0, 6, 8)}
            for pn in secs[0]["panels"]:
                x, y, w, h = grid[pn["title"]]
                pn["gridPos"] = {"x": x, "y": y, "w": w, "h": h}
        out = to_v2(d, secs)
        zero_base_steps(out)
        (OUT / f"{name}.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
