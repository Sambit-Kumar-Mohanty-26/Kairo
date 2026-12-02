"""Replace Linux cooked v1 link headers with Ethernet without altering records' order."""
import hashlib
from pathlib import Path
import struct

from capture_inventory import MAGIC


def convert(source, destination):
    with source.open("rb") as original, destination.open("xb") as ethernet:
        header = original.read(24)
        endian, _ = MAGIC[header[:4]]
        if struct.unpack_from(endian + "I", header, 20)[0] != 113:
            raise ValueError("Expected Linux cooked capture v1")
        ethernet.write(header[:20] + struct.pack(endian + "I", 1))
        lengths = struct.Struct(endian + "II")
        count = 0
        while record := original.read(16):
            if len(record) != 16:
                raise ValueError("Incomplete record header")
            captured, wire = lengths.unpack(record[8:])
            packet = original.read(captured)
            if len(packet) != captured or captured < 16 or captured > wire:
                raise ValueError(f"Invalid cooked frame at ordinal {count}")
            # Fixed locally administered MACs. Protocol and L3 bytes come from the capture.
            ethernet.write(record[:8] + lengths.pack(captured-2, wire-2))
            ethernet.write(bytes.fromhex("020000000002020000000001") + packet[14:])
            count += 1
    return count


def verify(source, destination):
    source_hash, derived_hash, timestamps = (hashlib.sha256() for _ in range(3))
    with source.open("rb") as original, destination.open("rb") as ethernet:
        a, b = original.read(24), ethernet.read(24)
        source_hash.update(a)
        derived_hash.update(b)
        endian, _ = MAGIC[a[:4]]
        assert b == a[:20] + struct.pack(endian + "I", 1)
        lengths = struct.Struct(endian + "II")
        count = 0
        while record := original.read(16):
            other = ethernet.read(16)
            size, wire = lengths.unpack(record[8:])
            packet = original.read(size)
            frame = ethernet.read(size-2)
            assert other == record[:8] + lengths.pack(size-2, wire-2)
            assert frame == bytes.fromhex("020000000002020000000001") + packet[14:]
            for digest, raw in ((source_hash, record+packet), (derived_hash, other+frame), (timestamps, record[:8])):
                digest.update(raw)
            count += 1
        assert not ethernet.read(1)
    return dict(original_sha256=source_hash.hexdigest(), derived_sha256=derived_hash.hexdigest(),
                timestamp_records_sha256=timestamps.hexdigest(), packets=count)


if __name__ == "__main__":
    import json
    here = Path(__file__).resolve().parent
    source = here/"inputs/1.pcap"
    target = here/"inputs/1-ethernet-r3.pcap"
    expected = convert(source, target)
    result = verify(source, target)
    assert result["packets"] == expected
    (here/"revision-3/conversion.json").write_text(json.dumps(result, indent=2)+"\n")
