"""Revision 3 diagnostics on the frozen capture, references and exporter rows."""
import csv
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import socket
import struct

import numpy as np
from export_capture import sha
from reconcile import HERE, INPUT, OUT, ip, key, packet_index

R3 = HERE / "revision-3"
FLAGS = ("FIN", "SYN", "RST", "PSH", "ACK", "URG", "ECE", "CWR")


def tuple_key(proto, src, sport, dst, dport):
    def port(value):
        return int(value, 16) if value.lower().startswith("0x") else int(value)
    return key(int(proto), ip(src), port(sport), ip(dst), port(dport))[0]


def render(k):
    protocol, a, ap, b, bp = k
    return [protocol, socket.inet_ntoa(struct.pack("!I", a)), ap,
            socket.inet_ntoa(struct.pack("!I", b)), bp]


def references(groups, receipts):
    intervals = defaultdict(list)
    for receipt in receipts:
        path = INPUT / Path(receipt["archive_path"]).name
        if path.name not in {f"UNSW-NB15_{i}.csv" for i in range(1, 5)}:
            continue
        assert sha(path) == receipt["sha256"]
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as source:
            for row in csv.reader(source):
                proto = {"tcp": 6, "udp": 17}.get(row[4].lower())
                if proto is None:
                    continue
                k = tuple_key(proto, *row[:4])
                if k in groups:
                    intervals[k].append((int(row[28]), int(row[29])))
    return intervals


