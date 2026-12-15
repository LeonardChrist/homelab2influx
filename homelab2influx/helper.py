


"""h2i: helper CLI used inside metric commands.

Subcommands:
  h2i cat PATH [PATH...]          print first readable file (glob allowed)
  h2i maxglob PATTERN [--div N]  print max value of all matching files, divided by N
  h2i smart DEVICE FIELD [-t TYPE]  extract one value from smartctl --json
  h2i battery [FIELD] [-d BAT]   battery info from /sys/class/power_supply
  h2i net [rx|tx] [--iface NAME]  interface throughput in bytes/s (1s sample)
  h2i cpu                        CPU usage percent (1s sample)
  h2i mem [FIELD]                percent | used_gb | total_gb
  h2i probe DEVICE FIELD [--disks N]  LaCie RAID status via SG_IO

smart FIELDs: smart_ok, temp_c, power_on_hours, reallocated, pending,
bytes_written, bytes_read, model, serial, attr_<ID> (raw value of attribute ID).
battery FIELDs: percent, status, charging, health, voltage_v, power_w.
probe FIELDs: raid_type, raid_state, disks, disk_ok.

Prints "n/a" (exit 1) when a value cannot be determined.
"""
import argparse
import glob
import json
import subprocess
import sys
import time


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def _na(msg="n/a"):
    print(msg)
    return 1


def cmd_cat(args):
    for p in args.paths:
        for hit in sorted(glob.glob(p)) or ([p] if not any(c in p for c in "*?[") else []):
            v = _read(hit)
            if v is not None:
                print(v)
                return 0
    return _na()


def cmd_maxglob(args):
    vals = []
    for hit in sorted(glob.glob(args.pattern)):
        v = _read(hit)
        if v is None:
            continue
        try:
            vals.append(float(v))
        except ValueError:
            continue
    if not vals:
        return _na()
    m = max(vals)
    print(m / args.div if args.div else m)
    return 0


ATTR = {5: "reallocated", 197: "pending", 9: "power_on_hours",
        241: "bytes_written", 242: "bytes_read"}


def smart_extract(j, field):
    # generic raw value of any attribute id: attr_<ID>
    if field.startswith("attr_"):
        try:
            aid = int(field[5:])
        except ValueError:
            return None
        for a in j.get("ata_smart_attributes", {}).get("table", []):
            if a.get("id") == aid:
                return a.get("raw", {}).get("value")
        return None
    if field == "smart_ok":
        st = j.get("smart_status", {})
        return 1 if st.get("passed") else (0 if "passed" in st else None)
    if field == "temp_c":
        return j.get("temperature", {}).get("current")
    if field == "power_on_hours":
        return j.get("power_on_time", {}).get("hours")
    if field in ("model", "serial"):
        key = "model_name" if field == "model" else "serial_number"
        return j.get(key) or None
    if field in ("bytes_written", "bytes_read"):
        for page in j.get("ata_device_statistics", {}).get("pages", []):
            for e in page.get("table", []):
                want = "Logical Sectors Written" if field == "bytes_written" \
                       else "Logical Sectors Read"
                if e.get("name") == want:
                    return e.get("value") * 512
    out = None
    for a in j.get("ata_smart_attributes", {}).get("table", []):
        if ATTR.get(a.get("id")) == field:
            v = a.get("raw", {}).get("value")
            out = v * 512 if field.startswith("bytes_") and v is not None else v
    if field == "reallocated" and out is None:
        out = j.get("scsi_grown_defect_list")
    return out


def cmd_smart(args):
    p = subprocess.run(["smartctl", "-j", "-x", "-d", args.type, args.device],
                       capture_output=True, text=True, timeout=120)
    try:
        j = json.loads(p.stdout or "{}")
    except ValueError:
        return _na("smartctl produced no JSON")
    if not j:
        return _na()
    v = smart_extract(j, args.field)
    if v is None:
        return _na()
    print(v if not isinstance(v, float) else int(v) if float(v).is_integer() else v)
    return 0


def battery_read(dev):
    """Read sysfs values; prefer energy_* and fall back to charge_*
    (Apple/macSMC batteries expose charge_* instead of energy_*)."""
    base = f"/sys/class/power_supply/{dev}"
    d = {}
    for k in ("capacity", "status", "voltage_now", "current_now"):
        v = _read(f"{base}/{k}")
        if v is not None:
            d[k] = v
    for key, alternatives in {
        "now": ("energy_now", "charge_now"),
        "full": ("energy_full", "charge_full"),
        "full_design": ("energy_full_design", "charge_full_design"),
    }.items():
        for alt in alternatives:
            v = _read(f"{base}/{alt}")
            if v is not None:
                d[key] = v
                break
    return d


