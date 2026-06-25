# -*- coding: utf-8 -*-
#
# jamesjp thailand - 3D Offset
# offset_core.py
#
# Pure-geometry helper module for the "3D Offset" Fusion 360 add-in.
#
# This module deliberately contains NO event handlers and NO global state so
# that it can be safely re-imported / reloaded by Fusion while developing.
# Everything here works in WORLD (model) space using adsk.core.Vector3D /
# Point3D math.  The main add-in file is responsible for the Fusion command UI
# and for turning the world-space points produced here into real sketch
# geometry.
#
# Author: jamesjp thailand
#

import math

import adsk.core
import adsk.fusion


# A small tolerance used for "is this vector basically zero / parallel" tests.
# Fusion internal units are centimetres, so 1e-7 cm is far below anything the
# user could ever care about.
EPS = 1e-7

# Sampling point counts for the three quality levels requested in the spec.
SAMPLE_COUNTS = {
    'Low': 16,
    'Medium': 48,
    'High': 128,
}


# ---------------------------------------------------------------------------
# Tiny vector / point helpers
#
# adsk.core.Vector3D.normalize() mutates in place and returns a bool, which is
# easy to misuse, so we wrap the common operations in small pure functions that
# always return fresh objects.
# ---------------------------------------------------------------------------

def vec(x, y, z):
    return adsk.core.Vector3D.create(x, y, z)


def pnt(x, y, z):
    return adsk.core.Point3D.create(x, y, z)


def sub_points(p_to, p_from):
    """Return the Vector3D pointing from p_from to p_to."""
    return adsk.core.Vector3D.create(
        p_to.x - p_from.x,
        p_to.y - p_from.y,
        p_to.z - p_from.z,
    )


def normalized(v):
    """Return a unit-length copy of v, or None when v is degenerate (near zero)."""
    if v is None:
        return None
    c = v.copy()
    if c.length < EPS:
        return None
    c.normalize()
    return c


def cross(a, b):
    """Cross product a x b as a fresh Vector3D."""
    return a.crossProduct(b)


def dot(a, b):
    return a.dotProduct(b)


def point_plus_scaled_vector(p, v, scale):
    """Return Point3D = p + v * scale."""
    return adsk.core.Point3D.create(
        p.x + v.x * scale,
        p.y + v.y * scale,
        p.z + v.z * scale,
    )


def is_parallel(a, b, tol=1e-3):
    """True when unit-ish vectors a and b are (anti)parallel within tol."""
    na = normalized(a)
    nb = normalized(b)
    if na is None or nb is None:
        return True  # a zero vector is "parallel" to everything for our purposes
    return abs(na.dotProduct(nb)) > (1.0 - tol)


# ---------------------------------------------------------------------------
# Curve access
#
# The user may select a sketch curve (SketchLine / SketchArc / SketchCircle /
# SketchFittedSpline / SketchFixedSpline / ...) OR a BRepEdge.  Both expose a
# world-space CurveEvaluator3D, but the access path differs, so we normalise it
# here.
# ---------------------------------------------------------------------------

def get_world_curve(entity):
    """
    Return (evaluator, worldCurve3D, kind) for the selected entity, all in WORLD
    space.

    kind is one of: 'edge', 'sketch'.

    Raises ValueError if the entity cannot be evaluated as a curve.
    """
    edge = adsk.fusion.BRepEdge.cast(entity)
    if edge:
        # BRep geometry / evaluator are already in world (model) space.
        return edge.evaluator, edge.geometry, 'edge'

    sketch_curve = adsk.fusion.SketchCurve.cast(entity)
    if sketch_curve:
        # Every concrete sketch curve exposes worldGeometry (the curve mapped
        # into model space).  Its evaluator therefore also works in world space.
        world_geom = sketch_curve.worldGeometry
        return world_geom.evaluator, world_geom, 'sketch'

    raise ValueError('Selected entity is not a curve or edge that can be evaluated.')


def get_parameter_extents(evaluator):
    """Return (startParam, endParam). Raises on failure."""
    ok, p0, p1 = evaluator.getParameterExtents()
    if not ok:
        raise ValueError('Could not read the curve parameter extents.')
    return p0, p1


def sample_curve(evaluator, count):
    """
    Sample `count` points and unit tangents evenly along the curve.

    Sampling is done by ARC LENGTH when the evaluator supports it (so points are
    evenly spaced even on non-uniformly parameterised splines), falling back to
    uniform parameter spacing otherwise.

    Returns (points, tangents) as two equal-length lists of Point3D / Vector3D
    (world space).  Tangents are unit length; a degenerate tangent is replaced
    by the previous valid one.
    """
    p0, p1 = get_parameter_extents(evaluator)

    params = _length_uniform_params(evaluator, p0, p1, count)
    if params is None:
        # Fall back to uniform parameter sampling.
        params = [p0 + (p1 - p0) * (i / (count - 1)) for i in range(count)]

    points = []
    tangents = []
    last_tan = None
    for t in params:
        ok_pt, pt = evaluator.getPointAtParameter(t)
        if not ok_pt:
            continue
        points.append(pt)

        ok_tan, tan = evaluator.getTangent(t)
        n_tan = normalized(tan) if ok_tan else None
        if n_tan is None:
            n_tan = last_tan if last_tan is not None else vec(1, 0, 0)
        last_tan = n_tan
        tangents.append(n_tan)

    if len(points) < 2:
        raise ValueError('Could not sample enough points along the curve.')

    return points, tangents


