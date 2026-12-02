"""Run the committed exploratory revision 4 protocol on revision 3 memberships."""
import csv
from collections import Counter
import gzip
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys

import joblib
import numpy as np

from export_capture import sha
from reconcile import HERE, INPUT, UNKNOWN, labels_for, packet_index

ROOT = HERE.parents[4]
R3 = HERE / "revision-3"
R4 = HERE / "revision-4"


def check(path, expected):
    if sha(path) != expected:
        raise ValueError(f"SHA-256 mismatch for {path}")


def load_flow():
    path = ROOT / "agent/flow.py"
    spec = importlib.util.spec_from_file_location("pilot_agent_flow", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.Flow


def selected_units(codes, names, times):
    counts = Counter()
    benign = []
    with gzip.open(R3/"packet-groups.csv.gz", "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            # Revision 3 had exactly one NF row in one-to-one and merge components.
            if row["relationship"] not in ("exact_1_to_1", "partial_1_to_1", "merge"):
                counts["excluded_"+row["relationship"]] += 1
                continue
            nf = set(map(int, row["nf_packet_ordinals_per_row"].split()))
            pieces = [set(map(int, v.split())) for v in row["cic_packet_ordinals_per_row"].split(";")]
            parts = [sorted(i for i in part & nf if codes[i]) for part in pieces]
            parts = [part for part in parts if part]
            shared = sorted(i for part in parts for i in part)
            if not shared:
                counts["no_common_label"] += 1
                continue
            assert len(set(shared)) == len(shared)
            classes = {names[codes[i]] for i in shared}
            if len(classes) > 1:
                counts["mixed_family"] += 1
                continue
            name = next(iter(classes))
            counts[name] += 1
            if name == "Benign":
                benign.append((int(row["nf_rows"]), int(times[shared].min()//60_000_000), parts, shared))
    return counts, benign


def decode_selected(path, wanted):
    result = {}
    with path.open("rb") as stream:
        header = stream.read(24)
        if header[:4] != bytes.fromhex("d4c3b2a1") or struct.unpack_from("<I",header,20)[0] != 113:
            raise ValueError("Expected the original microsecond Linux cooked v1 capture")
        record = struct.Struct("<IIII")
        ordinal = 0
        while raw := stream.read(16):
            _, _, length, _ = record.unpack(raw)
            if ordinal in wanted:
                frame = stream.read(length)
                off = 16
                ether = int.from_bytes(frame[off-2:off], "big")
                while ether in (33024,34984):
                    ether = int.from_bytes(frame[off+2:off+4],"big")
                    off += 4
                if ether != 2048:
                    raise ValueError("Eligible packet has no IPv4 header")
                hlen = (frame[off]&15)*4
                transport = off+hlen
                proto = frame[off+9]
                if proto == 6:
                    thlen = (frame[transport+12]>>4)*4
                    flags = frame[transport+13]
                    win = struct.unpack_from("!H",frame,transport+14)[0]
                elif proto == 17:
                    thlen,flags,win = 8,0,-1
                else:
                    raise ValueError("Eligible packet has no supported transport")
                total = struct.unpack_from("!H",frame,off+2)[0]
                payload = total-hlen-thlen
                if payload < 0 or len(frame) < off+total:
                    raise ValueError(f"Truncated or invalid packet {ordinal}")
                source_ip, dest_ip = struct.unpack_from("!4s4s",frame,off+12)
                sp,dp = struct.unpack_from("!HH",frame,transport)
                result[ordinal] = (source_ip,sp,dest_ip,dp,proto,payload,win,thlen,flags,length)
            else:
                stream.seek(length,1)
            ordinal += 1
    if len(result) != len(wanted):
        raise ValueError("Incomplete packet inventory")
    return result


def vector(Flow, ids, packets, times, features):
    a,ap,b,bp,proto,*_ = packets[ids[0]]
    origin = int(times[ids[0]])
    flow = Flow(a.hex(),ap,b.hex(),bp,str(proto),0.0,id="pilot")
    psh=ack=fwd_psh=0
    for i in ids:
        x,xp,y,yp,_,payload,win,hdr,flags,wire = packets[i]
        forward = (x,xp,y,yp)==(a,ap,b,bp)
        flow.add((int(times[i])-origin)/1e6,forward,payload,wire,win,hdr)
        psh += bool(flags&8)
        ack += bool(flags&16)
        fwd_psh += bool(flags&8) and forward
    f=flow.features()
    def max_iat(ts):
        return max(((b-a)*1e6 for a,b in zip(ts,ts[1:])),default=0.0)
    f.update({"Average Packet Size":sum(flow.all_len)/len(flow.all_len),
              "Avg Fwd Segment Size":sum(flow.fwd_len)/len(flow.fwd_len),
              "Flow IAT Max":max_iat(flow.all_ts),"Bwd IAT Max":max_iat(flow.bwd_ts),
              "PSH Flag Count":psh,"ACK Flag Count":ack,"Fwd PSH Flags":fwd_psh,
              "Down/Up Ratio":len(flow.bwd_ts)/len(flow.fwd_ts)})
    return [f[name] for name in features]


def verdicts(art, anomaly, x):
    from kairo_ml.hybrid import _cascade_predict_proba
    probs, available = _cascade_predict_proba(art, np.asarray(x,dtype=np.float32))
    if not available:
        raise ValueError("Frozen cascade unavailable")
    alert = probs.argmax(axis=1) != int(art["_cascade_normal"])
    normal = ~alert
    if normal.any():
        alert[normal] = anomaly.score_flows(np.asarray(x,dtype=np.float32)[normal]) > anomaly.threshold
    return alert


def main():
    git = subprocess.check_output(
        ["git","log","-1","--format=%H","--",str(R4/"protocol.json")], cwd=ROOT, text=True).strip()
    if not git.startswith("79e8984"):
        raise ValueError("Expected committed revision 4 protocol")
    m = json.loads((R3/"manifest.json").read_bytes())
    source = INPUT/"1.pcap"
    check(source,m["capture"]["input_sha256"])
    check(R3/"packet-groups.csv.gz",m["results"]["packet_groups_sha256"])
    for item in m["capture"]["inputs"]:
        check(INPUT/Path(item["archive_path"]).name,item["sha256"])
    print("Inputs verified. Rebuilding reference labels.",flush=True)
    times,_,_,groups = packet_index(source)
    codes,names,support = labels_for(times+1_000_000,groups,include_unknown_causes=True)
    counts,units = selected_units(codes,names,times)
    print("Units:",counts,flush=True)
    packets=decode_selected(source,{i for _,_,_,shared in units for i in shared})
    fit_dir=ROOT/"ml/artifacts/experiments/research-v2"
    fit=json.loads((fit_dir/"fit.json").read_bytes())
    for name in ("cascade.joblib","anomaly.joblib"):
        check(fit_dir/name,fit["artifacts"][name])
    art=joblib.load(fit_dir/"cascade.joblib")
    anomaly=joblib.load(fit_dir/"anomaly.joblib")
    Flow=load_flow()
    features=art["features"]
    a,b,owner=[],[],[]
    for i,(_,_,parts,shared) in enumerate(units):
        a.extend(vector(Flow,part,packets,times,features) for part in parts)
        owner.extend([i]*len(parts))
        b.append(vector(Flow,shared,packets,times,features))
    print("Scoring frozen artifacts.",flush=True)
    left=np.zeros(len(units),dtype=bool)
    np.logical_or.at(left,owner,verdicts(art,anomaly,a))
    right=verdicts(art,anomaly,b)
    disagreement=left != right
    bins=np.array([minute for _,minute,_,_ in units])
    categories=np.column_stack((disagreement,left&~right,right&~left,left&right,~left&~right))
    blocks=np.array([[int(m.sum()),*categories[m].sum(axis=0)] for minute in np.unique(bins) if (m:=bins==minute).any()])
    draw=np.random.default_rng(42).integers(len(blocks),size=(2000,len(blocks)))
    sums=blocks[draw].sum(axis=1)
    interval=np.quantile(sums[:,1:]/sums[:,0,None],[.025,.975],axis=0)
    names_metric=("disagreement","cic_only","nfstream_only","both","neither")
    path=R4/"benign-pairs.csv.gz"
    with gzip.open(path,"wt",newline="") as stream:
        writer=csv.writer(stream)
        writer.writerow(["nf_row","epoch_minute","shared_packets","cic_fragments","cic_or_alert","nf_alert"])
        writer.writerows((idx,minute,len(shared),len(parts),int(l),int(r))
                         for (idx,minute,parts,shared),l,r in zip(units,left,right))
    report=dict(protocol_commit=git,protocol_sha256=sha(R4/"protocol.json"),
                revision_3_manifest_sha256=sha(R3/"manifest.json"),fit_manifest_sha256=sha(fit_dir/"fit.json"),
                artifact_hashes={k:fit["artifacts"][k] for k in ("cascade.joblib","anomaly.joblib")},
                anomaly_threshold=anomaly.threshold,agent_flow_sha256=sha(ROOT/"agent/flow.py"),
                analysis_code_sha256=sha(Path(__file__)),capture_sha256=sha(source),
                shifted_reference_label_support=support, unit_counts=counts,
                benign_packet_count=sum(len(unit[3]) for unit in units),benign_units=len(units),
                occupied_blocks=len(blocks),pair_ledger_sha256=sha(path),
                metrics={k:dict(count=int(categories[:,i].sum()),rate=float(categories[:,i].mean()),
                                block_bootstrap_ci95=interval[:,i].tolist()) for i,k in enumerate(names_metric)})
    (R4/"results.json").write_bytes((json.dumps(report,indent=2)+"\n").encode())
    print(report["metrics"])


if __name__=="__main__":
    main()
