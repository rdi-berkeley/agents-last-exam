"""Rendered-surface collision queries, independent of kit identity credit."""

import math
from collections import defaultdict, deque


EPSILON = 0.00001
BODY_RADIUS = 0.2
BODY_HEIGHT = 1.8
FOOT_CLEARANCE = 0.1


def surface_components(triangles, vertex_ids=None):
    """Partition surface evidence into connected components and identify closed shells."""
    parents = list(range(len(triangles)))

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    shared = {}
    for index, triangle in enumerate(triangles):
        for corner, point in enumerate(triangle):
            key = vertex_ids[index][corner] if vertex_ids is not None else tuple(round(coordinate, 6) for coordinate in point)
            if key in shared:
                parents[root(index)] = root(shared[key])
            else:
                shared[key] = index
    groups = defaultdict(list)
    for index, triangle in enumerate(triangles):
        groups[root(index)].append(index)
    result = []
    for group in groups.values():
        edges = defaultdict(int)
        for triangle_index in group:
            points = (vertex_ids[triangle_index] if vertex_ids is not None else
                      [tuple(round(coordinate, 6) for coordinate in point) for point in triangles[triangle_index]])
            for index in range(3):
                edges[tuple(sorted((points[index], points[(index + 1) % 3])))] += 1
        result.append({'triangles': [triangles[index] for index in group],
                       'closed': all(count == 2 for count in edges.values())})
    if vertex_ids is not None:
        closed = [component for component in result if component['closed']]
        open_triangles = [triangle for component in result if not component['closed'] for triangle in component['triangles']]
        return closed + surface_components(open_triangles)
    return result


def bounds(points):
    return tuple(min(point[axis] for point in points) for axis in range(3)), tuple(
        max(point[axis] for point in points) for axis in range(3))


def overlaps(first, second):
    return all(first[0][axis] < second[1][axis] - EPSILON and
               first[1][axis] > second[0][axis] + EPSILON for axis in range(3))


def surface_box(extent, box):
    padding = tuple(2 * EPSILON if axis < 2 and extent[1][axis] - extent[0][axis] < EPSILON else 0
                    for axis in range(3))
    return (tuple(box[0][axis] - padding[axis] for axis in range(3)),
            tuple(box[1][axis] + padding[axis] for axis in range(3)))


def triangle_intersects(triangle, box):
    """Clip a surface triangle to the interior of an axis-aligned clearance box."""
    polygon = triangle
    for axis in range(3):
        for boundary, sign in ((box[0][axis] + EPSILON, 1), (box[1][axis] - EPSILON, -1)):
            clipped = []
            previous = polygon[-1]
            previous_distance = sign * (previous[axis] - boundary)
            for current in polygon:
                distance = sign * (current[axis] - boundary)
                if (distance >= 0) != (previous_distance >= 0):
                    fraction = previous_distance / (previous_distance - distance)
                    clipped.append(tuple(previous[coord] + fraction * (current[coord] - previous[coord])
                                         for coord in range(3)))
                if distance >= 0:
                    clipped.append(current)
                previous, previous_distance = current, distance
            if not clipped:
                return False
            polygon = clipped
    return True


def has_area(triangle):
    first = tuple(triangle[1][axis] - triangle[0][axis] for axis in range(3))
    second = tuple(triangle[2][axis] - triangle[0][axis] for axis in range(3))
    return sum((first[axis] * second[(axis + 1) % 3] - first[(axis + 1) % 3] * second[axis]) ** 2
               for axis in range(3)) > 1e-18


def inside_closed_surface(point, triangles):
    """Parity on one closed connected component, deduplicating triangulated face hits."""
    crossings = set()
    for first, second, third in triangles:
        side_y, side_z = second[1] - first[1], second[2] - first[2]
        next_y, next_z = third[1] - first[1], third[2] - first[2]
        determinant = side_y * next_z - next_y * side_z
        if abs(determinant) < 1e-12:
            continue
        delta_y, delta_z = point[1] - first[1], point[2] - first[2]
        first_weight = (delta_y * next_z - next_y * delta_z) / determinant
        second_weight = (side_y * delta_z - delta_y * side_z) / determinant
        if first_weight < -1e-9 or second_weight < -1e-9 or first_weight + second_weight > 1 + 1e-9:
            continue
        distance = first[0] + first_weight * (second[0] - first[0]) + second_weight * (third[0] - first[0]) - point[0]
        if distance > EPSILON:
            crossings.add(round(distance, 7))
    return len(crossings) % 2 == 1