def _length_uniform_params(evaluator, p0, p1, count):
    """
    Return a list of `count` parameter values whose corresponding points are
    evenly spaced by arc length, or None if the evaluator does not support the
    length queries.
    """
    try:
        ok_len, total_len = evaluator.getLengthAtParameter(p0, p1)
    except Exception:
        return None
    if not ok_len or total_len <= EPS:
        return None

    params = []
    for i in range(count):
        target = total_len * (i / (count - 1))
        ok_param, t = evaluator.getParameterAtLength(p0, target)
        if not ok_param:
            return None
        params.append(t)
    return params


# ---------------------------------------------------------------------------
# Classification: straight line / planar curve / non-planar 3D curve
# ---------------------------------------------------------------------------

def is_straight_line_curve(world_curve):
    """True when the underlying Curve3D is a Line3D."""
    return adsk.core.Line3D.cast(world_curve) is not None


def best_fit_plane(points):
    """
    Fit a plane to a set of Point3D using the determinant method (no numpy).

    Returns (centroid: Point3D, normal: Vector3D|None, max_deviation: float).

    `normal` is a unit vector (or None if the points are collinear / there is no
    well-defined plane).  `max_deviation` is the largest absolute distance of any
    point from the fitted plane, in cm.

    Reference: the standard "robust plane fit" that picks the most numerically
    stable axis from the covariance matrix determinants, avoiding a full
    eigen-decomposition.
    """
    n = len(points)
    cx = sum(p.x for p in points) / n
    cy = sum(p.y for p in points) / n
    cz = sum(p.z for p in points) / n
    centroid = adsk.core.Point3D.create(cx, cy, cz)

    # Covariance (relative to centroid).
    xx = xy = xz = yy = yz = zz = 0.0
    for p in points:
        rx = p.x - cx
        ry = p.y - cy
        rz = p.z - cz
        xx += rx * rx
        xy += rx * ry
        xz += rx * rz
        yy += ry * ry
        yz += ry * rz
        zz += rz * rz

    det_x = yy * zz - yz * yz
    det_y = xx * zz - xz * xz
    det_z = xx * yy - xy * xy
    det_max = max(det_x, det_y, det_z)

    if det_max <= EPS:
        # All points (nearly) collinear -> no unique plane.
        return centroid, None, 0.0

    if det_max == det_x:
        normal = adsk.core.Vector3D.create(
            det_x,
            xz * yz - xy * zz,
            xy * yz - xz * yy,
        )
    elif det_max == det_y:
        normal = adsk.core.Vector3D.create(
            xz * yz - xy * zz,
            det_y,
            xy * xz - yz * xx,
        )
    else:
        normal = adsk.core.Vector3D.create(
            xy * yz - xz * yy,
            xy * xz - yz * xx,
            det_z,
        )

    normal = normalized(normal)
    if normal is None:
        return centroid, None, 0.0

    # Largest perpendicular distance of any sample from the plane.
    max_dev = 0.0
    for p in points:
        d = abs((p.x - cx) * normal.x + (p.y - cy) * normal.y + (p.z - cz) * normal.z)
        if d > max_dev:
            max_dev = d

    return centroid, normal, max_dev


def classify_curve(world_curve, points):
    """
    Return one of 'line', 'planar', 'nonplanar' plus a fitted plane normal
    (Vector3D or None) for the sampled points.

    Returns (kind, plane_normal).
    """
    if is_straight_line_curve(world_curve):
        return 'line', None

    centroid, normal, max_dev = best_fit_plane(points)
    if normal is None:
        # Degenerate (collinear) - treat as a line for offsetting purposes.
        return 'line', None

    # Characteristic size = diagonal of the point cloud bounding box.
    char = _bounding_diagonal(points)
    # Relative planarity tolerance: deviation must be well under the size of the
    # curve.  1e-4 of the diagonal is comfortably tight while tolerating noise.
    planar_tol = max(char * 1e-4, 1e-6)

    if max_dev <= planar_tol:
        return 'planar', normal
    return 'nonplanar', normal


def _bounding_diagonal(points):
    xs = [p.x for p in points]
    ys = [p.y for p in points]
    zs = [p.z for p in points]
    dx = max(xs) - min(xs)
    dy = max(ys) - min(ys)
    dz = max(zs) - min(zs)
    return math.sqrt(dx * dx + dy * dy + dz * dz)


# ---------------------------------------------------------------------------
# Reference-normal resolution for the SINGLE STRAIGHT LINE case
#
# A single straight line has infinitely many offset planes, so we deterministic-
# ally choose a reference vector following the priority list from the spec, then
# build the offset direction as cross(reference, lineDir).  The first reference
# that yields a non-degenerate offset direction wins.
# ---------------------------------------------------------------------------

def _sketch_normal(sketch):
    """World-space normal of a Sketch = xDirection x yDirection."""
    if sketch is None:
        return None
    try:
        return normalized(cross(sketch.xDirection, sketch.yDirection))
    except Exception:
        return None


