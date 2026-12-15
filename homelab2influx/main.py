

"""homelab2influx: collect metrics, write InfluxDB, alert on changes, monthly report."""
import argparse
import datetime as dt
import os
import sys
import time

from . import influxw, mailer, metrics as metrics_mod, report
from . import store as store_mod
from .env import Settings


def log(msg):
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def status_of(m, value):
    """Map a metric value to a status string.

    Numeric with thresholds -> OK/WARNING/CRITICAL.
    With ok_values -> OK if the value is in the list, else CRITICAL.
    Otherwise the value itself is the status (any change is an event).
    """
    if isinstance(value, (int, float)):
        if m.crit_above is not None and value > m.crit_above:
            return "CRITICAL"
        if m.crit_below is not None and value < m.crit_below:
            return "CRITICAL"
        if m.warn_above is not None and value > m.warn_above:
            return "WARNING"
        if m.warn_below is not None and value < m.warn_below:
            return "WARNING"
        if any(t is not None for t in (m.crit_above, m.crit_below,
                                        m.warn_above, m.warn_below)):
            return "OK"
    if m.ok_values:
        return "OK" if str(value) in m.ok_values else "CRITICAL"
    return str(value)


def process_alert(settings, store, m, value, notify=True):
    """Debounced alert state machine. Returns (old, new) on confirmed change."""
    confirm = max(1, settings.getint("ALERT_CONFIRM_SAMPLES", 2))
    st = status_of(m, value)
    k = f"alert:{m.name}"
    last = store.kv_get(k + ":status")
    if last is None:
        # first run: adopt state silently unless it is already bad
        store.kv_set(k + ":status", st)
        store.kv_set(k + ":value", str(value))
        store.kv_set(k + ":count", "0")
        if st not in ("OK", "COLLECTION_FAILED") and notify:
            _send_alert(settings, m, "UNKNOWN", "?", st, value)
        return None
    if st == last:
        store.kv_set(k + ":pending", st)
        store.kv_set(k + ":count", "0")
        return None
    pending = store.kv_get(k + ":pending")
    count = int(store.kv_get(k + ":count") or 0)
    if pending == st:
        count += 1
    else:
        pending, count = st, 1
    store.kv_set(k + ":pending", pending)
    store.kv_set(k + ":count", str(count))
    if count < confirm:
        return None
    old = last
    oldv = store.kv_get(k + ":value") or "?"
    store.kv_set(k + ":status", st)
    store.kv_set(k + ":value", str(value))
    store.kv_set(k + ":count", "0")
    store.add_event(m.field, old, st, str(value))
    log(f"ALERT {m.name}: {old} -> {st} (value={value})")
    if notify:
        _send_alert(settings, m, old, oldv, st, value)
    return (old, st)


def _send_alert(settings, m, old, oldv, new, value):
    if not settings.get("SMTP_HOST"):
        log("WARNING: no SMTP_HOST set, alert email skipped")
        return
    subj = f"{m.name}: {old} -> {new}"
    body = (f"Metric {m.name} on {settings.get('HOST_TAG') or os.uname().nodename} "
            f"changed status from '{old}' (previous value: {oldv}) to '{new}' "
            f"(current value: {value}) at {dt.datetime.now():%Y-%m-%d %H:%M}.")
    try:
        mailer.send(settings, mailer.build(settings, subj, body))
        log(f"alert email sent: {subj} (previous value: {oldv}, current value: {value})")
    except Exception as e:
        log(f"ERROR: alert email failed: {e}")


def collect(mlist):
    return [(m, metrics_mod.run(m)) for m in mlist]


def cycle(settings, mlist, store, writer, notify=True):
    results = collect(mlist)
    groups = {}
    for m, r in results:
        if r["ok"]:
            groups.setdefault(m.measurement or writer.measurement if writer
                             else m.measurement or "homelab", {})[m.field] = r["value"]
            store.add_sample(m.field, r["value"])
        else:
            log(f"WARNING: metric {m.name} failed: {r['error']}")
    if groups and writer:
        writer.write_groups(groups)
    events = []
    for m, r in results:
        if not m.is_alert:
            continue
        value = r["value"] if r["ok"] else "COLLECTION_FAILED"
        ev = process_alert(settings, store, m, value, notify=notify)
        if ev:
            events.append((m, ev))
    return groups, events


def maybe_monthly(settings, store, force=False):
    if not force and not settings.getbool("REPORT_MONTHLY", True):
        return
    today = dt.date.today()
    if not force and today.day != max(1, settings.getint("REPORT_DAY", 1)):
        return
    key = "report:" + today.strftime("%Y-%m")
    if not force and store.kv_get(key):
        return
    first = today.replace(day=1)
    start = (first - dt.timedelta(days=1)).replace(day=1)
    t0, t1 = time.mktime(start.timetuple()), time.mktime(first.timetuple())
    _send_report(settings, store, start.strftime("%B %Y"), t0, t1)
    store.kv_set(key, "1")


