import numpy as np


MAX_ROUTE_CELLS = 65536
MAX_ROUTE_GOALS = 48
MAX_ROUTE_PASSES = 16


def cover_route(costs):
    costs = np.asarray(costs, dtype=np.float64)
    if (costs.ndim != 2 or costs.shape[0] != costs.shape[1] or len(costs) < 2
            or not np.isfinite(costs).all() or np.any(costs < 0)
            or not np.allclose(costs, costs.T)):
        raise ValueError('Route costs must be finite, nonnegative and symmetric.')
    remaining = set(range(1, len(costs) - 1))
    route = [0]
    while remaining:
        following = min(remaining, key=lambda index: (costs[route[-1], index], index))
        route.append(following)
        remaining.remove(following)
    route.append(len(costs) - 1)
    for _ in range(MAX_ROUTE_PASSES):
        improvement = None
        for begin in range(1, len(route) - 2):
            for end in range(begin + 1, len(route) - 1):
                delta = (costs[route[begin - 1], route[end]] + costs[route[begin], route[end + 1]]
                         - costs[route[begin - 1], route[begin]] - costs[route[end], route[end + 1]])
                if delta < -1e-9 and (improvement is None or delta < improvement[0]):
                    improvement = delta, begin, end
        if improvement is None:
            break
        _, begin, end = improvement
        route[begin:end + 1] = reversed(route[begin:end + 1])
    return route


def select_cover_goal(goals, needed, grid, safe, distance_function, return_pose=None):
    candidates = [goals[index] for index in needed]
    nearest = min(candidates, key=lambda goal: goal.travel_m)
    if len(candidates) < 2 or len(candidates) > MAX_ROUTE_GOALS or safe.size > MAX_ROUTE_CELLS:
        return nearest
    cells = [grid.index(goal.x, goal.y) for goal in candidates]
    if any(not grid.contains(*cell) or not safe[cell] for cell in cells):
        return nearest
    terminal = None if return_pose is None else grid.index(*return_pose[:2])
    if terminal is not None and (not grid.contains(*terminal) or not safe[terminal]):
        terminal = None
    costs = np.zeros((len(candidates) + 2, len(candidates) + 2))
    costs[0, 1:-1] = costs[1:-1, 0] = [goal.travel_m for goal in candidates]
    for index, cell in enumerate(cells, 1):
        distance = distance_function(safe, cell) * grid.resolution
        for other in range(index + 1, len(candidates) + 1):
            costs[index, other] = costs[other, index] = distance[cells[other - 1]]
        if terminal is not None:
            costs[index, -1] = costs[-1, index] = distance[terminal]
    if not np.isfinite(costs).all():
        return nearest
    return candidates[cover_route(costs)[1] - 1]