def _planar_face_normal(edge):
    """Return the normal of a planar face adjacent to the edge, if any."""
    try:
        for face in edge.faces:
            surf = face.geometry
            plane = adsk.core.Plane.cast(surf)
            if plane:
                return normalized(plane.normal)
    except Exception:
        pass
    return None


def _curved_face_normal_at_edge_mid(edge):
    """
    Evaluate the surface normal of an adjacent (non-planar) face near the edge
    midpoint.  Used as the offset reference for edges that bound cylindrical /
    conical / freeform faces.
    """
    try:
        ev = edge.evaluator
        p0, p1 = get_parameter_extents(ev)
        mid = (p0 + p1) * 0.5
        ok_pt, mid_pt = ev.getPointAtParameter(mid)
        if not ok_pt:
            return None
        for face in edge.faces:
            try:
                ok_n, n = face.evaluator.getNormalAtPoint(mid_pt)
                if ok_n:
                    nn = normalized(n)
                    if nn is not None:
                        return nn
            except Exception:
                continue
    except Exception:
        pass
    return None


def _camera_up(app):
    try:
        vp = app.activeViewport
        if vp:
            return normalized(vp.camera.upVector)
    except Exception:
        pass
    return None


def _active_sketch_normal(app):
    try:
        sk = adsk.fusion.Sketch.cast(app.activeEditObject)
        return _sketch_normal(sk)
    except Exception:
        return None


def reference_candidates(entity, line_dir, app):
    """
    Build the ordered list of candidate reference vectors for the single-line
    case, following the spec priority.  Each entry is (label, Vector3D|None);
    None entries are simply skipped by the caller.
    """
    candidates = []

    edge = adsk.fusion.BRepEdge.cast(entity)
    sketch_curve = adsk.fusion.SketchCurve.cast(entity)

    # 1 & 2) Sketch line whose parent sketch has a valid plane (covers both a
    #        default sketch plane and a sketch built on a construction plane -
    #        the sketch normal already encodes whichever plane it lives on).
    if sketch_curve:
        candidates.append(('parent sketch normal', _sketch_normal(sketch_curve.parentSketch)))

    if edge:
        # 3) Edge on a planar face -> that face's normal.
        candidates.append(('planar face normal', _planar_face_normal(edge)))
        # 4) Edge on a curved face -> face normal evaluated at the edge midpoint.
        candidates.append(('curved face normal @ midpoint', _curved_face_normal_at_edge_mid(edge)))

    # 5) Active sketch (if one is being edited).
    candidates.append(('active sketch normal', _active_sketch_normal(app)))

    # 6) Viewport camera up vector.
    candidates.append(('camera up vector', _camera_up(app)))

    # 7) World Z.
    candidates.append(('world Z', vec(0, 0, 1)))

    # 8) If the line is parallel to world Z, world X is the natural choice.
    candidates.append(('world X', vec(1, 0, 0)))

    # 9) Last resort: world Y.
    candidates.append(('world Y', vec(0, 1, 0)))

    return candidates


def resolve_offset_direction(entity, line_dir, app, flip):
    """
    Deterministically resolve the offset direction for a straight line.

    Walks the reference-vector priority list and returns the first
    offsetDir = normalize(cross(reference, lineDir)) that is non-degenerate.

    Returns (offset_dir: Vector3D, reference_label: str).
    Guaranteed to succeed because the world X/Y/Z fallbacks cannot all be
    parallel to a single line direction.
    """
    line_dir = normalized(line_dir)
    if line_dir is None:
        raise ValueError('Line direction is degenerate (zero-length line).')

    for label, ref in reference_candidates(entity, line_dir, app):
        ref = normalized(ref)
        if ref is None:
            continue
        offset_dir = normalized(cross(ref, line_dir))
        if offset_dir is None:
            # reference parallel to the line -> cross product collapses; try next.
            continue
        if flip:
            offset_dir.scaleBy(-1.0)
        return offset_dir, label

    raise ValueError('Could not resolve an offset direction (no valid reference vector).')


# ---------------------------------------------------------------------------
# Offset-point generation
# ---------------------------------------------------------------------------

def offset_straight_line(evaluator, entity, app, distance, flip):
    """
    Offset a single straight line.

        lineDir   = normalize(B - A)
        offsetDir = normalize(cross(referenceNormal, lineDir))   (auto reference)
        A2 = A + offsetDir * distance
        B2 = B + offsetDir * distance

    Returns (offset_points=[A2, B2], info_dict).
    """
    p0, p1 = get_parameter_extents(evaluator)
    ok_a, a = evaluator.getPointAtParameter(p0)
    ok_b, b = evaluator.getPointAtParameter(p1)
    if not (ok_a and ok_b):
        raise ValueError('Could not evaluate the line end points.')

    line_dir = sub_points(b, a)
    offset_dir, ref_label = resolve_offset_direction(entity, line_dir, app, flip)

    a2 = point_plus_scaled_vector(a, offset_dir, distance)
    b2 = point_plus_scaled_vector(b, offset_dir, distance)

    info = {
        'kind': 'line',
        'reference': ref_label,
        'closed': False,
    }
    return [a2, b2], info


