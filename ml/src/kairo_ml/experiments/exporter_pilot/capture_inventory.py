"""Inventory a publisher-supplied classic PCAP without loading packet payloads into the report."""
import argparse
import hashlib
import json
import struct
from collections import defaultdict
from pathlib import Path

MAGIC = {
    b"\xd4\xc3\xb2\xa1": ("<", 1_000_000),
    b"\xa1\xb2\xc3\xd4": (">", 1_000_000),
    b"\x4d\x3c\xb2\xa1": ("<", 1_000_000_000),
    b"\xa1\xb2\x3c\x4d": (">", 1_000_000_000),
}


def inventory(stream):
    digest = hashlib.sha256()
    header = stream.read(24)
    if len(header) != 24 or header[:4] not in MAGIC:
        raise ValueError("Expected a complete classic PCAP header")
    digest.update(header)
    endian, ticks = MAGIC[header[:4]]
    major, minor, _, _, snaplen, linktype = struct.unpack(endian+"HHIIII", header[4:])
    if (major, minor) != (2, 4):
        raise ValueError("Unsupported PCAP version")
    record = struct.Struct(endian+"IIII")
    bins = defaultdict(lambda: [0, 0, 0])
    truncated = 0
    count = 0
    while packet_header := stream.read(record.size):
        if len(packet_header) != record.size:
            raise ValueError(f"Truncated record header at packet {count}")
        seconds, fraction, captured, original = record.unpack(packet_header)
        if fraction >= ticks or captured > min(original, snaplen):
            raise ValueError(f"Inconsistent record lengths or timestamp at packet {count}")
        digest.update(packet_header)
        remaining = captured
        while remaining:
            data = stream.read(min(remaining, 65536))
            if not data:
                raise ValueError(f"Truncated payload at packet {count}")
            digest.update(data)
            remaining -= len(data)
        window = bins[seconds - seconds % 60]
        window[0] += 1
        window[1] += captured
        window[2] += original
        count += 1
        truncated += captured < original
    if not count:
        raise ValueError("Empty capture")
    return {
        "sha256": digest.hexdigest(), "packets": count, "truncated_packets": truncated,
        "snaplen": snaplen, "linktype": linktype, "timestamp_ticks_per_second": ticks,
        "window_fields": ["utc_start_epoch_second", "packets", "captured_bytes", "original_bytes"],
        "windows": [[start, *bins.get(start, [0, 0, 0])] for start in range(min(bins), max(bins)+60, 60)],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pcap", type=Path)
    args = parser.parse_args()
    with args.pcap.open("rb") as capture:
        result = inventory(capture)
    target = Path(__file__).with_name("capture-inventory.json")
    with target.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2)
