# jamesjp thailand — 3D Offset (Fusion 360 add-in) — Code Map

A Fusion 360 add-in that offsets selected curves/edges **without ever asking the user to pick a
plane**. It solves the offset direction automatically and works on **3D-sketch geometry that is not
on the base sketch plane** (the whole reason it exists). Two files do the work: a thin Fusion
command/UI/drawing layer, and a pure-geometry core with no Fusion state.

- **`jamesjp_thailand_3d_offset.py`** (~1230 lines) — the Fusion command: UI, event handlers,
  dispatch (`_build`), and all the code that turns world-space points into real sketch geometry.
- **`offset_core.py`** (~1250 lines) — pure geometry in WORLD space (Vector3D/Point3D math). **No**
  event handlers, **no** global state, so Fusion can `importlib.reload()` it during development.

Button lives in **SOLID → CREATE** (`SolidCreatePanel`). Command id `jamesjp_thailand_3d_offset_cmd`.

## Folder layout

```
jamesjp_thailand_3d_offset/
├─ jamesjp_thailand_3d_offset.py   main add-in (command, UI, dispatch, drawing)
├─ offset_core.py                  pure-geometry core (world-space, reloadable)
├─ jamesjp_thailand_3d_offset.manifest   runOnStartup=true, id, icon
├─ AddInIcon.svg                   add-in icon (manifest iconFilename)
├─ install.bat / uninstall.bat     portable per-user installer (copies to %APPDATA% AddIns)
├─ resources/
│  ├─ 3d_offset/{16x16,32x32,64x64}.png   command button icons (ICON_FOLDER)
│  ├─ toolclip.png                 300×300 hover-tooltip image (cmd_def.toolClipFilename)
│  └─ make_icons.py                icon generator
├─ README.md · CODEMAP.md          this map
└─ __pycache__/                    (ignored; install.bat skips it)
```

## Command inputs (`CommandCreatedHandler`)

| id | input | notes |
|----|-------|-------|
| `selection` | Curves / Edges | filters `SketchCurves` + `Edges`, min 1, unlimited |
| `distance`  | Offset Distance | default 0.1 cm = 1 mm (internal units are **cm**) |
| `flip`      | Flip Direction | toggles which side the offset goes |
| `quality`   | Sampling Quality | **IntegerSpinner** (4–2000, default 48) = #points sampled for curved/spline offsets; arcs & circles are exact and ignore it |

## The dispatch: `_build(inputs)` (shared by preview + execute)

Order matters — first match wins:

1. **`all_arcs` gate** — `all(_will_offset_as_true_arc(e))`. If **every** selected entity is an
   arc/circle that can become a true concentric offset, **skip** native + connected-line shortcuts
   (so an in-plane arc isn't intercepted by Fusion's own offset and rebuilt its way).
2. If **not** all arcs:
   - **`_try_native_sketch_offset`** — Fusion's OWN `Sketch.offset` for **in-plane** sketch curves
     (real chains/arcs/corners). Returns None for off-plane 3D curves / BRep edges.
   - **`_try_connected_line_offset`** — a joined **coplanar straight-line** chain → one mitred
     connected polyline (`offset_core.offset_connected_polyline`).
3. **`_try_connected_profile_offset`** — a joined **coplanar profile of lines + arcs** (≥1 arc) →
   ONE connected, trimmed offset drawn on the profile's own plane (works tilted/3D). **This is the
   "slot / filleted-corner / rounded-rectangle" path.**
4. **Per-entity fallback** — each entity independently: arcs/circles → **true concentric**
   (`_create_arc_circle_on_source_center`); everything else → lines/splines into one shared result
   sketch. A true-arc that can't be hosted falls back to a spline (never silently dropped).

## True concentric arc / circle (the "click R, get R" feature)

Goal: offsetting an arc/circle yields a **real arc/circle with its own new centre point**, so the
**Dimension tool shows R**, not a linear distance.

- **`_arc_concentric_ok(entity, arc)`** — true for an in-plane sketch arc/circle (drawn in its own
  sketch) OR a tilted/3D sketch arc/circle (hosted on a construction plane). BRep edges → False.
- **`_concentric_target_sketch`** — returns `(sketch, is_new)`: the curve's **parent sketch** when
  coplanar; else a **new sketch on a construction plane** built on the curve's own plane.
  - **`_construction_plane_through_arc`** — `setByThreePoints(start, center, end)` of the arc.
  - **`_construction_plane_through_circle`** — a circle exposes only its centre, so it adds **two
    helper sketch points on the circle** + the centre for `setByThreePoints` (these helpers + the
    plane persist; parametric mode forbids a Point3D-based plane).
