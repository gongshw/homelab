#!/usr/bin/env python3
"""quota99 - LLM quota and balance exporter.

Polls two providers and exposes them as Prometheus metrics:

  * MiniMax Token Plan -> minimax_quota_*    (5-hour window and weekly window)
  * DeepSeek account   -> deepseek_balance_* (CNY balance, granted vs paid)

The two polls are independent: a failing provider never hides the other's
data, and a provider with no key configured is not polled at all (it emits no
series rather than a misleading zero).

Both endpoints are free read-only GETs - they report entitlement/balance and
do not consume quota.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MINIMAX_URLS = (
    "https://www.minimaxi.com/v1/api/openplatform/coding_plan/remains",
    "https://www.minimaxi.com/v1/token_plan/remains",
)
DEEPSEEK_URL = "https://api.deepseek.com/user/balance"

LISTEN_ADDR = os.environ.get("LISTEN_ADDR", "0.0.0.0")
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "9100"))
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "120"))
HTTP_TIMEOUT = int(os.environ.get("HTTP_TIMEOUT", "20"))


class Provider:
    """Per-provider poll state. Never raises; errors are recorded and exposed."""

    def __init__(self, name):
        self.name = name
        self.lock = threading.Lock()
        self.rows = []            # provider-specific rows
        self.success = 0.0
        self.last_poll = 0.0
        self.error = ""

    def record(self, rows):
        with self.lock:
            self.rows = rows
            self.success = 1.0
            self.error = ""
            self.last_poll = time.time()

    def fail(self, message):
        with self.lock:
            self.success = 0.0
            self.error = message
            self.last_poll = time.time()


minimax = Provider("minimax")
deepseek = Provider("deepseek")


def _get_json(url, api_key):
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "quota99-exporter/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def poll_minimax(api_key):
    last_error = "no endpoint tried"
    for url in MINIMAX_URLS:
        try:
            payload = _get_json(url, api_key)
        except urllib.error.HTTPError as exc:
            last_error = f"{url} -> HTTP {exc.code}"
            continue
        except Exception as exc:
            last_error = f"{url} -> {type(exc).__name__}: {exc}"
            continue

        base_resp = payload.get("base_resp") or {}
        if base_resp.get("status_code") != 0:
            last_error = (
                f"{url} -> base_resp.status_code={base_resp.get('status_code')} "
                f"status_msg={base_resp.get('status_msg')!r}"
            )
            continue

        rows = payload.get("model_remains") or []
        if not rows:
            last_error = f"{url} -> empty model_remains"
            continue
        minimax.record(rows)
        return

    minimax.fail(last_error)


def poll_deepseek(api_key):
    try:
        payload = _get_json(DEEPSEEK_URL, api_key)
    except Exception as exc:
        deepseek.fail(f"{DEEPSEEK_URL} -> {type(exc).__name__}: {exc}")
        return

    infos = payload.get("balance_infos") or []
    if not infos:
        deepseek.fail(f"{DEEPSEEK_URL} -> empty balance_infos")
        return

    rows = []
    for info in infos:
        currency = info.get("currency") or "unknown"
        try:
            total = float(info.get("total_balance") or 0.0)
        except (TypeError, ValueError):
            total = 0.0
        rows.append({
            "currency": currency,
            "total": total,
            "granted": _as_float(info.get("granted_balance")),
            "topped_up": _as_float(info.get("topped_up_balance")),
        })

    rows.append({"available": 1 if payload.get("is_available") else 0})
    deepseek.record(rows)


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _label(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _render_minimax():
    with minimax.lock:
        rows = list(minimax.rows)
        success = minimax.success
        last_poll = minimax.last_poll
        error = minimax.error

    out = [
        "# HELP minimax_quota_remaining_percent Remaining quota percentage of a MiniMax Token Plan window.",
        "# TYPE minimax_quota_remaining_percent gauge",
        "# HELP minimax_quota_status Window status (1 = in use with quota left, 2 = exhausted, 3 = untouched).",
        "# TYPE minimax_quota_status gauge",
        "# HELP minimax_quota_reset_timestamp_seconds Unix time when the window resets.",
        "# TYPE minimax_quota_reset_timestamp_seconds gauge",
        "# HELP minimax_quota_remaining_seconds Seconds until the window resets.",
        "# TYPE minimax_quota_remaining_seconds gauge",
        "# HELP minimax_quota_weekly_boost_permille Weekly allowance multiplier in permille (1500 = 1.5x).",
        "# TYPE minimax_quota_weekly_boost_permille gauge",
        "# HELP minimax_quota_scrape_success 1 when the last poll to MiniMax succeeded, 0 otherwise.",
        "# TYPE minimax_quota_scrape_success gauge",
        "# HELP minimax_quota_last_poll_timestamp_seconds Unix time of the last poll attempt.",
        "# TYPE minimax_quota_last_poll_timestamp_seconds gauge",
    ]

    for row in rows:
        model = _label(row.get("model_name", "unknown"))
        for window, percent_key, status_key, end_key, remains_key in (
            ("interval", "current_interval_remaining_percent", "current_interval_status", "end_time", "remains_time"),
            ("weekly", "current_weekly_remaining_percent", "current_weekly_status", "weekly_end_time", "weekly_remains_time"),
        ):
            percent = row.get(percent_key)
            status = row.get(status_key)
            end_ms = row.get(end_key)
            remains_ms = row.get(remains_key)
            tags = f'model="{model}",window="{window}"'
            if percent is not None:
                out.append(f"minimax_quota_remaining_percent{{{tags}}} {percent}")
            if status is not None:
                out.append(f"minimax_quota_status{{{tags}}} {status}")
            if end_ms is not None:
                out.append(f"minimax_quota_reset_timestamp_seconds{{{tags}}} {int(end_ms) / 1000.0:.3f}")
            if remains_ms is not None:
                out.append(f"minimax_quota_remaining_seconds{{{tags}}} {float(remains_ms) / 1000.0:.3f}")
        boost = row.get("weekly_boost_permille")
        if boost is not None:
            out.append(f'minimax_quota_weekly_boost_permille{{model="{model}"}} {boost}')

    out.append(f"minimax_quota_scrape_success {success}")
    out.append(f"minimax_quota_last_poll_timestamp_seconds {last_poll:.3f}")
    if error:
        out.append(f"# minimax last_error: {error}")
    return out


def _render_deepseek():
    with deepseek.lock:
        rows = list(deepseek.rows)
        success = deepseek.success
        last_poll = deepseek.last_poll
        error = deepseek.error

    out = [
        "# HELP deepseek_balance_total Total account balance.",
        "# TYPE deepseek_balance_total gauge",
        "# HELP deepseek_balance_granted Promotional (granted) credit portion of the balance.",
        "# TYPE deepseek_balance_granted gauge",
        "# HELP deepseek_balance_topped_up Paid (topped up) portion of the balance.",
        "# TYPE deepseek_balance_topped_up gauge",
        "# HELP deepseek_account_available 1 when the account can currently serve requests.",
        "# TYPE deepseek_account_available gauge",
        "# HELP deepseek_balance_scrape_success 1 when the last poll to DeepSeek succeeded, 0 otherwise.",
        "# TYPE deepseek_balance_scrape_success gauge",
        "# HELP deepseek_balance_last_poll_timestamp_seconds Unix time of the last poll attempt.",
        "# TYPE deepseek_balance_last_poll_timestamp_seconds gauge",
    ]

    for row in rows:
        if "currency" not in row:
            continue
        currency = _label(row["currency"])
        tags = f'currency="{currency}"'
        out.append(f"deepseek_balance_total{{{tags}}} {row['total']}")
        out.append(f"deepseek_balance_granted{{{tags}}} {row['granted']}")
        out.append(f"deepseek_balance_topped_up{{{tags}}} {row['topped_up']}")
    for row in rows:
        if "available" in row:
            out.append(f"deepseek_account_available {row['available']}")

    out.append(f"deepseek_balance_scrape_success {success}")
    out.append(f"deepseek_balance_last_poll_timestamp_seconds {last_poll:.3f}")
    if error:
        out.append(f"# deepseek last_error: {error}")
    return out


def render():
    out = []
    if minimax.rows or minimax.last_poll:
        out += _render_minimax()
    if deepseek.rows or deepseek.last_poll:
        out += _render_deepseek()
    out.append("")
    return "\n".join(out)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path == "/metrics":
            payload = render().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        elif path == "/healthz":
            # Healthy while at least one configured provider is serving fresh data.
            with minimax.lock:
                mm_ok = minimax.success == 1.0
            with deepseek.lock:
                ds_ok = deepseek.success == 1.0
            healthy = mm_ok or ds_ok
            payload = ("ok\n" if healthy else "degraded\n").encode()
            self.send_response(200 if healthy else 503)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
        else:
            payload = b"not found\n"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt: str, *args) -> None:
        return


def _loop(api_key, provider, poller):
    while True:
        time.sleep(POLL_INTERVAL)
        poller(api_key)


def main():
    minimax_key = os.environ.get("MINIMAX_API_KEY", "").strip()
    deepseek_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()

    if not minimax_key and not deepseek_key:
        print("neither MINIMAX_API_KEY nor DEEPSEEK_API_KEY is set", file=sys.stderr, flush=True)
        sys.exit(2)

    if minimax_key:
        poll_minimax(minimax_key)
        threading.Thread(target=_loop, args=(minimax_key, minimax, poll_minimax), daemon=True).start()
    if deepseek_key:
        poll_deepseek(deepseek_key)
        threading.Thread(target=_loop, args=(deepseek_key, deepseek, poll_deepseek), daemon=True).start()

    server = ThreadingHTTPServer((LISTEN_ADDR, LISTEN_PORT), Handler)
    server.daemon_threads = True
    print(
        f"listening on {LISTEN_ADDR}:{LISTEN_PORT}, polling every {POLL_INTERVAL}s "
        f"(minimax={'yes' if minimax_key else 'no'}, deepseek={'yes' if deepseek_key else 'no'})",
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
