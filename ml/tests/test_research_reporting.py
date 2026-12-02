import json
from pathlib import Path

import numpy as np
import pytest

from kairo_ml.eval_cicids2018 import MAP_2018_TO_KAIRO, RESEARCH_ALIASES
from kairo_ml.experiments.few_shot import family_block_split
from kairo_ml.experiments.replay_report import verify


PUBLISHED = Path(__file__).resolve().parents[1] / "artifacts/experiments/research-v2"


def test_family_block_split_class_support_and_gap():
    families = np.repeat(["Benign", "FTP", "Bot"], 20)
    pool, test = family_block_split(families, test_frac=.3, purge_gap=2)
    for start in (0, 20, 40):
        assert set(range(start, start+14)).issubset(pool)
        assert set(range(start+16, start+20)).issubset(test)
    assert not np.intersect1d(pool, test).size
    for invalid in (["Benign"]*20, ["FTP"]*20, ["FTP"]*20+["Bot"]*20):
        with pytest.raises(ValueError, match="benign and attack"):
            family_block_split(invalid, purge_gap=2)


def test_mirror_alias_coverage():
    audit = json.loads((PUBLISHED/"audit.json").read_bytes())
    report = audit["cic2018"]
    assert len(RESEARCH_ALIASES) == 8
    for alias, name in RESEARCH_ALIASES.items():
        assert MAP_2018_TO_KAIRO[alias] == report["aliases"][alias]["canonical"] == name
    assert set(RESEARCH_ALIASES.values()) == set(report["research_before_missing"])
    assert report["research_after_missing"] == []
    assert len(audit["model_features"]) == 30


def test_manifest_hash_chain(tmp_path):
    folder = PUBLISHED
    audit = json.loads((folder/"audit.json").read_bytes())
    verify(folder/audit["few_shot_summary"]["file"], audit["few_shot_summary"]["sha256"])
    verify(folder/"fit.json", audit["fit_manifest_sha256"])
    fit = json.loads((folder/"fit.json").read_bytes())
    for file, expected in fit["artifacts"].items():
        verify(folder/file, expected)
    verify(folder/audit["source_test_ids"], audit["source_test_ids_sha256"])
    for ref in [audit["cic2018"]["few_shot_corrected"],audit["cic2018"]["few_shot_legacy"],audit["unsw"]["few_shot"]]:
        path = folder/ref["manifest"]
        verify(path,ref["sha256"])
        for row in json.loads(path.read_bytes())["positive_budget_runs"]:
            for model in row["models"].values():
                verify(path.parent/model["file"],model["sha256"])
    changed = tmp_path/"fit.json"
    changed.write_bytes((folder/"fit.json").read_bytes()+b" ")
    with pytest.raises(ValueError,match="SHA-256 mismatch"):
        verify(changed,audit["fit_manifest_sha256"])
