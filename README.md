
# homelab2influx

Collects homelab metrics by running shell commands, writes the values to
InfluxDB v2 every 10 minutes, sends alert emails when critical values change,
and a monthly summary report. Successor of
[lacie-monitor](https://github.com/LeonardChrist/lacie-monitor), generalized so
new values can be taught without touching code.

## How it works

1. Every INTERVAL_MINUTES (default 10) all commands from config.yml run.
2. Each command's stdout becomes a field under its name in the measurement
   (default homelab, tagged with the host). Numeric output becomes a float,
   anything else a string.
3. Names with the alert prefix (default alert:) are additionally monitored:
   thresholds (warn_above, crit_above, warn_below, crit_below),
   ok_values, or the raw value itself define a status. A confirmed status
   change (debounced via ALERT_CONFIRM_SAMPLES) sends an email. A failing
   command on an alert metric counts as COLLECTION_FAILED, so a missing
   LaCie triggers a mail.
4. On REPORT_DAY (default: the 1st) the previous month's report
   (min/avg/max per metric, alert history, graphs) is emailed.
5. Samples and alert states live in a small SQLite file, so reports work even
   if InfluxDB was down sometimes.

## Quickstart (Docker)

```bash
git clone https://github.com/LeonardChrist/homelab2influx.git
cd homelab2influx
cp .env.example .env
$EDITOR .env          # InfluxDB token/org, SMTP credentials
$EDITOR config.yml    # fix the two /dev/disk/by-id/ device paths

# dedicated network for the InfluxDB connection (once, on the host)
docker network create influxnet

# attach the InfluxDB container to it in its own compose stack, then create
# the bucket (once)
influx bucket create -n homelab -r 0 --org your-org

docker compose up -d --build
docker logs -f homelab2influx
```

Test without the daemon:

```bash
docker compose run --rm homelab2influx python -m homelab2influx once --no-influx --no-email
docker compose run --rm homelab2influx python -m homelab2influx test-email
docker compose run --rm homelab2influx python -m homelab2influx report --days 7 --no-email
```

## Devices: fix config.yml

```bash
ls -l /dev/disk/by-id/
# LaCie: the usb-LaCie... entry WITHOUT -part suffix
# Internal SSD: the ata-... entry WITHOUT -part suffix
```

## The h2i helper CLI

Metric commands can use anything, but h2i (installed with the package) keeps
config.yml short:

| command | purpose |
| --- | --- |
| h2i cat PATH [PATH...] | first readable file (globs allowed) |
| h2i maxglob PATTERN --div N | max over all matching files, e.g. --div 1000 for millidegrees |
| h2i smart DEVICE FIELD [-t sat] | one value from smartctl --json |
| h2i battery FIELD [-d BAT0] | percent status charging health voltage_v power_w |
| h2i probe DEVICE FIELD [--disks N] | LaCie RAID via SG_IO: raid_type raid_state disks disk_ok |

## Configuration

### .env

See .env.example. Everything is an environment variable, so secrets stay out
of git. Key entries: INFLUX_URL, INFLUX_TOKEN, INFLUX_ORG,
INFLUX_BUCKET, INTERVAL_MINUTES, SMTP_*, ALERT_TO.

### config.yml

```yaml
metrics:
  - name: alert:lacie_raid_state      # alert: prefix -> monitored
    command: "h2i probe /dev/disk/by-id/usb-LaCie... raid_state"
    ok_values: ["Operational"]        # everything else is CRITICAL
  - name: alert:lacie_temp_c
    command: "h2i smart /dev/disk/by-id/usb-LaCie... temp_c"
    warn_above: 50                    # numeric thresholds map to
    crit_above: 58                    # OK / WARNING / CRITICAL
  - name: load_1m                     # no prefix -> just stored in InfluxDB
    command: "cut -d' ' -f1 /proc/loadavg"
```

Notes:

- An alert metric without thresholds or ok_values uses the raw value as its
  status: any change sends a mail (use for booleans or enums).
- measurement groups metrics by origin in InfluxDB (default: INFLUX_MEASUREMENT,
  e.g. one "ssd" point with all SSD fields, one "lacie" point, ...).
- timeout (seconds, default 120) can be set per metric.
- Changing a command does not reset its alert state.

## Container privileges

The container mounts /dev and runs privileged: smartctl needs raw device
access, and the LaCie RAID probe uses SG_IO (ATA PASS-THROUGH(12)). Only the
read-only GET_RAID_STATUS opcode is ever sent (ported from lacie-monitor).
For a least-privilege setup, replace privileged: true with
devices: [{ capabilities: [SYS_RAWIO] }] and the specific device paths.

## Network

Both containers must share the network influxnet:

```bash
docker network create influxnet
```

In the compose stack that runs InfluxDB, attach the influxdb service to it
and declare it as external:

```yaml
services:
  influxdb:
    networks:
      - influxnet
networks:
  influxnet:
    external: true
```

With INFLUX_URL=http://influxdb:8086 the collector then reaches the database
by its service name. No ports need to be published for this.

## Bucket

Point INFLUX_URL at your InfluxDB v2 (in the same Docker network, that is
simply http://influxdb:8086). Create the bucket once:

```bash
influx bucket create -n homelab -r 0
```

Unlimited retention (-r 0) is fine for Grafana dashboards; adjust to taste.

## Relation to lacie-monitor

lacie-monitor keeps running independently; its systemd timers can stay. But
since homelab2influx now covers RAID state, SMART health, temperature and
alerting, you can also stop the old timers and keep mail reporting in one tool.

```bash
sudo systemctl disable --now lacie-monitor.timer lacie-monitor-report.timer
```

## CLI

```bash
python -m homelab2influx run        # daemon (default)
python -m homelab2influx once      # one cycle, prints values
python -m homelab2influx status    # last value of every metric
python -m homelab2influx test-email
python -m homelab2influx report [--days N] [--no-email]
```
