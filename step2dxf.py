#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 hakoshiro
"""
step2dxf.py - STEPファイル(3D)から2DのDXFファイルを作成する

画面で操作したいときは step2dxf_gui.py (Windowsは step2dxf.bat)を使う。

準備:
    pip install cadquery-ocp-novtk ezdxf      (64bit版の Python 3.10 〜 3.14)

使い方:
    python step2dxf.py part.step                      三面図(正面・平面・右側面 / 第三角法)
    python step2dxf.py part.step --views front,top,right,iso
    python step2dxf.py part.step --section z=10       Z=10mm で切った断面
    python step2dxf.py part.step --face               一番広い平面の輪郭(レーザー加工などの板物向け)
    python step2dxf.py part.step --up y --front z     Y軸が上のCADで作ったモデル
    python step2dxf.py a.step b.step                  複数ファイルをまとめて変換

出力は実寸(1:1)、単位はmm。レイヤーは次のとおり。
    VISIBLE  外形線(実線)     HIDDEN   かくれ線(破線)
    TANGENT  接線エッジ        SECTION  断面の輪郭       FACE  平面の輪郭
線の太さの既定値は 0 (CADで表示できる一番細い線)。--lineweight で変えられる。
"""
import argparse
import math
import sys
import time
from pathlib import Path

import ezdxf
from ezdxf.lldxf.const import VALID_DXF_LINEWEIGHTS
from OCP.Bnd import Bnd_Box
from OCP.BndLib import BndLib_Add3dCurve
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section, BRepAlgoAPI_Splitter
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex, BRepBuilderAPI_Transform
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.GeomAbs import (
    GeomAbs_BezierCurve, GeomAbs_BSplineCurve, GeomAbs_Circle,
    GeomAbs_Ellipse, GeomAbs_Line, GeomAbs_Plane, GeomAbs_SurfaceOfRevolution, GeomAbs_Torus,
)
from OCP.gp import gp_Ax2, gp_Ax3, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

try:                    # cadquery-ocp 7系
    from OCP.TopTools import TopTools_ListOfShape as ShapeList
except ImportError:     # cadquery-ocp 8系
    from OCP.collections import List_TopoDS_Shape as ShapeList

TOL = 1e-3          # 同じ線とみなす距離 [mm]
TAU = 2 * math.pi
VIEW_NAMES = ("front", "back", "left", "right", "top", "bottom", "iso")


class ConvertError(Exception):
    """利用者にそのまま見せるエラー"""


def static(owner, name):
    """cadquery-ocp の 7系(名前の末尾に _s が付く)と 8系(付かない)の違いを吸収する"""
    return getattr(owner, name + "_s", None) or getattr(owner, name)


# ---------------------------------------------------------------- STEP読み込み

def read_step(path):
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ConvertError("STEPファイルとして読み込めませんでした")
    reader.TransferRoots()
    if reader.NbShapes() == 0:
        raise ConvertError("STEPファイルに形状が含まれていません")
    shape = reader.OneShape()
    if shape.IsNull():
        raise ConvertError("STEPファイルに形状が含まれていません")
    return shape


def explore(shape, kind):
    exp = TopExp_Explorer(shape, kind)
    while exp.More():
        yield exp.Current()
        exp.Next()


def bounds3d(shape):
    box = Bnd_Box()
    static(BRepBndLib, "AddOptimal")(shape, box, False, False)
    if box.IsVoid():
        raise ConvertError("形状が空です")
    return corners(box)


def corners(box):
    lo, hi = box.CornerMin(), box.CornerMax()
    return lo.X(), lo.Y(), lo.Z(), hi.X(), hi.Y(), hi.Z()


# ---------------------------------------------------------------- 2D図形
#
# 図形はタプルで表す。座標はすべて (x, y)。
#   ("line",    p0, p1)
#   ("arc",     center, r, start, sweep)            角度はラジアン、反時計回り
#   ("ellipse", center, major, ratio, start, end)
#   ("spline",  degree, control_points, knots, weights, samples, box)

