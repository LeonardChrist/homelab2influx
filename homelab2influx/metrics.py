
"""Metric definitions (config.yml) and command execution.

A metric is a name plus a shell command. An optional measurement
key groups metrics by origin in InfluxDB (default: one shared measurement). The command's stdout is parsed:
numeric output becomes a float field, anything else is used as a string
field (first line only). Names starting with the alert prefix (default
"alert:") are additionally monitored for state changes, which trigger
notification emails.
"""
import re
import subprocess

import yaml

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")


class Metric:
    def __init__(self, d, alert_prefix):
        raw = str(d.get("name", "")).strip()
        if not NAME_RE.match(raw.replace(":", "", 1) if raw.startswith(alert_prefix) else raw):
            raise ValueError(f"invalid metric name: {raw!r}")
        self.name = raw
        self.is_alert = raw.startswith(alert_prefix)
        self.field = raw[len(alert_prefix):] if self.is_alert else raw
        self.command = str(d.get("command", "")).strip()
        if not self.command:
            raise ValueError(f"metric {raw}: command is required")
        self.unit = str(d.get("unit", "")).strip()
        self.measurement = str(d.get("measurement", "")).strip()
        self.timeout = int(d.get("timeout", 120))

        def num(key):
            v = d.get(key)
            return None if v in (None, "") else float(v)

        self.warn_above = num("warn_above")
        self.crit_above = num("crit_above")
        self.warn_below = num("warn_below")
        self.crit_below = num("crit_below")
        self.ok_values = [str(v) for v in (d.get("ok_values") or [])]


def load(path, alert_prefix="alert:"):
    with open(path) as f:
        data = yaml.safe_load(f) or {}
    entries = data.get("metrics") or []
    if not isinstance(entries, list):
        raise ValueError("config.yml: 'metrics' must be a list")
    return [Metric(e, alert_prefix) for e in entries]


def run(metric):
    """Execute the metric command. Returns {ok, value} or {ok, error}."""
    try:
        p = subprocess.run(["/bin/sh", "-c", metric.command],
                           capture_output=True, text=True, timeout=metric.timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"timeout after {metric.timeout}s"}
    except OSError as e:
        return {"ok": False, "error": str(e)}
    if p.returncode != 0:
        detail = (p.stderr or p.stdout or "").strip().splitlines()
        return {"ok": False,
                "error": f"exit {p.returncode}: {detail[-1] if detail else 'no output'}"}
    out = p.stdout.strip()
    if not out:
        return {"ok": False, "error": "empty output"}
    try:
        return {"ok": True, "value": float(out)}
    except ValueError:
        return {"ok": True, "value": out.splitlines()[0].strip()}