class SurfaceIndex:
    def __init__(self, obstacles, rotation=0, shift=(0, 0)):
        self.surfaces = []
        self.bins = defaultdict(list)
        self.large = []
        self.blocked_passages = 0
        self.blocked_stairs = []
        self.floor_heights = {}
        self.stair_paths = {}
        self.floor_component_counts = {}

        def transform(point):
            horizontal = point[:2]
            for quarter in range(rotation % 4):
                horizontal = (-horizontal[1], horizontal[0])
            return (horizontal[0] + 2 * shift[0], horizontal[1] + 2 * shift[1], point[2])

        for obstacle in obstacles or ():
            if obstacle.get('dynamic_door'):
                continue
            owner = obstacle.get('stair_support')
            if owner is not None:
                position = transform(owner[:3])
                owner = (round(position[0] / 2), round(position[1] / 2),
                         round(position[2] / 3), (owner[3] + rotation) % 4)
                matrix = obstacle.get('stair_matrix')
                if matrix is not None:
                    base = transform(tuple(row[3] for row in matrix[:3]))
                    axes = []
                    for axis in range(3):
                        endpoint = transform(tuple(row[3] + row[axis] for row in matrix[:3]))
                        axes.append(tuple(endpoint[coordinate] - base[coordinate] for coordinate in range(3)))
                    self.stair_paths.setdefault(owner, (base, axes))
            floor = obstacle.get('floor_support')
            if floor is not None:
                position = transform(floor[:3])
                cell = (round(position[0] / 2), round(position[1] / 2), round(position[2] / 3))
                self.floor_heights[cell] = max(self.floor_heights.get(cell, -math.inf), floor[3])
                owner = ('F',) + cell
            for component in obstacle.get('surfaces', ()):
                triangles = [tuple(transform(point) for point in triangle) for triangle in component['triangles']]
                triangles = [triangle for triangle in triangles if has_area(triangle)]
                if not triangles:
                    continue
                extent = bounds([point for triangle in triangles for point in triangle])
                self.add(extent, triangles, component['closed'], owner)
            if 'surfaces' not in obstacle:
                lower = (obstacle['x0'], obstacle['y0'], obstacle['z0'])
                upper = (obstacle['x1'], obstacle['y1'], obstacle['z1'])
                self.add(bounds([transform((horizontal_x, horizontal_y, height))
                                 for horizontal_x in (lower[0], upper[0])
                                 for horizontal_y in (lower[1], upper[1])
                                 for height in (lower[2], upper[2])]), None, True, owner)

    def add(self, extent, triangles, closed, owner):
        index = len(self.surfaces)
        triangle_bounds = [bounds(triangle) for triangle in triangles] if triangles else None
        self.surfaces.append((extent, triangles, triangle_bounds, closed, owner))
        low_x, high_x = math.floor(extent[0][0] / 2), math.floor(extent[1][0] / 2)
        low_y, high_y = math.floor(extent[0][1] / 2), math.floor(extent[1][1] / 2)
        if (high_x - low_x + 1) * (high_y - low_y + 1) > 64:
            self.large.append(index)
        else:
            for horizontal_x in range(low_x, high_x + 1):
                for horizontal_y in range(low_y, high_y + 1):
                    self.bins[horizontal_x, horizontal_y].append(index)

    def candidates(self, box, support=None, floor_cells=()):
        indices = set(self.large)
        for horizontal_x in range(math.floor(box[0][0] / 2), math.floor(box[1][0] / 2) + 1):
            for horizontal_y in range(math.floor(box[0][1] / 2), math.floor(box[1][1] / 2) + 1):
                indices.update(self.bins.get((horizontal_x, horizontal_y), ()))
        return [self.surfaces[index] for index in sorted(indices)
                if overlaps(self.surfaces[index][0], surface_box(self.surfaces[index][0], box))
                and (support is None or self.surfaces[index][4] != support)
                and self.surfaces[index][4] not in floor_cells]

    @staticmethod
    def collides(box, candidates):
        for extent, triangles, triangle_bounds, closed, owner in candidates:
            query = surface_box(extent, box)
            if not overlaps(extent, query):
                continue
            if triangles is None:
                return True
            for triangle, triangle_bound in zip(triangles, triangle_bounds):
                if overlaps(triangle_bound, query) and triangle_intersects(triangle, query):
                    return True
            if closed:
                centre = tuple((box[0][axis] + box[1][axis]) / 2 for axis in range(3))
                if all(extent[0][axis] < centre[axis] < extent[1][axis] for axis in range(3)):
                    if inside_closed_surface(centre, triangles):
                        return True
        return False

    def corridor_components(self, origin, direction, sections, lanes, support=None, floor_cells=(), path=None):
        perpendicular = (-direction[1], direction[0])

        def position(along, across, floor, height):
            if path is not None:
                base, axes = path
                return tuple(base[coordinate] + axes[0][coordinate] * across + axes[1][coordinate] * along
                             + axes[2][coordinate] * floor + (height if coordinate == 2 else 0)
                             for coordinate in range(3))
            return (origin[0] + direction[0] * along + perpendicular[0] * across,
                    origin[1] + direction[1] * along + perpendicular[1] * across,
                    origin[2] + floor + height)

        def volume(section, first_lane, last_lane):
            start, end, floor = section
            points = [position(along, across, floor, height)
                      for along in (start, end)
                      for across in (first_lane - BODY_RADIUS, last_lane + BODY_RADIUS)
                      for height in (FOOT_CLEARANCE, BODY_HEIGHT)]
            return bounds(points)

        broad = bounds([point for section in sections
                        for point in volume(section, lanes[0], lanes[-1])])
        candidates = self.candidates(broad, support, floor_cells)
        cache = {}

        def clear(section_index, first_lane, last_lane):
            key = section_index, first_lane, last_lane
            if key not in cache:
                cache[key] = not self.collides(volume(sections[section_index], lanes[first_lane], lanes[last_lane]), candidates)
            return cache[key]

        free = {(section_index, lane_index) for section_index in range(len(sections))
                for lane_index in range(len(lanes)) if clear(section_index, lane_index, lane_index)}
        components = []
        while free:
            start = min(free)
            free.remove(start)
            reached = {start}
            pending = deque([start])
            while pending:
                section_index, lane_index = pending.popleft()
                for neighbour in ((section_index - 1, lane_index), (section_index + 1, lane_index),
                                  (section_index, lane_index - 1), (section_index, lane_index + 1)):
                    if neighbour not in free:
                        continue
                    if neighbour[0] == section_index and not clear(section_index, min(lane_index, neighbour[1]),
                                                                 max(lane_index, neighbour[1])):
                        continue
                    free.remove(neighbour)
                    reached.add(neighbour)
                    pending.append(neighbour)
            starts = [position(sections[0][0], lanes[lane_index], sections[0][2], 0)
                      for section_index, lane_index in sorted(reached) if section_index == 0]
            ends = [position(sections[-1][1], lanes[lane_index], sections[-1][2], 0)
                    for section_index, lane_index in sorted(reached) if section_index == len(sections) - 1]
            if starts and ends:
                components.append({'starts': starts, 'ends': ends})
        return components

    def corridor_clear(self, origin, direction, sections, lanes, support=None, floor_cells=(), path=None):
        return bool(self.corridor_components(origin, direction, sections, lanes, support, floor_cells, path))

    def passage_clear(self, first, second):
        direction = (second[0] - first[0], second[1] - first[1])
        origin = (first[0] + second[0], first[1] + second[1], 3 * first[2])
        first_height = self.floor_heights.get(first, origin[2]) - origin[2]
        second_height = self.floor_heights.get(second, origin[2]) - origin[2]
        sections = [(step / 10, (step + 1) / 10, first_height if step < 0 else second_height)
                    for step in range(-10, 10)]
        clear = self.corridor_clear(origin, direction, sections, [step / 10 for step in range(-8, 9)],
                                    floor_cells=(('F',) + first, ('F',) + second))
        self.blocked_passages += not clear
        return clear

    def stair_components(self, cell, direction):
        horizontal_x, horizontal_y, storey, yaw = cell
        sections = []
        for step in range(-8, 16):
            start, end = step / 4, (step + 1) / 4
            height = min(3, max(0, (step + 5) * 3 / 16))
            sections.append((start, end, height))
        entry = ('F', horizontal_x - direction[0], horizontal_y - direction[1], storey)
        arrival = ('F', horizontal_x + 2 * direction[0], horizontal_y + 2 * direction[1], storey + 1)
        components = self.corridor_components((2 * horizontal_x, 2 * horizontal_y, 3 * storey), direction,
                                             sections, [step / 10 for step in range(-6, 7)], support=cell,
                                             floor_cells=(entry, arrival), path=self.stair_paths.get(cell))
        if not components:
            self.blocked_stairs.append(list(cell))
        return components

    def stair_clear(self, cell, direction):
        return bool(self.stair_components(cell, direction))