def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def edge_to_prim(edge):
    """XY平面上のエッジを2D図形に変換する。長さがほぼ0なら None"""
    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()

    def at(u):
        p = curve.Value(u)
        return (p.X(), p.Y())

    kind = curve.GetType()
    n = 33 if kind in (GeomAbs_Line, GeomAbs_Circle, GeomAbs_Ellipse) else 129
    pts = [at(first + (last - first) * i / (n - 1)) for i in range(n)]
    if sum(dist(a, b) for a, b in zip(pts, pts[1:])) < TOL:
        return None

    if kind == GeomAbs_Line:
        return ("line", pts[0], pts[-1])

    if kind == GeomAbs_Circle:
        c = curve.Circle()
        o = c.Location()
        begin = pts[0] if c.Axis().Direction().Z() > 0 else pts[-1]
        start = math.atan2(begin[1] - o.Y(), begin[0] - o.X())
        return ("arc", (o.X(), o.Y()), c.Radius(), start, min(last - first, TAU))

    if kind == GeomAbs_Ellipse:
        e = curve.Ellipse()
        o, x = e.Location(), e.XAxis().Direction()
        a, b = e.MajorRadius(), e.MinorRadius()
        s, t = (first, last) if e.Axis().Direction().Z() > 0 else (-last, -first)
        return ("ellipse", (o.X(), o.Y()), (a * x.X(), a * x.Y()), b / a, s, t)

    # 投影によって直線や円弧になった曲線は、直線・円弧に戻す
    simple = as_line(pts) or as_arc(pts)
    if simple:
        return simple

    if kind == GeomAbs_BSplineCurve:
        return spline_prim(curve.BSpline(), first, last, pts, curve)
    if kind == GeomAbs_BezierCurve:
        from OCP.GeomConvert import GeomConvert
        return spline_prim(static(GeomConvert, "CurveToBSplineCurve")(curve.Bezier()), first, last, pts, curve)

    # その他の曲線(オフセット曲線など)はB-スプラインで近似する
    from OCP.Approx import Approx_Curve3d
    from OCP.GeomAbs import GeomAbs_C1
    approx = Approx_Curve3d(BRepAdaptor_Curve(edge), TOL, GeomAbs_C1, 200, 8)
    if not approx.HasResult():
        raise ConvertError("2D図形に変換できない曲線がありました")
    return spline_prim(approx.Curve(), first, last, pts, curve)


def spline_prim(bs, first, last, pts, curve):
    from OCP.Geom import Geom_BSplineCurve
    bs = bs.Copy()
    assert isinstance(bs, Geom_BSplineCurve)
    if bs.IsPeriodic():
        bs.SetNotPeriodic()
    if first > bs.FirstParameter() + 1e-12 or last < bs.LastParameter() - 1e-12:
        bs.Segment(max(first, bs.FirstParameter()), min(last, bs.LastParameter()))
    poles = [(bs.Pole(i).X(), bs.Pole(i).Y()) for i in range(1, bs.NbPoles() + 1)]
    knots = [bs.Knot(i) for i in range(1, bs.NbKnots() + 1) for _ in range(bs.Multiplicity(i))]
    weights = [bs.Weight(i) for i in range(1, bs.NbPoles() + 1)] if bs.IsRational() else None
    box = Bnd_Box()
    static(BndLib_Add3dCurve, "AddOptimal")(curve, first, last, 0.0, box)
    bx0, by0, _, bx1, by1, _ = corners(box)
    return ("spline", bs.Degree(), poles, knots, weights, pts, (bx0, by0, bx1, by1))


def as_line(pts):
    """点列が一直線上にあれば、その両端を結ぶ線分を返す"""
    a = pts[0]
    b = max(pts, key=lambda p: dist(a, p))
    a = max(pts, key=lambda p: dist(b, p))
    length = dist(a, b)
    if length < TOL:
        return None
    dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    if all(abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) < TOL / 2 for p in pts):
        return ("line", a, b)
    return None