def offset_planar_curve(points, tangents, plane_normal, distance, flip):
    """
    Offset a planar curve by moving each sampled point along its in-plane normal.

        offsetDir_i = normalize(cross(planeNormal, tangent_i))
        P2_i        = P_i + offsetDir_i * signedDistance

    This produces a true planar (parallel-curve) offset of the sampled polyline,
    which is then fitted with a spline by the caller.
    """
    signed = -distance if flip else distance
    out = []
    last_dir = None
    for p, t in zip(points, tangents):
        d = normalized(cross(plane_normal, t))
        if d is None:
            d = last_dir
        if d is None:
            # Should not happen for a planar curve, but stay safe.
            continue
        # Keep the offset side consistent if a tangent momentarily flips.
        if last_dir is not None and d.dotProduct(last_dir) < 0:
            d = d.copy()
            d.scaleBy(-1.0)
        last_dir = d
        out.append(point_plus_scaled_vector(p, d, signed))

    info = {
        'kind': 'planar',
        'reference': 'best-fit / sketch plane normal',
        'closed': _is_closed(points),
    }
    return out, info


def offset_nonplanar_curve(points, tangents, distance, flip):
    """
    Offset a non-planar 3D curve using a rotation-minimising (parallel-transport)
    frame so the offset direction varies smoothly without the violent twisting of
    a raw Frenet frame.

    The normals are computed with the "double reflection" RMF method
    (Wang, Juttler, Zheng & Liu, 2008), which is numerically stable and needs
    only the sample points and tangents.

        P2_i = P_i + N_i * signedDistance
    """
    signed = -distance if flip else distance
    normals = rotation_minimizing_normals(points, tangents)
    out = [point_plus_scaled_vector(p, n, signed) for p, n in zip(points, normals)]

    info = {
        'kind': 'nonplanar',
        'reference': 'rotation-minimizing frame (double reflection)',
        'closed': _is_closed(points),
    }
    return out, info


def rotation_minimizing_normals(points, tangents):
    """
    Compute a rotation-minimising normal at every sample using the double
    reflection method.  Returns a list of unit Vector3D normals, one per point.
    """
    n = len(points)
    normals = [None] * n

    # Seed normal: any unit vector perpendicular to the first tangent.
    normals[0] = _perpendicular(tangents[0])

    for i in range(n - 1):
        x_i = points[i]
        x_next = points[i + 1]
        t_i = tangents[i]
        t_next = tangents[i + 1]
        r_i = normals[i]

        # --- First reflection: across the plane bisecting x_i and x_next ---
        v1 = sub_points(x_next, x_i)
        c1 = dot(v1, v1)
        if c1 < EPS:
            # Coincident samples - just carry the normal forward.
            normals[i + 1] = r_i
            continue
        f = 2.0 / c1
        r_l = _reflect(r_i, v1, f)
        t_l = _reflect(t_i, v1, f)

        # --- Second reflection: align reflected tangent with the next tangent ---
        v2 = sub_points_vec(t_next, t_l)
        c2 = dot(v2, v2)
        if c2 < EPS:
            n_next = r_l
        else:
            n_next = _reflect(r_l, v2, 2.0 / c2)

        # Re-orthogonalise against the (exact) next tangent to kill drift, then
        # normalise.
        n_next = _orthogonalize(n_next, t_next)
        normals[i + 1] = n_next if n_next is not None else r_i

    return normals


# --- small linear-algebra helpers used by the RMF ---

def sub_points_vec(v_to, v_from):
    """Vector difference v_to - v_from (both are Vector3D)."""
    return adsk.core.Vector3D.create(
        v_to.x - v_from.x,
        v_to.y - v_from.y,
        v_to.z - v_from.z,
    )


def _reflect(v, axis, f):
    """Reflect vector v in the plane normal to `axis`: v - f*(axis.v)*axis."""
    d = dot(axis, v) * f
    return adsk.core.Vector3D.create(
        v.x - d * axis.x,
        v.y - d * axis.y,
        v.z - d * axis.z,
    )


def _orthogonalize(v, t):
    """Remove the component of v along unit-ish t, then normalise."""
    tn = normalized(t)
    if tn is None:
        return normalized(v)
    d = dot(v, tn)
    w = adsk.core.Vector3D.create(
        v.x - d * tn.x,
        v.y - d * tn.y,
        v.z - d * tn.z,
    )
    return normalized(w)


def _perpendicular(t):
    """Return an arbitrary unit vector perpendicular to t."""
    tn = normalized(t)
    if tn is None:
        return vec(0, 0, 1)
    # Cross with whichever world axis is least aligned with t for stability.
    ax = abs(tn.x)
    ay = abs(tn.y)
    az = abs(tn.z)
    if ax <= ay and ax <= az:
        helper = vec(1, 0, 0)
    elif ay <= ax and ay <= az:
        helper = vec(0, 1, 0)
    else:
        helper = vec(0, 0, 1)
    perp = normalized(cross(tn, helper))
    if perp is None:
        perp = normalized(cross(tn, vec(0, 1, 0)))
    return perp if perp is not None else vec(0, 0, 1)


def _is_closed(points):
    """True when the curve's first and last sampled points coincide."""
    if len(points) < 3:
        return False
    return points[0].distanceTo(points[-1]) < 1e-5