def tuple_audit(times, groups, intervals):
    ranked = []
    for k, ordinals in groups.items():
        seconds = times[ordinals] // 1_000_000
        present = np.zeros(len(seconds), dtype=bool)
        for start, end in intervals[k]:
            present |= (seconds >= start) & (seconds <= end)
        missing = seconds[~present]
        if len(missing):
            ranked.append((k, missing))
    assert sum(len(v) for _, v in ranked) == 529557
    top = sorted(ranked, key=lambda kv: (-len(kv[1]), kv[0]))[:50]
    # Sweep all integer shifts that place each tuple's median packet in a published
    # interval. Collapse overlapping shifts per tuple, then count tuples in common.
    edges = Counter()
    records = []
    for k, missing in top:
        median = int(np.sort(missing)[len(missing)//2])
        ranges = []
        for start, end in sorted(set(intervals[k])):
            low, high = start - median, end - median
            if ranges and low <= ranges[-1][1]+1:
                ranges[-1][1] = max(ranges[-1][1], high)
            else:
                ranges.append([low, high])
        for low, high in ranges:
            edges[low] += 1
            edges[high+1] -= 1
        records.append(dict(tuple=render(k), missing_packets=len(missing),
                            first_second=int(missing.min()), median_second=median,
                            last_second=int(missing.max()), reference_rows=len(intervals[k]),
                            median_shift_ranges_s=ranges))
    peak, current, best = 0, 0, []
    points = sorted(edges)
    for left,right in zip(points,points[1:]):
        current += edges[left]
        if current > peak:
            peak, best = current, []
        if current == peak and peak:
            best.append([left,right-1])
    recovered = Counter()
    for k, missing in ranked:
        covered = np.zeros(len(missing),dtype=bool)
        for start,end in intervals[k]:
            covered |= (missing+1 >= start) & (missing+1 <= end)
        recovered["all_missing_packets"] += int(covered.sum())
        recovered["all_missing_tuples_with_any_recovery"] += bool(covered.any())
        if any(k == top_key for top_key,_ in top):
            recovered["top_50_missing_packets"] += int(covered.sum())
    return dict(plus_one_recovered=recovered, unique_missing_tuples=len(ranked), missing_by_protocol=protocol_totals(ranked),
                top_50=records, top_50_missing_packets=sum(r["missing_packets"] for r in records),
                tuples_found=sum(bool(r["reference_rows"]) for r in records),
                best_common_offset_tuple_support=peak, best_offset_ranges_s=best)


def protocol_totals(ranked):
    counts = Counter()
    for k, packets in ranked:
        counts[k[0]] += len(packets)
    return counts


def cic_key(row):
    return tuple_key(row["Protocol"], row["Src IP"], row["Src Port"], row["Dst IP"], row["Dst Port"])


def cic_description(row_id, row):
    return dict(row=row_id, packets=int(row["Total Fwd Packet"])+int(row["Total Bwd packets"]),
                timestamp_utc=row["Timestamp"], duration_us=int(row["Flow Duration"]),
                flags={flag:int(row[f"{flag} Flag Count"]) for flag in FLAGS})


def nf_description(row_id, row):
    return dict(row=row_id, packets=int(row["bidirectional_packets"]),
                duration_ms=int(row["bidirectional_duration_ms"]),
                flags={flag:int(row[f"bidirectional_{flag.lower()}_packets"]) for flag in FLAGS})


def exporter_audit(cic, nf):
    repetitions = Counter(map(cic_key, cic))
    unresolved = defaultdict(Counter)
    unresolved_total = 0
    three_to_one = Counter()
    samples = {}
    with gzip.open(R3/"packet-groups.csv.gz", "rt", newline="") as stream:
        for entry in csv.DictReader(stream):
            cic_ids = [int(i) for i in entry["cic_rows"].split()]
            nf_ids = [int(i) for i in entry["nf_rows"].split()]
            relation = entry["relationship"]
            if relation == "membership_unresolved":
                for i in cic_ids:
                    row = cic_description(i,cic[i])
                    k = cic_key(cic[i])
                    by_proto = unresolved[k[0]]
                    by_proto["flows"] += 1
                    by_proto["packets"] += row["packets"]
                    by_proto["repeated_tuple_flows"] += repetitions[k] > 1
                    by_proto[f"packets_per_flow_{row['packets']}"] += 1
                    unresolved_total += 1
            if relation != "merge" or len(cic_ids) != 3 or len(nf_ids) != 1:
                continue
            parts = [set(map(int, p.split())) for p in entry["cic_packet_ordinals_per_row"].split(";")]
            ends = sorted(range(3), key=lambda i: min(parts[i]))
            n = nf_ids[0]
            merged = set(map(int,entry["nf_packet_ordinals_per_row"].split()))
            same = set.union(*parts) == merged
            proto = int(nf[n]["protocol"])
            flags = [cic_description(cic_ids[i],cic[cic_ids[i]]) for i in ends]
            # First two chunks ending with FIN is compatible with teardown.
            fin_pattern = tuple(bool(r["flags"]["FIN"]) for r in flags)
            reset_pattern = tuple(bool(r["flags"]["RST"]) for r in flags)
            three_to_one["total"] += 1
            three_to_one[f"protocol_{proto}"] += 1
            three_to_one[f"exact_union_{same}"] += 1
            three_to_one[f"fin_pattern_{fin_pattern}"] += 1
            for j, part in enumerate(ends[:2]):
                three_to_one[f"nonfinal_max_ordinal_before_next_{j}"] += max(parts[part]) < min(parts[ends[j+1]])
            bucket = (proto, same, fin_pattern, reset_pattern)
            if len(samples.setdefault(bucket,[])) < 2:
                samples[bucket].append(dict(component=int(entry["component"]), reference_label=entry["common_label"],
                    exact_packet_union=same, protocol=proto, cic=flags, nf=nf_description(n,nf[n])))
    assert unresolved_total == 3490
    return dict(unresolved_cic_total=unresolved_total,unresolved_by_protocol=unresolved,
                three_to_one=three_to_one, merge_samples=[v for values in samples.values() for v in values])


def main():
    manifest = json.loads((R3/"manifest.json").read_bytes())
    paths = [INPUT/"1.pcap", OUT/"revision-3/1-ethernet-r3.pcap_Flow.csv",
             OUT/"nfstream.csv", R3/"packet-groups.csv.gz"]
    expected = [manifest["capture"]["input_sha256"], *[manifest["results"][k] for k in
                ("cic_export_sha256","nf_export_sha256","packet_groups_sha256")]]
    for path,digest in zip(paths,expected):
        assert sha(path)==digest
    t,_,_,groups = packet_index(paths[0])
    intervals = references(groups,manifest["capture"]["inputs"])
    with paths[1].open(newline="") as c, paths[2].open(newline="") as n:
        report = exporter_audit(list(csv.DictReader(c)),list(csv.DictReader(n)))
    report["tuple_audit"] = tuple_audit(t,groups,intervals)
    report["revision_3_manifest_sha256"] = sha(R3/"manifest.json")
    report["decision_scope"] = "Diagnostics only. No inference, threshold changes or revision 4 execution."
    (R3/"join-and-merge-diagnostic.json").write_bytes((json.dumps(report,indent=2)+"\n").encode())
    print({k:v for k,v in report["tuple_audit"].items() if k!="top_50"})
    print(report["three_to_one"])


if __name__ == "__main__":
    main()
