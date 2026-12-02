"""Run the pinned exporter pair on the capture recorded in manifest.json."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main():
    from concurrent.futures import ThreadPoolExecutor

    manifest = json.loads((HERE/"manifest.json").read_text())
    pcap = HERE/"inputs"/"1.pcap"
    if sha(pcap) != manifest["capture"]["input_sha256"]:
        raise ValueError("Capture has not been verified")
    dst = HERE/"exports"
    dst.mkdir(exist_ok=True)
    java = HERE/"tooling"/"java"
    source = HERE/"tooling"/("CICFlowMeter-"+manifest["exporters_planned"]["cicflowmeter"]["commit"])
    native = source/"jnetpcap/win/jnetpcap-1.4.r1425"
    commands = {
        "cic": ["java","-Xmx3g","-Duser.timezone=UTC","-Duser.language=en","-Duser.country=US",
                "-Djava.library.path="+str(native),"-cp",str(java/"*"),"cic.cs.unb.ca.ifm.Cmd",str(pcap),str(dst)],
        "nf": [str(HERE/"tooling/python311/python.exe"),str(Path(__file__).resolve()),"nf"],
    }
    def run(item):
        name,cmd = item
        with (dst/(name+".log")).open("w") as out:
            p=subprocess.run(cmd,cwd=HERE,stdout=out,stderr=subprocess.STDOUT)
        return name,p.returncode
    with ThreadPoolExecutor(2) as pool:
        results=dict(pool.map(run,commands.items()))
    print(results)
    if any(results.values()):
        raise SystemExit(1)


if __name__=="__main__":
    if sys.argv[1:]==["nf"]:
        from nfstream import NFStreamer
        cfg=json.loads((HERE/"manifest.json").read_text())["exporters_planned"]["nfstream"]["constructor"]
        cfg["source"]=str(HERE/"inputs/1.pcap")
        count=NFStreamer(**cfg).to_csv(path=str(HERE/"exports/nfstream.csv"))
        print("Exported flows:",count)
    else:
        main()
