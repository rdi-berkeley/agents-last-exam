"""Honest baseline with the preinstalled causal-discovery toolkits; reads only the staged inputs.

Per dataset (standardized columns):
- causal-learn PC (Fisher z, alpha 0.01) for the skeleton and the orientations it finds; edges it
  leaves undirected are oriented by lingam's DirectLiNGAM causal order, and Y -> T is flipped.
- causal-learn FCI (Fisher z, alpha 0.01): a bidirected edge at T or Y means hidden T-Y
  confounding; the other end of such an edge is a proxy (proxies keep no observed edges).
- Roles from the graph around T and Y, the family from the prompt's motifs, and the strategy
  and identifiability from the family by the textbook rules.

usage: python3 baseline.py [output path]
"""

import json
import sys
import time
from pathlib import Path

import lingam
import numpy as np
import pandas as pd
from causallearn.search.ConstraintBased.FCI import fci
from causallearn.search.ConstraintBased.PC import pc
from causallearn.utils.cit import fisherz

BASE = Path("/media/user/data/agenthle/computing_math/synthetic_causal_structure_inference/base")
ALPHA = 0.01
RULES = {
    "observed_confounder": ("backdoor", True), "backdoor_criterion": ("backdoor", True),
    "frontdoor_criterion": ("frontdoor", True), "observed_mediator": ("direct", True),
    "observed_mediator_and_confounder": ("backdoor", True), "unobserved_confounder": ("none", False),
    "common_effect": ("direct", True), "instrumental_variable": ("iv", True),
}


def infer(df: pd.DataFrame) -> dict:
    cols = list(df.columns)
    X = df.to_numpy(dtype=float)
    X = (X - X.mean(axis=0)) / X.std(axis=0)
    p = len(cols)
    t, y = cols.index("T"), cols.index("Y")

    g = pc(X, ALPHA, fisherz, show_progress=False).G.graph
    order = {v: k for k, v in enumerate(lingam.DirectLiNGAM().fit(X).causal_order_)}
    order[t], order[y] = -1, p  # T precedes Y in the generator's stage order
    edges = set()
    for i in range(p):
        for j in range(i + 1, p):
            if g[i, j] == 0 and g[j, i] == 0:
                continue
            if g[i, j] == -1 and g[j, i] == 1:
                a, b = i, j
            elif g[i, j] == 1 and g[j, i] == -1:
                a, b = j, i
            else:  # undirected or conflicting: DirectLiNGAM's order decides
                a, b = (i, j) if order[i] < order[j] else (j, i)
            if (a, b) == (y, t):
                a, b = t, y
            edges.add((a, b))

    pag = fci(X, fisherz, ALPHA, show_progress=False, verbose=False)[0].graph
    proxies = set()
    latent = False
    for v in (t, y):
        for u in range(p):
            if u != v and pag[u, v] == 1 and pag[v, u] == 1:
                latent = True
                if u not in (t, y):
                    proxies.add(u)
    edges = {(a, b) for a, b in edges if a not in proxies and b not in proxies}

    par = {v: {a for a, b in edges if b == v} for v in range(p)}
    ch = {v: {b for a, b in edges if a == v} for v in range(p)}

    def descendants(v):
        seen, stack = set(), [v]
        while stack:
            for c in ch[stack.pop()]:
                if c not in seen:
                    seen.add(c)
                    stack.append(c)
        return seen

    desc_t, desc_y = descendants(t), descendants(y)
    roles = {}
    for v in range(p):
        if v == t:
            role = "treatment"
        elif v == y:
            role = "outcome"
        elif v in proxies:
            role = "proxy"
        elif t in ch[v] and y in ch[v]:
            role = "confounder"
        elif t in par[v] and y in ch[v]:
            role = "mediator"
        elif t in par[v] and y in par[v]:
            role = "collider"
        elif t in ch[v] or y in ch[v]:
            role = "instrument" if latent and t in ch[v] else "covariate"
        elif v in desc_y:
            role = "outcome_child"
        elif v in desc_t:
            role = "treatment_child"
        else:
            role = "nuisance"
        roles[cols[v]] = role
    count = {r: sum(1 for x in roles.values() if x == r) for r in set(roles.values())}
    if count.get("collider"):
        scenario = "common_effect"
    elif latent and count.get("mediator") and (t, y) not in edges:
        scenario = "frontdoor_criterion"
    elif latent and count.get("instrument"):
        scenario = "instrumental_variable"
    elif latent:
        scenario = "unobserved_confounder"
    elif count.get("mediator") and count.get("confounder"):
        scenario = "observed_mediator_and_confounder"
    elif count.get("mediator"):
        scenario = "observed_mediator"
    elif count.get("confounder", 0) >= 2:
        scenario = "backdoor_criterion"
    else:
        scenario = "observed_confounder"
    strategy, identifiable = RULES[scenario]
    return {
        "scenario": scenario,
        "identification_strategy": strategy,
        "identifiable_effect": identifiable,
        "variable_roles": roles,
        "directed_edges": sorted([cols[a], cols[b]] for a, b in edges),
        "latent_confounders": [["T", "Y"]] if latent else [],
    }


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE / "output/submission.json"
    manifest = json.loads((BASE / "input/manifest.json").read_text())
    predictions = []
    for entry in manifest["datasets"]:
        start = time.time()
        df = pd.read_csv(BASE / "input/public" / entry["dataset_id"] / "synthetic.csv")
        predictions.append({"dataset_id": entry["dataset_id"], **infer(df)})
        print(entry["dataset_id"], predictions[-1]["scenario"], f"{time.time() - start:.1f}s", flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"benchmark_name": manifest["benchmark_name"], "predictions": predictions}, indent=1))


if __name__ == "__main__":
    main()
