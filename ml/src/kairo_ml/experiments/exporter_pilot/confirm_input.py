"""Verify archive receipts, packet framing and independent benign/attack evidence."""
from collections import Counter
from pathlib import Path
import json
from capture_inventory import inventory
from export_capture import sha
from reconcile import INPUT,HERE,packet_index,labels_for


def prepare():
    receipts=[json.loads(line) for line in (INPUT/"receipts.jsonl").read_text().splitlines()]
    receipts+=json.loads((INPUT/"reference-receipts.json").read_text())
    capture=json.loads((INPUT/"capture-receipt.json").read_text())
    manifest=json.loads((HERE/"manifest.json").read_text())
    for item in receipts+[capture]:
        path=INPUT/Path(item["archive_path"]).name
        if path.stat().st_size!=item["bytes"] or sha(path)!=item["sha256"]:
            raise ValueError(f"Damaged download: {path.name}")
    pcap=INPUT/"1.pcap"
    with pcap.open("rb") as f:
        stats=inventory(f)
    if stats["sha256"]!=capture["sha256"]:raise ValueError("Hash differs during independent inventory")
    (HERE/"capture-inventory.json").write_text(json.dumps(stats,indent=2)+"\n")
    manifest["capture"].update(input_sha256=capture["sha256"],bytes=capture["bytes"],
        captured_packets=stats["packets"],inputs=receipts,hash_provenance="Local SHA-256 independently reread; lengths verified against authenticated-by-TLS publisher listing. Publisher SHA-256 unavailable.")
    t,_,_,groups=packet_index(pcap)
    codes,names,support=labels_for(t,groups)
    counts=Counter(names[i] for i in codes)
    manifest["capture"]["reference_support"]={"capture_min_epoch_us":int(t.min()),"capture_max_epoch_us":int(t.max()),
        "packets_by_reference_label":counts,**support,
        "label_rule":"UTC epoch second, bidirectional IPv4 TCP/UDP endpoints and ports. Include both labelled-flow endpoints in the closed integer-second interval. Benign requires explicit flow label 0 and no conflicting GT event. Attack requires agreement between a unique flow family and a unique GT family. Ambiguous/unsupported remains unknown."}
    manifest["status"]="labels_checked" if counts["Benign"] and sum(v for k,v in counts.items() if k not in ("Benign","unknown_or_conflicting")) else "inadequate_reference_support"
    (HERE/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    print(manifest["capture"]["reference_support"],flush=True)
    return manifest["status"]


if __name__=="__main__":
    if prepare()!="labels_checked":raise SystemExit(2)
