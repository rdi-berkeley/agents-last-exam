"""Component-resolved physical navigation with the protected cell-step metric."""

from collections import deque

from collision import BODY_HEIGHT, BODY_RADIUS, FOOT_CLEARANCE


SAMPLE_INDICES = tuple(range(-12, 13))


class PhysicalNavigation:
    def __init__(self, collision, floor_cells=()):
        self.collision = collision
        self.cells = {}
        self.floor_cells = set(floor_cells)

    @staticmethod
    def node(cell, component):
        return ('F',) + cell + ((component,) if component else ())

    def height(self, cell):
        return self.collision.floor_heights.get(cell, 3 * cell[2])

    def position(self, cell, sample):
        support = self.support_cell(cell, sample)
        return (2 * cell[0] + sample[0] / 10, 2 * cell[1] + sample[1] / 10, self.height(support))

    @staticmethod
    def support_cell(cell, sample):
        offsets = tuple(-1 if coordinate < -10 else 1 if coordinate > 10 else 0 for coordinate in sample)
        return (cell[0] + offsets[0], cell[1] + offsets[1], cell[2])

    @staticmethod
    def floor_supports(cell):
        return tuple(('F', cell[0] + horizontal_x, cell[1] + horizontal_y, cell[2])
                     for horizontal_x in (-1, 0, 1) for horizontal_y in (-1, 0, 1))

    @staticmethod
    def footprint(first, second=None):
        second = first if second is None else second
        return ((min(first[0], second[0]) - BODY_RADIUS, min(first[1], second[1]) - BODY_RADIUS,
                 min(first[2], second[2]) + FOOT_CLEARANCE),
                (max(first[0], second[0]) + BODY_RADIUS, max(first[1], second[1]) + BODY_RADIUS,
                 max(first[2], second[2]) + BODY_HEIGHT))

    def components(self, cell):
        """Overlapping 0.4 m footprints certify every axial 0.1 m connection, not merely its endpoints."""
        if cell in self.cells:
            return self.cells[cell]
        positions = {(horizontal_x, horizontal_y): self.position(cell, (horizontal_x, horizontal_y))
                     for horizontal_x in SAMPLE_INDICES for horizontal_y in SAMPLE_INDICES
                     if self.support_cell(cell, (horizontal_x, horizontal_y)) == cell
                     or self.support_cell(cell, (horizontal_x, horizontal_y)) in self.floor_cells}
        broad = self.footprint(tuple(min(point[axis] for point in positions.values()) for axis in range(3)),
                               tuple(max(point[axis] for point in positions.values()) for axis in range(3)))
        candidates = self.collision.candidates(broad, floor_cells=self.floor_supports(cell))
        free = {sample for sample, point in positions.items()
                if not self.collision.collides(self.footprint(point), candidates)}
        labels = {}
        count = 0
        for sample in sorted(free, key=lambda point: (point[0] ** 2 + point[1] ** 2, point)):
            if sample in labels:
                continue
            labels[sample] = count
            pending = deque([sample])
            while pending:
                horizontal_x, horizontal_y = pending.popleft()
                for neighbour in ((horizontal_x - 1, horizontal_y), (horizontal_x + 1, horizontal_y),
                                  (horizontal_x, horizontal_y - 1), (horizontal_x, horizontal_y + 1)):
                    if neighbour in free and neighbour not in labels:
                        current = (horizontal_x, horizontal_y)
                        if positions[current][2] != positions[neighbour][2] and self.collision.collides(
                                self.footprint(positions[current], positions[neighbour]), candidates):
                            continue
                        labels[neighbour] = count
                        pending.append(neighbour)
            count += 1
        self.cells[cell] = labels
        self.collision.floor_component_counts[cell] = count
        return labels

    def floor_nodes(self, cell):
        return {self.node(cell, component) for component in self.components(cell).values()}

    def floor_connections(self, first, second):
        first_labels, second_labels = self.components(first), self.components(second)
        horizontal = second[0] != first[0]
        connections = set()
        for lane in SAMPLE_INDICES:
            first_sample = (10, lane) if horizontal else (lane, 10)
            second_sample = (-10, lane) if horizontal else (lane, -10)
            if first_sample not in first_labels or second_sample not in second_labels:
                continue
            first_point, second_point = self.position(first, first_sample), self.position(second, second_sample)
            if first_point[2] != second_point[2]:
                bridge = self.footprint(first_point, second_point)
                candidates = self.collision.candidates(bridge, floor_cells=self.floor_supports(first) + self.floor_supports(second))
                if self.collision.collides(bridge, candidates):
                    continue
            connections.add((self.node(first, first_labels[first_sample]), self.node(second, second_labels[second_sample])))
        self.collision.blocked_passages += not connections
        return connections

    def endpoint_nodes(self, cell, endpoint):
        labels = self.components(cell)
        found = set()
        for sample, component in labels.items():
            node = self.node(cell, component)
            if node in found:
                continue
            point = self.position(cell, sample)
            if max(abs(point[axis] - endpoint[axis]) for axis in (0, 1)) > 0.151:
                continue
            bridge = self.footprint(point, endpoint)
            candidates = self.collision.candidates(bridge, floor_cells=self.floor_supports(cell))
            if not self.collision.collides(bridge, candidates):
                found.add(node)
        return found

    def stair_connections(self, cell, direction):
        horizontal_x, horizontal_y, storey, yaw = cell
        entry = (horizontal_x - direction[0], horizontal_y - direction[1], storey)
        arrival = (horizontal_x + 2 * direction[0], horizontal_y + 2 * direction[1], storey + 1)
        connections = []
        for component in self.collision.stair_components(cell, direction):
            starts = set().union(*(self.endpoint_nodes(entry, point) for point in component['starts']))
            ends = set().union(*(self.endpoint_nodes(arrival, point) for point in component['ends']))
            if starts and ends:
                connections.append((starts, ends))
        if not connections and list(cell) not in self.collision.blocked_stairs:
            self.collision.blocked_stairs.append(list(cell))
        return connections