# ---------------------------------------------------------------------------
# Connected multi-line offset (planar polyline / loop)
#
# When several straight segments are selected that join end-to-end into a single
# COPLANAR chain, a "normal" CAD offset keeps the result connected: every segment
# is offset within the common plane and adjacent offsets are extended/trimmed to
# their mitre intersection. This section builds that connected offset.
#
# It only applies when the selected lines really do form one simple chain/loop
# AND lie in a common plane (which two joined non-parallel segments always do).
# Non-coplanar chains have no single offset plane (adjacent offset lines become
# skew and never meet), so the caller falls back to independent offsetting.
# ---------------------------------------------------------------------------

def get_line_segment(entity):
    """
    Return (startPoint, endPoint) in WORLD space if `entity` is a straight line
    or linear edge, otherwise None.
    """
    try:
        evaluator, world_curve, _ = get_world_curve(entity)
    except Exception:
        return None
    if not is_straight_line_curve(world_curve):
        return None
    try:
        p0, p1 = get_parameter_extents(evaluator)
        ok0, a = evaluator.getPointAtParameter(p0)
        ok1, b = evaluator.getPointAtParameter(p1)
        if ok0 and ok1 and a.distanceTo(b) > EPS:
            return a, b
    except Exception:
        pass
    return None


def build_polyline_from_segments(segments):
    """
    Order a list of (A, B) world-space segments into ONE connected vertex chain
    by welding shared endpoints (the user may pick the lines in any order).

    Returns (vertices, is_closed) where `vertices` is the ordered list of Point3D,
    or None when the segments do not form a single simple chain/loop -
    i.e. disconnected pieces, a branch / T-junction, or a degenerate segment.
    """
    if len(segments) < 2:
        return None

    # Endpoint-welding tolerance, scaled to the overall extent of the selection.
    pts = []
    for a, b in segments:
        pts.append(a)
        pts.append(b)
    tol = max(1e-6, _bounding_diagonal(pts) * 1e-5)

    nodes = []  # representative Point3D for each welded node

    def node_id(p):
        for i, q in enumerate(nodes):
            if p.distanceTo(q) <= tol:
                return i
        nodes.append(p)
        return len(nodes) - 1

    edges = []
    adj = {}
    deg = {}
    for a, b in segments:
        ia, ib = node_id(a), node_id(b)
        if ia == ib:
            return None  # zero-length / self-looping segment
        idx = len(edges)
        edges.append((ia, ib))
        adj.setdefault(ia, []).append((idx, ib))
        adj.setdefault(ib, []).append((idx, ia))
        deg[ia] = deg.get(ia, 0) + 1
        deg[ib] = deg.get(ib, 0) + 1

    if any(d > 2 for d in deg.values()):
        return None  # a vertex shared by 3+ segments is a junction, not a chain

    ends = [nd for nd, d in deg.items() if d == 1]
    if len(ends) == 2:
        is_closed = False
        start = ends[0]
    elif len(ends) == 0:
        is_closed = True
        start = edges[0][0]
    else:
        return None  # malformed (an open chain must have exactly two ends)

    # Walk the chain following unvisited edges. With every degree <= 2 there is
    # at most one forward edge, so the walk is unambiguous.
    visited = set()
    vertices = [nodes[start]]
    current = start
    while True:
        forward = [(ei, other) for (ei, other) in adj[current] if ei not in visited]
        if not forward:
            break
        ei, other = forward[0]
        visited.add(ei)
        vertices.append(nodes[other])
        current = other

    if len(visited) != len(edges):
        return None  # a single walk did not cover every segment -> disconnected

    if is_closed and len(vertices) >= 2 and vertices[0].distanceTo(vertices[-1]) <= tol:
        vertices = vertices[:-1]  # drop the repeated closing vertex

    if len(vertices) < (3 if is_closed else 2):
        return None

    return vertices, is_closed


def line_intersection_coplanar(qa, da, qb, db):
    """
    Intersection point of two COPLANAR lines  qa + t*da  and  qb + s*db.

    Returns a Point3D, or None when the lines are parallel.

    Derivation: for coplanar lines, t = ((qb-qa) x db) . (da x db) / |da x db|^2.
    """
    cdd = cross(da, db)
    denom = dot(cdd, cdd)             # |da x db|^2
    if denom < EPS:
        return None                   # parallel -> no single intersection
    diff = sub_points(qb, qa)
    t = dot(cross(diff, db), cdd) / denom
    return point_plus_scaled_vector(qa, da, t)


