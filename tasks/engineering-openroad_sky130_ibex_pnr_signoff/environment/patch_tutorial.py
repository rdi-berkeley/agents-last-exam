"""Reword FlowTutorial.md's pointer to the removed designs/sky130hd/ibex/config.mk, keeping the
file's mtime; fail the build if the passage is not found."""
import os
import sys

path = sys.argv[1]
old = """View the default design configuration of `ibex` design:

```shell
less ./designs/sky130hd/ibex/config.mk
```

You can view `ibex` design `config.mk`
[here](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/blob/master/flow/designs/sky130hd/ibex/config.mk).
"""
new = """Each design's configuration is the `config.mk` in its design directory,
`./designs/<platform>/<design>/config.mk`.
"""
stat = os.stat(path)
with open(path, encoding="utf-8") as fh:
    text = fh.read()
if text.count(old) != 1:
    sys.exit(f"tutorial passage not found once in {path}")
with open(path, "w", encoding="utf-8") as fh:
    fh.write(text.replace(old, new))
os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
print("patched", path)
