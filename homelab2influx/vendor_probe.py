"""LaCie vendor RAID-status probe over SG_IO (Linux).

Ported from LeonardChrist/lacie-monitor (lacie_monitor/vendor.py), which was
reverse-engineered from LaCie Desktop Manager 3.2.0. Only the read-only
GET_RAID_STATUS (opcode 0x50) request is ever built; configuration opcodes
are deliberately not implemented.

Transport: a 512-byte "LaCie command" mailbox tunnelled through ATA SMART
WRITE LOG (0xB0/0xD6) followed by SMART READ LOG (0xB0/0xD5), log address
0x00, wrapped in SCSI ATA PASS-THROUGH(12) (0xA1). Confirmed working on USB 3
with -d sat. See the lacie-monitor repo (docs/PROTOCOL.md) for details.
"""
import ctypes
import fcntl
import os

MAGIC = b"LACIE000"
OP_RAID_STATUS = 0x50
LOG_ADDR_ARG = 0x4FC24F00

RAID_TYPES = {0: "RAID0", 1: "RAID1", 3: "JBOD", 5: "RAID5",
              6: "RAID5+spare", 0x10: "RAID10"}
RAID_STATES = {0x00: "Operational", 0x01: "Building", 0x80: "Degraded",
               0x81: "Synchronizing", 0xC0: "Broken", 0xFF: "Degraded"}
DISK_STATES = {0x1: "OK", 0x7: "Not used", 0x8: "Synchronizing", 0xC: "Failed"}


class ProtocolError(Exception):
    pass


def build_request(seq, lun=None):
    b = bytearray(512)
    b[0:8] = MAGIC
    b[8] = ord("W")
    b[9] = seq & 0xFF
    b[0xA] = OP_RAID_STATUS
    b[0xE] = 0x02
    if lun is None:
        b[0xF] = 0x00
    else:
        b[0xF] = 0x01
        b[0x10] = lun & 0xFF
    return bytes(b)


def _taskfile(features, arg=LOG_ADDR_ARG):
    return bytes([features, 0x01, arg & 0xFF, (arg >> 8) & 0xFF,
                  (arg >> 16) & 0xFF, (arg >> 24) & 0xFF, 0xB0])


def cdb_write_log():
    return bytes([0xA1, 0x0A, 0x06]) + _taskfile(0xD6) + b"\x00\x00"


def cdb_read_log():
    return bytes([0xA1, 0x08, 0x0E]) + _taskfile(0xD5) + b"\x00\x00"


def check_reply(buf, seq):
    if len(buf) < 0x40:
        raise ProtocolError("short reply")
    if buf[0:8] != MAGIC:
        raise ProtocolError("bad magic (bridge did not answer LaCie command)")
    if buf[8] != ord("R") or buf[9] != (seq & 0xFF) or buf[0xA] != OP_RAID_STATUS:
        raise ProtocolError(f"bad header {buf[8:0xB].hex()}")
    if buf[0xB] or buf[0xC]:
        raise ProtocolError(f"device returned error {buf[0xB]:02x}{buf[0xC]:02x}")


def parse_lun(buf, seq, n_disks=None):
    check_reply(buf, seq)
    rtype, rstate = buf[0x11], buf[0x12]
    count = buf[0x37] if n_disks is None else n_disks
    disks = []
    for i in range(min(count, 0x80)):
        byte = buf[0x38 + i // 2]
        st = (byte >> 4) if i % 2 == 0 else (byte & 0xF)
        disks.append((i + 1, st, DISK_STATES.get(st, f"unknown({st:#x})")))
    return {"raid_type": RAID_TYPES.get(rtype, f"type{rtype:#x}"),
            "raid_state": RAID_STATES.get(rstate, f"state{rstate:#x}"),
            "disks": disks}


SG_IO = 0x2285
SG_DXFER_TO_DEV, SG_DXFER_FROM_DEV = -2, -3


class SgIoHdr(ctypes.Structure):
    _fields_ = [("interface_id", ctypes.c_int), ("dxfer_direction", ctypes.c_int),
                ("cmd_len", ctypes.c_ubyte), ("mx_sb_len", ctypes.c_ubyte),
                ("iovec_count", ctypes.c_ushort), ("dxfer_len", ctypes.c_uint),
                ("dxferp", ctypes.c_void_p), ("cmdp", ctypes.c_void_p),
                ("sbp", ctypes.c_void_p), ("timeout", ctypes.c_uint),
                ("flags", ctypes.c_uint), ("pack_id", ctypes.c_int),
                ("usr_ptr", ctypes.c_void_p), ("status", ctypes.c_ubyte),
                ("masked_status", ctypes.c_ubyte), ("msg_status", ctypes.c_ubyte),
                ("sb_len_wr", ctypes.c_ubyte), ("host_status", ctypes.c_ushort),
                ("driver_status", ctypes.c_ushort), ("resid", ctypes.c_int),
                ("duration", ctypes.c_uint), ("info", ctypes.c_uint)]


def _sg(fd, cdb, direction, data):
    cdb_b = ctypes.create_string_buffer(cdb, len(cdb))
    buf = ctypes.create_string_buffer(data, len(data))
    sense = ctypes.create_string_buffer(32)
    h = SgIoHdr(interface_id=ord("S"), dxfer_direction=direction, cmd_len=len(cdb),
                mx_sb_len=32, dxfer_len=len(data), dxferp=ctypes.addressof(buf),
                cmdp=ctypes.addressof(cdb_b), sbp=ctypes.addressof(sense), timeout=10000)
    fcntl.ioctl(fd, SG_IO, h)
    if h.status or h.host_status or (h.driver_status & ~0x08):
        raise ProtocolError(f"SG_IO status={h.status} host={h.host_status} "
                            f"driver={h.driver_status} "
                            f"sense={sense.raw[:h.sb_len_wr].hex()}")
    return buf.raw


class Probe:
    def __init__(self, dev):
        self.dev = dev if dev.startswith("/") else f"/dev/{dev}"
        self.seq = 0

    def _transact(self, lun):
        self.seq = (self.seq + 1) & 0xFF
        req = build_request(self.seq, lun)
        fd = os.open(self.dev, os.O_RDWR | os.O_NONBLOCK)
        try:
            _sg(fd, cdb_write_log(), SG_DXFER_TO_DEV, req)
            rep = _sg(fd, cdb_read_log(), SG_DXFER_FROM_DEV, bytes(512))
        finally:
            os.close(fd)
        return rep

    def raid_status(self, lun=0, n_disks=2):
        return parse_lun(self._transact(lun), self.seq, n_disks)
