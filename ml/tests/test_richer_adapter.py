import numpy as np
import pytest

from kairo_ml.experiments.richer_adapter.adapters import (
    LeafAdapter, ResidualXGB, SplineResidual, f1, fit_threshold,
)
from kairo_ml.experiments.richer_adapter.run import evaluate_cell, split_inner


def sample():
    rng = np.random.RandomState(42)
    x = rng.normal(size=(160, 3))
    y = x[:,0] > 0
    z = np.full(len(y), -2.)
    leaves = np.column_stack((y.astype(int), (x[:,1]>0).astype(int)))
    return x,y,z,leaves


@pytest.mark.parametrize("make", [
    lambda: ResidualXGB((2,20),42,True),
    lambda: LeafAdapter(1,True),
    lambda: SplineResidual(1,[0,1,2],True),
])
def test_adapters_improve_shifted_synthetic_margin(make):
    x,y,z,leaves=sample()
    models=[make().fit(x[:120],y[:120],z[:120],leaves[:120]) for _ in range(2)]
    scores=[m.predict(x[120:],z[120:],leaves[120:]) for m in models]
    np.testing.assert_allclose(*scores)
    assert f1(y[120:],scores[0]>=.5) > f1(y[120:],z[120:]>=0)+.5


def test_xgb_offset_applies_at_inference_and_control_ignores_it():
    x,y,_,_=sample()
    z=np.where(y,.75,-.75)
    use=ResidualXGB((1,3),42,True).fit(x,y,z)
    assert use.calibration[1]>0
    assert np.all(use.predict(x,np.ones(len(x)))>use.predict(x,np.zeros(len(x))))
    control=ResidualXGB((1,3),42,False).fit(x,y,z)
    np.testing.assert_array_equal(control.predict(x,z),control.predict(x,-z))


def test_threshold_grid_and_split():
    _,y,_,_=sample()
    assert fit_threshold(np.full(10,.6),np.ones(10,dtype=bool))==.5
    assert split_inner(np.array([True]*31+[False]),42) is None
    fit,val=split_inner(y[:120],42)
    assert set(fit).isdisjoint(val)
    assert len(fit)+len(val)==120


def test_test_labels_do_not_change_selection():
    x,y,z,leaves=sample()
    protocol={"defaults":{"tree":[1,4],"leaf":1,"spline":1,"tuned_target_xgb":[1,4]},
              "grids":{"tree":[[1,4],[2,4]],"leaf":[1],"spline":[1],"tuned_target_xgb":[[1,4],[2,4]]}}
    test=np.arange(120,len(y))
    ds=dict(x=x,y=y,z=z,leaves=leaves,labels=np.where(y,"Attack","Benign"),test=test,
            row_ids=np.arange(len(y)),continuous=[0,1,2])
    def run():
        cell={"fit":np.arange(120),"seed":42,"results":{}}
        evaluate_cell(cell,ds,protocol)
        assert set(cell["inner_validation_ids"]).isdisjoint(test)
        return [(r.get("family"),r.get("config"),r.get("threshold")) for r in cell["results"].values()]
    first=run()
    ds["y"]=y.copy()
    ds["y"][test]=~y[test]
    ds["labels"]=np.where(ds["y"],"Attack","Benign")
    assert first==run()
