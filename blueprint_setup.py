# SPDX-License-Identifier: GPL-3.0-or-later
# Blueprint Auto Setup: one-click car blueprint reference setup for Blender.

bl_info = {
    "name": "Blueprint Auto Setup",
    "author": "NotKingAl3x",
    "version": (1, 1, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar (N) > Blueprints",
    "description": "Cuts a 4-view car blueprint sheet (side/front/top/rear) and sets it up "
                   "as scaled, aligned reference images from real Length/Width/Height.",
    "doc_url": "https://github.com/NotKingAl3x/blender-blueprint-auto-setup",
    "tracker_url": "https://github.com/NotKingAl3x/blender-blueprint-auto-setup/issues",
    "category": "3D View",
}

import os
import math

import bpy
import numpy as np
from bpy.props import (BoolProperty, FloatProperty, IntProperty, PointerProperty,
                       StringProperty)

VIEWS = ("side", "front", "top", "rear")
TAG = "bp_auto_setup"


# --------------------------------------------------------------------------
# Image helpers
# --------------------------------------------------------------------------

def load_sheet(path):
    """Return (bpy image, RGB float array, top-left origin, alpha composited on white)."""
    if not path.strip():
        raise RuntimeError("Pick a blueprint image first (folder icon in the panel).")
    path = bpy.path.abspath(path)
    if not os.path.isfile(path):
        raise RuntimeError("Blueprint image not found: %s" % path)
    img = bpy.data.images.load(path, check_existing=True)
    w, h = img.size
    if w == 0 or h == 0:
        raise RuntimeError("Blender could not read this image (try PNG or JPG).")
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    px = buf.reshape(h, w, 4)[::-1]  # flip to top-left origin
    a = px[..., 3:4]
    rgb = px[..., :3] * a + (1.0 - a)
    return img, rgb


def paper_color(rgb):
    """Background colour of the sheet, taken from the pixels along its border."""
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    return np.median(border, axis=0).astype(np.float32)


def paper_is_dark(rgb):
    p = paper_color(rgb)
    return float(p[0] * 0.299 + p[1] * 0.587 + p[2] * 0.114) < 0.5


def ink_mask(rgb, threshold):
    """Pixels that belong to drawing (dark or coloured), not paper/watermark."""
    lum = rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114
    sat = rgb.max(axis=2) - rgb.min(axis=2)
    # Watermarks are pure grey and light; any tinted pixel (even pale blue paint) is drawing.
    return (lum < threshold) | ((sat > 0.08) & (lum < 0.97))


def downsample_any(mask, s):
    if s <= 1:
        return mask
    h, w = mask.shape
    h2, w2 = h // s, w // s
    m = mask[:h2 * s, :w2 * s].reshape(h2, s, w2, s)
    return m.any(axis=(1, 3))


def _morph(mask, r, erode):
    out = mask.copy()
    for axis in (0, 1):
        src = out.copy()
        for k in range(1, r + 1):
            a = np.zeros_like(src)
            b = np.zeros_like(src)
            if axis == 0:
                a[k:] = src[:-k]
                b[:-k] = src[k:]
            else:
                a[:, k:] = src[:, :-k]
                b[:, :-k] = src[:, k:]
            if erode:
                out &= a
                out &= b
            else:
                out |= a
                out |= b
    return out


def erode(mask, r):
    return _morph(mask, r, True) if r > 0 else mask


def dilate(mask, r):
    return _morph(mask, r, False) if r > 0 else mask


def label_runs(mask, conn8=True):
    """Connected components via run-length union-find.
    Returns rows, starts, ends (exclusive), labels (0..n-1), n."""
    h, w = mask.shape
    pad = np.zeros((h, w + 2), dtype=np.int8)
    pad[:, 1:-1] = mask
    d = np.diff(pad, axis=1)
    rows, starts = np.nonzero(d == 1)
    _, ends = np.nonzero(d == -1)
    n = len(rows)
    if n == 0:
        return rows, starts, ends, np.zeros(0, dtype=np.int64), 0
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    ptr = np.searchsorted(rows, np.arange(h + 1)).tolist()
    S = starts.tolist()
    E = ends.tolist()
    k = 1 if conn8 else 0
    for y in range(1, h):
        i, i1 = ptr[y - 1], ptr[y]
        j, j1 = ptr[y], ptr[y + 1]
        while i < i1 and j < j1:
            if S[j] < E[i] + k and S[i] < E[j] + k:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri
            if E[i] < E[j]:
                i += 1
            else:
                j += 1
    roots = np.array([find(i) for i in range(n)])
    uniq, labels = np.unique(roots, return_inverse=True)
    return rows, starts, ends, labels, len(uniq)


def fill_holes(mask):
    rows, s, e, lab, n = label_runs(~mask, conn8=False)
    if n == 0:
        return mask
    h, w = mask.shape
    border = np.zeros(n, dtype=bool)
    touch = (rows == 0) | (rows == h - 1) | (s == 0) | (e == w)
    border[lab[touch]] = True
    out = mask.copy()
    for r, a, b, l in zip(rows.tolist(), s.tolist(), e.tolist(), lab.tolist()):
        if not border[l]:
            out[r, a:b] = True
    return out


def components(mask):
    rows, s, e, lab, n = label_runs(mask, conn8=True)
    comps = []
    if n == 0:
        return comps
    area = np.zeros(n)
    np.add.at(area, lab, e - s)
    x0 = np.full(n, 1 << 30)
    np.minimum.at(x0, lab, s)
    x1 = np.zeros(n, dtype=np.int64)
    np.maximum.at(x1, lab, e)
    y0 = np.full(n, 1 << 30)
    np.minimum.at(y0, lab, rows)
    y1 = np.zeros(n, dtype=np.int64)
    np.maximum.at(y1, lab, rows + 1)
    for i in range(n):
        comps.append(dict(area=float(area[i]), x0=int(x0[i]), y0=int(y0[i]),
                          x1=int(x1[i]), y1=int(y1[i])))
    comps.sort(key=lambda c: -c["area"])
    return comps


def group_components(comps, gap):
    """Merge pieces of one drawing that got split (e.g. roof cut off by the glass)."""
    groups = []
    used = [False] * len(comps)
    for i, seed in enumerate(comps):
        if used[i]:
            continue
        used[i] = True
        g = dict(seed)
        changed = True
        while changed:
            changed = False
            for j, c in enumerate(comps):
                if used[j]:
                    continue
                if (c["x0"] < g["x1"] + gap and c["x1"] > g["x0"] - gap and
                        c["y0"] < g["y1"] + gap and c["y1"] > g["y0"] - gap):
                    used[j] = True
                    changed = True
                    g["area"] += c["area"]
                    g["x0"], g["y0"] = min(g["x0"], c["x0"]), min(g["y0"], c["y0"])
                    g["x1"], g["y1"] = max(g["x1"], c["x1"]), max(g["y1"], c["y1"])
        groups.append(g)
    groups.sort(key=lambda c: -c["area"])
    return groups


def cut_header(m, c, band):
    """If a drawing is glued to the header (download icons) at the top of the sheet,
    cut it at the narrow neck between them. Only cuts inside the header band."""
    if c["y0"] >= band:
        return c
    rc = m[c["y0"]:c["y1"], c["x0"]:c["x1"]].sum(axis=1)
    limit = min(len(rc), int(band) - c["y0"] + 1)
    peak = 0
    for y in range(limit):
        peak = max(peak, rc[y])
        if peak and rc[y] < 0.35 * peak:
            y2 = y
            while y2 < len(rc) and rc[y2] < 0.35 * peak:
                y2 += 1
            if y2 >= len(rc):
                return c
            c = dict(c)
            c["y0"] += y2  # first row below the neck that is solid again
            return c
    return c


def trim_edges(m, c, frac=0.015):
    """Drop nearly-empty edge rows/columns (specks of watermark touching a tyre etc.)."""
    c = dict(c)
    sub = m[c["y0"]:c["y1"], c["x0"]:c["x1"]]
    rc = sub.sum(axis=1)
    t = max(2, frac * (c["x1"] - c["x0"]))
    a, b = 0, len(rc)
    while b > a and rc[b - 1] < t:
        b -= 1
    while a < b and rc[a] < t:
        a += 1
    c["y0"], c["y1"] = c["y0"] + a, c["y0"] + b
    sub = m[c["y0"]:c["y1"], c["x0"]:c["x1"]]
    cc = sub.sum(axis=0)
    t = max(2, frac * (c["y1"] - c["y0"]))
    a, b = 0, len(cc)
    while b > a and cc[b - 1] < t:
        b -= 1
    while a < b and cc[a] < t:
        a += 1
    c["x0"], c["x1"] = c["x0"] + a, c["x0"] + b
    return c


def detect_views(rgb, settings):
    """Find the 4 drawings on the sheet and decide which is side/front/top/rear."""
    h, w = rgb.shape[:2]
    s = max(1, math.ceil(max(w, h) / 1400))
    if paper_is_dark(rgb):  # light lines on a dark sheet: detect on the negative
        rgb = 1.0 - rgb
    ink = downsample_any(ink_mask(rgb, settings.ink_threshold), s)
    r = settings.line_removal

    def find(line_art):
        c = 2 if line_art else 0
        m = ink
        if line_art:  # join the outlines, then fill each closed drawing solid
            m = fill_holes(dilate(m, c))
        m = erode(m, r + c)  # thins away dimension lines, text, watermark strokes
        comps = components(m)
        # Drop sheet furniture that sits wholly in the top/bottom band: title, download
        # icons, logo, scale bar. Otherwise the icons get merged into the front view.
        band = 0.09 * m.shape[0]
        comps = [k for k in comps if not (k["y1"] <= band or k["y0"] >= m.shape[0] - band)]
        if comps:  # ignore specks (leftover letters) when merging
            comps = [k for k in comps if k["area"] >= comps[0]["area"] * 0.002]
        return m, comps, band

    m, comps, band = find(settings.line_art)
    # An outline-only sheet has no solid areas: fall back to line-art mode by itself.
    if not settings.line_art and (len(comps) < 4 or comps[3]["area"] < 0.004 * m.size):
        m, comps, band = find(True)
        settings.line_art = True
    comps = group_components(comps, max(4, round(0.008 * max(m.shape))))
    if len(comps) < 4:
        raise RuntimeError("Found only %d drawings on the sheet. Set the crop boxes by hand "
                           "or lower 'Line removal'." % len(comps))
    big = [trim_edges(m, cut_header(m, c, band)) for c in comps[:4]]
    boxes = []
    for c in big:  # undo erosion, back to full resolution
        x0 = max(0, (c["x0"] - r) * s)
        y0 = max(0, (c["y0"] - r) * s)
        x1 = min(w, (c["x1"] + r) * s)
        y1 = min(h, (c["y1"] + r) * s)
        boxes.append(dict(x=x0, y=y0, w=x1 - x0, h=y1 - y0))

    # The two drawings with the longest extent show the car's length (side + top).
    boxes.sort(key=lambda b: -max(b["w"], b["h"]))
    longs, shorts = boxes[:2], boxes[2:]
    L, W, H = settings.length, settings.width, settings.height

    def aspect(b):
        return min(b["w"], b["h"]) / max(b["w"], b["h"])

    # Side view aspect ~ H/L, top view aspect ~ W/L.
    a0, a1 = aspect(longs[0]), aspect(longs[1])
    e_keep = abs(a0 - H / L) + abs(a1 - W / L)
    e_swap = abs(a1 - H / L) + abs(a0 - W / L)
    side, top = (longs[0], longs[1]) if e_keep <= e_swap else (longs[1], longs[0])

    # Front comes first in reading order (above, or left of, the rear view).
    f, b = shorts
    fcx, fcy = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
    bcx, bcy = b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
    if abs(fcy - bcy) > 0.25 * max(f["h"], b["h"]):
        front, rear = (f, b) if fcy < bcy else (b, f)
    else:
        front, rear = (f, b) if fcx < bcx else (b, f)
    return dict(side=side, front=front, top=top, rear=rear)


# --------------------------------------------------------------------------
# Properties
# --------------------------------------------------------------------------

class BPView(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Use", default=True)
    x: IntProperty(name="X", min=0, description="Left edge in sheet pixels")
    y: IntProperty(name="Y", min=0, description="Top edge in sheet pixels")
    w: IntProperty(name="W", min=0, description="Width in sheet pixels")
    h: IntProperty(name="H", min=0, description="Height in sheet pixels")
    flip: BoolProperty(name="Flip", default=False,
                       description="Mirror the drawing (use when the car's front points right "
                                   "in the side/top view)")


def _new_sheet(self, context):
    """A different image was picked: detect again, starting in normal mode."""
    self.detected = False
    self.line_art = False


class BPSettings(bpy.types.PropertyGroup):
    image_path: StringProperty(name="Blueprint", subtype="FILE_PATH",
                               description="Blueprint sheet (PNG/JPG/WebP)",
                               update=_new_sheet)
    length: IntProperty(name="Length", default=4500, min=100, description="mm, bumper to bumper")
    width: IntProperty(name="Width", default=1900, min=100, description="mm, without mirrors")
    height: IntProperty(name="Height", default=1300, min=100, description="mm, ground to roof")
    line_art: BoolProperty(name="Line-art sheet", default=False,
                           description="Sheet is outlines only (white/uncoloured car)")
    ink_threshold: FloatProperty(name="Ink threshold", default=0.80, min=0.05, max=0.98,
                                 description="Brightness below which a pixel counts as drawing")
    line_removal: IntProperty(name="Line removal", default=2, min=0, max=10,
                              description="Removes dimension lines/text thinner than ~2x this (px)")
    margin: FloatProperty(name="Crop margin", subtype="PERCENTAGE", default=6.0,
                          min=0.0, soft_max=25.0, max=50.0, precision=0,
                          description="How much of the sheet is kept around each drawing, as % "
                                      "of the car length. Raise it if mirrors, fins or antennas "
                                      "are cut off; lower it to hide dimension lines. Other "
                                      "views are blanked out. Click Build again to apply")
    shared_scale: BoolProperty(name="One scale for all views", default=True,
                               description="Scale every view from the side-view length (sheet "
                                           "drawn at one scale). Off: fit each view on its own")
    fix_stretch: BoolProperty(name="Correct stretched sheet", default=False,
                              description="Fit side/front/rear heights to the real height "
                                          "(for faulty sheets drawn taller or flatter than "
                                          "the real car)")
    opacity: FloatProperty(name="Opacity", default=0.5, min=0.0, max=1.0)
    lock: BoolProperty(name="Unselectable", default=True)
    ortho_only: BoolProperty(name="Ortho views only", default=True,
                             description="Hide the references in perspective view")
    dim_box: BoolProperty(name="Dimension box", default=True,
                          description="Wire box of L x W x H to check the fit")
    save_png: BoolProperty(name="Save crops as PNG", default=False,
                           description="Write side/front/top/rear PNGs next to the sheet")
    detected: BoolProperty(default=False)
    report: StringProperty(default="")
    side: PointerProperty(type=BPView)
    front: PointerProperty(type=BPView)
    top: PointerProperty(type=BPView)
    rear: PointerProperty(type=BPView)


# --------------------------------------------------------------------------
# Operators
# --------------------------------------------------------------------------

def check_sheet(st):
    """Compare the drawings with each other and with the real dimensions.
    Scale comes from the side-view length; everything else is measured with it."""
    lines = []
    if not st.side.w:
        return [("BAD", "No side view: can't check")]
    s = st.length / st.side.w  # mm per pixel

    def judge(label, got, want):
        err = (got - want) / want * 100
        lvl = "OK" if abs(err) <= 2.5 else ("WARN" if abs(err) <= 5 else "BAD")
        # short lines: the sidebar is narrow. "drawing vs real" in mm.
        lines.append((lvl, "%s %d vs %d (%+.1f%%)" % (label, got, want, err)))
        return err

    errs = [judge("Side height", st.side.h * s, st.height)]
    if st.front.w:
        errs.append(judge("Front height", st.front.h * s, st.height))
    if st.rear.w:
        errs.append(judge("Rear height", st.rear.h * s, st.height))
    if st.top.w:
        judge("Top length", max(st.top.w, st.top.h) * s, st.length)
        tw = min(st.top.w, st.top.h) * s
        if st.front.w:
            fw = st.front.w * s
            d = (tw - fw) / fw * 100
            lvl = "OK" if abs(d) <= 3 else ("WARN" if abs(d) <= 6 else "BAD")
            lines.append((lvl, "Width top/front %d/%d (%+.1f%%)" % (tw, fw, d)))
    rank = {"OK": 0, "WARN": 1, "BAD": 2}
    worst = max((l for l, _ in lines), key=lambda l: rank[l])
    lines.insert(0, ("INFO", "Drawing vs real, in mm:"))
    if worst == "OK":
        lines.insert(0, ("OK", "Blueprint looks correct"))
        return lines
    off = [e for e in errs if abs(e) > 2.5]
    same_way = len(off) >= 2 and (all(e > 0 for e in off) or all(e < 0 for e in off))
    if worst == "WARN":
        # A few % is normal: line thickness, antennas, tyre sizes, rounding on the sheet.
        lines.insert(0, ("WARN", "Slightly off, usually fine"))
        if same_way:
            lines.append(("INFO", "Exact fit: Correct stretched sheet"))
        return lines
    lines.insert(0, ("BAD", "Blueprint is FAULTY"))
    if same_way:
        lines.append(("INFO", "Sheet is stretched (all heights off)"))
        lines.append(("INFO", "Fix: tick Correct stretched sheet"))
    lines.append(("INFO", "Or check the dimensions you typed"))
    return lines


def run_detect(st):
    _, rgb = load_sheet(st.image_path)
    found = detect_views(rgb, st)
    for name in VIEWS:
        v, b = getattr(st, name), found[name]
        v.x, v.y, v.w, v.h = b["x"], b["y"], b["w"], b["h"]
    st.detected = True


class BP_OT_detect(bpy.types.Operator):
    bl_idname = "bp.detect"
    bl_label = "Detect Views"
    bl_description = "Find the side, front, top and rear drawings on the sheet"

    def execute(self, context):
        st = context.scene.bp_settings
        try:
            run_detect(st)
        except RuntimeError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        self.report({"INFO"}, "Views detected. Check them with 'Show Detection'.")
        return {"FINISHED"}


def store_report(st, lines):
    st.report = "\n".join("%s\t%s" % l for l in lines)


class BP_OT_check(bpy.types.Operator):
    bl_idname = "bp.check"
    bl_label = "Check Blueprint"
    bl_description = "Measure the drawings and tell whether the sheet is drawn correctly"

    def execute(self, context):
        st = context.scene.bp_settings
        try:
            if not st.detected:
                run_detect(st)
        except RuntimeError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        lines = check_sheet(st)
        store_report(st, lines)
        self.report({"WARNING"} if lines[0][0] == "BAD" else {"INFO"}, lines[0][1])
        return {"FINISHED"}


class BP_OT_swap(bpy.types.Operator):
    bl_idname = "bp.swap"
    bl_label = "Swap"
    bl_description = "Swap the crop boxes of two views"
    a: StringProperty()
    b: StringProperty()

    def execute(self, context):
        st = context.scene.bp_settings
        va, vb = getattr(st, self.a), getattr(st, self.b)
        for k in ("x", "y", "w", "h"):
            ta = getattr(va, k)
            setattr(va, k, getattr(vb, k))
            setattr(vb, k, ta)
        return {"FINISHED"}


COLORS = {"side": (1, 0, 0), "front": (0, 0.7, 0), "top": (0, 0.3, 1), "rear": (1, 0.5, 0)}


class BP_OT_show(bpy.types.Operator):
    bl_idname = "bp.show_detection"
    bl_label = "Show Detection"
    bl_description = "Make an image with the detected boxes drawn on the sheet"

    def execute(self, context):
        st = context.scene.bp_settings
        try:
            if not st.detected:
                run_detect(st)
            _, rgb = load_sheet(st.image_path)
        except RuntimeError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        out = rgb.copy()
        hh, ww = out.shape[:2]
        t = max(2, ww // 400)
        for name in VIEWS:
            v = getattr(st, name)
            if v.w == 0 or v.h == 0:
                continue
            x0, y0 = v.x, v.y
            x1, y1 = min(ww, v.x + v.w), min(hh, v.y + v.h)
            c = COLORS[name]
            out[y0:y0 + t, x0:x1] = c
            out[max(y0, y1 - t):y1, x0:x1] = c
            out[y0:y1, x0:x0 + t] = c
            out[y0:y1, max(x0, x1 - t):x1] = c
            # dashed outline: what gets cut out with the current Crop margin
            X0, Y0, X1, Y1 = crop_window(st, v)
            X0, Y0, X1, Y1 = max(0, X0), max(0, Y0), min(ww, X1), min(hh, Y1)
            dash = np.zeros(max(ww, hh), bool)
            dash[(np.arange(len(dash)) // (4 * t)) % 2 == 0] = True
            for yy in (Y0, Y1 - 1):
                xs = np.arange(X0, X1)[dash[:X1 - X0]]
                out[yy, xs] = c
            for xx in (X0, X1 - 1):
                ys = np.arange(Y0, Y1)[dash[:Y1 - Y0]]
                out[ys, xx] = c
        img = bpy.data.images.get("BP_Detection")
        if img and tuple(img.size) != (ww, hh):
            bpy.data.images.remove(img)
            img = None
        if img is None:
            img = bpy.data.images.new("BP_Detection", ww, hh, alpha=True)
        rgba = np.concatenate([out, np.ones((hh, ww, 1), np.float32)], axis=2)[::-1]
        img.pixels.foreach_set(rgba.astype(np.float32).ravel())
        img.update()
        shown = False
        for area in context.screen.areas:
            if area.type == "IMAGE_EDITOR":
                area.spaces.active.image = img
                shown = True
                break
        self.report({"INFO"}, "Red=side, green=front, blue=top, orange=rear; "
                    "dashed = cut-out with Crop margin. " +
                    ("Shown in the Image Editor." if shown else
                     "Open 'BP_Detection' in an Image Editor to see it."))
        return {"FINISHED"}


def clear_previous(scene):
    # Only this scene's setup: other scenes (e.g. one per car) keep theirs.
    for ob in list(scene.objects):
        if ob.get(TAG):
            bpy.data.objects.remove(ob, do_unlink=True)
    for me in list(bpy.data.meshes):
        if me.get(TAG) and me.users == 0:
            bpy.data.meshes.remove(me)
    for im in list(bpy.data.images):
        if im.get(TAG) and im.users == 0:
            bpy.data.images.remove(im)


def margin_px(st, v):
    """Crop margin in sheet pixels: a % of the car length, so every view gets the same
    real-world room for mirrors, fins and antennas."""
    ref = st.side.w if (st.side.enabled and st.side.w > 0) else max(v.w, v.h)
    return int(round(st.margin / 100.0 * ref))


def crop_window(st, v):
    """(x0, y0, x1, y1) of what is cut out for a view: its box plus the margin."""
    p = margin_px(st, v)
    return v.x - p, v.y - p, v.x + v.w + p, v.y + v.h + p


def make_view_image(rgb, v, name, st, sheet_name):
    hh, ww = rgb.shape[:2]
    bg = paper_color(rgb)
    X0, Y0, X1, Y1 = crop_window(st, v)
    # Real sheet pixels inside the window (so mirrors/fins outside the box show);
    # paper colour only where the window runs off the sheet. Symmetric around the
    # box, so the drawing stays centred.
    crop = np.empty((Y1 - Y0, X1 - X0, 3), np.float32)
    crop[:] = bg
    sx0, sy0, sx1, sy1 = max(0, X0), max(0, Y0), min(ww, X1), min(hh, Y1)
    if sx1 > sx0 and sy1 > sy0:
        crop[sy0 - Y0:sy1 - Y0, sx0 - X0:sx1 - X0] = rgb[sy0:sy1, sx0:sx1]
    # A big margin can reach into a neighbouring drawing: blank the other views out.
    for other in VIEWS:
        o = getattr(st, other)
        if o is v or not o.w or not o.h:
            continue
        ox0, oy0, ox1, oy1 = o.x - 2, o.y - 2, o.x + o.w + 2, o.y + o.h + 2
        if ox0 < v.x + v.w and ox1 > v.x and oy0 < v.y + v.h and oy1 > v.y:
            continue  # overlaps this view's own drawing: leave it alone
        bx0, by0, bx1, by1 = max(ox0, X0), max(oy0, Y0), min(ox1, X1), min(oy1, Y1)
        if bx1 > bx0 and by1 > by0:
            crop[by0 - Y0:by1 - Y0, bx0 - X0:bx1 - X0] = bg
    rotated = False
    if name == "top" and crop.shape[0] > crop.shape[1]:
        crop = np.rot90(crop, 1)  # vertical top view -> horizontal, front assumed at top
        rotated = True
    if v.flip:
        crop = crop[:, ::-1]
    ch, cw = crop.shape[:2]
    rgba = np.concatenate([crop, np.ones((ch, cw, 1), np.float32)], axis=2)[::-1]
    iname = "BP_%s_%s" % (sheet_name, name)
    old = bpy.data.images.get(iname)
    if old and old.users == 0:  # never pull an image out from under another scene
        bpy.data.images.remove(old)
    img = bpy.data.images.new(iname, cw, ch, alpha=True)
    img.pixels.foreach_set(np.ascontiguousarray(rgba, dtype=np.float32).ravel())
    img[TAG] = True
    if st.save_png:
        folder = os.path.dirname(bpy.path.abspath(st.image_path))
        path = os.path.join(folder, "%s_%s.png" % (sheet_name, name))
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    else:
        img.pack()
    # drawing size in px (after rotation) without padding
    dw, dh = (v.h, v.w) if rotated else (v.w, v.h)
    return img, dw, dh


class BP_OT_build(bpy.types.Operator):
    bl_idname = "bp.build"
    bl_label = "Build Blueprint Setup"
    bl_description = "Crop the views and place them as scaled reference images"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        st = scene.bp_settings
        try:
            if not st.detected:
                run_detect(st)
            _, rgb = load_sheet(st.image_path)
        except RuntimeError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}

        clear_previous(scene)
        # This scene's own Blueprints collection (never one shared with another scene).
        def scene_count(c):
            return sum(1 for s in bpy.data.scenes if c in s.collection.children_recursive)

        coll = next((c for c in scene.collection.children
                     if c.name.split(".")[0] == "Blueprints" and scene_count(c) == 1), None)
        if coll is None:
            coll = bpy.data.collections.new("Blueprints")
            scene.collection.children.link(coll)

        L, W, H = st.length / 1000.0, st.width / 1000.0, st.height / 1000.0
        off = max(L, W, H) * 0.6
        sheet = bpy.path.display_name_from_filepath(st.image_path).replace(" ", "_")

        for name in VIEWS:
            v = getattr(st, name)
            if not v.enabled or v.w < 4 or v.h < 4:
                continue
            img, dw, dh = make_view_image(rgb, v, name, st, sheet)
            if st.shared_scale and st.side.enabled and st.side.w > 0:
                scale = L / st.side.w  # whole sheet is drawn at one scale (e.g. 1:25)
            elif name in ("side", "top"):
                scale = L / dw  # metres per pixel, fitted to the length
            else:
                scale = H / dh  # front/rear fitted to the height (mirrors don't matter)
            cw, ch = img.size
            # Vertical scale: same as horizontal, unless we correct a stretched sheet
            # by fitting side/front/rear heights to the real height.
            vscale = H / dh if (st.fix_stretch and name != "top") else scale

            ob = bpy.data.objects.new("BP_" + name.capitalize(), None)
            ob[TAG] = True
            ob.empty_display_type = "IMAGE"
            ob.data = img
            ob.empty_display_size = max(cw, ch) * scale
            ob.scale = (1.0, vscale / scale, 1.0)
            ob.empty_image_offset = (-0.5, -0.5)
            ob.empty_image_depth = "BACK"
            ob.empty_image_side = "FRONT"
            ob.show_empty_image_only_axis_aligned = True
            ob.show_empty_image_orthographic = True
            ob.show_empty_image_perspective = not st.ortho_only
            ob.use_empty_image_alpha = True
            ob.color[3] = st.opacity
            ob.hide_select = st.lock
            r90 = math.pi / 2
            if name == "side":      # seen from Right view (numpad 3), car front -> -Y
                ob.rotation_euler = (r90, 0, r90)
                ob.location = (-off, 0, dh * vscale / 2)
            elif name == "front":   # Front view (numpad 1)
                ob.rotation_euler = (r90, 0, 0)
                ob.location = (0, off, dh * vscale / 2)
            elif name == "rear":    # Back view (ctrl + numpad 1)
                ob.rotation_euler = (r90, 0, math.pi)
                ob.location = (0, -off, dh * vscale / 2)
            else:                   # Top view (numpad 7)
                ob.rotation_euler = (0, 0, r90)
                ob.location = (0, 0, -0.01)
            coll.objects.link(ob)

        if st.dim_box:
            me = bpy.data.meshes.new("BP_DimensionBox")
            me[TAG] = True
            x, y = W / 2, L / 2
            verts = [(-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0),
                     (-x, -y, H), (x, -y, H), (x, y, H), (-x, y, H)]
            edges = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
                     (0, 4), (1, 5), (2, 6), (3, 7)]
            me.from_pydata(verts, edges, [])
            box = bpy.data.objects.new("BP_DimensionBox", me)
            box[TAG] = True
            box.display_type = "WIRE"
            box.hide_render = True
            box.hide_select = True
            coll.objects.link(box)

        lines = check_sheet(st)
        if st.fix_stretch:
            lines.append(("INFO", "Heights fitted to %d mm" % st.height))
        store_report(st, lines)
        if lines[0][0] == "BAD" and not st.fix_stretch:
            self.report({"WARNING"}, "Set up, but: " + lines[0][1] + ". See the panel.")
        else:
            self.report({"INFO"}, "Blueprint set up. Use numpad 1/3/7 to check views.")
        return {"FINISHED"}


class BP_OT_clear(bpy.types.Operator):
    bl_idname = "bp.clear"
    bl_label = "Remove Setup"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        clear_previous(context.scene)
        return {"FINISHED"}


class BP_OT_reset(bpy.types.Operator):
    bl_idname = "bp.reset_detection"
    bl_label = "Re-detect"
    bl_description = "Forget the crop boxes and detect again"

    def execute(self, context):
        context.scene.bp_settings.detected = False
        return bpy.ops.bp.detect()


# --------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------

class BP_PT_panel(bpy.types.Panel):
    bl_label = "Blueprint Setup"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Blueprints"

    def draw(self, context):
        st = context.scene.bp_settings
        col = self.layout.column()
        col.prop(st, "image_path", text="")
        box = col.box()
        box.label(text="Real dimensions (mm)")
        box.prop(st, "length")
        box.prop(st, "width")
        box.prop(st, "height")
        col.prop(st, "margin", slider=True)
        col.prop(st, "fix_stretch")
        row = col.row(align=True)
        row.scale_y = 1.4
        row.operator("bp.build", icon="IMAGE_REFERENCE")
        row = col.row(align=True)
        row.operator("bp.check", icon="VIEWZOOM")
        row.operator("bp.clear", icon="TRASH")
        if st.report:
            icons = {"OK": "CHECKMARK", "WARN": "ERROR", "BAD": "CANCEL", "INFO": "INFO"}
            box = col.box()
            for line in st.report.split("\n"):
                lvl, _, text = line.partition("\t")
                box.label(text=text, icon=icons.get(lvl, "INFO"))


class BP_PT_views(bpy.types.Panel):
    bl_label = "Views (crop boxes)"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Blueprints"
    bl_parent_id = "BP_PT_panel"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        st = context.scene.bp_settings
        col = self.layout.column()
        row = col.row(align=True)
        row.operator("bp.detect" if not st.detected else "bp.reset_detection", icon="VIEWZOOM")
        row.operator("bp.show_detection", icon="HIDE_OFF")
        for name in VIEWS:
            v = getattr(st, name)
            b = col.box()
            r = b.row()
            r.prop(v, "enabled", text=name.capitalize())
            r.prop(v, "flip", toggle=True)
            r = b.row(align=True)
            r.prop(v, "x")
            r.prop(v, "y")
            r = b.row(align=True)
            r.prop(v, "w")
            r.prop(v, "h")
        r = col.row(align=True)
        op = r.operator("bp.swap", text="Swap Side/Top")
        op.a, op.b = "side", "top"
        op = r.operator("bp.swap", text="Swap Front/Rear")
        op.a, op.b = "front", "rear"


class BP_PT_options(bpy.types.Panel):
    bl_label = "Options"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Blueprints"
    bl_parent_id = "BP_PT_panel"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        st = context.scene.bp_settings
        col = self.layout.column()
        for p in ("shared_scale", "opacity", "lock", "ortho_only", "dim_box", "save_png",
                  "line_art", "ink_threshold", "line_removal"):
            col.prop(st, p)


classes = (BPView, BPSettings, BP_OT_detect, BP_OT_check, BP_OT_swap, BP_OT_show, BP_OT_build,
           BP_OT_clear, BP_OT_reset, BP_PT_panel, BP_PT_views, BP_PT_options)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.bp_settings = PointerProperty(type=BPSettings)


def unregister():
    del bpy.types.Scene.bp_settings
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
