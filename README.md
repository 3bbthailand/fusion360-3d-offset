# jamesjp thailand — 3D Offset

A Fusion 360 add-in that creates a **3D offset** of selected lines, curves, arcs,
circles, connected profiles, 3D-sketch curves, or BRep edges — **without ever
asking you to pick a plane**. It solves the offset direction automatically and
works on geometry that is **not on the base sketch plane** (true 3D sketches),
which Fusion's built-in Offset cannot do.

<p align="center">
  <img src="docs/a.png" width="46%" alt="A profile drawn on a plane tilted in 3D (source)">
  &nbsp;&nbsp;
  <img src="docs/b.png" width="46%" alt="The connected 3D offset of that profile">
</p>
<p align="center"><em>A profile on a plane tilted anywhere in 3D (left) and its clean
connected offset (right) — arcs stay arcs, corners stay joined, and no plane
selection is ever required.</em></p>

You never have to select a plane. The add-in solves the offset direction
**automatically** — even for a single straight line, which mathematically has
infinitely many offset planes. Instead of stopping with *"a single line has
infinite offset planes"*, this tool uses a deterministic reference-vector
priority chain to pick one sensible, repeatable answer.

- **Add-in / branding:** jamesjp thailand
- **Tool name:** 3D Offset
- **Project:** `jamesjp_thailand_3d_offset`
- **API:** Python, `adsk.core` + `adsk.fusion`

---

## Folder structure

```
jamesjp_thailand_3d_offset/
├── jamesjp_thailand_3d_offset.manifest   # add-in manifest (JSON)
├── jamesjp_thailand_3d_offset.py         # main add-in (command UI + lifecycle)
├── offset_core.py                        # geometry math helper module
├── AddInIcon.svg                         # manifest dialog icon (iconFilename)
├── README.md
└── resources/
    ├── make_icons.py                     # regenerates the icons (optional)
    └── 3d_offset/                        # toolbar button icons (resourceFolder)
        ├── 16x16.png
        ├── 32x32.png
        └── 64x64.png
```

---

## Installation

### Option A — run `install.bat` (Windows, easiest)

Double-click **`install.bat`**. It copies the add-in into your Fusion **AddIns**
folder for the current user (no admin rights needed), then tells you to **Run** it
from Fusion's Add-Ins dialog. Portable: copy this whole folder to any PC / user
and run it there. `uninstall.bat` removes it (with a confirmation).

### Option B — copy into the Fusion add-ins folder

