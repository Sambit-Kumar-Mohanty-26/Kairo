"""Source-informed few-shot heads for a frozen cascade."""
import numpy as np
from scipy import sparse
from scipy.optimize import minimize
from scipy.special import expit
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from xgboost import XGBClassifier


def optimize_head(design, y, penalties, source_column=None):
    prior = np.zeros(design.shape[1])
    bounds = [(None, None)] * len(prior)
    if source_column is not None:
        prior[source_column] = 1.0
        bounds[source_column] = (0.0, None)
    y = np.asarray(y, dtype=float)

    def objective(weights):
        z = design @ weights
        delta = weights - prior
        loss = np.logaddexp(0, z).sum() - y @ z + penalties @ (delta * delta)
        grad = design.T @ (expit(z) - y) + 2 * penalties * delta
        return loss, grad

    result = minimize(objective, prior, jac=True, bounds=bounds, method="L-BFGS-B",
                      options={"maxiter": 200})
    if not np.isfinite(result.fun):
        raise ValueError(result.message)
    return result.x, bool(result.success)


def fit_calibration(z0, y):
    weights, _ = optimize_head(np.column_stack((np.ones(len(y)), z0)), y,
                               np.array([0.0, 1.0]), 1)
    return weights


class ResidualXGB:
    def __init__(self, config, seed, use_source):
        self.use_source = use_source
        self.model = XGBClassifier(max_depth=config[0], n_estimators=config[1],
                                   tree_method="hist", learning_rate=.1, reg_lambda=5,
                                   min_child_weight=1, subsample=1, n_jobs=1, random_state=seed)

    def _margin(self, z0):
        if not self.use_source:
            return np.zeros(len(z0))
        return self.calibration[0] + self.calibration[1] * z0

    def fit(self, x, y, z0, leaves=None):
        if self.use_source:
            self.calibration = fit_calibration(z0, y)
        self.model.fit(x, y, base_margin=self._margin(z0))
        self.size = self.model.get_booster().num_boosted_rounds()
        return self

    def predict(self, x, z0, leaves=None):
        return self.model.predict_proba(x, base_margin=self._margin(z0))[:, 1]


class LeafAdapter:
    def __init__(self, lam, use_leaves):
        self.lam, self.use_leaves = lam, use_leaves

    def _design(self, x, z0, leaves):
        dense = np.column_stack((np.ones(len(x)), z0, self.scaler.transform(x)))
        if not self.use_leaves:
            return dense
        return sparse.hstack((dense, self.encoder.transform(leaves) / np.sqrt(leaves.shape[1])),
                             format="csr")

    def fit(self, x, y, z0, leaves):
        self.scaler = StandardScaler().fit(x)
        if self.use_leaves:
            self.encoder = OneHotEncoder(handle_unknown="ignore").fit(leaves)
        design = self._design(x, z0, leaves)
        self.size = design.shape[1]
        weights = np.r_[0., 1., np.ones(x.shape[1]), np.full(self.size-x.shape[1]-2, self.lam)]
        self.weights, self.converged = optimize_head(design, y, weights, 1)
        return self

    def predict(self, x, z0, leaves):
        return expit(self._design(x, z0, leaves) @ self.weights)

    def leaf_coverage(self, leaves):
        return self.encoder.transform(leaves).nnz / leaves.size


class SplineResidual:
    def __init__(self, lam, continuous, use_source):
        self.lam, self.continuous, self.use_source = lam, continuous, use_source

    def _design(self, x, z0):
        columns = [np.ones(len(x))]
        if self.use_source:
            columns.append(z0)
        for j, low, high, knots in self.bases:
            values = (np.clip(x[:, j], low, high)-low) / (high-low)
            columns.append(values)
            columns.extend(np.maximum(values-knot, 0) for knot in knots)
        return np.column_stack(columns)

    def fit(self, x, y, z0, leaves=None):
        columns = np.asarray(x[:, self.continuous], dtype=float)
        centered = columns - columns.mean(axis=0)
        norm = np.linalg.norm(centered, axis=0)
        correlation = np.divide(abs(centered.T @ (y-y.mean())), norm,
                                out=np.zeros_like(norm), where=norm > 0)
        order = np.argsort(-correlation, kind="stable")
        self.bases = []
        for index in [i for i in order if norm[i] > 0][:12]:
            j = self.continuous[index]
            low, high = columns[:, index].min(), columns[:, index].max()
            knots = np.unique(np.quantile(columns[:, index], [.2,.4,.6,.8]))
            knots = (knots[(knots > low) & (knots < high)]-low)/(high-low)
            self.bases.append((j, low, high, knots))
        design = self._design(x, z0)
        self.size = design.shape[1]
        penalties = np.full(self.size, float(self.lam))
        penalties[0] = 0
        if self.use_source:
            penalties[1] = 1
        self.weights, self.converged = optimize_head(design, y, penalties, 1 if self.use_source else None)
        return self

    def predict(self, x, z0, leaves=None):
        return expit(self._design(x, z0) @ self.weights)


def f1(y, predicted):
    tp = np.count_nonzero(y & predicted)
    denominator = np.count_nonzero(y) + np.count_nonzero(predicted)
    return 2 * tp / denominator if denominator else 0.0


def fit_threshold(scores, y):
    return max((i / 40 for i in range(2, 39)),
               key=lambda t: (f1(y, scores >= t), -abs(t-.5), -t))