- **`_create_arc_circle_on_source_center`** — adds a fresh centre `SketchPoint`, then
  `addByCenterRadius` (circle) or `addByCenterStartSweep` (arc). Sweep from **`_signed_sweep`**
  (signed CCW angle via the evaluated mid point — orientation-independent, verified for reflex arcs
  and the 0/2π seam).

## Connected mixed profile (lines + arcs) — `offset_core` + drawing

- **`get_profile_segment` / `build_profile_chain`** — extract line/arc segments and weld endpoints
  into ONE ordered, oriented chain (open or closed); pick-order-independent.
- **`offset_connected_profile`** — offset every segment to the SAME side in the common plane (lines
  shift `cross(normal,tangent)·d`; arcs go `R ∓ d` by travel sense), then **trim each junction** to
  the intersection of the two adjacent offset curves (`line_intersection_coplanar`,
  `line_circle_intersection`, `circle_circle_intersection`). Returns primitive lines/arcs that meet
  at a **0 gap** (numerically verified flat/tilted/corner/shuffled).
- **`_draw_connected_prims`** — draws each primitive **independently at its exact coordinates**
  (line `addByTwoPoints(a,b)`, arc `addByThreePoints(a,mid,b)`), then welds touching endpoints with
  **coincidence constraints**. Independent drawing is deliberate — it sidesteps the CCW arc
  start/end swap (see gotchas) that otherwise drew a wrong diagonal segment.

## `offset_core.py` map (pure geometry, world space)

- Vector/point helpers; `get_world_curve` (sketch curve **or** BRep edge → world evaluator);
  `sample_curve` (arc-length even sampling); `best_fit_plane`; `classify_curve` (line/planar/nonplanar).
- Single straight line: deterministic reference-vector priority chain (`reference_candidates` →
  parent-sketch normal, face normal, active sketch, camera-up, world Z/X/Y) → `offset_straight_line`.
- `offset_planar_curve`; `offset_nonplanar_curve` (rotation-minimizing / double-reflection frame).
- Connected straight-line chain: `build_polyline_from_segments` → `offset_connected_polyline` (mitred).
- Arc/circle: `get_arc_circle_params`, `offset_arc_circle` (R ± d, collapse-guarded).
- Connected mixed profile: `get_profile_segment`, `build_profile_chain`, `offset_connected_profile`,
  intersection + `rotate_about_axis` helpers, `is_coplanar_with_sketch`.

## Conventions / gotchas (Fusion API, hard-won)

- **Internal units are cm.** `modelToSketchSpace` is rigid (length-preserving), so radii/distances
  carry through unchanged.
- **Arcs are stored CCW → Fusion may SWAP an arc's start/end points.** Never trust
  `arc.endSketchPoint` to be the "forward" end — find endpoints **by location**
  (`_nearer_sketch_point`), or (better) draw each segment independently from its own coordinates.
  This swap was the root cause of the "diagonal line" bug.
- **`setByPlane(Plane)` and `setByPoint(Point3D)` only work in DIRECT-edit mode** — they FAIL in
  parametric mode. For parametric construction planes use **`setByThreePoints`** with real
  SketchPoint/ConstructionPoint/BRepVertex entities (fails if the 3 are collinear — e.g. an exact
  semicircle → falls back to spline).
- **`addByCenterRadius` / `addByCenterStartSweep` / `addByThreePoints` return None on failure** (they
  do NOT raise) — always check.
- Native `Sketch.offset` only works for **in-plane** sketch curves; off-plane 3D needs the
  construction-plane path. `_curve_in_sketch_plane` is the in-plane test.
- **Tooltips are 300 px wide** → toolclip PNG is 300×300, set via `cmd_def.toolClipFilename`.
- Fusion holds only **weak refs** to event handlers — keep them in the module-level `_handlers` list
  or they're GC'd and the command silently dies.
- **`_log()`** writes to the **Text Commands** palette (open with **Ctrl+Alt+C**) — the prime
  debugging channel. (A verbose `profile SRC` / `profile prim #` trace is currently left in the
  profile path; safe to strip once stable.)

## Dev / install workflow

- **Source of truth:** `C:\360\add-in\jamesjp_thailand_3d_offset\`.
- **Fusion loads from** `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\jamesjp_thailand_3d_offset\`
  — a SEPARATE copy. Editing the source does nothing until you **copy the files over** and clear
  `__pycache__`. `install.bat` does exactly this copy (portable, per-user, no admin).
- **Python add-ins do NOT hot-reload.** After copying, reload in Fusion: **Shift+S → Add-Ins tab →
  3D Offset → Stop → Run** (or restart Fusion). `manifest.runOnStartup=true` auto-loads on startup.
- **Verification without Fusion:** the pure geometry in `offset_core.py` is unit-testable with a tiny
  mock `adsk.core` (Vector3D/Point3D shim) — used to prove junctions connect to a 0 gap, sweeps land
  on the right endpoint, etc.