def as_arc(pts):
    """点列が1つの円弧上にあれば、その円弧を返す"""
    closed = dist(pts[0], pts[-1]) < TOL
    n = len(pts)
    p, q, r = (pts[0], pts[n // 3], pts[2 * n // 3]) if closed else (pts[0], pts[n // 2], pts[-1])
    d = 2 * (p[0] * (q[1] - r[1]) + q[0] * (r[1] - p[1]) + r[0] * (p[1] - q[1]))
    if abs(d) < 1e-12:
        return None
    p2, q2, r2 = (v[0] ** 2 + v[1] ** 2 for v in (p, q, r))
    c = ((p2 * (q[1] - r[1]) + q2 * (r[1] - p[1]) + r2 * (p[1] - q[1])) / d,
         (p2 * (r[0] - q[0]) + q2 * (p[0] - r[0]) + r2 * (q[0] - p[0])) / d)
    radius = dist(c, p)
    # 隠線処理の近似で、本来の円も 0.001mm ほどずれることがある
    if any(abs(dist(c, v) - radius) > TOL * 2 for v in pts):
        return None
    angles = [math.atan2(v[1] - c[1], v[0] - c[0]) for v in pts]
    steps = [(b - a + math.pi) % TAU - math.pi for a, b in zip(angles, angles[1:])]
    if not (all(s > 0 for s in steps) or all(s < 0 for s in steps)):
        return None
    sweep = sum(steps)
    start = angles[0] if sweep > 0 else angles[-1]
    return ("arc", c, radius, start, min(abs(sweep), TAU))


def sample(prim, n=33):
    kind = prim[0]
    if kind == "line":
        return [prim[1], prim[2]]
    if kind == "arc":
        _, c, r, start, sweep = prim
        return [(c[0] + r * math.cos(start + sweep * i / (n - 1)),
                 c[1] + r * math.sin(start + sweep * i / (n - 1))) for i in range(n)]
    if kind == "ellipse":
        _, c, m, ratio, s, e = prim
        out = []
        for i in range(n):
            u = s + (e - s) * i / (n - 1)
            cu, su = math.cos(u), math.sin(u) * ratio
            out.append((c[0] + m[0] * cu - m[1] * su, c[1] + m[1] * cu + m[0] * su))
        return out
    return prim[5]


def prim_box(prim):
    """図形を囲む長方形 (xmin, ymin, xmax, ymax) を正確に求める"""
    kind = prim[0]
    if kind == "spline":
        return prim[6]
    if kind == "line":
        pts = [prim[1], prim[2]]
    else:
        # 円弧も楕円も  中心 + m*cos(u) + w*sin(u)  の形。端点と、X・Yが極値になる点を調べる
        if kind == "arc":
            _, c, r, s, sweep = prim
            m, w, e = (r, 0.0), (0.0, r), s + sweep
        else:
            _, c, m, ratio, s, e = prim
            w = (-m[1] * ratio, m[0] * ratio)
        us = [s, e]
        for k in (0, 1):
            u = math.atan2(w[k], m[k])
            u += math.ceil((s - u) / math.pi) * math.pi
            while u < e:
                us.append(u)
                u += math.pi
        pts = [tuple(c[k] + m[k] * math.cos(u) + w[k] * math.sin(u) for k in (0, 1)) for u in us]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def bounds2d(prims):
    boxes = [prim_box(p) for p in prims]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


# ---------------------------------------------------------------- 重複線の整理

def union(spans, tol):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + tol:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def subtract(spans, cuts, tol):
    out = []
    for a, b in spans:
        for c, d in cuts:
            if d <= a or c >= b:
                continue
            if c - a > tol:
                out.append([a, c])
            a = max(a, d)
        if b - a > tol:
            out.append([a, b])
    return out


class Carriers:
    """同じ直線・同じ円の上に乗る図形をまとめる入れ物"""

    def __init__(self):
        self.items = []
        self.grid = {}

    def find(self, key, cell, same, new):
        cells = [round(k / c) for k, c in zip(key, cell)]
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for k in (-1, 0, 1):
                    for item in self.grid.get((cells[0] + i, cells[1] + j, cells[2] + k), ()):
                        if same(item):
                            return item
        item = new()
        item["spans"] = {}
        self.items.append(item)
        self.grid.setdefault(tuple(cells), []).append(item)
        return item


def clean(layers):
    """
    layers: [(レイヤー名, 図形リスト), ...]  先に書いたレイヤーほど優先。
    一直線につながる線分や円弧を1本にまとめ、優先レイヤーと重なる部分を取り除く。
    """
    everything = [p for _, prims in layers for p in prims]
    if not everything:
        return []
    x0, y0, x1, y1 = bounds2d(everything)
    ox, oy = (x0 + x1) / 2, (y0 + y1) / 2

    lines, circles = Carriers(), Carriers()
    result, seen = [], set()

    for layer, prims in layers:
        for prim in sorted(prims, key=lambda p: -dist(p[1], p[2]) if p[0] == "line" else 0):
            if prim[0] == "line":
                a, b = prim[1], prim[2]
                length = dist(a, b)
                if length < TOL:
                    continue
                dx, dy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
                if dx < -1e-6 or (abs(dx) <= 1e-6 and dy < 0):
                    dx, dy = -dx, -dy
                off = (a[0] - ox) * dy - (a[1] - oy) * dx

                def on_line(it, a=a, b=b):
                    return all(abs((p[0] - ox) * it["dy"] - (p[1] - oy) * it["dx"] - it["off"]) < TOL
                               for p in (a, b))

                item = lines.find((dx, dy, off), (0.01, 0.01, max(TOL, (x1 - x0 + y1 - y0) * 0.01)),
                                  on_line, lambda: {"dx": dx, "dy": dy, "off": off})
                t = sorted((p[0] - ox) * item["dx"] + (p[1] - oy) * item["dy"] for p in (a, b))
                item["spans"].setdefault(layer, []).append(t)

            elif prim[0] == "arc":
                _, c, r, start, sweep = prim
                item = circles.find((c[0], c[1], r), (TOL * 2,) * 3,
                                    lambda it: dist(it["c"], c) < TOL and abs(it["r"] - r) < TOL,
                                    lambda: {"c": c, "r": r})
                start %= TAU
                end = start + sweep
                spans = item["spans"].setdefault(layer, [])
                spans.append([start, min(end, TAU)])
                if end > TAU:
                    spans.append([0.0, end - TAU])

            else:
                pts = sample(prim)
                ends = sorted((round(p[0] / (TOL * 5)), round(p[1] / (TOL * 5))) for p in (pts[0], pts[-1]))
                mid = pts[len(pts) // 2]
                key = (*ends, (round(mid[0] / (TOL * 5)), round(mid[1] / (TOL * 5))))
                if key not in seen:
                    seen.add(key)
                    result.append((layer, prim))

    order = [name for name, _ in layers]
    for item in lines.items:
        dx, dy, off = item["dx"], item["dy"], item["off"]
        # 基準点から線上への垂線の足
        fx, fy = ox + off * dy, oy - off * dx
        taken = []
        for layer in order:
            spans = subtract(union(item["spans"].get(layer, []), TOL), taken, TOL)
            for a, b in spans:
                result.append((layer, ("line", (fx + dx * a, fy + dy * a), (fx + dx * b, fy + dy * b))))
            taken = union(taken + spans, TOL)

    for item in circles.items:
        c, r = item["c"], item["r"]
        tol = min(TOL / r, 0.01)
        taken = []
        for layer in order:
            spans = subtract(union(item["spans"].get(layer, []), tol), taken, tol)
            taken = union(taken + [list(s) for s in spans], tol)
            # 0度をまたぐ円弧をつなぎ直す
            if len(spans) > 1 and spans[0][0] < tol and spans[-1][1] > TAU - tol:
                head = spans.pop(0)
                spans[-1][1] = TAU + head[1]
            for a, b in spans:
                result.append((layer, ("arc", c, r, a, b - a)))
    return result


# ---------------------------------------------------------------- 投影・断面・平面

AXES = {"x": (1, 0, 0), "-x": (-1, 0, 0), "y": (0, 1, 0),
        "-y": (0, -1, 0), "z": (0, 0, 1), "-z": (0, 0, -1)}


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def neg(a):
    return tuple(-v for v in a)


def view_axes(front, up):
    """各ビューの (視点の向き, 図面の右方向) を返す"""
    n, u = AXES[front], AXES[up]
    r = cross(u, n)
    if r == (0, 0, 0):
        raise ConvertError("--front と --up には別の軸を指定してください")
    iso = tuple(a + b + c for a, b, c in zip(n, r, u))
    return {
        "front": (n, r), "back": (neg(n), neg(r)),
        "right": (r, neg(n)), "left": (neg(r), n),
        "top": (u, r), "bottom": (neg(u), r),
        "iso": (iso, cross(u, iso)),
        "iso_back": (neg(iso), neg(cross(u, iso))),     # 等角図の反対側(GUIの面選びで使う)
    }


def compound_prims(compound):
    if compound is None or compound.IsNull():
        return []
    static(BRepLib, "BuildCurves3d")(compound)
    prims = (edge_to_prim(static(TopoDS, "Edge")(e)) for e in explore(compound, TopAbs_EDGE))
    return [p for p in prims if p]


def split_meridians(shape):
    """
    回転体(トーラスなど)の継ぎ目の線を、外形線とかくれ線が切り替わる位置で分割する。
    継ぎ目が投影図の輪郭と重なると、隠線処理が1本の線全体をまとめて「隠れている」と
    判定することがあるため、あらかじめ分けておく。
    """
    points = []
    for f in explore(shape, TopAbs_FACE):
        face = static(TopoDS, "Face")(f)
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() == GeomAbs_Torus:
            axis = surface.Torus().Axis()
        elif surface.GetType() == GeomAbs_SurfaceOfRevolution:
            axis = surface.AxeOfRevolution()
        else:
            continue
        origin, direction = axis.Location(), gp_Vec(axis.Direction())
        for e in explore(face, TopAbs_EDGE):
            edge = static(TopoDS, "Edge")(e)
            if static(BRep_Tool, "Degenerated")(edge):
                continue
            curve = BRepAdaptor_Curve(edge)
            first, last = curve.FirstParameter(), curve.LastParameter()

            def along(u):       # 接線の軸方向成分(符号が変わる所が分割位置)
                p, v = gp_Pnt(), gp_Vec()
                curve.D1(u, p, v)
                size = v.Magnitude()
                return (v.Dot(direction) / size if size > 1e-12 else 0.0), p, v

            # 軸を含む平面に乗っている線(子午線)だけを対象にする
            n = 48
            us = [first + (last - first) * (i + 0.5) / n for i in range(n)]
            values = [along(u) for u in us]
            meridian = all(
                abs(gp_Vec(origin, p).Crossed(direction).Dot(v)) < 1e-6 * (1 + v.Magnitude() * origin.Distance(p))
                for _, p, v in values)
            if not meridian:
                continue
            for a, b, (va, _, _), (vb, _, _) in zip(us, us[1:], values, values[1:]):
                if va * vb >= 0:
                    continue
                for _ in range(60):
                    mid = (a + b) / 2
                    vm = along(mid)[0]
                    if va * vm > 0:
                        a, va = mid, vm
                    else:
                        b = mid
                points.append(along((a + b) / 2)[1])
    if not points:
        return shape

    unique = []
    for p in points:
        if all(p.Distance(q) > 1e-6 for q in unique):
            unique.append(p)
    args, tools = ShapeList(), ShapeList()
    args.Append(shape)
    for p in unique:
        tools.Append(BRepBuilderAPI_MakeVertex(p).Vertex())
    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(args)
    splitter.SetTools(tools)
    splitter.Build()
    if not splitter.IsDone() or splitter.Shape().IsNull():
        return shape
    return splitter.Shape()


def project_raw(shape, normal, xdir):
    """隠線処理をして、レイヤーごとの線を {レイヤー名: 図形リスト} で返す"""
    algo = HLRBRep_Algo()
    algo.Add(shape)
    algo.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*normal), gp_Dir(*xdir))))
    algo.Update()
    algo.Hide()
    out = HLRBRep_HLRToShape(algo)

    return {
        "VISIBLE": compound_prims(out.VCompound()) + compound_prims(out.OutLineVCompound()),
        "TANGENT": compound_prims(out.Rg1LineVCompound()),
        "HIDDEN": compound_prims(out.HCompound()) + compound_prims(out.OutLineHCompound()),
    }


