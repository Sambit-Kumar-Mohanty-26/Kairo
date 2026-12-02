"""Conservative packet-ordinal reconciliation for the January PCAP."""
from array import array
from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path
import socket
import struct

import numpy as np
from capture_inventory import MAGIC

HERE = Path(__file__).resolve().parent
INPUT = HERE/"inputs"
OUT = HERE/"exports"
UNKNOWN = "unknown_or_conflicting"


def key(proto, a, ap, b, bp):
    left, right = (a, ap), (b, bp)
    return (proto, *min(left,right), *max(left,right)), left <= right


@lru_cache(maxsize=8192)
def ip(text):
    return int.from_bytes(socket.inet_aton(text),"big")


def packet_index(path):
    times, sizes, directions = array("q"), array("I"), bytearray()
    groups = defaultdict(list)
    with path.open("rb") as f:
        header=f.read(24)
        endian,precision=MAGIC[header[:4]]
        linktype=struct.unpack_from(endian+"I",header,20)[0]
        if linktype not in (1,113):
            raise ValueError("Expected Ethernet or Linux cooked v1 capture")
        l2_size=16 if linktype==113 else 14
        record=struct.Struct(endian+"IIII")
        while raw:=f.read(16):
            sec,frac,length,_=record.unpack(raw)
            packet=f.read(length)
            ordinal=len(times)
            times.append(sec*1000000+frac*1000000//precision)
            sizes.append(length)
            directions.append(0)
            if length<l2_size: continue
            off=l2_size
            ether=int.from_bytes(packet[off-2:off],"big")
            while ether in (33024,34984) and length>=off+4:
                ether=int.from_bytes(packet[off+2:off+4],"big")
                off+=4
            if ether!=2048 or length<off+20: continue
            proto=packet[off+9]
            ports=off+(packet[off]&15)*4
            if proto not in (6,17) or length<ports+4 or int.from_bytes(packet[off+6:off+8],"big")&0x3fff: continue
            a,b=struct.unpack_from("!II",packet,off+12)
            ap,bp=struct.unpack_from("!HH",packet,ports)
            k,direction=key(proto,a,ap,b,bp)
            directions[-1]=direction
            groups[k].append(ordinal)
    times=np.asarray(times)
    groups={k:np.array(v,dtype=np.int32) for k,v in groups.items()}
    return times,np.asarray(sizes),np.frombuffer(directions,dtype=np.uint8),groups


def labels_for(times, groups, include_unknown_causes=False):
    # Published labels are second-resolution intervals. Use both sources for attacks.
    names=["Benign","Analysis","Backdoor","DoS","Exploits","Fuzzers","Generic","Reconnaissance","Shellcode","Worms"]
    bits={s.lower():1<<i for i,s in enumerate(names)}
    bits["backdoors"]=bits["backdoor"]
    flow=np.zeros(len(times),dtype=np.uint16)
    gt=np.zeros_like(flow)
    lo,hi=int(times.min()//1000000),int(times.max()//1000000)
    support=Counter()
    def add(target,k,lo_s,hi_s,mask):
        ids=groups.get(k)
        if ids is None:return
        t=times[ids]
        match=ids[(t>=lo_s*1000000)&(t<(hi_s+1)*1000000)]
        target[match]|=mask
    def port(s):
        return int(s,16) if s.lower().startswith("0x") else int(s)
    def flow_key(protocol,a,ap,b,bp):
        if protocol.lower() not in ("tcp","udp"):return None
        return key(6 if protocol.lower()=="tcp" else 17,ip(a),port(ap),ip(b),port(bp))[0]
    for path in sorted(INPUT.glob("UNSW-NB15_[1-4].csv")):
        with path.open(encoding="utf-8-sig",errors="replace",newline="") as f:
            for r in csv.reader(f):
                start,end=int(r[28]),int(r[29])
                if end<lo or start>hi:continue
                cat=r[47].strip().lower() if r[48].strip()=="1" else "benign"
                support["flow_rows_in_time_range"]+=1
                k=flow_key(r[4],*r[:4])
                if k:add(flow,k,start,end,bits.get(cat,32768))
    with (INPUT/"NUSW-NB15_GT.csv").open(encoding="utf-8-sig",errors="replace",newline="") as f:
        for r in csv.DictReader(f):
            start,end=int(r["Start time"]),int(r["Last time"])
            if end<lo or start>hi:continue
            support["ground_truth_rows_in_time_range"]+=1
            k=flow_key(r["Protocol"],r["Source IP"],r["Source Port"],r["Destination IP"],r["Destination Port"])
            if k:add(gt,k,start,end,bits.get(r["Attack category"].strip().lower(),32768))
    codes=np.zeros(len(times),dtype=np.uint8)
    for i,name in enumerate(names):
        m=1<<i
        codes[(flow==m)&(gt==(0 if i==0 else m))]=i+1
    if include_unknown_causes:
        eligible = np.zeros(len(times), dtype=bool)
        for ordinals in groups.values():
            eligible[ordinals] = True
        unknown = codes == 0
        multiple = ((flow & (flow - 1)) != 0) | ((gt & (gt - 1)) != 0)
        outside = unknown & ~eligible
        no_flow = unknown & eligible & (flow == 0)
        mixed = unknown & eligible & (flow != 0) & multiple
        remaining = unknown & ~(outside | no_flow | mixed)
        causes = {
            "outside_supported_ipv4_tcp_udp": int(outside.sum()),
            "no_published_flow_row": int(no_flow.sum()),
            "mixed_reference_families": int(mixed.sum()),
            "ground_truth_conflict": int((remaining & (gt != 0)).sum()),
            "missing_ground_truth_corroboration": int((remaining & (gt == 0)).sum()),
        }
        assert sum(causes.values()) == int(unknown.sum())
        support["unknown_causes"] = causes
        support["eligible_packet_count"] = int(eligible.sum())
    return codes,[UNKNOWN]+names,dict(support)


@lru_cache(maxsize=4096)
def cic_time(s):
    return int(datetime.strptime(s,"%d/%m/%Y %I:%M:%S %p").replace(tzinfo=timezone.utc).timestamp())*1000000


def assign(path, kind, times, dirs, groups):
    owners=np.full(len(times),-1,dtype=np.int32)
    flows=[]
    status=[]
    with path.open(encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            if kind=="CIC":
                a,b,ap,bp,proto=[r[c] for c in ("Src IP","Dst IP","Src Port","Dst Port","Protocol")]
                start=cic_time(r["Timestamp"])
                unit=1000000
                dur=int(r["Flow Duration"])
                nf,nb=int(r["Total Fwd Packet"]),int(r["Total Bwd packets"])
            else:
                a,b,ap,bp,proto=[r[c] for c in ("src_ip","dst_ip","src_port","dst_port","protocol")]
                start=int(r["bidirectional_first_seen_ms"])*1000
                end=int(r["bidirectional_last_seen_ms"])*1000
                unit=1000
                nf,nb=int(r["src2dst_packets"]),int(r["dst2src_packets"])
            n=nf+nb
            found=None
            if int(proto) in (6,17) and ":" not in a and ":" not in b and n:
                k,d=key(int(proto),ip(a),int(ap),ip(b),int(bp))
                ids=groups.get(k)
                if ids is not None:
                    t=times[ids]
                    if np.all(t[1:]>=t[:-1]):
                        low,high=np.searchsorted(t,[start,start+unit])
                        for i in range(low,min(high,len(t)-n+1)):
                            j=i+n-1
                            ok=t[j]-t[i]==dur if kind=="CIC" else end<=t[j]<end+unit
                            if not ok or dirs[ids[i]]!=d:continue
                            candidate=ids[i:j+1]
                            if np.count_nonzero(dirs[candidate]==d)!=nf:continue
                            if found is not None:
                                found=None
                                break
                            found=candidate
            flows.append(found)
            status.append("unique" if found is not None else "unresolved")
    # Do not assign packets to two rows from the same exporter.
    for i,v in enumerate(flows):
        if v is None:continue
        old=owners[v]
        for other in np.unique(old[old>=0]):
            status[other]=status[i]="overlapping"
        owners[v]=i
    owners.fill(-1)
    for i,v in enumerate(flows):
        if status[i]=="unique": owners[v]=i
        else:flows[i]=None
    return flows,owners,Counter(status)

def summarize(times,sizes,codes,names,groups,dirs,inventory_support, cic_path=None, report_dir=HERE):
    c,co,cs=assign(cic_path or next(OUT.glob("*Flow.csv")),"CIC",times,dirs,groups)
    n,no,ns=assign(OUT/"nfstream.csv","NF",times,dirs,groups)
    total=len(c)+len(n)
    parent=list(range(total))
    def root(i):
        while i!=parent[i]:
            parent[i]=parent[parent[i]]
            i=parent[i]
        return i
    both=(co>=0)&(no>=0)
    # Compress a pair of flow IDs into a single integer.
    for edge in np.unique(co[both].astype(np.int64)*len(n)+no[both]):
        ci,ni=divmod(int(edge),len(n))
        parent[root(ci)]=root(len(c)+ni)
    components=defaultdict(lambda:[[],[]])
    class_counts={"CIC":Counter(),"NF":Counter()}
    def label(v):
        if v is None or not len(v):return UNKNOWN
        value=codes[v[0]]
        return names[value] if value and np.all(codes[v]==value) else UNKNOWN
    for side,(rows,offset,engine) in enumerate([(c,0,"CIC"),(n,len(c),"NF")]):
        for i,v in enumerate(rows):
            class_counts[engine][label(v)]+=1
            components[root(offset+i)][side].append(i)
    coverage=defaultdict(Counter)
    common_flows = Counter()
    common_packets = np.zeros(len(times), dtype=bool)
    packet_exact=np.zeros(len(times),dtype=bool)
    paired=Counter()
    with gzip.open(report_dir/"packet-groups.csv.gz","wt",encoding="ascii",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["component","relationship","common_label","cic_rows","nf_rows","cic_packet_ordinals_per_row","nf_packet_ordinals_per_row","feature_changes","prediction_flip"])
        for ident,(ci,ni) in enumerate(components.values()):
            cv=[c[i] for i in ci if c[i] is not None]
            nv=[n[i] for i in ni if n[i] is not None]
            if not cv and not nv:relation="membership_unresolved"
            elif not cv:relation="unmatched_NF"
            elif not nv:relation="unmatched_CIC"
            elif len(ci)==len(ni)==1:
                relation="exact_1_to_1" if np.array_equal(cv[0],nv[0]) else "partial_1_to_1"
            elif len(ci)==1:relation="split"
            elif len(ni)==1:relation="merge"
            else:relation="many_to_many"
            classes={label(v) for v in cv+nv}
            cls=classes.pop() if len(classes)==1 else UNKNOWN
            coverage[cls][relation]+=1
            if cls != UNKNOWN and cv and nv:
                shared = np.intersect1d(np.concatenate(cv), np.concatenate(nv), assume_unique=True)
                common_packets[shared] = True
                common_flows["CIC"] += sum(np.isin(v, shared).all() for v in cv)
                common_flows["NF"] += sum(np.isin(v, shared).all() for v in nv)
            if relation=="exact_1_to_1" and cls!=UNKNOWN:
                packet_exact[cv[0]]=True
                paired[cls]+=1
            def ordinals(vs):return ";".join(" ".join(map(str,v)) for v in vs)
            writer.writerow([ident,relation,cls," ".join(map(str,ci))," ".join(map(str,ni)),ordinals(cv),ordinals(nv),"NA","NA"])
    windows=[]
    bins=times//60000000
    counts={}
    for i,name in enumerate(names):
        m=codes==i
        if np.any(m):
            counts[name]=dict(packets=int(m.sum()),captured_bytes=int(sizes[m].sum()),
                              labelled_both=int((m&both&(codes!=0)).sum()),exact_labelled_packets=int((m&packet_exact).sum()))
    for minute in range(int(bins.min()),int(bins.max())+1):
        m=bins==minute
        windows.append(dict(start_utc_epoch_s=minute*60,packets=int(m.sum()),captured_bytes=int(sizes[m].sum()),
            reference_labelled=int((m&(codes!=0)).sum()),both_memberships=int((both&m).sum()),
            common_exact_labelled=int((m&packet_exact).sum()),unsupported_or_unlabelled=int((m&(codes==0)).sum()),
            unmatched_or_unresolved=int((m&~both).sum()),alerts=None))
    common_flows = {k:int(common_flows[k]) for k in ("CIC","NF")}
    return dict(common_labelled_packets=int(common_packets.sum()), common_labelled_flows=common_flows,
                packet_accounting={"CIC": int((co>=0).sum()), "NF": int((no>=0).sum()),
                                   "both":int(both.sum()), "neither":int(((co<0)&(no<0)).sum()),
                                   "CIC_only":int(((co>=0)&(no<0)).sum()), "NF_only":int(((co<0)&(no>=0)).sum())},
                cic_rows=len(c),nf_rows=len(n),membership_status={"CIC":cs,"NF":ns},
                flow_labels=class_counts, component_counts=coverage,reference_packets=counts,
                capture_common_labelled_packet_fraction=float((both&(codes!=0)).mean()),
                coverage_definition="Common-labelled packets here are an upper bound: both memberships reconstructed and packet independently labelled. Flow-level and exact gates can only reduce coverage.",
                exact_labelled_pairs=paired,windows=windows,reference_rows=inventory_support)


if __name__=="__main__":
    from export_capture import sha
    manifest=json.loads((HERE/"manifest.json").read_text())
    path=INPUT/"1.pcap"
    if sha(path)!=manifest["capture"]["input_sha256"]:raise ValueError("Capture changed")
    t,s,d,g=packet_index(path)
    codes,names,support=labels_for(t,g)
    result=summarize(t,s,codes,names,g,d,support)
    (HERE/"match-coverage.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
