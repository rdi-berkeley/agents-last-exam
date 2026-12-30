import itertools
import math
from types import SimpleNamespace

import fcl
import mujoco
import numpy as np
from scipy.spatial import ConvexHull

from common import CandidateFailure, EvaluationError
from refcheck import RefChecker, _tf
from refmath import pose_T


GEOMETRY_TOLERANCE = 5e-5


def joint_chain(model, body, prefix=''):
    joints = []
    while body > 0:
        for joint in range(model.body_jntadr[body], model.body_jntadr[body] + model.body_jntnum[body]):
            joints.append(prefix + (mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_JOINT, joint) or f'unnamed_{joint}'))
        body = model.body_parentid[body]
    return tuple(reversed(joints))


def collision_enabled(model, geom):
    return bool(model.geom_contype[geom] or model.geom_conaffinity[geom]
                or geom in model.pair_geom1 or geom in model.pair_geom2)


class Shape:
    def __init__(self, kind, size, vertices=None):
        self.kind = int(kind)
        self.size = np.asarray(size, float)
        self.position, self.rotation = np.zeros(3), np.eye(3)
        self.planes = None
        if kind == mujoco.mjtGeom.mjGEOM_MESH:
            hull = ConvexHull(vertices)
            corners = vertices[hull.vertices]
            self.planes = hull.equations
            triangles = vertices[hull.simplices]
            points = np.concatenate((corners, triangles.mean(axis=1)))
        elif kind == mujoco.mjtGeom.mjGEOM_BOX:
            points = np.array(list(itertools.product((-1, 0, 1), repeat=3))) * self.size
        elif kind == mujoco.mjtGeom.mjGEOM_CYLINDER:
            angles = np.arange(64) * (2 * math.pi / 64)
            points = np.array([[self.size[0] * math.cos(angle), self.size[0] * math.sin(angle), height]
                               for height in (-self.size[1], 0, self.size[1]) for angle in angles])
        elif kind in (mujoco.mjtGeom.mjGEOM_SPHERE, mujoco.mjtGeom.mjGEOM_CAPSULE):
            points = np.array([[self.size[0] * math.sin(latitude) * math.cos(longitude),
                                self.size[0] * math.sin(latitude) * math.sin(longitude),
                                self.size[0] * math.cos(latitude)]
                               for latitude in np.linspace(0, math.pi, 17)
                               for longitude in np.arange(32) * (2 * math.pi / 32)])
            if kind == mujoco.mjtGeom.mjGEOM_CAPSULE:
                points[:, 2] += np.sign(points[:, 2]) * self.size[1]
        else:
            raise CandidateFailure(f'Unsupported robot collision geometry type: {kind}')
        if len(points) > 512:
            extrema = np.unique(np.concatenate((np.argmin(points, axis=0), np.argmax(points, axis=0))))
            selected = np.unique(np.concatenate((np.linspace(0, len(points) - 1, 506, dtype=int), extrema)))
            points = points[selected]
        center = points.mean(axis=0)
        self.samples = np.concatenate((points, (points + center) / 2, center[None]))

    @classmethod
    def compiled(cls, model, geom):
        mesh = int(model.geom_dataid[geom])
        vertices = None
        if model.geom_type[geom] == mujoco.mjtGeom.mjGEOM_MESH:
            start, count = int(model.mesh_vertadr[mesh]), int(model.mesh_vertnum[mesh])
            vertices = np.asarray(model.mesh_vert[start:start + count], float)
        return cls(model.geom_type[geom], model.geom_size[geom], vertices)

    def world_samples(self):
        return self.samples @ self.rotation.T + self.position

    def contains(self, world_points, tolerance=GEOMETRY_TOLERANCE):
        points = (world_points - self.position) @ self.rotation
        if self.planes is not None:
            result = np.ones(len(points), dtype=bool)
            for start in range(0, len(self.planes), 256):
                planes = self.planes[start:start + 256]
                result &= np.all(points @ planes[:, :3].T + planes[:, 3] <= tolerance, axis=1)
            return result
        if self.kind == mujoco.mjtGeom.mjGEOM_BOX:
            return np.all(np.abs(points) <= self.size + tolerance, axis=1)
        if self.kind == mujoco.mjtGeom.mjGEOM_CYLINDER:
            return (np.linalg.norm(points[:, :2], axis=1) <= self.size[0] + tolerance) & (
                np.abs(points[:, 2]) <= self.size[1] + tolerance)
        if self.kind == mujoco.mjtGeom.mjGEOM_CAPSULE:
            points[:, 2] -= np.clip(points[:, 2], -self.size[1], self.size[1])
        return np.linalg.norm(points, axis=1) <= self.size[0] + tolerance