def select_layers(raw, hidden, tangent):
    """必要なレイヤーだけを選び、重複線を整理する"""
    names = ["VISIBLE"] + ["TANGENT"] * tangent + ["HIDDEN"] * hidden
    return clean([(name, raw[name]) for name in names])


def to_xy(shape, origin, normal, xdir):
    """指定した平面がXY平面に重なるように形状を移動する"""
    trsf = gp_Trsf()
    trsf.SetTransformation(gp_Ax3(gp_Pnt(*origin), gp_Dir(*normal), gp_Dir(*xdir)))
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def section(shape, axis, value, axes):
    """軸に垂直な平面で切った断面の輪郭を作る"""
    box = bounds3d(shape)
    i = "xyz".index(axis)
    if not box[i] - TOL <= value <= box[i + 3] + TOL:
        raise ConvertError(f"断面 {axis}={value:g} は形状の範囲外です"
                           f"({axis} は {box[i]:.3f} 〜 {box[i + 3]:.3f} mm)")
    # 平面図・正面図・側面図のうち、この平面を正面から見るビューの向きに合わせる
    normal, xdir = next(axes[v] for v in ("front", "top", "right") if axes[v][0][i] != 0)
    origin = tuple(value if k == i else 0.0 for k in range(3))
    algo = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(*origin), gp_Dir(*normal)), False)
    algo.Approximation(True)
    algo.Build()
    if not algo.IsDone():
        raise ConvertError("断面の計算に失敗しました")
    prims = compound_prims(to_xy(algo.Shape(), origin, normal, xdir))
    if not prims:
        raise ConvertError(f"断面 {axis}={value:g} には線がありません")
    return clean([("SECTION", prims)])


