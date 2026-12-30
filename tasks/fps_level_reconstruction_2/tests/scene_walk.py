import time


class SceneCycleError(ValueError):
    pass


class TraversalBudgetExceeded(RuntimeError):
    pass


class TraversalBudget:
    def __init__(self, max_work=1_000_000, max_seconds=600, clock=time.monotonic):
        self.max_work = max_work
        self.clock = clock
        self.deadline = clock() + max_seconds
        self.work = 0

    def step(self):
        self.work += 1
        if self.work > self.max_work or self.clock() > self.deadline:
            raise TraversalBudgetExceeded("Scene traversal exceeded its execution budget; extraction is incomplete")


def walk_expanded(roots, expand, budget):
    """Visit every occurrence in an acyclic expansion, without a nesting limit."""
    pending = [(iter(roots), None)]
    active = set()
    while pending:
        budget.step()
        iterator, identity = pending[-1]
        try:
            item = next(iterator)
        except StopIteration:
            pending.pop()
            if identity is not None:
                active.remove(identity)
            continue
        expansion = expand(item)
        if expansion is None:
            continue
        identity, children = expansion
        if identity in active:
            raise SceneCycleError("Scene contains a cyclic collection or hierarchy reference")
        active.add(identity)
        pending.append((iter(children), identity))