def cmd_battery(args):
    d = battery_read(args.device)
    f = args.field
    if f == "percent":
        v = d.get("capacity")
        print(v) if v is not None else _na()
        return 0 if v is not None else 1
    if f == "status":
        v = d.get("status")
        print(v) if v else _na()
        return 0 if v else 1
    if f == "charging":
        print(1 if d.get("status") == "Charging" else 0)
        return 0
    if f == "health":
        full, fd = d.get("full"), d.get("full_design")
        if not full or not fd:
            return _na()
        print(round(float(full) / float(fd) * 100, 1))
        return 0
    if f == "voltage_v":
        v = d.get("voltage_now")
        print(round(float(v) / 1e6, 3)) if v else _na()
        return 0 if v else 1
    if f == "power_w":
        u, i = d.get("voltage_now"), d.get("current_now")
        if not u or not i:
            return _na()
        print(round(float(u) * float(i) / 1e12, 2))
        return 0
    return _na(f"unknown field {f}")


def cmd_cpu(args):
    """CPU usage from two /proc/stat samples, 1s apart."""
    def snap():
        with open("/proc/stat") as f:
            for line in f:
                if line.startswith("cpu "):
                    v = [int(x) for x in line.split()[1:]]
                    return sum(v), v[3] + (v[4] if len(v) > 4 else 0)
    t0, i0 = snap()
    time.sleep(1)
    t1, i1 = snap()
    dt, di = t1 - t0, i1 - i0
    if dt <= 0:
        return _na()
    print(round((1 - di / dt) * 100, 1))
    return 0


def cmd_mem(args):
    """RAM usage from /proc/meminfo."""
    m = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, _, v = line.partition(":")
            m[k] = float(v.strip().split()[0])  # kB
    total, avail = m.get("MemTotal"), m.get("MemAvailable", m.get("MemFree"))
    if not total or avail is None:
        return _na()
    used = total - avail
    if args.field == "percent":
        print(round(used / total * 100, 1))
    elif args.field == "used_gb":
        print(round(used / 1024 / 1024, 2))
    elif args.field == "total_gb":
        print(round(total / 1024 / 1024, 2))
    else:
        return _na(f"unknown field {args.field}")
    return 0


def cmd_net(args):
    """Network throughput from two /proc/net/dev samples, 1s apart.

    Sums all physical interfaces (skips lo, veth, docker, bridges).
    Needs network_mode: host, otherwise this measures the container netns.
    """
    skip = ("lo", "veth", "docker", "br-")
    def snap():
        out = {}
        for line in open("/proc/net/dev"):
            if ":" not in line:
                continue
            name, rest = line.split(":", 1)
            name = name.strip()
            if name.startswith(skip):
                continue
            if args.iface and name != args.iface:
                continue
            f = rest.split()
            out[name] = (int(f[0]), int(f[8]))  # rx bytes, tx bytes
        return out
    a = snap()
    time.sleep(1)
    b = snap()
    names = set(a) & set(b)
    if not names:
        return _na("no interface found")
    drx = sum(b[n][0] - a[n][0] for n in names)
    dtx = sum(b[n][1] - a[n][1] for n in names)
    if args.field == "rx":
        print(drx)
    elif args.field == "tx":
        print(dtx)
    else:
        return _na(f"unknown field {args.field}")
    return 0


def cmd_probe(args):
    from .vendor_probe import Probe, ProtocolError
    try:
        r = Probe(args.device).raid_status(n_disks=args.disks)
    except (ProtocolError, OSError) as e:
        return _na(f"probe failed: {e}")
    f = args.field
    if f == "raid_type":
        print(r["raid_type"])
    elif f == "raid_state":
        print(r["raid_state"])
    elif f == "disks":
        print(",".join(f"{i}:{t}" for i, _, t in r["disks"]))
    elif f == "disk_ok":
        print(1 if all(t == "OK" for _, _, t in r["disks"]) else 0)
    else:
        return _na(f"unknown field {f}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="h2i",
                                description="helper commands for homelab2influx metrics")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("cat"); a.add_argument("paths", nargs="+"); a.set_defaults(fn=cmd_cat)
    a = sub.add_parser("maxglob"); a.add_argument("pattern"); a.add_argument("--div", type=float, default=0)
    a.set_defaults(fn=cmd_maxglob)
    a = sub.add_parser("smart"); a.add_argument("device"); a.add_argument("field")
    a.add_argument("-t", "--type", default="sat"); a.set_defaults(fn=cmd_smart)
    a = sub.add_parser("battery"); a.add_argument("field")
    a.add_argument("-d", "--device", default="BAT0"); a.set_defaults(fn=cmd_battery)
    a = sub.add_parser("net"); a.add_argument("field", nargs="?", default="rx"); a.add_argument("--iface"); a.set_defaults(fn=cmd_net)
    a = sub.add_parser("cpu"); a.set_defaults(fn=cmd_cpu)
    a = sub.add_parser("mem"); a.add_argument("field", nargs="?", default="percent"); a.set_defaults(fn=cmd_mem)
    a = sub.add_parser("probe"); a.add_argument("device"); a.add_argument("field")
    a.add_argument("--disks", type=int, default=2); a.set_defaults(fn=cmd_probe)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