def planar_faces(shape, axes):
    """平面を面積の大きい順に [(面, 面積, 外向きの法線), ...] で返す。同じ面積なら上面・正面を先にする"""
    found = []
    for f in explore(shape, TopAbs_FACE):
        face = static(TopoDS, "Face")(f)
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            continue
        props = GProp_GProps()
        static(BRepGProp, "SurfaceProperties")(face, props)
        plane = surface.Plane()
        d = plane.Axis().Direction()
        normal = (d.X(), d.Y(), d.Z())
        if plane.Direct() == (face.Orientation() == TopAbs_REVERSED):
            normal = neg(normal)
        found.append((face, abs(props.Mass()), normal))
    if not found:
        raise ConvertError("平面が見つかりませんでした")
    order = ("top", "front", "right", "left", "back", "bottom", None)
    return sorted(found, key=lambda item: (-round(item[1], 3), order.index(facing_view(item[2], axes))))


def facing_view(normal, axes):
    """法線の向きと一致するビューの名前を返す。斜めの面は None"""
    for name in VIEW_NAMES[:6]:
        if sum(a * b for a, b in zip(normal, axes[name][0])) > 1 - 1e-9:
            return name
    return None


def face_outline(face, normal, axes):
    """平面の輪郭(穴を含む)を、部品の外側から見た向きで作る"""
    plane = BRepAdaptor_Surface(face).Plane()
    o, x = plane.Location(), plane.XAxis().Direction()
    name = facing_view(normal, axes)
    xdir = axes[name][1] if name else (x.X(), x.Y(), x.Z())
    moved = to_xy(face, (o.X(), o.Y(), o.Z()), normal, xdir)
    return clean([("FACE", compound_prims(moved))])


