"""Count fragmentation on revision 4 units without loading any detector."""
from collections import Counter, defaultdict
import csv
import gzip
import json
from pathlib import Path

from export_capture import sha
from reconcile import INPUT, labels_for, packet_index
from run_revision4 import R3, R4, check


def main():
    manifest_path = R3 / "manifest.json"
    result_path = R4 / "results.json"
    results = json.loads(result_path.read_bytes())
    check(manifest_path, results["revision_3_manifest_sha256"])
    manifest = json.loads(manifest_path.read_bytes())
    capture = INPUT / "1.pcap"
    ledger = R3 / "packet-groups.csv.gz"
    pairs = R4 / "benign-pairs.csv.gz"
    check(capture, results["capture_sha256"])
    check(ledger, manifest["results"]["packet_groups_sha256"])
    check(pairs, results["pair_ledger_sha256"])
    for item in manifest["capture"]["inputs"]:
        check(INPUT / Path(item["archive_path"]).name, item["sha256"])

    benign = Counter()
    with gzip.open(pairs, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            fragments = int(row["cic_fragments"])
            cic, nf = int(row["cic_or_alert"]), int(row["nf_alert"])
            group = "fragmented" if fragments > 1 else "one_fragment"
            benign[group, "units"] += 1
            benign[group, "cic_only"] += cic == 1 and nf == 0
            benign[group, "nf_only"] += cic == 0 and nf == 1

    times, _, _, groups = packet_index(capture)
    codes, names, _ = labels_for(times + 1_000_000, groups)
    families = defaultdict(Counter)
    with gzip.open(ledger, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["relationship"] not in ("exact_1_to_1", "partial_1_to_1", "merge"):
                continue
            nf = set(map(int, row["nf_packet_ordinals_per_row"].split()))
            cic = (set(map(int, part.split())) for part in row["cic_packet_ordinals_per_row"].split(";"))
            labels = [{codes[i] for i in part & nf if codes[i]} for part in cic]
            contributing = [part for part in labels if part]
            combined = set().union(*contributing)
            if len(combined) != 1:
                continue
            name = names[next(iter(combined))]
            families[name]["units"] += 1
            families[name]["fragmented"] += len(contributing) > 1

    for name, counts in families.items():
        assert counts["units"] == results["unit_counts"][name]
    assert families["Benign"]["fragmented"] == benign["fragmented", "units"]
    report = {
        "revision_4_results_sha256": sha(result_path),
        "revision_3_packet_ledger_sha256": sha(ledger),
        "analysis_code_sha256": sha(Path(__file__)),
        "fragment_definition": "A CIC row with at least one labelled packet ordinal shared with the NFStream flow.",
        "benign": {group: {k: benign[group, k] for k in ("units", "cic_only", "nf_only")}
                   for group in ("one_fragment", "fragmented")},
        "attack_families": {name: counts for name, counts in sorted(families.items()) if name != "Benign"},
    }
    (R4 / "fragmentation.json").write_bytes((json.dumps(report, indent=2) + "\n").encode())
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
