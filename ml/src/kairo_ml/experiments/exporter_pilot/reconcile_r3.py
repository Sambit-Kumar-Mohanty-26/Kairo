"""Reconcile the original NFStream export and the Ethernet CICFlowMeter export."""
import csv
import json
from pathlib import Path

from export_capture import sha
from reconcile import packet_index, labels_for, summarize


def main():
    here = Path(__file__).resolve().parent
    report_dir = here/"revision-3"
    manifest = json.loads((report_dir/"predeclared.json").read_bytes())
    conversion = json.loads((report_dir/"conversion.json").read_bytes())
    audit = json.loads((report_dir/"label-audit.json").read_bytes())
    source = here/"inputs/1.pcap"
    derived = here/"inputs/1-ethernet-r3.pcap"
    if sha(source) != conversion["original_sha256"] or sha(derived) != conversion["derived_sha256"]:
        raise ValueError("Capture integrity check failed")
    times, sizes, directions, groups = packet_index(source)
    codes, names, support = labels_for(times, groups, include_unknown_causes=True)
    if support["unknown_causes"] != audit["unknown_causes"]:
        raise ValueError("Unknown-label audit differs")
    cic = here/"exports/revision-3/1-ethernet-r3.pcap_Flow.csv"
    nf = here/"exports/nfstream.csv"
    coverage = summarize(times, sizes, codes, names, groups, directions, support,
                         cic_path=cic, report_dir=report_dir)
    pairs = coverage["exact_labelled_pairs"]
    if not coverage["cic_rows"]:
        raise ValueError("CICFlowMeter CSV has no data rows")
    emitted = {}
    for engine, path, fields in (
        ("CIC", cic, ("Total Fwd Packet", "Total Bwd packets")),
        ("NF", nf, ("bidirectional_packets",)),
    ):
        with path.open(newline="", encoding="utf-8-sig") as source_file:
            emitted[engine] = sum(sum(int(row[field]) for field in fields)
                                  for row in csv.DictReader(source_file))
    accounting = coverage["packet_accounting"]
    assert accounting["both"] + accounting["CIC_only"] + accounting["NF_only"] + accounting["neither"] == len(times)
    for engine in ("CIC", "NF"):
        assert accounting[engine] <= emitted[engine]
    coverage["emitted_packet_counts"] = emitted
    coverage["csv_packet_counts_without_unique_assignment"] = {
        engine: emitted[engine] - accounting[engine] for engine in emitted
    }
    packet_rate = coverage["common_labelled_packets"] / audit["packet_gate_denominator"]
    flow_rates = {engine:coverage["common_labelled_flows"][engine]/coverage[key]
                  for engine,key in (("CIC","cic_rows"),("NF","nf_rows"))}
    per_class = {name:dict(exact_pairs=pairs.get(name,0),
                           exact_packet_fraction=v["exact_labelled_packets"]/v["packets"])
                 for name,v in coverage["reference_packets"].items() if name != names[0]}
    gate_passed = (packet_rate >= .90 and all(v >= .90 for v in flow_rates.values())
                   and all(v["exact_pairs"] >= 100 and v["exact_packet_fraction"] >= .80 for v in per_class.values()))
    (report_dir/"match-coverage.json").write_text(json.dumps(coverage,indent=2)+"\n")
    manifest["status"] = "feature_gate_pending" if gate_passed else "stopped_feasibility_failed"
    manifest["capture_conversion"] = conversion
    manifest["results"] = {
        "predeclared_sha256":sha(report_dir/"predeclared.json"),
        "label_audit_sha256":sha(report_dir/"label-audit.json"),
        "coverage_sha256":sha(report_dir/"match-coverage.json"),
        "packet_groups_sha256":sha(report_dir/"packet-groups.csv.gz"),
        "cic_export_sha256":sha(cic),"nf_export_sha256":sha(nf),
        "cic_log_sha256":sha(cic.parent/"cic.log"),
        "packet_gate_denominator":audit["packet_gate_denominator"],
        "common_labelled_packet_fraction":packet_rate,
        "common_labelled_flow_fraction":flow_rates,"per_class_exact":per_class,
        "feature_compatibility_gate":"unevaluated","paired_alert_disagreement":None,
        "hypothesis_verdict":"untested",
    }
    (report_dir/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    print(json.dumps(manifest["results"],indent=2))


if __name__=="__main__":
    main()