# ---------------------------------------------------------------- 配置とDXF出力

def arrange(views, angle="third", gap=None):
    """正面図の左下を原点にして第三角法・第一角法で並べるための、ビューごとの移動量を返す"""
    boxes = {name: bounds2d([p for _, p in items]) for name, items in views.items()}
    base = boxes.get("front") or next(iter(boxes.values()))
    if gap is None:
        gap = max(max(b[2] - b[0], b[3] - b[1]) for b in boxes.values()) * 0.25

    flip = angle == "first"
    east, west = ("left", "right") if flip else ("right", "left")
    north, south = ("bottom", "top") if flip else ("top", "bottom")
    shift = {}

    # front と同じ列のビューはXを、同じ行のビューはYをそろえたまま動かす
    right_edge, left_edge, top_edge, bottom_edge = base[2], base[0], base[3], base[1]
    if "front" in boxes:
        shift["front"] = (0.0, 0.0)
    if north in boxes:
        b = boxes[north]
        shift[north] = (0.0, top_edge + gap - b[1])
        upper = shift[north][1]
        upper_mid = upper + (b[1] + b[3]) / 2
    else:
        upper_mid = None
    if south in boxes:
        b = boxes[south]
        shift[south] = (0.0, bottom_edge - gap - b[3])
    if west in boxes:
        b = boxes[west]
        shift[west] = (left_edge - gap - b[2], 0.0)
    for name in (east, "back"):
        if name in boxes:
            b = boxes[name]
            shift[name] = (right_edge + gap - b[0], 0.0)
            right_edge += gap + b[2] - b[0]
    if "iso" in boxes:      # 等角図は右上の空いた場所に置く
        b = boxes["iso"]
        only = len(boxes) == 1
        dy = 0.0 if only else top_edge + gap - b[1]
        if upper_mid is not None:
            dy = max(dy, upper_mid - (b[1] + b[3]) / 2)
        shift["iso"] = (0.0 if only else base[2] + gap - b[0], dy)

    origin = boxes["front"][:2] if "front" in boxes else None
    if origin is None:
        origin = (min(b[0] + shift[n][0] for n, b in boxes.items()),
                  min(b[1] + shift[n][1] for n, b in boxes.items()))
    return {name: (dx - origin[0], dy - origin[1]) for name, (dx, dy) in shift.items()}


