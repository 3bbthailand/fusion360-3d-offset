# -*- coding: utf-8 -*-
#
# ============================================================================
#  jamesjp thailand  -  3D Offset
# ============================================================================
#
#  A Fusion 360 add-in that creates a 3D offset of one or more selected lines,
#  curves, sketch curves, 3D sketch curves, or BRep edges.
#
#  The user never selects a plane.  The offset direction is solved
#  automatically:
#
#    * straight line   -> deterministic reference-vector priority chain, then
#                         offsetDir = normalize(cross(reference, lineDir))
#    * planar curve    -> in-plane normal of the (sketch / best-fit) plane
#    * non-planar curve-> rotation-minimising (parallel-transport) frame
#
#  All heavy geometry math lives in offset_core.py.  This file owns the Fusion
#  command, its UI, and the preview / execute lifecycle.
#
#  Author : jamesjp thailand
#  Tool   : 3D Offset
# ============================================================================

import os
import sys
import math
import traceback
import importlib

import adsk.core
import adsk.fusion

# Make sure this add-in's folder is importable, then (re)load the geometry core.
_THIS_DIR = os.path.dirname(os.path.realpath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.append(_THIS_DIR)

import offset_core           # noqa: E402
importlib.reload(offset_core)  # pick up edits during development


# ----------------------------------------------------------------------------
# Identifiers / branding
# ----------------------------------------------------------------------------
COMPANY = 'jamesjp thailand'
CMD_ID = 'jamesjp_thailand_3d_offset_cmd'
CMD_NAME = '3D Offset'
CMD_TOOLTIP = (
    'jamesjp thailand - 3D Offset\n\n'
    'Select one or more lines, curves, sketch curves, 3D sketch curves or edges '
    'and create a 3D offset copy of each. The offset direction is solved '
    'automatically - you never have to pick a plane, even for a single straight '
    'line, and it works on 3D sketch geometry that is not on the sketch plane.'
)

# Panel the button is added to. SolidCreatePanel is the SOLID > CREATE panel,
# which is always available in the Design workspace and is the natural home for
# a geometry-creation tool.
PANEL_ID = 'SolidCreatePanel'

# Name applied to the resulting sketch.
RESULT_NAME = '{} - 3D Offset Result'.format(COMPANY)

# Absolute path to the icon resource folder (Fusion looks for 16x16.png /
# 32x32.png / 64x64.png inside it).
ICON_FOLDER = os.path.join(_THIS_DIR, 'resources', '3d_offset')

# Command input ids.
IN_SELECTION = 'selection'
IN_DISTANCE = 'distance'
IN_FLIP = 'flip'
IN_QUALITY = 'quality'

# Default sample count for curved / spline offsets when the user leaves the
# Sampling Quality field at its default. Arcs and circles are exact and ignore it.
_DEFAULT_SAMPLES = 48


# ----------------------------------------------------------------------------
# Globals
#
# Fusion only holds a weak reference to event handlers, so anything we add()
# MUST be kept alive in a module-level list or it will be garbage collected and
# the command will silently stop working.
# ----------------------------------------------------------------------------
_handlers = []
_app = None
_ui = None


def _log(message):
    """Write a debug line to the Fusion Text Commands palette (never raises)."""
    try:
        if _app:
            _app.log('[{} 3D Offset] {}'.format(COMPANY, message))
    except Exception:
        pass


def _show_error(message):
    """Show a clear message box and log the full traceback (never raises)."""
    try:
        full = '{}\n\n{}'.format(message, traceback.format_exc())
        _log(full)
        if _ui:
            _ui.messageBox('{} - 3D Offset\n\n{}'.format(COMPANY, message),
                           'jamesjp thailand - 3D Offset')
    except Exception:
        pass


# ============================================================================
#  Geometry build (shared by preview + execute)
# ============================================================================

def _read_inputs(inputs):
    """
    Pull the user inputs from the command and return a dict, or None when the
    inputs are not yet valid (e.g. nothing selected).
    """
    sel_in = adsk.core.SelectionCommandInput.cast(inputs.itemById(IN_SELECTION))
    dist_in = adsk.core.ValueCommandInput.cast(inputs.itemById(IN_DISTANCE))
    flip_in = adsk.core.BoolValueCommandInput.cast(inputs.itemById(IN_FLIP))
    qual_in = adsk.core.IntegerSpinnerCommandInput.cast(inputs.itemById(IN_QUALITY))

    if not (sel_in and dist_in and flip_in):
        return None
    if sel_in.selectionCount < 1:
        return None

    # Collect EVERY selected curve / edge (one or more), like a normal offset.
    entities = [sel_in.selection(i).entity for i in range(sel_in.selectionCount)]
    distance = dist_in.value          # internal units (cm)
    flip = flip_in.value
    # Sampling quality = number of points sampled along curved / spline offsets;
    # the user types it now. Arcs and circles are exact and ignore it.
    samples = qual_in.value if qual_in else _DEFAULT_SAMPLES

    if distance is None or distance <= offset_core.EPS:
        return None

    return {
        'entities': entities,
        'distance': distance,
        'flip': flip,
        'samples': samples,
    }


def _compute_offset_points(entity, distance, flip, samples):
    """
    Evaluate ONE selected entity and return (offset_points, info) in WORLD space.
    All geometry decisions happen here. `samples` is the number of points to take
    along the curve (user-controlled Sampling Quality).
    """
    count = max(2, int(samples))

    evaluator, world_curve, _ = offset_core.get_world_curve(entity)

    # 1) Straight line -> deterministic automatic offset.
    if offset_core.is_straight_line_curve(world_curve):
        return offset_core.offset_straight_line(evaluator, entity, _app, distance, flip)

    # 2) Sample the curve, then classify planar vs non-planar.
    points, tangents = offset_core.sample_curve(evaluator, count)
    kind, plane_normal = offset_core.classify_curve(world_curve, points)

    if kind == 'line':
        # Sampled points turned out collinear - fall back to the line rule.
        return offset_core.offset_straight_line(evaluator, entity, _app, distance, flip)

    if kind == 'planar' and plane_normal is not None:
        # Use the TRUE plane of the sampled 3D points (the best-fit normal).
        #
        # For an ordinary 2D sketch curve that genuinely lies IN its parent
        # sketch plane, snap to the exact sketch-plane normal for numerical
        # precision -- but ONLY when the curve is actually coplanar with that
        # plane. For a 3D sketch curve drawn OFF the base plane (the whole
        # reason this add-in exists), the parent-plane normal is wrong and must
        # NOT override the best-fit normal, otherwise the offset is computed in
        # the wrong plane and comes out distorted.
        sketch_curve = adsk.fusion.SketchCurve.cast(entity)
        if sketch_curve:
            sk_normal = offset_core._sketch_normal(sketch_curve.parentSketch)
            if sk_normal is not None and offset_core.is_parallel(sk_normal, plane_normal, tol=1e-3):
                plane_normal = sk_normal
        return offset_core.offset_planar_curve(points, tangents, plane_normal, distance, flip)

    # 3) Non-planar 3D curve.
    return offset_core.offset_nonplanar_curve(points, tangents, distance, flip)


def _compute_offset_for_entity(entity, distance, flip, samples):
    """
    Decide how ONE selected entity is offset and return (category, payload):

      ('arc',    (arc_offset_dict, source_entity))  - a TRUE concentric arc /
                  circle (same centre, new radius) drawn into the SOURCE curve's
                  own sketch, with its own new centre point at the same spot.
      ('points', (offset_points, info))             - a line / spline offset to
                  be drawn from world-space points in the shared result sketch.

    Arcs and circles are offset concentrically whenever they are a sketch
    arc/circle lying in their parent sketch's plane (so a new centre point can be
    placed at the source centre). Tilted 3D arcs or BRep edges fall through to the
    point-based (spline) offset.
    """
    arc = offset_core.get_arc_circle_params(entity)
    # Only take the true-arc path when we have everything needed to rebuild it
    # exactly; a circle always does, an arc needs its evaluated midpoint.
    if arc is not None and not (arc['type'] == 'arc' and arc.get('midPoint') is None):
        if _arc_concentric_ok(entity, arc):
            return 'arc', (offset_core.offset_arc_circle(arc, distance, flip), entity)

    return 'points', _compute_offset_points(entity, distance, flip, samples)


def _arc_concentric_ok(entity, arc):
    """
    True when `entity` (whose arc/circle params are `arc`) can be rebuilt as a
    TRUE concentric offset - a real arc / circle with its own centre point, so the
    Dimension tool shows R. This covers an in-plane sketch arc/circle (drawn into
    its own sketch) AND a tilted / 3D-sketch ARC or CIRCLE (hosted on a
    construction plane built on the curve's own plane). BRep edges return False and
    take the spline path.
    """
    sketch_curve = adsk.fusion.SketchCurve.cast(entity)
    if (sketch_curve and sketch_curve.parentSketch
            and offset_core.is_coplanar_with_sketch(
                arc['center'], arc['normal'], sketch_curve.parentSketch)):
        return True  # in-plane sketch arc / circle -> draw in its own sketch
    # tilted / 3D sketch arc OR circle -> hosted on a construction plane.
    return (adsk.fusion.SketchArc.cast(entity) is not None
            or adsk.fusion.SketchCircle.cast(entity) is not None)


def _construction_plane_through_arc(root, src_arc):
    """
    A parametric construction plane coincident with a (possibly tilted / 3D) arc's
    own plane, built through the arc's start, centre and end points. Returns None
    when it cannot be made - e.g. an exact semicircle whose three points are
    collinear (setByThreePoints then fails) - so the caller falls back to a spline.
    """
    try:
        planes = root.constructionPlanes
        cpi = planes.createInput()
        if not cpi.setByThreePoints(src_arc.startSketchPoint,
                                    src_arc.centerSketchPoint,
                                    src_arc.endSketchPoint):
            return None
        return planes.add(cpi)
    except Exception as ex:
        _log('Could not build a construction plane on the arc plane: {}'.format(ex))
        return None


def _construction_plane_through_circle(root, src_circle, arc_offset):
    """
    A parametric construction plane on a (tilted / 3D) circle's own plane. A circle
    exposes only its centre point, so two helper sketch points are placed on the
    circle (in its parent sketch) to give setByThreePoints three non-collinear
    points. Returns None if it cannot be built; in parametric mode the helper
    points and plane persist (they define the plane).
    """
    parent = src_circle.parentSketch
    if parent is None:
        return None
    center = arc_offset['center']
    normal = arc_offset['normal']
    r = arc_offset['radius']
    # Two orthonormal directions in the circle's plane.
    u = offset_core.normalized(offset_core.cross(normal, offset_core.vec(0, 0, 1)))
    if u is None:
        u = offset_core.normalized(offset_core.cross(normal, offset_core.vec(1, 0, 0)))
    v = offset_core.normalized(offset_core.cross(normal, u)) if u is not None else None
    if u is None or v is None:
        return None

    helpers = []
    try:
        sp1 = parent.sketchPoints.add(parent.modelToSketchSpace(
            offset_core.point_plus_scaled_vector(center, u, r)))
        sp2 = parent.sketchPoints.add(parent.modelToSketchSpace(
            offset_core.point_plus_scaled_vector(center, v, r)))
        helpers = [sp1, sp2]
        planes = root.constructionPlanes
        cpi = planes.createInput()
        if not cpi.setByThreePoints(src_circle.centerSketchPoint, sp1, sp2):
            raise ValueError('setByThreePoints failed')
        return planes.add(cpi)
    except Exception as ex:
        _log('Could not build a construction plane on the circle plane: {}'.format(ex))
        for h in helpers:
            try:
                h.deleteMe()
            except Exception:
                pass
        return None


def _concentric_target_sketch(source_entity, arc_offset, root):
    """
    Choose where to draw the concentric offset, returning (sketch, is_new):
      * in-plane sketch arc/circle   -> its OWN parent sketch (is_new False);
      * tilted / 3D-sketch arc/circle -> a NEW sketch on a construction plane built
                                         on the curve's own plane (is_new True).
    Returns (None, False) when neither applies (a BRep edge, or a construction
    plane that could not be built) so the caller falls back to the spline offset.
    """
    sketch_curve = adsk.fusion.SketchCurve.cast(source_entity)
    if (sketch_curve and sketch_curve.parentSketch
            and offset_core.is_coplanar_with_sketch(
                arc_offset['center'], arc_offset['normal'], sketch_curve.parentSketch)):
        return sketch_curve.parentSketch, False

    plane = None
    src_arc = adsk.fusion.SketchArc.cast(source_entity)
    if src_arc is not None:
        plane = _construction_plane_through_arc(root, src_arc)
    else:
        src_circle = adsk.fusion.SketchCircle.cast(source_entity)
        if src_circle is not None:
            plane = _construction_plane_through_circle(root, src_circle, arc_offset)

    if plane is not None:
        sk = root.sketches.add(plane)
        try:
            sk.name = RESULT_NAME
        except Exception:
            pass
        return sk, True
    return None, False


def _create_arc_circle_on_source_center(source_entity, arc_offset):
    """
    Draw the concentric offset arc / circle as a REAL arc / circle with its OWN
    brand-new centre point at the same spot as the original centre (an independent
    copy, NOT linked to the original). Because it is a true arc / circle, the
    Dimension tool labels it with its radius R, not a linear distance.

    In-plane curves are drawn into their own sketch; tilted / 3D-sketch arcs are
    drawn on a construction plane built on the arc's own plane.

    Returns the host Sketch on success, or None when the arc/circle cannot be
    hosted as a true arc (the caller then falls back to the spline offset). Raises
    ValueError if Fusion rejects otherwise-hostable geometry.
    """
    design = adsk.fusion.Design.cast(_app.activeProduct)
    root = design.rootComponent if design else None
    if root is None:
        return None
    sketch, is_new = _concentric_target_sketch(source_entity, arc_offset, root)
    if sketch is None:
        return None

    created = None
    sketch.isComputeDeferred = True
    try:
        center_s = sketch.modelToSketchSpace(arc_offset['center'])
        # A brand-new, independent sketch point sitting at the centre location;
        # the offset is built ON it, so the offset owns its own centre point.
        center_pt = sketch.sketchPoints.add(center_s)
        if arc_offset['kind'] == 'circle':
            # addByCenterRadius / addByCenterStartSweep return None on failure
            # (they do NOT raise), so the result is checked explicitly below.
            created = sketch.sketchCurves.sketchCircles.addByCenterRadius(
                center_pt, arc_offset['newRadius'])
        else:  # arc - new centre point + start/end scaled to the new radius; the
            # evaluated mid-arc point gives the signed sweep so it curves the same
            # way as the source.
            s = sketch.modelToSketchSpace(arc_offset['newStartPoint'])
            m = sketch.modelToSketchSpace(arc_offset['newMidPoint'])
            e = sketch.modelToSketchSpace(arc_offset['newEndPoint'])
            sweep = _signed_sweep(center_s, s, m, e)
            created = sketch.sketchCurves.sketchArcs.addByCenterStartSweep(
                center_pt, s, sweep)
    finally:
        sketch.isComputeDeferred = False

    if not created:
        if is_new:
            # Remove the empty new sketch (and its construction plane) we made.
            plane = None
            try:
                plane = sketch.referencePlane
            except Exception:
                plane = None
            try:
                sketch.deleteMe()
            except Exception:
                pass
            try:
                if plane:
                    plane.deleteMe()
            except Exception:
                pass
        raise ValueError(
            'Fusion rejected the offset {k} (new radius {r:.4g}); the curve may be '
            'too small or degenerate.'.format(
                k=arc_offset['kind'], r=arc_offset['newRadius']))
    return sketch


def _will_offset_as_true_arc(entity):
    """
    True when `entity` is an arc or full circle (a curve carrying a radius "R")
    that the per-entity path can turn into a TRUE concentric arc / circle reusing
    the source's own centre point (a sketch arc / circle lying in its parent
    sketch's plane). False for non-arc curves, BRep edges and tilted 3D-sketch
    arcs: those are better served by the native offset / spline paths and so must
    NOT bypass them.
    """
    arc = offset_core.get_arc_circle_params(entity)
    if arc is None:
        return False
    if arc['type'] == 'arc' and arc.get('midPoint') is None:
        return False  # cannot rebuild the sweep safely -> leave to other paths
    return _arc_concentric_ok(entity, arc)


def _signed_sweep(center_s, start_s, mid_s, end_s):
    """
    Signed sweep angle (radians) of the arc start -> mid -> end about `center_s`,
    measured in SKETCH space (the sketch XY plane, +Z out of the plane).

    The sign matches Fusion's addByCenterStartSweep convention: positive is
    counter-clockwise, negative is clockwise. The evaluated mid-arc point is what
    disambiguates the two possible arcs between start and end, so the rebuilt arc
    sweeps the same way as the original (no sweep-sign guesswork).
    """
    def angle_of(p):
        return math.atan2(p.y - center_s.y, p.x - center_s.x)

    a_start = angle_of(start_s)
    a_mid = angle_of(mid_s)
    a_end = angle_of(end_s)

    tau = 2.0 * math.pi
    mid_ccw = (a_mid - a_start) % tau   # how far CCW the mid point sits from start
    end_ccw = (a_end - a_start) % tau   # how far CCW the end point sits from start

    if mid_ccw <= end_ccw:
        # The mid point lies on the counter-clockwise arc from start to end.
        return end_ccw
    # The mid point lies on the other side -> the arc actually sweeps clockwise.
    return end_ccw - tau


def _add_offset_to_sketch(sketch, offset_points, info):
    """
    Draw ONE offset result into the given sketch. World-space points are
    converted to the sketch's local space; out-of-plane Z values are preserved,
    so non-planar input becomes a genuine 3D curve.

    Result kinds:
      'line'     -> a single straight line
      'polyline' -> a connected chain of lines (corners share a sketch point so
                    the offset is genuinely connected, like a normal offset)
      else       -> a fitted spline
    """
    kind = info['kind']

    if kind == 'line':
        a2 = sketch.modelToSketchSpace(offset_points[0])
        b2 = sketch.modelToSketchSpace(offset_points[1])
        sketch.sketchCurves.sketchLines.addByTwoPoints(a2, b2)

    elif kind == 'polyline':
        lines = sketch.sketchCurves.sketchLines
        verts = [sketch.modelToSketchSpace(p) for p in offset_points]
        first_line = None
        prev_line = None
        for i in range(len(verts) - 1):
            # Reuse the previous line's end point as this line's start so the
            # segments are truly joined (shared vertex), not just touching.
            start = prev_line.endSketchPoint if prev_line is not None else verts[i]
            ln = lines.addByTwoPoints(start, verts[i + 1])
            if first_line is None:
                first_line = ln
            prev_line = ln
        if info.get('closed') and first_line is not None and prev_line is not None \
                and len(verts) >= 3:
            lines.addByTwoPoints(prev_line.endSketchPoint, first_line.startSketchPoint)

    else:
        pts = adsk.core.ObjectCollection.create()
        for wp in offset_points:
            pts.add(sketch.modelToSketchSpace(wp))
        spline = sketch.sketchCurves.sketchFittedSplines.add(pts)
        # Best-effort close for closed inputs (circles, closed splines).
        if info.get('closed'):
            try:
                spline.isClosed = True
            except Exception:
                pass


def _create_result_sketch(results):
    """
    Create ONE new sketch on the root XY plane and draw every offset result into
    it (one or more curves), the way a normal offset produces all its copies in
    a single place.

    `results` is a list of (offset_points, info) tuples.
    Returns the created Sketch.
    """
    design = adsk.fusion.Design.cast(_app.activeProduct)
    if not design:
        raise ValueError('No active Fusion Design. Open a design and try again.')

    root = design.rootComponent
    sketch = root.sketches.add(root.xYConstructionPlane)
    sketch.name = RESULT_NAME

    # Defer recompute while we add geometry (faster, esp. at High quality or
    # with many selected curves).
    sketch.isComputeDeferred = True
    try:
        for offset_points, info in results:
            _add_offset_to_sketch(sketch, offset_points, info)
    finally:
        sketch.isComputeDeferred = False

    return sketch


def _curve_in_sketch_plane(curve):
    """
    True when a sketch curve lies in its parent sketch's plane (z == 0 in sketch
    space along its whole length). Fusion's native offset only works on in-plane
    geometry, so off-plane 3D sketch curves must take the custom path.
    """
    try:
        ev = curve.geometry.evaluator  # geometry is in SKETCH space
        ok, p0, p1 = ev.getParameterExtents()
        if not ok:
            return False
        for i in range(5):
            ok_pt, pt = ev.getPointAtParameter(p0 + (p1 - p0) * (i / 4.0))
            if not ok_pt or abs(pt.z) > 1e-4:
                return False
        return True
    except Exception:
        return False


def _native_direction_point(curve, distance, flip):
    """
    Build the sketch-space direction Point3D that tells Sketch.offset which side
    to offset on. In sketch space the plane is XY (normal +Z), so the in-plane
    normal to the curve is (+Z) x tangent = (-ty, tx, 0). Flip reverses the side.
    """
    try:
        ev = curve.geometry.evaluator
        ok, p0, p1 = ev.getParameterExtents()
        if not ok:
            return None
        t_mid = (p0 + p1) * 0.5
        ok_pt, pt = ev.getPointAtParameter(t_mid)
        ok_tan, tan = ev.getTangent(t_mid)
        if not (ok_pt and ok_tan):
            return None
        nx, ny = -tan.y, tan.x
        length = math.hypot(nx, ny)
        if length < 1e-9:
            return None
        step = (distance if distance > 1e-6 else 1.0) / length
        if flip:
            step = -step
        return adsk.core.Point3D.create(pt.x + nx * step, pt.y + ny * step, pt.z)
    except Exception:
        return None


def _try_native_sketch_offset(entities, distance, flip):
    """
    Offset in-plane sketch curves with Fusion's OWN Sketch.offset engine - the
    same code path as the interactive Offset tool. This gives true connected
    chains, real arcs/circles and proper mitred corners, far more robustly than
    any hand-rolled geometry.

    Returns the parent Sketch on success, or None to fall back to the custom 3D
    path when it does not apply: any selection that is not all sketch curves in
    ONE sketch lying in that sketch's plane (BRep edges, off-plane 3D sketch
    curves, curves spanning multiple sketches), or if the native call fails.
    """
    curves = []
    for entity in entities:
        sc = adsk.fusion.SketchCurve.cast(entity)
        if not sc:
            return None  # a BRep edge / non-sketch entity -> custom path
        curves.append(sc)
    if not curves:
        return None

    parent = curves[0].parentSketch
    if not parent:
        return None
    for sc in curves:
        if not _curve_in_sketch_plane(sc):
            return None  # off-plane 3D sketch curve -> Fusion can't, custom path

    direction_point = _native_direction_point(curves[0], distance, flip)
    if direction_point is None:
        return None

    objs = adsk.core.ObjectCollection.create()
    for sc in curves:
        objs.add(sc)

    try:
        parent.isComputeDeferred = True
        try:
            created = parent.offset(objs, direction_point, distance)
        finally:
            parent.isComputeDeferred = False
    except Exception as ex:
        # Curves spanning sketches, an unsupported set, or the retired call
        # misbehaving - hand off to the custom offset instead of failing.
        _log('Native Sketch.offset unavailable ({}); using custom offset.'.format(ex))
        return None

    if not created or created.count == 0:
        return None
    return parent


def _try_connected_line_offset(entities, distance, flip):
    """
    If 2+ selected entities are straight lines that join end-to-end into a single
    COPLANAR chain or loop, return (offset_vertices, info) for a CONNECTED,
    mitred offset - the way a normal offset keeps a polyline joined.

    Returns None (so the caller falls back to independent per-curve offsetting)
    when the selection is not a single coplanar straight-line chain: e.g. a lone
    curve, disconnected lines, any non-line entity, collinear-only lines (no
    plane/area), or a genuinely non-coplanar 3D chain (offset lines would be
    skew and never meet).
    """
    if len(entities) < 2:
        return None

    segments = []
    for entity in entities:
        seg = offset_core.get_line_segment(entity)
        if seg is None:
            return None  # at least one selection is not a straight line
        segments.append(seg)

    chain = offset_core.build_polyline_from_segments(segments)
    if chain is None:
        return None  # not one simple connected chain/loop
    vertices, is_closed = chain

    # Recover the common plane and require the chain to actually be coplanar.
    _, normal, max_dev = offset_core.best_fit_plane(vertices)
    if normal is None:
        return None  # all collinear -> no plane / no area to offset within
    diag = offset_core._bounding_diagonal(vertices)
    if max_dev > max(diag * 1e-4, 1e-6):
        return None  # non-coplanar 3D chain -> no single offset plane

    return offset_core.offset_connected_polyline(vertices, is_closed, normal, distance, flip)


def _try_connected_profile_offset(entities, distance, flip):
    """
    If 2+ selected curves form a single connected COPLANAR profile of straight
    lines and at least one ARC (e.g. a slot, an arc with two legs, a filleted
    corner), offset the whole profile as ONE connected result: every piece offset
    to the same side within the profile's plane, adjacent pieces trimmed/extended
    to meet. Drawn on the profile's own plane so it works tilted / in 3D too.

    Returns the created Sketch, or None when the selection is not such a profile
    (a lone curve, all straight lines, a full circle in the mix, a disconnected or
    non-coplanar set) so the caller falls back to the other paths.
    """
    if len(entities) < 2:
        return None

    segments = []
    has_arc = False
    for entity in entities:
        seg = offset_core.get_profile_segment(entity)
        if seg is None:
            return None  # a full circle / spline / unsupported entity in the set
        if seg['type'] == 'arc':
            has_arc = True
        segments.append(seg)
    if not has_arc:
        return None  # all straight lines -> _try_connected_line_offset handles it

    chain = offset_core.build_profile_chain(segments)
    if chain is None:
        return None  # not one simple connected chain / loop
    ordered, is_closed = chain

    pts = []
    for s in ordered:
        pts.append(s['a'])
        pts.append(s['b'])
        if s['type'] == 'arc':
            pts.append(s['mid'])
            pts.append(s['center'])
    _, normal, max_dev = offset_core.best_fit_plane(pts)
    if normal is None:
        return None
    diag = offset_core._bounding_diagonal(pts)
    if max_dev > max(diag * 1e-3, 1e-5):
        return None  # not a single coplanar profile

    _log('profile SRC normal=({:.4f},{:.4f},{:.4f}) dist={:.4f} flip={} closed={}'.format(
        normal.x, normal.y, normal.z, distance, flip, is_closed))
    for i, s in enumerate(ordered):
        if s['type'] == 'line':
            _log('  src#{} line a=({:.4f},{:.4f},{:.4f}) b=({:.4f},{:.4f},{:.4f})'.format(
                i, s['a'].x, s['a'].y, s['a'].z, s['b'].x, s['b'].y, s['b'].z))
        else:
            _log('  src#{} arc  a=({:.4f},{:.4f},{:.4f}) b=({:.4f},{:.4f},{:.4f}) '
                 'c=({:.4f},{:.4f},{:.4f}) r={:.4f} mid=({:.4f},{:.4f},{:.4f})'.format(
                     i, s['a'].x, s['a'].y, s['a'].z, s['b'].x, s['b'].y, s['b'].z,
                     s['center'].x, s['center'].y, s['center'].z, s['radius'],
                     s['mid'].x, s['mid'].y, s['mid'].z))

    result = offset_core.offset_connected_profile(ordered, is_closed, normal, distance, flip)
    if result is None:
        return None  # an inward offset would collapse an arc
    prims, info = result
    return _create_profile_sketch(ordered, prims, info)


def _create_profile_sketch(ordered, prims, info):
    """
    Create a new sketch on the profile's own plane (a construction plane built
    through one of its arcs) and draw the connected offset primitives into it.
    Returns the Sketch, or None if it could not be hosted.
    """
    design = adsk.fusion.Design.cast(_app.activeProduct)
    root = design.rootComponent if design else None
    if root is None:
        return None

    plane = None
    for s in ordered:
        if s['type'] == 'arc':
            src_arc = adsk.fusion.SketchArc.cast(s.get('entity'))
            if src_arc:
                plane = _construction_plane_through_arc(root, src_arc)
                if plane is not None:
                    break
    if plane is None:
        return None

    sketch = root.sketches.add(plane)
    try:
        sketch.name = RESULT_NAME
    except Exception:
        pass

    created_any = False
    sketch.isComputeDeferred = True
    try:
        created_any = _draw_connected_prims(sketch, prims, info)
    finally:
        sketch.isComputeDeferred = False

    if not created_any:
        ref = None
        try:
            ref = sketch.referencePlane
        except Exception:
            ref = None
        try:
            sketch.deleteMe()
        except Exception:
            pass
        try:
            if ref:
                ref.deleteMe()
        except Exception:
            pass
        return None
    return sketch


def _nearer_sketch_point(sp_a, sp_b, target):
    """
    Return whichever of two SketchPoints sits closer to `target` (a Point3D in the
    same sketch space). Fusion stores arcs counter-clockwise and may swap an arc's
    start/end points, so the forward end of a drawn arc must be found by location,
    not by assuming it is endSketchPoint.
    """
    try:
        return sp_a if sp_a.geometry.distanceTo(target) <= sp_b.geometry.distanceTo(target) else sp_b
    except Exception:
        return sp_b


def _draw_connected_prims(sketch, prims, info):
    """
    Draw the connected offset primitives (lines and arcs).

    Each segment is drawn at its OWN exact coordinates (start a, end b, and for an
    arc the evaluated mid), NOT by chaining off the previous segment's end point.
    The geometry is already pre-trimmed so consecutive pieces meet at a 0 gap, so
    drawing each piece independently both reproduces the correct shape and makes a
    wrong/diagonal segment impossible (it sidesteps Fusion's CCW arc start/end
    swap completely). Touching endpoints are then welded with coincidence
    constraints so the profile is a genuinely connected chain / loop. Arcs keep
    their own centre point. Returns True if any curve was created.
    """
    lines = sketch.sketchCurves.sketchLines
    arcs = sketch.sketchCurves.sketchArcs
    constraints = sketch.geometricConstraints

    drawn = []   # per prim: (point_at_a, point_at_b) | None
    for idx, o in enumerate(prims):
        a_s = sketch.modelToSketchSpace(o['a'])
        b_s = sketch.modelToSketchSpace(o['b'])
        _log('profile prim #{i}: {t} a=({ax:.3f},{ay:.3f},{az:.3f}) '
             'b=({bx:.3f},{by:.3f},{bz:.3f})'.format(
                 i=idx, t=o['type'], ax=o['a'].x, ay=o['a'].y, az=o['a'].z,
                 bx=o['b'].x, by=o['b'].y, bz=o['b'].z))
        if o['type'] == 'line':
            curve = lines.addByTwoPoints(a_s, b_s)
        else:  # arc - through start, mid, end (unambiguous; the mid pins the sweep)
            mid_s = sketch.modelToSketchSpace(o['mid'])
            curve = arcs.addByThreePoints(a_s, mid_s, b_s)
        if curve is None:
            drawn.append(None)
            continue
        # Identify each end by LOCATION (robust to any start/end swap).
        pt_a = _nearer_sketch_point(curve.startSketchPoint, curve.endSketchPoint, a_s)
        pt_b = _nearer_sketch_point(curve.startSketchPoint, curve.endSketchPoint, b_s)
        drawn.append((pt_a, pt_b))

    if not any(d is not None for d in drawn):
        return False

    # Weld each segment's end to the next segment's start (plus the wrap-around for
    # a closed loop). Best-effort: a failed weld never aborts the others.
    n = len(prims)
    seams = n if info.get('closed') else n - 1
    for j in range(seams):
        cur = drawn[j]
        nxt = drawn[(j + 1) % n]
        if cur is None or nxt is None:
            continue
        try:
            constraints.addCoincident(cur[1], nxt[0])  # this.end <-> next.start
        except Exception:
            pass

    return True


def _build(inputs):
    """
    Full pipeline used by both preview and execute: read -> compute -> create.

    If 2+ joined coplanar straight lines are selected, they are offset as ONE
    connected (mitred) polyline. Otherwise every selected curve / edge is offset
    independently into a single result sketch; a failure on one selection is
    logged and skipped so the rest still succeed, and only when nothing at all
    can be offset is an error raised.

    Returns the created Sketch, or None if inputs are not ready.
    """
    params = _read_inputs(inputs)
    if params is None:
        return None

    distance = params['distance']
    flip = params['flip']
    samples = params['samples']
    entities = params['entities']

    # Curves carrying a radius "R" (arcs / full circles) must become TRUE
    # concentric offsets with their own centre point, rebuilt from
    # center + start + end. Fusion's native Sketch.offset would otherwise
    # intercept any in-plane arc/circle and rebuild it its own way. So when EVERY
    # selected entity is such an arc/circle, skip the native and connected-line
    # shortcuts and go straight to the per-entity concentric path below. Mixed
    # selections (e.g. a slot's lines + arcs) still use the native engine so
    # connected chains stay joined.
    all_arcs = bool(entities) and all(_will_offset_as_true_arc(e) for e in entities)

    if not all_arcs:
        # Best path: in-plane sketch curves -> Fusion's OWN native offset engine
        # (the real Offset tool). Handles chains, arcs, circles and corners
        # exactly like the UI. Only the cases Fusion cannot do (off-plane 3D
        # sketch curves, BRep edges) fall through to the custom geometry below.
        native = _try_native_sketch_offset(entities, distance, flip)
        if native is not None:
            _log('Used Fusion native Sketch.offset on {n} curve(s) in sketch "{name}".'
                 .format(n=len(entities), name=native.name))
            return native

        # Custom 3D path: connected offset of a joined coplanar line chain.
        connected = _try_connected_line_offset(entities, distance, flip)
        if connected is not None:
            offset_points, info = connected
            _log('Connected offset: closed={closed}, vertices={n}, reference={reference}'
                 .format(n=len(offset_points), **info))
            return _create_result_sketch([(offset_points, info)])

    # Connected coplanar profile of lines + arcs (any orientation, incl. tilted /
    # 3D): offset the whole thing as ONE joined, trimmed result on its own plane.
    # This keeps an arc and its legs connected instead of flying apart.
    profile = _try_connected_profile_offset(entities, distance, flip)
    if profile is not None:
        _log('Connected profile offset drawn on {n} curve(s).'.format(n=len(entities)))
        return profile

    # Fallback path: offset each selected entity independently. Arcs / circles
    # become TRUE concentric arcs / circles (their own plane); everything else
    # becomes lines / splines collected into one shared result sketch.
    design = adsk.fusion.Design.cast(_app.activeProduct)
    if not design:
        raise ValueError('No active Fusion Design. Open a design and try again.')
    root = design.rootComponent

    point_results = []   # (offset_points, info) -> shared sketch
    arc_jobs = []        # (arc_offset, source_entity) -> new centre point, same spot
    errors = []

    for idx, entity in enumerate(entities):
        try:
            category, payload = _compute_offset_for_entity(entity, distance, flip, samples)
            if category == 'arc':
                arc_offset, _ = payload
                arc_jobs.append(payload)
                _log('Offset #{i}: true concentric {k} (R {r:.4g} -> {nr:.4g})'.format(
                    i=idx + 1, k=arc_offset['kind'],
                    r=arc_offset['radius'], nr=arc_offset['newRadius']))
            else:
                offset_points, info = payload
                if not offset_points or len(offset_points) < 2:
                    raise ValueError('no offset geometry generated')
                point_results.append((offset_points, info))
                _log('Offset #{i}: kind={kind}, reference={reference}, closed={closed}, '
                     'points={n}'.format(i=idx + 1, n=len(offset_points), **info))
        except Exception as ex:
            errors.append('selection #{i}: {msg}'.format(i=idx + 1, msg=ex))
            _log('Offset #{i} failed: {msg}'.format(i=idx + 1, msg=ex))

    last_sketch = None

    # Build the true concentric arcs / circles first. Any that cannot be hosted as
    # a real arc (an exact-semicircle tilted arc, a tilted circle, a BRep edge)
    # fall back to a spline added to the shared result sketch built afterwards.
    for arc_offset, source_entity in arc_jobs:
        sketch = None
        try:
            sketch = _create_arc_circle_on_source_center(source_entity, arc_offset)
        except Exception as ex:
            # Fusion rejected an otherwise-hostable arc (e.g. a degenerate sweep on
            # the construction plane). Don't drop the selection - degrade to the
            # spline path it used before, exactly like the "returns None" case.
            _log('True {} offset rejected ({}); falling back to spline.'
                 .format(arc_offset['kind'], ex))
        if sketch is not None:
            last_sketch = sketch
            continue
        try:
            pts, info = _compute_offset_points(source_entity, distance, flip, samples)
            point_results.append((pts, info))
            _log('Offset: true arc unavailable -> spline ({} points).'.format(len(pts)))
        except Exception as ex:
            errors.append('creating {} offset: {}'.format(arc_offset['kind'], ex))
            _log('Failed to create {} offset: {}'.format(arc_offset['kind'], ex))

    if point_results:
        try:
            sketch = _create_result_sketch(point_results)
            if sketch is not None:
                last_sketch = sketch
        except Exception as ex:
            errors.append('creating line/spline result: {}'.format(ex))
            _log('Failed to create line/spline result: {}'.format(ex))

    if last_sketch is None:
        raise ValueError(
            'No offset geometry could be generated for the selection(s).\n  - '
            + '\n  - '.join(errors))

    if errors:
        _log('{n} selection(s) skipped:\n  - {skipped}'.format(
            n=len(errors), skipped='\n  - '.join(errors)))

    return last_sketch


# ============================================================================
#  Event handlers
# ============================================================================

class CommandExecuteHandler(adsk.core.CommandEventHandler):
    """OK pressed -> create the final, clean geometry."""

    def notify(self, args):
        try:
            event_args = adsk.core.CommandEventArgs.cast(args)
            sketch = _build(event_args.command.commandInputs)
            if sketch is None:
                _show_error('Please select a curve or edge and a valid distance.')
        except ValueError as ve:
            _show_error(str(ve))
        except Exception:
            _show_error('Unexpected error while creating the 3D offset.')


class CommandPreviewHandler(adsk.core.CommandEventHandler):
    """
    Fired automatically whenever an input changes.  Geometry created here is
    rolled back by Fusion before the next preview / before execute / on cancel,
    so we simply rebuild from scratch each time.  isValidResult stays False so
    that OK runs execute() and produces a single clean final result.
    """

    def notify(self, args):
        try:
            event_args = adsk.core.CommandEventArgs.cast(args)
            sketch = _build(event_args.command.commandInputs)
            # Leave isValidResult = False -> execute() will recreate cleanly.
            if sketch is None:
                _log('Preview skipped: inputs not ready.')
        except ValueError as ve:
            # Expected, recoverable validation issues - log quietly, no popup
            # spam during interactive editing.
            _log('Preview not available: {}'.format(ve))
        except Exception:
            _log('Preview error:\n{}'.format(traceback.format_exc()))


class CommandInputChangedHandler(adsk.core.InputChangedEventHandler):
    """Lightweight hook - Fusion already re-fires executePreview on changes."""

    def notify(self, args):
        try:
            changed = adsk.core.InputChangedEventArgs.cast(args)
            _log('Input changed: {}'.format(changed.input.id))
        except Exception:
            _log('inputChanged error:\n{}'.format(traceback.format_exc()))


class CommandValidateInputsHandler(adsk.core.ValidateInputsEventHandler):
    """Enable OK only when at least one entity is selected and distance > 0."""

    def notify(self, args):
        val_args = None
        try:
            val_args = adsk.core.ValidateInputsEventArgs.cast(args)
            inputs = val_args.inputs
            sel_in = adsk.core.SelectionCommandInput.cast(inputs.itemById(IN_SELECTION))
            dist_in = adsk.core.ValueCommandInput.cast(inputs.itemById(IN_DISTANCE))
            ok = bool(sel_in and dist_in
                      and sel_in.selectionCount >= 1
                      and dist_in.value is not None
                      and dist_in.value > offset_core.EPS)
            val_args.areInputsValid = ok
        except Exception:
            if val_args is not None:
                val_args.areInputsValid = False
            _log('validateInputs error:\n{}'.format(traceback.format_exc()))


class CommandDestroyHandler(adsk.core.CommandEventHandler):
    """Command terminated (OK / Cancel) - nothing to clean up explicitly."""

    def notify(self, args):
        try:
            _log('Command destroyed.')
        except Exception:
            pass


class CommandCreatedHandler(adsk.core.CommandCreatedEventHandler):
    """Build the command dialog and wire up the rest of the handlers."""

    def notify(self, args):
        try:
            created = adsk.core.CommandCreatedEventArgs.cast(args)
            cmd = created.command
            cmd.isExecutedWhenPreEmpted = False
            inputs = cmd.commandInputs

            # --- Selection: one or more curves / edges ---
            sel_in = inputs.addSelectionInput(
                IN_SELECTION,
                'Curves / Edges',
                'Select one or more lines, curves, sketch curves, 3D sketch curves, or edges')
            sel_in.addSelectionFilter('SketchCurves')  # lines, arcs, circles, splines
            sel_in.addSelectionFilter('Edges')         # BRep edges (linear & curved)
            sel_in.setSelectionLimits(1, 0)            # minimum 1, maximum 0 == unlimited

            # --- Offset distance (default 1 mm) ---
            inputs.addValueInput(
                IN_DISTANCE,
                'Offset Distance',
                'mm',
                adsk.core.ValueInput.createByReal(0.1))  # 0.1 cm == 1 mm internal

            # --- Flip direction ---
            inputs.addBoolValueInput(IN_FLIP, 'Flip Direction', True, '', False)

            # --- Sampling quality: type the number of points sampled along
            #     curved / spline offsets. Arcs and circles are exact and ignore
            #     it. (min 4, max 2000, default 48) ---
            quality = inputs.addIntegerSpinnerCommandInput(
                IN_QUALITY, 'Sampling Quality', 4, 2000, 1, _DEFAULT_SAMPLES)
            quality.tooltip = 'Number of points sampled along curved / spline offsets.'
            quality.tooltipDescription = (
                'Higher = smoother, more accurate spline offsets but slower. '
                'Arcs and circles are exact and ignore this value.')

            # --- Wire up handlers (and keep them alive) ---
            on_execute = CommandExecuteHandler()
            cmd.execute.add(on_execute)
            _handlers.append(on_execute)

            on_preview = CommandPreviewHandler()
            cmd.executePreview.add(on_preview)
            _handlers.append(on_preview)

            on_changed = CommandInputChangedHandler()
            cmd.inputChanged.add(on_changed)
            _handlers.append(on_changed)

            on_validate = CommandValidateInputsHandler()
            cmd.validateInputs.add(on_validate)
            _handlers.append(on_validate)

            on_destroy = CommandDestroyHandler()
            cmd.destroy.add(on_destroy)
            _handlers.append(on_destroy)

            _log('Command created.')
        except Exception:
            _show_error('Failed to create the 3D Offset command dialog.')


# ============================================================================
#  Add-in entry points
# ============================================================================

def run(context):
    global _app, _ui
    try:
        _app = adsk.core.Application.get()
        _ui = _app.userInterface

        # Re-create the command definition cleanly (handles reload during dev).
        existing = _ui.commandDefinitions.itemById(CMD_ID)
        if existing:
            existing.deleteMe()

        # Use the icon folder only if it actually contains the PNGs, otherwise
        # fall back to a definition without a custom resource folder so the
        # add-in still loads.
        resource_folder = ICON_FOLDER if _icons_present() else ''
        cmd_def = _ui.commandDefinitions.addButtonDefinition(
            CMD_ID, CMD_NAME, CMD_TOOLTIP, resource_folder)

        # Larger tool-clip image shown in the command's hover tooltip (a 300px
        # PNG). Best-effort: a missing file just leaves the text-only tooltip.
        toolclip = os.path.join(_THIS_DIR, 'resources', 'toolclip.png')
        if os.path.isfile(toolclip):
            try:
                cmd_def.toolClipFilename = toolclip
            except Exception:
                _log('Could not set tool clip image.')

        on_created = CommandCreatedHandler()
        cmd_def.commandCreated.add(on_created)
        _handlers.append(on_created)

        # Add the button to the SOLID > CREATE panel.
        panel = _ui.allToolbarPanels.itemById(PANEL_ID)
        if panel:
            existing_ctrl = panel.controls.itemById(CMD_ID)
            if existing_ctrl:
                existing_ctrl.deleteMe()
            control = panel.controls.addCommand(cmd_def)
            control.isPromoted = True            # show directly on the panel
            control.isPromotedByDefault = True
        else:
            _log('Panel "{}" not found; command is still available via search.'.format(PANEL_ID))

        _log('Add-in started. Tool "{}" added to panel "{}".'.format(CMD_NAME, PANEL_ID))
    except Exception:
        _show_error('Failed to start the 3D Offset add-in.')


def stop(context):
    global _app, _ui, _handlers
    try:
        if not _ui:
            _ui = adsk.core.Application.get().userInterface

        # Remove the toolbar control.
        panel = _ui.allToolbarPanels.itemById(PANEL_ID)
        if panel:
            control = panel.controls.itemById(CMD_ID)
            if control:
                control.deleteMe()

        # Remove the command definition.
        cmd_def = _ui.commandDefinitions.itemById(CMD_ID)
        if cmd_def:
            cmd_def.deleteMe()

        _handlers = []
        _log('Add-in stopped and cleaned up.')
    except Exception:
        _show_error('Failed to stop the 3D Offset add-in cleanly.')


def _icons_present():
    """True when at least the 16/32 px icons exist in the resource folder."""
    try:
        return (os.path.isfile(os.path.join(ICON_FOLDER, '16x16.png'))
                and os.path.isfile(os.path.join(ICON_FOLDER, '32x32.png')))
    except Exception:
        return False