def offset_connected_polyline(vertices, is_closed, plane_normal, distance, flip):
    """
    Offset a connected, coplanar polyline so the result stays connected, mitring
    the corners - the standard CAD offset of a polyline / loop.

    Per segment the offset direction is cross(planeNormal, segmentDir) taken on a
    consistent side (Flip negates it). Each shared corner is the intersection of
    the two adjacent offset lines (so acute corners correctly run past `distance`,
    exactly like a real mitre); the open ends are offset perpendicularly.

    Returns (offset_vertices, info).
    """
    n = len(vertices)
    seg_count = n if is_closed else n - 1

    dirs = []
    perps = []
    bases = []  # a known point lying on each offset line
    for i in range(seg_count):
        v0 = vertices[i]
        v1 = vertices[(i + 1) % n]
        d = normalized(sub_points(v1, v0))
        if d is None:
            d = vec(1, 0, 0)
        p = normalized(cross(plane_normal, d))
        if p is None:
            p = vec(0, 0, 1)
        if flip:
            p.scaleBy(-1.0)
        dirs.append(d)
        perps.append(p)
        bases.append(point_plus_scaled_vector(v0, p, distance))

    out = []
    if is_closed:
        for i in range(n):
            a = (i - 1) % seg_count
            b = i % seg_count
            ip = line_intersection_coplanar(bases[a], dirs[a], bases[b], dirs[b])
            if ip is None:  # consecutive segments parallel -> offsets coincide
                ip = point_plus_scaled_vector(vertices[i], perps[b], distance)
            out.append(ip)
    else:
        out.append(point_plus_scaled_vector(vertices[0], perps[0], distance))
        for i in range(1, n - 1):
            ip = line_intersection_coplanar(bases[i - 1], dirs[i - 1], bases[i], dirs[i])
            if ip is None:
                ip = point_plus_scaled_vector(vertices[i], perps[i], distance)
            out.append(ip)
        out.append(point_plus_scaled_vector(vertices[n - 1], perps[n - 2], distance))

    info = {
        'kind': 'polyline',
        'reference': 'connected coplanar chain (best-fit plane)',
        'closed': is_closed,
    }
    return out, info


# ---------------------------------------------------------------------------
# True concentric offset for arcs and circles (curves with a radius)
#
# A point-sampled-and-respline offset of an arc only *approximates* the result.
# But every arc / circle has a real CENTER, so its true offset is simply a
# concentric arc / circle: same centre, same plane, radius R -> R +/- distance.
# This section extracts that exact geometry so the caller can rebuild a genuine
# arc / circle (not a fitted spline).
# ---------------------------------------------------------------------------

def get_arc_circle_params(entity):
    """
    If `entity` evaluates to a circular arc or a full circle, return its true
    geometry in WORLD space; otherwise None.

    circle -> {'type':'circle', 'center', 'normal', 'radius'}
    arc    -> {'type':'arc', 'center', 'normal', 'radius',
               'startPoint', 'endPoint', 'midPoint'}
    """
    try:
        evaluator, world_curve, _ = get_world_curve(entity)
    except Exception:
        return None

    circle = adsk.core.Circle3D.cast(world_curve)
    if circle:
        n = normalized(circle.normal)
        if n is None:
            return None
        return {'type': 'circle', 'center': circle.center, 'normal': n,
                'radius': circle.radius}

    arc = adsk.core.Arc3D.cast(world_curve)
    if arc:
        n = normalized(arc.normal)
        if n is None:
            return None
        # A real point on the middle of the arc, used to pin the arc's sweep
        # direction unambiguously when it is rebuilt from three points.
        mid = None
        try:
            p0, p1 = get_parameter_extents(evaluator)
            ok_mid, mp = evaluator.getPointAtParameter((p0 + p1) * 0.5)
            if ok_mid:
                mid = mp
        except Exception:
            mid = None
        return {'type': 'arc', 'center': arc.center, 'normal': n,
                'radius': arc.radius, 'startPoint': arc.startPoint,
                'endPoint': arc.endPoint, 'midPoint': mid}

    return None


def _radial_point(center, point, new_r):
    """Point at distance `new_r` from `center` along the direction center->point."""
    u = normalized(sub_points(point, center))
    if u is None:
        u = vec(1, 0, 0)
    return point_plus_scaled_vector(center, u, new_r)


def offset_arc_circle(params, distance, flip):
    """
    True concentric offset of an arc / circle.

        newRadius = radius + distance        (Flip -> radius - distance)

    The centre, plane and (for an arc) the angular sweep are preserved; only the
    radius changes, so the result is a genuine arc / circle. Raises ValueError if
    an inward offset would collapse the curve (newRadius <= 0).

    Returns a dict ready for creation:
      {'kind':'circle'|'arc', 'center', 'normal', 'radius', 'newRadius',
       and for arcs: 'newStartPoint', 'newMidPoint', 'newEndPoint'}
    """
    r = params['radius']
    new_r = (r - distance) if flip else (r + distance)
    if new_r <= EPS:
        raise ValueError(
            'inward offset ({d:.4g}) is at least the radius ({r:.4g}); the curve '
            'would collapse - use a smaller distance or untick Flip Direction'
            .format(d=distance, r=r))

    out = {
        'kind': params['type'],
        'center': params['center'],
        'normal': params['normal'],
        'radius': r,
        'newRadius': new_r,
    }
    if params['type'] == 'arc':
        c = params['center']
        out['newStartPoint'] = _radial_point(c, params['startPoint'], new_r)
        out['newEndPoint'] = _radial_point(c, params['endPoint'], new_r)
        mp = params.get('midPoint')
        out['newMidPoint'] = _radial_point(c, mp, new_r) if mp is not None else None
    return out


def is_coplanar_with_sketch(center, normal, sketch):
    """
    True when a curve with the given world-space `center` and `normal` lies in
    `sketch`'s plane: its normal is parallel to the sketch normal AND its centre
    sits on the sketch plane (z == 0 in sketch space).
    """
    sk_n = _sketch_normal(sketch)
    if sk_n is None or not is_parallel(sk_n, normal, tol=1e-3):
        return False
    try:
        cs = sketch.modelToSketchSpace(center)
    except Exception:
        return False
    return abs(cs.z) <= 1e-4