def layout(views, angle="third", gap=None):
    """ビューを並べて [(レイヤー名, 図形, 移動量), ...] にする"""
    shift = arrange(views, angle, gap)
    return [(layer, prim, shift[name]) for name, items in views.items() for layer, prim in items]


def write_dxf(items, path, lineweight=0.0):
    """DXFに書き出す。lineweight は線の太さ[mm]"""
    weight = round(lineweight * 100)
    if weight not in VALID_DXF_LINEWEIGHTS:
        raise ConvertError(f"線の太さ {lineweight:g} mm はDXFで使えません")
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4         # mm
    doc.header["$MEASUREMENT"] = 1
    doc.linetypes.add("HIDDEN", pattern=[4.5, 3.0, -1.5], description="Hidden __ __ __ __")
    styles = {"VISIBLE": (7, "CONTINUOUS"), "HIDDEN": (3, "HIDDEN"), "TANGENT": (8, "CONTINUOUS"),
              "SECTION": (7, "CONTINUOUS"), "FACE": (7, "CONTINUOUS")}
    for name in dict.fromkeys(layer for layer, _, _ in items):
        color, linetype = styles[name]
        doc.layers.add(name, color=color, linetype=linetype, lineweight=weight)

    msp = doc.modelspace()
    lo, hi = [math.inf] * 2, [-math.inf] * 2
    for layer, prim, (dx, dy) in items:
        attr = {"layer": layer}

        def mv(p):
            return (p[0] + dx, p[1] + dy)

        box = prim_box(prim)
        lo = [min(a, b) for a, b in zip(lo, mv(box[:2]))]
        hi = [max(a, b) for a, b in zip(hi, mv(box[2:]))]

        if prim[0] == "line":
            msp.add_line(mv(prim[1]), mv(prim[2]), attr)
        elif prim[0] == "arc":
            _, c, r, start, sweep = prim
            if sweep > TAU - min(TOL / r, 0.01):
                msp.add_circle(mv(c), r, attr)
            else:
                msp.add_arc(mv(c), r, math.degrees(start), math.degrees(start + sweep), dxfattribs=attr)
        elif prim[0] == "ellipse":
            _, c, major, ratio, s, e = prim
            if e - s > TAU - 1e-6:
                s, e = 0.0, TAU
            msp.add_ellipse(mv(c), major, ratio, s, e, attr)
        else:
            _, degree, poles, knots, weights = prim[:5]
            spline = msp.add_spline(degree=degree, dxfattribs=attr)
            spline.control_points = [(*mv(p), 0) for p in poles]
            spline.knots = knots
            if weights:
                spline.weights = weights

    # 破線の細かさを部品の大きさに合わせる
    doc.header["$LTSCALE"] = round(min(max(max(hi[0] - lo[0], hi[1] - lo[1]) / 300, 0.05), 50), 3)
    doc.header["$EXTMIN"], doc.header["$EXTMAX"] = (*lo, 0), (*hi, 0)
    doc.set_modelspace_vport(height=(hi[1] - lo[1]) * 1.1 or 1,
                             center=((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2))
    doc.saveas(path)
    return hi[0] - lo[0], hi[1] - lo[1]


# ---------------------------------------------------------------- コマンドライン

def parse_args(argv):
    ap = argparse.ArgumentParser(
        description="STEPファイルから2DのDXFファイルを作成します(単位mm・実寸)")
    ap.add_argument("step", nargs="+", type=Path, help="STEPファイル(複数可)")
    ap.add_argument("-o", "--output", type=Path, help="出力DXF(省略時は入力と同じ場所・同じ名前)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--views", default="front,top,right",
                      help="描くビュー。" + ",".join(VIEW_NAMES) + " からカンマ区切り(既定: front,top,right)")
    mode.add_argument("--section", metavar="軸=位置", help="断面を出力。例: --section z=10")
    mode.add_argument("--face", action="store_true", help="一番広い平面の輪郭だけを出力")
    ap.add_argument("--angle", choices=("third", "first"), default="third",
                    help="third=第三角法(既定) / first=第一角法")
    ap.add_argument("--up", choices=AXES, default="z", help="モデルの上方向(既定: z)")
    ap.add_argument("--front", choices=AXES, default="-y", help="正面図を見る側(既定: -y)")
    ap.add_argument("--no-hidden", action="store_true", help="かくれ線を描かない")
    ap.add_argument("--tangent", action="store_true", help="フィレットなどの接線エッジも描く")
    ap.add_argument("--lineweight", type=float, default=0.0, metavar="MM",
                    help="線の太さ mm(既定: 0)。0, 0.13, 0.18, 0.25, 0.35, 0.5 など")
    ap.add_argument("--gap", type=float, help="ビューの間隔 mm(省略時は自動)")
    # "--front -y" の "-y" がオプションと誤解されないようにつなげる
    fixed, argv = [], list(argv)
    while argv:
        a = argv.pop(0)
        if a in ("--up", "--front") and argv and argv[0] in AXES:
            a += "=" + argv.pop(0)
        fixed.append(a)
    args = ap.parse_args(fixed)

    args.views = list(dict.fromkeys(v.strip().lower() for v in args.views.split(",") if v.strip()))
    bad = [v for v in args.views if v not in VIEW_NAMES]
    if bad or not args.views:
        ap.error(f"--views に使えない名前があります: {', '.join(bad) or '(空)'}")
    if args.section:
        axis, _, value = args.section.lower().partition("=")
        try:
            args.section = (axis.strip(), float(value))
        except ValueError:
            ap.error("--section は z=10 の形で指定してください")
        if args.section[0] not in ("x", "y", "z"):
            ap.error("--section の軸は x, y, z のどれかです")
    if round(args.lineweight * 100) not in VALID_DXF_LINEWEIGHTS:
        ap.error("--lineweight に使える値: " + ", ".join(f"{w / 100:g}" for w in VALID_DXF_LINEWEIGHTS))
    if args.output and len(args.step) > 1:
        ap.error("-o は入力が1ファイルのときだけ使えます")
    return args


def convert(src, dst, args):
    if not src.is_file():
        raise ConvertError("ファイルが見つかりません")
    axes = view_axes(args.front, args.up)
    shape = read_step(src)
    if args.section:
        views = {"front": section(shape, *args.section, axes)}
    elif args.face:
        face, _, normal = planar_faces(shape, axes)[0]
        views = {"front": face_outline(face, normal, axes)}
    else:
        views = {}
        shape = split_meridians(shape)
        for name in args.views:
            items = select_layers(project_raw(shape, *axes[name]), not args.no_hidden, args.tangent)
            if items:
                views[name] = items
    if not any(views.values()):
        raise ConvertError("描ける線がありませんでした")
    items = layout(views, args.angle, args.gap)
    return len(items), write_dxf(items, dst, args.lineweight)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    failed = 0
    for src in args.step:
        dst = args.output or src.with_suffix(".dxf")
        t = time.time()
        try:
            count, (w, h) = convert(src, dst, args)
        except (ConvertError, OSError) as e:
            print(f"エラー: {src}: {e}", file=sys.stderr)
            failed += 1
            continue
        print(f"{src.name} -> {dst}  (図形 {count} 個, {w:.2f} x {h:.2f} mm, {time.time() - t:.1f} 秒)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
