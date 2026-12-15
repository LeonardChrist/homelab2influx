
"""InfluxDB v2 writer."""
import os

from influxdb_client import InfluxDBClient, Point
from influxdb_client.client.write_api import SYNCHRONOUS


class Writer:
    def __init__(self, settings):
        url = settings.get("INFLUX_URL", "http://influxdb:8086")
        token = settings.get("INFLUX_TOKEN")
        if not token:
            raise ValueError("INFLUX_TOKEN is not set")
        self.bucket = settings.get("INFLUX_BUCKET", "homelab")
        self.measurement = settings.get("INFLUX_MEASUREMENT", "homelab")
        self.host = settings.get("HOST_TAG", "") or os.uname().nodename
        self.client = InfluxDBClient(url=url, token=token,
                                     org=settings.get("INFLUX_ORG"), timeout=30_000)
        self.api = self.client.write_api(write_options=SYNCHRONOUS)

    def write(self, fields, measurement=None):
        """fields: {name: float|int|str} -> one point, tag host."""
        self.write_groups({measurement or self.measurement: fields})

    def write_groups(self, groups):
        """groups: {measurement: {field: value}} -> one point per measurement."""
        for meas, fields in groups.items():
            if not fields:
                continue
            pt = Point(meas).tag("host", self.host)
            for k, v in fields.items():
                if isinstance(v, bool):
                    pt.field(k, v)
                elif isinstance(v, (int, float)):
                    pt.field(k, float(v))
                else:
                    pt.field(k, str(v))
            self.api.write(bucket=self.bucket, record=pt)

    def close(self):
        self.api.close()
        self.client.close()