1. Copy the whole `jamesjp_thailand_3d_offset` folder into your Fusion 360
   **Add-Ins** folder:
   - **Windows:**
     `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\`
   - **macOS:**
     `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/`
2. Start (or restart) Fusion 360.
3. Open **Utilities → Add-Ins → Scripts and Add-Ins** (or press **Shift+S**).
4. Go to the **Add-Ins** tab, select **jamesjp_thailand_3d_offset**, and click
   **Run**. Tick **Run on Startup** if you want it loaded automatically.

> The folder name, the `.manifest` file name, and the `.py` file name must all
> match (`jamesjp_thailand_3d_offset`). Keep them together.

### Option C — load from anywhere

In **Scripts and Add-Ins → Add-Ins**, click the green **+** and browse to the
`jamesjp_thailand_3d_offset` folder, then **Run**.

---

## How to run

After running the add-in, a **3D Offset** button appears on the **SOLID → CREATE**
panel in the Design workspace (it is promoted, so it shows directly on the
panel). You can also find it by name with the **Search** (`S`) shortcut.

---

## How to use 3D Offset

1. Click **3D Offset** on the SOLID → CREATE panel.
2. **Select one or more** entities (like a normal offset — each one is offset
   independently into the same result sketch). Supported:
   - `SketchLine`
   - `SketchArc`
   - `SketchCircle`
   - `SketchFittedSpline`
   - `SketchFixedSpline`
   - `BRepEdge` (straight or curved)
   - any selectable sketch curve / edge that the Fusion API can evaluate
3. Set the **Offset Distance** (default **1 mm**).
4. Optionally tick **Flip Direction** to offset to the other side.
5. Set **Sampling Quality** — the number of points sampled along curved / spline
   offsets (type any value, **4–2000**, default **48**). Arcs and circles are
   offset exactly and ignore this value.
6. A live **preview** updates as you change distance, flip, or quality.
7. Click **OK**. A new sketch named **“jamesjp thailand - 3D Offset Result”** is
   created containing the offset geometry.

---

## Two offset engines (how the work is split)

The add-in routes every selection to the best available engine:

1. **In-plane sketch curves → Fusion's own native `Sketch.offset`** (the exact
   engine behind the interactive **Offset** tool). When everything you select is
   sketch curves that lie in **one sketch's plane**, the offset is produced by
   Fusion itself — so chains stay connected, arcs stay arcs, circles stay
   circles, and corners are mitred, identical to the normal Offset command. This
   is the most robust path and is used whenever it can be.
2. **Everything Fusion's offset cannot do → the custom 3D engine** (below). This
   covers exactly the cases the native tool fails on, which is *why this add-in
   exists*: sketch geometry **not on the sketch plane** (true 3D sketch curves)
   and **BRep edges**. Autodesk's own documentation confirms the native Offset
   cannot handle off-plane 3D sketch geometry, so these use the deterministic
   math described below.

The sections that follow describe the **custom 3D engine** used for case 2.

## How the single-line offset is solved automatically

A single straight line has start point **A** and end point **B**:

```
lineDir = normalize(B - A)
```

The tool then chooses a **reference vector** using this deterministic priority
(the first one that produces a valid result wins):

1. **SketchLine** → its parent sketch's plane normal.
2. **Sketch built on a construction plane** → that plane's normal (this is the
   same value as (1): a sketch's normal already encodes whichever plane it was
   created on).
3. **BRepEdge on a planar face** → that planar face's normal.
4. **BRepEdge on a curved face** (cylinder / cone / freeform) → the face normal
   evaluated near the edge midpoint.
5. **Active sketch** being edited → its plane normal.
6. **Viewport camera up vector**.
7. **World Z axis.**
8. If the line is (nearly) parallel to world Z → **world X axis**.
9. Final fallback → **world Y axis**.

The offset direction is the cross product:

```
offsetDir = normalize(cross(referenceNormal, lineDir))
```

If `offsetDir` is degenerate (the reference vector is parallel to the line, so
the cross product collapses), the tool automatically falls through to the next
reference in the list. Because the world X/Y/Z axes cannot all be parallel to a
single line, a valid direction is **always** found.

If **Flip Direction** is enabled:

```
offsetDir = -offsetDir
```

Finally:

```
A2 = A + offsetDir * offsetDistance
B2 = B + offsetDir * offsetDistance
```

and a new line is created from **A2** to **B2**. The tool never asks you to
select a plane and never fails just because you selected a single line.

### Planar curves (including planes tilted anywhere in 3D)

> This is the key case the add-in exists for. Fusion's built-in Offset only
> works on geometry lying in the *active* sketch plane. A planar curve drawn in
> **3D space at an angle** — i.e. **not coplanar** with its sketch's base plane —
> is handled correctly here.

- The curve's **true plane** is found by a robust **best-fit** of the sampled
  3D points (a determinant-based fit — no NumPy required), so the offset is
  computed in the curve's *own* plane regardless of which sketch plane it was
  started on.
- Only when the curve genuinely lies in its parent sketch plane is the exact
  sketch-plane normal substituted (purely for numerical precision); a tilted /
  off-plane curve keeps its best-fit normal.
- Each sampled point is moved along its **in-plane normal**
  (`cross(planeNormal, tangent)`), giving a true parallel-curve offset, which is
  then rebuilt as a fitted spline.

### Non-planar 3D curves

- The curve is sampled, and a **rotation-minimising frame** (the *double
  reflection* method, Wang et al. 2008) is propagated along it. This is a
  parallel-transport frame that avoids the violent twisting of a raw Frenet
  frame.
- Each sample is offset along its local frame normal, and a **3D fitted spline**
  is created through the offset points.

### Arcs & circles — true concentric offset (its own centre point, dimensionable as R)

A curve that has a **radius** (an arc or a full circle) is **not** point-sampled
and rebuilt as a spline — that would only *approximate* the offset. Instead it is
offset as a **true concentric** arc/circle, **so you can dimension it as a radius
(R)** with the Dimension tool, not a linear distance:

- Only the radius changes: `newR = R + distance` (tick **Flip Direction** for
  `R − distance`, the smaller side). An inward offset that would collapse the
  curve (`newR ≤ 0`) is reported instead of producing junk.
- The result gets its **own new centre point** at the original centre (an
  independent copy — moving one centre does not move the other). An **arc** keeps
  its angular sweep, rebuilt as a genuine arc from the evaluated mid point (no
  sweep-direction ambiguity); a **circle** is rebuilt with `addByCenterRadius`.
- It is drawn on the curve's **own plane**: an in-plane arc/circle goes straight
  into its parent sketch; a **tilted / 3D-sketch** arc/circle is hosted on a
  **construction plane** built on its own plane (for a circle, two helper points
  on it give the plane its three points). Either way the result is a real
  arc/circle, never a spline.
- Only a **BRep circular edge** (no parent sketch) or an exact-semicircle tilted
  arc (whose three plane points are collinear) falls back to a spline offset.

### Connected profiles — lines **and** arcs (chains & loops)

When you select **two or more curves that join end-to-end** (in any order) and
lie in a **common plane**, they are offset as **one connected profile**, just
like a normal offset — not as loose, disconnected parallel copies. This works for
pure straight-line chains **and** for mixed **line + arc** profiles (slots,
filleted corners, rounded rectangles), in any orientation including tilted / 3D:

- The selected segments are welded by their shared endpoints into a single
  ordered chain (or closed loop). If they don't form one simple chain — they're
  disconnected, branch at a T-junction, or aren't coplanar — the tool falls back
  to offsetting each entity independently.
- Every segment is offset to the **same side** within the common plane (lines
  shift perpendicular; arcs change radius by travel sense), then each junction is
  **trimmed to the intersection of its two adjacent offset curves** (line↔line,
  line↔arc, arc↔arc) — so corners mitre and tangent joins stay smooth, exactly
  like a CAD offset.
- A mixed profile is drawn on its **own plane** (a construction plane), each piece
  at its exact coordinates, then touching endpoints are **welded with coincidence
  constraints** so the result is a genuinely joined chain / loop.
- **Flip Direction** switches the whole profile to the other side (inner ↔ outer
  for a closed loop).

---

## Output

- The result is created as new **sketch geometry** in a fresh sketch named
  **“jamesjp thailand - 3D Offset Result”**.
- A straight line yields a sketch line; a curve yields a sketch fitted spline.
- For non-planar input, the spline points keep their out-of-plane Z values, so
  the result is a genuine **3D sketch curve**.

---

## Preview behaviour

- Preview geometry is generated by Fusion's `executePreview` event on every
  input change (distance, flip, quality, or selection).
- Fusion automatically **rolls back** the preview before the next preview, before
  **OK**, and on **Cancel**, so nothing is left behind if you cancel.
- On **OK**, the final geometry is recreated cleanly by the `execute` event, so
  you always get a single, tidy result sketch.

---

## Limitations

- **Fusion sketches are plane-based.** Free-form (spline) results are created in a
  sketch on the root XY plane, with world points converted via
  `Sketch.modelToSketchSpace` (out-of-plane Z preserved, so the curve stays 3D).
  True concentric arcs/circles and connected profiles are instead drawn on the
  curve's **own plane** (its parent sketch, or a construction plane for tilted /
  3D geometry).
- Free-form planar and non-planar curves use a **discretised** offset: sampled,
  offset point-by-point, and refitted with a spline. Higher Sampling Quality gives
  a more faithful result at the cost of more points. (Arcs, circles, and connected
  line/arc profiles are exact and do not depend on it.)
- A spline (point) offset is not a CAD "true offset with trimming": self-
  intersections from offsetting a concave free-form curve inward by a large
  distance are not auto-trimmed. Connected line/arc **profiles** *are* trimmed at
  their junctions.
- Connected offsetting needs a **single coplanar chain/loop**. Disconnected
  selections, T-junctions, or genuinely non-coplanar chains are offset
  **independently**, each into the shared result sketch.

---

## Known Fusion 360 API limitations / notes

- **No dedicated 3D-sketch creation API.** You cannot create a stand-alone "3D
  sketch" object; instead any sketch holds 3D geometry once out-of-plane points
  are added. This add-in uses that supported behaviour.
- **Internal units are centimetres.** The distance input is shown in mm but the
  API returns the value in cm; the code uses the cm value directly for
  world-space math (1 mm = 0.1 cm).
- **Event handlers are weakly referenced.** Fusion garbage-collects command
  handlers unless you keep a reference to them. All handlers are stored in a
  module-level `_handlers` list to keep them alive.
- **Geometry created during `executePreview` is transient** and is rolled back
  automatically; do not rely on it persisting.
- **`SketchFittedSpline.isClosed`** may not be settable in every situation, so it
  is set inside a `try/except` and silently ignored on failure.
- If the icon resource folder is missing, the add-in still loads — it falls back
  to a command definition without a custom icon.

---

## Troubleshooting / debug log

The add-in logs progress and errors to the **Text Commands** palette
(**View → Show Text Commands**, or the small toolbar at the bottom of the
window). Each line is prefixed with `[jamesjp thailand 3D Offset]`. Errors also
raise a clear message box; Fusion itself is never crashed (every Fusion API call
is wrapped in `try/except`).

---

## Author

**jamesjp thailand** — 3D Offset add-in for Autodesk Fusion 360.

## License

Copyright © 2026 jamesjp thailand. **All rights reserved.** See [LICENSE](LICENSE).
This software may not be used, copied, modified, or distributed without express
prior written permission. Viewing this repository grants no license to it.