def covered(shape, others):
    points = shape.world_samples()
    inside = np.zeros(len(points), dtype=bool)
    for other in others:
        inside |= other.contains(points)
    return bool(inside.all())


def obstacle_errors(model, data, scene):
    errors = []
    margin = scene['collision']['obstacle_margin']
    for obstacle in scene['obstacles']:
        name = 'obs_' + obstacle['id']
        geom = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_GEOM, name)
        body = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, name)
        if geom < 0 or body < 0:
            errors.append(f'{name}: required geom/body missing')
            continue
        if model.body_weldid[body] != 0 or model.geom_bodyid[geom] != body or model.body_geomnum[body] != 1:
            errors.append(f'{name}: geom must belong to its single-geom static body')
        if not collision_enabled(model, geom):
            errors.append(f'{name}: collision geometry disabled')
        kind = mujoco.mjtGeom.mjGEOM_BOX if obstacle['type'] == 'box' else mujoco.mjtGeom.mjGEOM_CYLINDER
        size = (np.asarray(obstacle['size']) / 2 + margin if obstacle['type'] == 'box' else
                np.array([obstacle['radius'] + margin, obstacle['length'] / 2 + margin, 0]))
        if model.geom_type[geom] != kind or not np.allclose(model.geom_size[geom][:len(size)], size, atol=1e-6, rtol=0):
            errors.append(f'{name}: geometry type/size differs')
            continue
        actual = Shape.compiled(model, geom)
        actual.position, actual.rotation = data.geom_xpos[geom], data.geom_xmat[geom].reshape(3, 3)
        expected = Shape(kind, size)
        transform = pose_T(obstacle['pose'])
        expected.position, expected.rotation = transform[:3, 3], transform[:3, :3]
        if not covered(actual, [expected]) or not covered(expected, [actual]):
            errors.append(f'{name}: world geometry pose differs')
    return errors


