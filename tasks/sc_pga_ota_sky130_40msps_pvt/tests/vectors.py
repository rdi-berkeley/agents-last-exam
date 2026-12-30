#!/usr/bin/env python3
"""Scored vector set: list of [code, a], a = ideal differential output (V). usage: vectors.py seed out.json [n_random]
Always contains the full-scale and near-full-scale points of the extreme codes; the rest is random code and output
in [-1, 1], ordered randomly so every vector follows a different predecessor."""
import json, random, sys
seed, out = int(sys.argv[1]), sys.argv[2]; n = int(sys.argv[3]) if len(sys.argv) > 3 else 24
r = random.Random(seed)
v = [[c, a] for c in (0, 63) for a in (1.0, -1.0)]
v += [[r.choice([1, 2, 4, 7, 15, 16, 31, 32, 48]), r.choice([0.97, -0.97, 0.03, -0.03])] for _ in range(4)]
v += [[r.randrange(64), round(r.uniform(-1, 1), 4)] for _ in range(n)]
r.shuffle(v)
json.dump(v, open(out, "w"))
print(len(v), "vectors")
