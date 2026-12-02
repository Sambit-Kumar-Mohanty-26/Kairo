"""Run the richer-adapter benchmark and its in-memory cost comparison."""
import argparse
import json
import os
from pathlib import Path
import sys


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True,help="New output directory")
    parser.add_argument("--cost-only",action="store_true",help="Use the checked-in accuracy run configurations")
    args=parser.parse_args()
    os.environ["OPENBLAS_NUM_THREADS"]="1"
    os.environ["OMP_NUM_THREADS"]="1"
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
    from kairo_ml.config import ARTIFACTS
    from kairo_ml.experiments.richer_adapter.cost import run_cost
    from kairo_ml.experiments.richer_adapter.run import main as run_accuracy
    if args.cost_only:
        run_cost(args.out,ARTIFACTS/"experiments/richer-adapter-v2")
    else:
        run_accuracy(args.out,45*60)
        manifest=json.loads((args.out/"manifest.json").read_bytes())
        if manifest["status"] != "complete":
            parser.exit(1,"Accuracy run is partial. See the output manifest.\n")
        run_cost(args.out/"cost",args.out)


if __name__=="__main__":
    main()