class GeneratedGeometry:
    def __init__(self, model, scene, checkers, prefixes):
        self.model, self.data, self.scene = model, mujoco.MjData(model), scene
        self.checkers, self.prefixes = checkers, prefixes
        self.expected, self.actual = [], []
        for checker, prefix in zip(checkers, prefixes):
            for item in checker.geoms:
                if item['g'] is not None:
                    shape = Shape.compiled(checker.m, item['g'])
                else:
                    definition = next(shape for shape in scene['tools'][checker.spec['model_id']]['shapes']
                                      if item['name'] == 'tool:' + shape['id'])
                    kind = mujoco.mjtGeom.mjGEOM_BOX if definition['type'] == 'box' else mujoco.mjtGeom.mjGEOM_CYLINDER
                    size = np.asarray(definition['size']) / 2 if definition['type'] == 'box' else np.array(
                        [definition['radius'], definition['length'] / 2, 0])
                    shape = Shape(kind, size)
                self.expected.append(dict(checker=checker, item=item, shape=shape,
                                          key=joint_chain(checker.m, item['body'], prefix)))
        obstacles = {'obs_' + obstacle['id'] for obstacle in scene['obstacles']}
        self.obstacles = []
        for geom in range(model.ngeom):
            name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_GEOM, geom) or f'geom{geom}'
            if not collision_enabled(model, geom):
                continue
            if name in obstacles:
                self.obstacles.append(dict(geom=geom, name=name[4:], obj=RefChecker._fcl_geom(SimpleNamespace(m=model), geom)))
            elif model.geom_type[geom] != mujoco.mjtGeom.mjGEOM_PLANE:
                self.actual.append(dict(geom=geom, name=name, shape=Shape.compiled(model, geom),
                                        key=joint_chain(model, model.geom_bodyid[geom]),
                                        obj=RefChecker._fcl_geom(SimpleNamespace(m=model), geom)))
            else:
                raise CandidateFailure(f'Unexpected plane collision geometry outside the scene: {name}')
        self.joints = []
        for checker, prefix in zip(checkers, prefixes):
            for name in checker.joint_names:
                joint = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, prefix + name)
                if joint < 0:
                    raise CandidateFailure(f'Generated model lacks joint {prefix + name}')
                self.joints.append(int(model.jnt_qposadr[joint]))

    def pose(self, configuration):
        self.data.qpos[:] = 0
        self.data.qpos[self.joints] = configuration
        mujoco.mj_kinematics(self.model, self.data)
        offset = 0
        for checker in self.checkers:
            checker._pose(configuration[offset:offset + checker.n])
            offset += checker.n
        for expected in self.expected:
            transform = expected['checker']._geom_world(expected['item'], expected['checker'].d)
            expected['shape'].position, expected['shape'].rotation = transform[:3, 3], transform[:3, :3]
        for actual in self.actual + self.obstacles:
            geom = actual['geom']
            position, rotation = self.data.geom_xpos[geom], self.data.geom_xmat[geom].reshape(3, 3)
            if 'shape' in actual:
                actual['shape'].position, actual['shape'].rotation = position, rotation
            actual['obj'].setTransform(_tf(rotation, position))

    def geometry_errors(self):
        errors = []
        for source, destination, label in ((self.expected, self.actual, 'missing/incorrect'),
                                            (self.actual, self.expected, 'extra/misplaced')):
            for record in source:
                others = [other['shape'] for other in destination if other['key'] == record['key']]
                if not covered(record['shape'], others):
                    name = record.get('name', record.get('item', {}).get('name'))
                    errors.append(f'{label} collision geometry: {name}; moving chain={record["key"]}')
        return errors

    def map_bodies(self):
        for actual in self.actual:
            options = [expected for expected in self.expected if expected['key'] == actual['key']]
            if not options:
                raise CandidateFailure(f'Unexpected moving collision group: {actual["name"]}')
            actual['reference'] = min(options, key=lambda expected: float(np.linalg.norm(
                actual['shape'].world_samples().mean(axis=0) - expected['shape'].world_samples().mean(axis=0))))

    def colliding(self):
        request = fcl.CollisionRequest()
        for actual in self.actual:
            reference = actual['reference']
            checker, item = reference['checker'], reference['item']
            for obstacle in self.obstacles:
                if obstacle['name'] == 'floor' and item['body'] in checker.fixed_base:
                    continue
                if fcl.collide(actual['obj'], obstacle['obj'], request, fcl.CollisionResult()):
                    return True
        for left, right in itertools.combinations(self.actual, 2):
            left_ref, right_ref = left['reference'], right['reference']
            if left_ref['checker'] is right_ref['checker']:
                checker = left_ref['checker']
                first, second = left_ref['item'], right_ref['item']
                if first['tool'] or second['tool']:
                    tool, other = (first, second) if first['tool'] else (second, first)
                    if other['tool'] or other['body'] in checker.tool_touch or other['body'] == tool['body']:
                        continue
                elif (first['body'], second['body']) not in checker.pairs_checked and (
                        second['body'], first['body']) not in checker.pairs_checked:
                    continue
            if fcl.collide(left['obj'], right['obj'], request, fcl.CollisionResult()):
                return True
        return False


def generated_geometry_errors(model, scene, checkers, prefixes, states=(), categories=()):
    data = mujoco.MjData(model)
    mujoco.mj_kinematics(model, data)
    errors = obstacle_errors(model, data, scene)
    if errors:
        return errors
    inspected = GeneratedGeometry(model, scene, checkers, prefixes)
    lower = np.concatenate([checker.lower for checker in checkers])
    upper = np.concatenate([checker.upper for checker in checkers])
    poses = [np.clip(np.zeros(len(lower)), lower, upper), (lower + upper) / 2,
             lower * 0.35 + upper * 0.65]
    for index, pose in enumerate(poses):
        inspected.pose(pose)
        errors = obstacle_errors(model, inspected.data, scene) + inspected.geometry_errors()
        if errors:
            return [f'pose {index}: {message}' for message in errors[:8]]
    inspected.map_bodies()
    selected, counts = [], {}
    for index, state in enumerate(states):
        category = categories[index] if index < len(categories) else 'state'
        if counts.get(category, 0) < 2 and len(selected) < 20:
            selected.append(state)
            counts[category] = counts.get(category, 0) + 1
    for index, configuration in enumerate(selected):
        if not all(np.isfinite(configuration)) or np.any(np.asarray(configuration) < lower) or np.any(np.asarray(configuration) > upper):
            continue
        inspected.pose(configuration)
        expected_collision = False
        offset = 0
        for checker in checkers:
            expected_collision |= bool(checker.collisions(configuration[offset:offset + checker.n], first_only=True))
            offset += checker.n
        if len(checkers) == 2 and not expected_collision:
            for left, right in itertools.product(checkers[0].geoms, checkers[1].geoms):
                if fcl.collide(left['obj'], right['obj'], fcl.CollisionRequest(), fcl.CollisionResult()):
                    expected_collision = True
                    break
        if inspected.colliding() != expected_collision:
            return [f'Generated-model collision query differs at selected state {index}']
    return []