def _send_report(settings, store, label, t0, t1, no_email=False):
    title, text, html, imgs = report.render(store, label, t0, t1)
    log(f"monthly report generated ({label})")
    if no_email:
        print(text)
        return
    mailer.send(settings, mailer.build(settings, title, text, html, imgs))
    log("monthly report email sent")


def cmd_run(settings, mlist, store, args):
    writer = influxw.Writer(settings)
    interval = max(60, settings.getint(
        "INTERVAL_SECONDS", 60 * max(1, settings.getint("INTERVAL_MINUTES", 10))))
    log(f"homelab2influx started: {len(mlist)} metrics, interval {interval}s, "
        f"influx={settings.get('INFLUX_URL')} bucket={settings.get('INFLUX_BUCKET', 'homelab')}")
    while True:
        try:
            cycle(settings, mlist, store, writer)
        except Exception as e:
            log(f"ERROR: cycle failed: {e}")
        try:
            maybe_monthly(settings, store)
        except Exception as e:
            log(f"ERROR: monthly report check failed: {e}")
        time.sleep(interval)


def cmd_once(settings, mlist, store, args):
    writer = None if args.no_influx else influxw.Writer(settings)
    groups, events = cycle(settings, mlist, store, writer, notify=not args.no_email)
    for meas, fields in sorted(groups.items()):
        print(f"[{meas}]")
        for k, v in fields.items():
            print(f"  {k}: {v}")
    if events:
        print("alerts:", ", ".join(f"{m.name}: {o}->{n}" for m, (o, n) in events))
    return 0


def cmd_test_email(settings, mlist, store, args):
    msg = mailer.build(settings, "Test email",
                       f"Test from homelab2influx on {os.uname().nodename} at "
                       f"{dt.datetime.now():%Y-%m-%d %H:%M}. SMTP settings work.")
    mailer.send(settings, msg)
    print("test email sent to", settings.get("ALERT_TO"))
    return 0


def cmd_report(settings, mlist, store, args):
    if args.days:
        t1 = time.time()
        t0 = t1 - args.days * 86400
        _send_report(settings, store, f"last {args.days} days", t0, t1,
                     no_email=args.no_email)
    else:
        first = dt.date.today().replace(day=1)
        start = (first - dt.timedelta(days=1)).replace(day=1)
        t0, t1 = time.mktime(start.timetuple()), time.mktime(first.timetuple())
        _send_report(settings, store, start.strftime("%B %Y"), t0, t1,
                     no_email=args.no_email)
    return 0


def cmd_status(settings, mlist, store, args):
    last = store.last_samples()
    if not last:
        print("no samples yet")
        return 2
    for name in sorted(last):
        ts, num, s = last[name]
        v = num if num is not None else s
        print(f"{name}: {v}  (at {dt.datetime.fromtimestamp(ts):%Y-%m-%d %H:%M})")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="homelab2influx",
                                description="Collect metrics and write them to InfluxDB")
    p.add_argument("--env", default=os.environ.get("ENV_FILE", ".env"),
                   help="path to .env file (default: ./ .env)")
    p.add_argument("--config", default=os.environ.get("CONFIG_PATH", "config.yml"),
                   help="path to config.yml")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("run", help="daemon: collect every INTERVAL_MINUTES")
    a = sub.add_parser("once", help="single collection cycle")
    a.add_argument("--no-influx", action="store_true")
    a.add_argument("--no-email", action="store_true")
    sub.add_parser("test-email", help="send a test email")
    a = sub.add_parser("report", help="render and send the monthly report now")
    a.add_argument("--days", type=int, help="report over the last N days instead")
    a.add_argument("--no-email", action="store_true")
    sub.add_parser("status", help="show last value of every metric")
    args = p.parse_args(argv)

    settings = Settings(args.env)
    if not os.path.exists(args.config):
        print(f"error: config not found: {args.config}", file=sys.stderr)
        return 3
    try:
        mlist = metrics_mod.load(args.config, settings.get("ALERT_PREFIX", "alert:"))
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 3
    store = store_mod.Store(os.path.join(settings.get("DATA_DIR", "data"), "state.db"))

    dispatch = {"run": cmd_run, "once": cmd_once, "test-email": cmd_test_email,
                "report": cmd_report, "status": cmd_status}
    fn = dispatch[args.cmd or "run"]
    try:
        return fn(settings, mlist, store, args)
    except KeyboardInterrupt:
        return 0
    finally:
        store.close()
