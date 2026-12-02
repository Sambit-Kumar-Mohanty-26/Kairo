"""Count unknown-label causes and record the revision 3 denominator before matching."""
from pathlib import Path
import json
from reconcile import packet_index, labels_for

here=Path(__file__).resolve().parent
times, sizes, directions, groups=packet_index(here/"inputs/1.pcap")
codes, names, support=labels_for(times, groups, include_unknown_causes=True)
causes=support["unknown_causes"]
unknown=sum(causes.values())
assert unknown == 530144
missing=causes["outside_supported_ipv4_tcp_udp"]+causes["no_published_flow_row"]
labelable=int((codes!=0).sum())
changed=2*missing>unknown
report=dict(**support, capture_packets=len(times), unknown=unknown, independently_labelled=labelable,
            denominator_changed=changed, packet_gate_denominator=labelable if changed else len(times))
(here/"revision-3/label-audit.json").write_text(json.dumps(report,indent=2)+"\n")
print(json.dumps(report,indent=2))
