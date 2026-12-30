from collections import defaultdict


class PrefixCounts:
    def __init__(self, source_count, destination_count):
        self.source_count = source_count
        self.destination_count = destination_count
        self.tree = [[0] * (destination_count + 1) for _ in range(source_count + 1)]

    def add(self, source, destination):
        while source <= self.source_count:
            current = destination
            while current <= self.destination_count:
                self.tree[source][current] += 1
                current += current & -current
            source += source & -source

    def query(self, source, destination):
        total = 0
        while source > 0:
            current = destination
            while current > 0:
                total += self.tree[source][current]
                current -= current & -current
            source -= source & -source
        return total

    def crossings(self, source, destination):
        return (
            self.query(source - 1, self.destination_count)
            - self.query(source - 1, destination)
            + self.query(self.source_count, destination - 1)
            - self.query(source, destination - 1)
        )


def crossing_counts(moved):
    if not moved:
        return {}, {}
    sources = {value: index + 1 for index, value in enumerate(sorted({item[1] for item in moved}))}
    destinations = {value: index + 1 for index, value in enumerate(sorted({item[2] for item in moved}))}
    ordered = sorted(enumerate(moved), key=lambda item: (item[1][3], item[0]))
    over, under = {}, {}
    for sequence, counts in ((ordered, over), (reversed(ordered), under)):
        prefix = PrefixCounts(len(sources), len(destinations))
        for _, (parent, origin, destination, _) in sequence:
            source_index, destination_index = sources[origin], destinations[destination]
            counts[parent] = prefix.crossings(source_index, destination_index)
            prefix.add(source_index, destination_index)
    return over, under


def chart(machine, wale0, width, row_limit=None):
    first, last = machine.pattern
    row_count = max(0, last - first + 1)
    selected_count = row_count if row_limit is None else min(row_count, row_limit)
    by_cell = defaultdict(list)
    for loop in machine.loops:
        row = loop["course"] - first
        if 0 <= row < selected_count and wale0 <= loop["wale"] < wale0 + width:
            by_cell[row, loop["wale"] - wale0].append(loop)
    rows = []
    for row_index in range(selected_count):
        course = first + row_index
        moved = []
        for wale in range(width):
            for loop in by_cell.get((row_index, wale), ()):
                for parent_id in loop["parents"]:
                    parent = machine.loops[parent_id]
                    if parent["wale"] != loop["wale"]:
                        moved.append((parent_id, parent["wale"], loop["wale"], parent["moved_at"] or 0))
        over, under = crossing_counts(moved)
        row = []
        for wale in range(width):
            cell = by_cell.get((row_index, wale), ())
            if not cell:
                row.append(("-",))
                continue
            signatures = []
            for loop in sorted(cell, key=lambda item: (item["kind"], item["id"])):
                parents = tuple(
                    (
                        machine.loops[parent_id]["course"] - course,
                        machine.loops[parent_id]["wale"] - loop["wale"],
                        over.get(parent_id, 0),
                        under.get(parent_id, 0),
                    )
                    for parent_id in loop["parents"]
                )
                signatures.append((loop["kind"], loop["carriers"], parents))
            row.append(tuple(signatures) if len(signatures) > 1 else signatures[0])
        rows.append(row)
    return rows, row_count