# ---------------------------------------------------------------------------
# Connected offset of a MIXED coplanar profile (straight lines AND arcs)
#
# When a profile made of joined lines and arcs (e.g. a slot, a filleted corner,
# an arc with two tangent legs) is selected, a real offset keeps the result
# connected: every segment is offset to the SAME side within the profile's common
# plane and adjacent offsets are trimmed / extended to where they intersect. This
# section builds that connected offset for ANY orientation (incl. tilted / 3D),
# returning primitive lines / arcs the add-in then draws sharing junction points.
# ---------------------------------------------------------------------------

def get_profile_segment(entity):
    """
    Return a world-space segment dict for a straight line or a circular arc, or
    None for anything else (full circle, spline, or a curve we cannot chain):

      line: {'type':'line', 'a', 'b', 'entity'}
      arc : {'type':'arc', 'a', 'b', 'center', 'radius', 'normal', 'mid', 'entity'}
    """
    seg = get_line_segment(entity)
    if seg is not None:
        return {'type': 'line', 'a': seg[0], 'b': seg[1], 'entity': entity}
    p = get_arc_circle_params(entity)
    if p is not None and p['type'] == 'arc' and p.get('midPoint') is not None:
        return {'type': 'arc', 'a': p['startPoint'], 'b': p['endPoint'],
                'center': p['center'], 'radius': p['radius'], 'normal': p['normal'],
                'mid': p['midPoint'], 'entity': entity}
    return None


def build_profile_chain(segments):
    """
    Order mixed (line / arc) segments into ONE connected chain by welding shared
    endpoints, orienting each segment so that a -> b follows the chain direction.

    Returns (ordered_segments, is_closed), or None when the segments are not a
    single simple chain / loop (disconnected, a T-junction, or a degenerate piece).
    """
    if len(segments) < 2:
        return None

    pts = []
    for s in segments:
        pts.append(s['a'])
        pts.append(s['b'])
    tol = max(1e-6, _bounding_diagonal(pts) * 1e-5)

    nodes = []

    def node_id(p):
        for i, q in enumerate(nodes):
            if p.distanceTo(q) <= tol:
                return i
        nodes.append(p)
        return len(nodes) - 1

    edges = []   # (node_a, node_b, segment_index)
    adj = {}
    deg = {}
    for si, s in enumerate(segments):
        ia, ib = node_id(s['a']), node_id(s['b'])
        if ia == ib:
            return None  # zero-length / self-closing segment
        ei = len(edges)
        edges.append((ia, ib, si))
        adj.setdefault(ia, []).append((ei, ib))
        adj.setdefault(ib, []).append((ei, ia))
        deg[ia] = deg.get(ia, 0) + 1
        deg[ib] = deg.get(ib, 0) + 1

    if any(d > 2 for d in deg.values()):
        return None  # a vertex shared by 3+ segments is a junction, not a chain

    ends = [nd for nd, d in deg.items() if d == 1]
    if len(ends) == 2:
        is_closed = False
        start = ends[0]
    elif len(ends) == 0:
        is_closed = True
        start = edges[0][0]
    else:
        return None

    visited = set()
    ordered = []
    current = start
    while True:
        forward = [(ei, other) for (ei, other) in adj[current] if ei not in visited]
        if not forward:
            break
        ei, other = forward[0]
        visited.add(ei)
        _, _, si = edges[ei]
        s = dict(segments[si])
        # Orient the segment so 'a' is the node we are entering from.
        enter = nodes[current]
        if s['a'].distanceTo(enter) > s['b'].distanceTo(enter):
            s['a'], s['b'] = s['b'], s['a']
        ordered.append(s)
        current = other

    if len(visited) != len(edges):
        return None  # one walk did not cover every segment -> disconnected
    return ordered, is_closed


def _angle_ccw(u, w, normal):
    """Counter-clockwise angle (0..2pi) from vector u to vector w about `normal`."""
    ang = math.atan2(dot(cross(u, w), normal), dot(u, w))
    if ang < 0:
        ang += 2.0 * math.pi
    return ang


def _arc_sweep_sign_world(a, mid, b, center, normal):
    """+1 when the arc a -> mid -> b travels CCW about `normal`, else -1."""
    ua = sub_points(a, center)
    um = sub_points(mid, center)
    ub = sub_points(b, center)
    return 1.0 if _angle_ccw(ua, um, normal) <= _angle_ccw(ua, ub, normal) else -1.0


def rotate_about_axis(v, axis, ang):
    """Rodrigues rotation of vector v about unit-ish `axis` by `ang` radians."""
    a = normalized(axis)
    if a is None:
        return v.copy()
    c = math.cos(ang)
    s = math.sin(ang)
    cr = cross(a, v)
    d = dot(a, v) * (1.0 - c)
    return adsk.core.Vector3D.create(
        v.x * c + cr.x * s + a.x * d,
        v.y * c + cr.y * s + a.y * d,
        v.z * c + cr.z * s + a.z * d,
    )


def line_circle_intersection(q, d, center, radius, ref):
    """
    In-plane intersection of the line through `q` with direction `d` and the
    circle (center, radius). Returns the intersection nearest `ref` (or None).
    """
    du = normalized(d)
    if du is None:
        return None
    w = sub_points(q, center)
    b = dot(du, w)
    c = dot(w, w) - radius * radius
    disc = b * b - c
    if disc < 0:
        return None
    sq = math.sqrt(max(0.0, disc))
    p1 = point_plus_scaled_vector(q, du, -b + sq)
    p2 = point_plus_scaled_vector(q, du, -b - sq)
    if ref is None:
        return p1
    return p1 if p1.distanceTo(ref) <= p2.distanceTo(ref) else p2


def circle_circle_intersection(c0, r0, c1, r1, normal, ref):
    """
    In-plane intersection of two circles. Returns the point nearest `ref` (or None
    when the circles do not meet).
    """
    dvec = sub_points(c1, c0)
    d = dvec.length
    if d < EPS or d > r0 + r1 + EPS or d < abs(r0 - r1) - EPS:
        return None
    a = (d * d + r0 * r0 - r1 * r1) / (2.0 * d)
    h = math.sqrt(max(0.0, r0 * r0 - a * a))
    du = normalized(dvec)
    base = point_plus_scaled_vector(c0, du, a)
    perp = normalized(cross(normal, du))
    if perp is None:
        return base
    p1 = point_plus_scaled_vector(base, perp, h)
    p2 = point_plus_scaled_vector(base, perp, -h)
    if ref is None:
        return p1
    return p1 if p1.distanceTo(ref) <= p2.distanceTo(ref) else p2


def _arc_mid_for_extent(center, a, b, radius, sgn, normal):
    """Midpoint of the arc that runs from a to b about center in the `sgn` (CCW=+)
    direction, lying on the radius-`radius` circle."""
    ua = normalized(sub_points(a, center))
    ub = normalized(sub_points(b, center))
    if ua is None or ub is None:
        return _radial_point(center, a, radius)
    raw = math.atan2(dot(cross(ua, ub), normal), dot(ua, ub))
    if sgn >= 0:
        theta = raw if raw >= 0 else raw + 2.0 * math.pi
    else:
        theta = raw if raw <= 0 else raw - 2.0 * math.pi
    mid_dir = rotate_about_axis(ua, normal, theta * 0.5)
    return point_plus_scaled_vector(center, mid_dir, radius)


def _intersect_offset_pair(o0, o1, normal, ref):
    """Intersection point used to trim two consecutive offset primitives."""
    if o0['type'] == 'line' and o1['type'] == 'line':
        return line_intersection_coplanar(o0['a'], o0['dir'], o1['a'], o1['dir'])
    if o0['type'] == 'line' and o1['type'] == 'arc':
        return line_circle_intersection(o0['a'], o0['dir'], o1['center'], o1['radius'], ref)
    if o0['type'] == 'arc' and o1['type'] == 'line':
        return line_circle_intersection(o1['a'], o1['dir'], o0['center'], o0['radius'], ref)
    return circle_circle_intersection(o0['center'], o0['radius'],
                                      o1['center'], o1['radius'], normal, ref)


def offset_connected_profile(ordered, is_closed, normal, distance, flip):
    """
    Offset a connected coplanar profile of lines and arcs, keeping it connected.

    Every segment is offset to the SAME side (cross(normal, tangent) * signed
    distance for lines; radius -/+ distance for arcs depending on travel sense),
    then each interior junction is trimmed to the intersection of its two adjacent
    offset curves, so lines extend to meet arcs and vice-versa - a real offset.

    Returns (primitives, info), or None if an inward offset collapses an arc.
    primitives: {'type':'line','a','b'} | {'type':'arc','center','radius','a','b','mid'}
    """
    sd = -distance if flip else distance

    offs = []
    for s in ordered:
        if s['type'] == 'line':
            d = normalized(sub_points(s['b'], s['a'])) or vec(1, 0, 0)
            L = normalized(cross(normal, d)) or vec(0, 0, 1)
            offs.append({'type': 'line', 'dir': d,
                         'a': point_plus_scaled_vector(s['a'], L, sd),
                         'b': point_plus_scaled_vector(s['b'], L, sd)})
        else:
            sgn = _arc_sweep_sign_world(s['a'], s['mid'], s['b'], s['center'], normal)
            new_r = s['radius'] - sd * sgn
            if new_r <= EPS:
                return None  # inward offset collapses this arc -> whole profile fails
            offs.append({'type': 'arc', 'center': s['center'], 'radius': new_r,
                         'sgn': sgn, 'normal': normal,
                         'a': _radial_point(s['center'], s['a'], new_r),
                         'b': _radial_point(s['center'], s['b'], new_r)})

    n = len(offs)
    junctions = n if is_closed else n - 1
    for j in range(junctions):
        o0 = offs[j]
        o1 = offs[(j + 1) % n]
        ip = _intersect_offset_pair(o0, o1, normal, o0['b'])
        if ip is not None:
            o0['b'] = ip
            o1['a'] = ip

    prims = []
    for o in offs:
        if o['type'] == 'line':
            prims.append({'type': 'line', 'a': o['a'], 'b': o['b']})
        else:
            prims.append({'type': 'arc', 'center': o['center'], 'radius': o['radius'],
                          'a': o['a'], 'b': o['b'],
                          'mid': _arc_mid_for_extent(o['center'], o['a'], o['b'],
                                                     o['radius'], o['sgn'], o['normal'])})
    info = {'closed': is_closed, 'reference': 'connected coplanar profile'}
    return prims, info
