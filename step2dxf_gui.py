#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 hakoshiro
"""
step2dxf_gui.py - プレビューを見ながらSTEPファイルを2DのDXFファイルに変換する

    python step2dxf_gui.py [ファイル.step]

形状の計算は別プロセスで行う。重いファイルでも画面は固まらず、計算側が異常終了しても
画面は残る。変換そのものの処理は step2dxf.py にある。
"""
import math
import multiprocessing as mp
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

VIEW_LABELS = {"front": "正面", "back": "背面", "left": "左側面", "right": "右側面",
               "top": "平面(上)", "bottom": "下面", "iso": "等角図"}
# ビュー選択ボタンの位置 (行, 列)。第三角法の並び。第一角法では上下と左右が入れ替わる
VIEW_CELLS = {"top": (0, 1), "iso": (0, 3), "left": (1, 0), "front": (1, 1),
              "right": (1, 2), "back": (1, 3), "bottom": (2, 1)}
SWAP = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}
AXIS_LABELS = {"+X": "x", "-X": "-x", "+Y": "y", "-Y": "-y", "+Z": "z", "-Z": "-z"}
WEIGHTS = ("0", "0.05", "0.09", "0.13", "0.18", "0.25", "0.35", "0.5", "0.7", "1")
COLORS = {"VISIBLE": "#111111", "HIDDEN": "#16913f", "TANGENT": "#8a8a8a",
          "SECTION": "#111111", "FACE": "#111111"}
MAX_FACES = 200


# ---------------------------------------------------------------- 計算側(別プロセス)

def face_polygons(core, face):
    """面の輪郭を3Dの多角形のリストにする。先頭が外周、残りが穴"""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.GeomAbs import GeomAbs_Line
    from OCP.TopAbs import TopAbs_REVERSED, TopAbs_WIRE
    from OCP.TopoDS import TopoDS

    outer = core.static(BRepTools, "OuterWire")(face)
    polygons = []
    for w in core.explore(face, TopAbs_WIRE):
        wire = core.static(TopoDS, "Wire")(w)
        exp, points = BRepTools_WireExplorer(wire, face), []
        while exp.More():
            edge = exp.Current()
            curve = BRepAdaptor_Curve(edge)
            a, b = curve.FirstParameter(), curve.LastParameter()
            if edge.Orientation() == TopAbs_REVERSED:
                a, b = b, a
            n = 1 if curve.GetType() == GeomAbs_Line else 24
            for i in range(n):
                p = curve.Value(a + (b - a) * i / n)
                points.append((p.X(), p.Y(), p.Z()))
            exp.Next()
        if len(points) >= 3:
            polygons.insert(0 if wire.IsSame(outer) else len(polygons), points)
    return polygons


def worker(conn):
    """画面側からの依頼 (種類, 引数...) を順番に計算して (依頼, 成功?, 結果) を返す"""
    core = shape = split = None
    raw = {}
    while True:
        try:
            request = conn.recv()
        except (EOFError, OSError):
            return
        kind = request[0]
        try:
            if core is None:
                import step2dxf as core
            if kind == "load":
                shape = core.read_step(request[1])
                split, raw = None, {}
                result = core.bounds3d(shape)
            elif kind == "view":
                _, name, up, front, tangent = request
                key = (name, up, front)
                if key not in raw:
                    if split is None:
                        split = core.split_meridians(shape)
                    raw[key] = core.project_raw(split, *core.view_axes(front, up)[name])
                # かくれ線あり・なしの両方を返し、画面側ですぐ切り替えられるようにする
                result = core.select_layers(raw[key], True, tangent)
            elif kind == "section":
                _, axis, value, up, front = request
                result = core.section(shape, axis, value, core.view_axes(front, up))
            elif kind == "faces":
                _, up, front = request
                axes = core.view_axes(front, up)
                result = []
                for face, area, normal in core.planar_faces(shape, axes)[:MAX_FACES]:
                    outline = core.face_outline(face, normal, axes)
                    if not outline:
                        continue
                    x0, y0, x1, y1 = core.bounds2d([p for _, p in outline])
                    result.append({"outline": outline, "area": area, "normal": normal,
                                   "facing": core.facing_view(normal, axes),
                                   "size": (x1 - x0, y1 - y0), "polygons": face_polygons(core, face)})
            answer = (request, True, result)
        except ModuleNotFoundError as e:
            answer = (request, False, f"必要なライブラリがありません: {e.name}\nREADME.md の「インストール」を見てください。")
        except Exception as e:
            known = core is not None and isinstance(e, core.ConvertError)
            answer = (request, False, str(e) if known else f"計算中にエラーが起きました: {type(e).__name__}: {e}")
        try:
            conn.send(answer)
        except (BrokenPipeError, OSError):
            return


# ---------------------------------------------------------------- プレビュー

def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def unit(v):
    size = math.sqrt(dot(v, v))
    return tuple(x / size for x in v)


class Preview(tk.Canvas):
    """図面のプレビュー。ホイールで拡大縮小、ドラッグで移動、ダブルクリックで全体表示"""

    def __init__(self, master, **kw):
        super().__init__(master, background="white", highlightthickness=0, **kw)
        self.items, self.labels, self.frame = [], [], None
        self.weight, self.scale_, self.ox, self.oy = 0.0, 1.0, 0.0, 0.0
        self.message, self.fitted, self._later, self._drag = "", True, None, None
        self.bind("<Configure>", lambda e: self.fit() if self.fitted else self.redraw())
        self.bind("<MouseWheel>", lambda e: self.zoom(e.x, e.y, 1.2 if e.delta > 0 else 1 / 1.2))
        self.bind("<Button-4>", lambda e: self.zoom(e.x, e.y, 1.2))
        self.bind("<Button-5>", lambda e: self.zoom(e.x, e.y, 1 / 1.2))
        for b in (1, 2):
            self.bind(f"<ButtonPress-{b}>", lambda e: setattr(self, "_drag", (e.x, e.y)))
            self.bind(f"<B{b}-Motion>", self.pan)
        self.bind("<Double-Button-1>", lambda e: self.fit())

    def show(self, items, labels=(), frame=None, weight=0.0, message=""):
        """frame=(xmin, ymin, xmax, ymax) が前回と同じなら、拡大位置を保ったまま描き直す"""
        same = (frame is not None and self.frame is not None
                and all(abs(a - b) < 1e-6 for a, b in zip(frame, self.frame)))
        self.items, self.labels, self.weight, self.message = items, list(labels), weight, message
        self.frame = frame
        if same:
            self.redraw()
        else:
            self.fit()

    def fit(self):
        self.fitted = True
        w, h = self.winfo_width(), self.winfo_height()
        if self.frame and w > 10 and h > 10:
            x0, y0, x1, y1 = self.frame
            margin = 44
            self.scale_ = min(max(w - 2 * margin, 20) / max(x1 - x0, 1e-6),
                              max(h - 2 * margin, 20) / max(y1 - y0, 1e-6))
            self.ox = w / 2 - (x0 + x1) / 2 * self.scale_
            self.oy = h / 2 + (y0 + y1) / 2 * self.scale_
        self.redraw()

    def zoom(self, x, y, factor):
        if not self.items or not 1e-4 < self.scale_ * factor < 1e6:
            return
        self.fitted = False
        self.scale_ *= factor
        self.ox, self.oy = x + (self.ox - x) * factor, y + (self.oy - y) * factor
        self.scale("all", x, y, factor, factor)
        if self._later:             # 拡大が落ち着いたら曲線をなめらかに描き直す
            self.after_cancel(self._later)
        self._later = self.after(150, self.redraw)

    def pan(self, e):
        if not self._drag or not self.items:
            return
        dx, dy = e.x - self._drag[0], e.y - self._drag[1]
        self._drag = (e.x, e.y)
        self.fitted = False
        self.ox, self.oy = self.ox + dx, self.oy + dy
        self.move("all", dx, dy)

    def redraw(self):
        self._later = None
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if self.message:
            self.create_text(w / 2, h / 2, text=self.message, fill="#666666",
                             width=max(w - 60, 100), justify="center", font="TkDefaultFont")
        s, ox, oy = self.scale_, self.ox, self.oy
        width = max(1, round(self.weight * 96 / 25.4))
        # 外形線がかくれ線の上に来るように描く
        for layer, prim, (dx, dy) in sorted(self.items, key=lambda i: i[0] != "HIDDEN"):
            xy = [c for x, y in outline_points(prim, s)
                  for c in (ox + (x + dx) * s, oy - (y + dy) * s)]
            options = {"dash": (6, 4)} if layer == "HIDDEN" else {}
            self.create_line(*xy, fill=COLORS[layer], width=width, **options)
        for text, x, y in self.labels:
            self.create_text(ox + x * s, oy - y * s + 8, text=text, anchor="n",
                             fill="#8a8a8a", font="TkDefaultFont")


def outline_points(prim, scale):
    """画面上でなめらかに見える点数で図形を折れ線にする"""
    import step2dxf as core
    if prim[0] == "arc":
        n = int(abs(prim[4]) * math.sqrt(max(prim[2] * scale, 1)) * 2) + 3
    elif prim[0] == "ellipse":
        n = int(abs(prim[5] - prim[4]) * math.sqrt(max(math.hypot(*prim[2]) * scale, 1)) * 2) + 3
    else:
        n = 2
    return core.sample(prim, min(max(n, 5), 400))


class ModelView(tk.Canvas):
    """モデルを斜めから見た図に、選んだ面や切断面を重ねて表示する。on_pick を渡すとクリックで面を選べる"""

    def __init__(self, master, on_pick=None, **kw):
        super().__init__(master, background="white", highlightthickness=1,
                         highlightbackground="#c8c8c8", cursor="hand2" if on_pick else "", **kw)
        self.on_pick, self.faces, self.lines, self.selected, self.extent = on_pick, [], [], None, ()
        self.direction, self.xdir, self.ydir = (1, 1, 1), (1, 0, 0), (0, 1, 0)
        self.bind("<Configure>", lambda e: self.redraw())
        if on_pick:
            self.bind("<Button-1>", self.click)

    def show(self, faces, lines, direction, xdir, selected, extent=()):
        """extent は、線のほかに枠内へ収めたい3Dの点"""
        self.extent = extent
        self.faces, self.lines, self.selected = faces, lines, selected
        n, x = unit(direction), unit(xdir)
        y = (n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0])
        self.direction, self.xdir, self.ydir = n, x, y
        self.redraw()

    def clear(self):
        self.lines = []
        self.redraw()

    def flat(self, p):
        return dot(p, self.xdir), dot(p, self.ydir)

    def redraw(self):
        import step2dxf as core
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if not self.lines or w < 20:
            return
        x0, y0, x1, y1 = core.bounds2d([p for _, p in self.lines])
        for x, y in map(self.flat, self.extent):
            x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
        self.s = min((w - 20) / max(x1 - x0, 1e-6), (h - 20) / max(y1 - y0, 1e-6))
        self.ox = w / 2 - (x0 + x1) / 2 * self.s
        self.oy = h / 2 + (y0 + y1) / 2 * self.s

        def screen(points):
            return [c for x, y in points for c in (self.ox + x * self.s, self.oy - y * self.s)]

        if self.selected is not None and self.selected < len(self.faces):
            polygons = self.faces[self.selected]["polygons"]
            for i, polygon in enumerate(polygons):
                self.create_polygon(*screen(map(self.flat, polygon)), outline="#1a6fd4",
                                    fill="#bcd9fb" if i == 0 else "white", width=2)
        for _, prim in self.lines:
            self.create_line(*screen(core.sample(prim, 25)), fill="#444444")

    def click(self, e):
        if not self.lines:
            return
        x, y = (e.x - self.ox) / self.s, (self.oy - e.y) / self.s
        best, depth = None, -math.inf
        for i, face in enumerate(self.faces):
            slope = dot(face["normal"], self.direction)
            if slope < 1e-6 or not face["polygons"]:        # 裏を向いた面は選べない
                continue
            if not inside(x, y, [self.flat(p) for p in face["polygons"][0]]):
                continue
            if any(inside(x, y, [self.flat(p) for p in hole]) for hole in face["polygons"][1:]):
                continue
            # 重なっている面のうち、一番手前のものを選ぶ
            p0 = face["polygons"][0][0]
            q = tuple(a * x + b * y for a, b in zip(self.xdir, self.ydir))
            t = dot(face["normal"], tuple(a - b for a, b in zip(p0, q))) / slope
            if t > depth + 1e-6:
                best, depth = i, t
        if best is not None:
            self.on_pick(best)


def inside(x, y, polygon):
    """点が多角形の内側にあるか"""
    result = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            result = not result
    return result


# ---------------------------------------------------------------- 画面

class App:
    def __init__(self, root, path=None):
        self.root = root
        self.unit = max(root.winfo_fpixels("1i") / 96, 1)       # 高解像度画面での拡大率
        self.path, self.bounds = None, None
        self.cache, self.waiting = {}, None
        self.face_index, self.output = 0, None
        self.process = self.conn = None
        self._section_later = None

        root.title("STEP → DXF 変換")
        # 画面からはみ出さない大きさで開く
        w, h = root.winfo_screenwidth() * 0.92, root.winfo_screenheight() * 0.86
        root.geometry(f"{int(min(1120 * self.unit, w))}x{int(min(760 * self.unit, h))}")
        root.minsize(int(min(820 * self.unit, w)), int(min(600 * self.unit, h)))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Control-o>", lambda e: self.open())
        root.bind("<Control-s>", lambda e: self.save())
        self.build()
        self.start_worker()
        self.refresh()
        self.poll()
        if path:
            self.load(path)

    # ---- 部品の配置

    def build(self):
        u = self.unit
        side = ttk.Frame(self.root, padding=int(10 * u), width=int(316 * u))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        main = ttk.Frame(self.root)
        main.pack(side="left", fill="both", expand=True)

        self.open_button = ttk.Button(side, text="STEPファイルを開く…", command=self.open)
        self.open_button.pack(fill="x", ipady=3)
        self.file_label = ttk.Label(side, text="ファイルが開かれていません", foreground="#666666",
                                    wraplength=int(290 * u))
        self.file_label.pack(fill="x", pady=(4, 8))

        # 下から順に置き、画面が低くても保存ボタンが隠れないようにする
        self.save_button = ttk.Button(side, text="DXFに書き出す…", command=self.save)
        self.save_button.pack(side="bottom", fill="x", ipady=6)
        line = ttk.Frame(side)
        line.pack(side="bottom", fill="x", pady=8)
        ttk.Label(line, text="線の太さ").pack(side="left")
        self.weight = tk.StringVar(value="0")
        box = ttk.Combobox(line, textvariable=self.weight, values=WEIGHTS, width=6, state="readonly")
        box.pack(side="left", padx=6)
        box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(line, text="mm(0 = 一番細い線)").pack(side="left")

        pose = ttk.LabelFrame(side, text="モデルの向き", padding=int(8 * u))
        pose.pack(side="bottom", fill="x")
        self.up, self.front = tk.StringVar(value="+Z"), tk.StringVar(value="-Y")
        for col, (text, var) in enumerate((("上方向", self.up), ("正面", self.front))):
            ttk.Label(pose, text=text).grid(row=0, column=col * 2, padx=(0 if col == 0 else 14, 4))
            c = ttk.Combobox(pose, textvariable=var, values=list(AXIS_LABELS), width=5, state="readonly")
            c.grid(row=0, column=col * 2 + 1)
            c.bind("<<ComboboxSelected>>", lambda e, v=var: self.pose_changed(v))

        self.mode = tk.StringVar(value="views")
        modes = ttk.Frame(side)
        modes.pack(fill="x")
        for i, (value, text) in enumerate((("views", "投影図"), ("section", "断面"), ("face", "面の輪郭"))):
            self.toggle(modes, text, self.mode, value=value).grid(row=0, column=i, sticky="ew")
            modes.columnconfigure(i, weight=1, uniform="mode")
        self.panel = ttk.Frame(side)
        self.panel.pack(fill="both", expand=True, pady=8)
        self.build_views()
        self.build_section()
        self.build_faces()

        self.preview = Preview(main)
        self.preview.pack(fill="both", expand=True)
        bar = ttk.Frame(main, padding=(int(8 * u), 4))
        bar.pack(fill="x")
        self.status = ttk.Label(bar, text="")
        self.status.pack(side="left")
        ttk.Button(bar, text="全体表示", command=self.preview.fit).pack(side="right")
        ttk.Label(bar, text="ホイール: 拡大縮小 / ドラッグ: 移動", foreground="#666666").pack(side="right", padx=10)
        self.progress = ttk.Progressbar(bar, mode="indeterminate", length=int(90 * u))

    def toggle(self, master, text, variable, value=None):
        """押し込み式のボタン。value を渡すと択一、渡さないとオン・オフ"""
        options = dict(text=text, variable=variable, indicatoron=False, command=self.refresh,
                       selectcolor="#bcd9fb", background="#f4f4f4", activebackground="#e3eefb",
                       relief="flat", offrelief="flat", overrelief="flat", borderwidth=1,
                       highlightthickness=1, highlightbackground="#b5b5b5", padx=4, pady=5)
        if value is None:
            return tk.Checkbutton(master, **options)
        return tk.Radiobutton(master, value=value, **options)

    def build_views(self):
        f = self.views_panel = ttk.Frame(self.panel)
        ttk.Label(f, text="出力する面(複数選べます)").pack(anchor="w", pady=(0, 4))
        self.cross = ttk.Frame(f)
        self.cross.pack(fill="x")
        self.views, self.view_buttons = {}, {}
        for name, label in VIEW_LABELS.items():
            self.views[name] = tk.BooleanVar(value=name in ("front", "top", "right"))
            self.view_buttons[name] = self.toggle(self.cross, label, self.views[name])
        for i in range(4):
            self.cross.columnconfigure(i, weight=1, uniform="view")
        self.hidden, self.tangent = tk.BooleanVar(value=True), tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="かくれ線を出力する", variable=self.hidden,
                        command=self.refresh).pack(anchor="w", pady=(12, 2))
        ttk.Checkbutton(f, text="接線エッジ(フィレットの境目など)を出力する", variable=self.tangent,
                        command=self.refresh).pack(anchor="w", pady=2)
        self.angle = tk.StringVar(value="third")
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=(10, 0))
        ttk.Label(row, text="並べ方").pack(side="left", padx=(0, 8))
        for value, text in (("third", "第三角法"), ("first", "第一角法")):
            ttk.Radiobutton(row, text=text, value=value, variable=self.angle,
                            command=self.refresh).pack(side="left", padx=(0, 8))

    def build_section(self):
        f = self.section_panel = ttk.Frame(self.panel)
        ttk.Label(f, text="切る向き").pack(anchor="w", pady=(0, 4))
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.axis = tk.StringVar(value="z")
        for i, axis in enumerate("xyz"):
            b = self.toggle(row, f"{axis.upper()}軸に垂直", self.axis, value=axis)
            b.configure(command=self.section_centre)
            b.grid(row=0, column=i, sticky="ew")
            row.columnconfigure(i, weight=1, uniform="axis")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(12, 2))
        ttk.Label(row, text="位置").pack(side="left")
        self.position = tk.StringVar(value="0")
        entry = ttk.Entry(row, textvariable=self.position, width=11, justify="right")
        entry.pack(side="left", padx=6)
        entry.bind("<Return>", lambda e: self.position_typed())
        entry.bind("<FocusOut>", lambda e: self.position_typed())
        ttk.Label(row, text="mm").pack(side="left")
        self.slider = ttk.Scale(f, from_=0, to=1, command=self.slider_moved)
        self.slider.pack(fill="x", pady=4)
        self.range_label = ttk.Label(f, text="", foreground="#666666")
        self.range_label.pack(anchor="w")
        ttk.Label(f, text="切る位置").pack(anchor="w", pady=(12, 4))
        self.locator = ModelView(f, height=int(170 * self.unit))
        self.locator.pack(fill="x")

    def build_faces(self):
        u = self.unit
        f = self.face_panel = ttk.Frame(self.panel)
        ttk.Label(f, text="出力する面(図をクリックしても選べます)").pack(anchor="w", pady=(0, 4))
        self.back = tk.BooleanVar(value=False)
        self.picker = ModelView(f, self.pick_face, height=int(170 * u))
        self.picker.pack(fill="x")
        ttk.Checkbutton(f, text="反対側から見る", variable=self.back,
                        command=self.refresh).pack(anchor="w", pady=4)
        box = ttk.Frame(f)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("side", "size", "area"), show="headings",
                                 height=5, selectmode="browse")
        for name, text, width in (("side", "向き", 66), ("size", "大きさ mm", 124), ("area", "面積 mm²", 80)):
            self.tree.heading(name, text=text)
            self.tree.column(name, width=int(width * u), anchor="w" if name == "side" else "e")
        scroll = ttk.Scrollbar(box, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.tree_selected)
        self.tree_key = None

    # ---- 計算プロセスとのやりとり

    def start_worker(self):
        self.stop_worker()
        context = mp.get_context("spawn")
        self.conn, child = context.Pipe()
        self.process = context.Process(target=worker, args=(child,), daemon=True)
        self.process.start()
        child.close()

    def stop_worker(self):
        if self.process:
            self.conn.close()
            self.process.terminate()
            self.process.join(2)
        self.process = self.conn = self.waiting = None

    def request(self, key):
        """計算を1つだけ依頼する。終わるまで次は出さないので、常に最新の設定が優先される"""
        if self.waiting is None:
            self.waiting = key
            try:
                self.conn.send(key)
            except OSError:
                self.worker_died()

    def poll(self):
        try:
            while self.conn and self.conn.poll():
                key, ok, result = self.conn.recv()
                self.waiting = None
                self.received(key, ok, result)
        except (EOFError, OSError):
            self.worker_died()
        self.root.after(30, self.poll)

    def worker_died(self):
        failed = self.waiting
        self.start_worker()
        self.path = self.bounds = None
        self.cache.clear()
        self.file_label.configure(text="ファイルが開かれていません")
        self.refresh()
        if failed:
            messagebox.showerror("計算できませんでした",
                                 "形状の計算中に処理が異常終了しました。\n"
                                 "ファイルを開き直すか、CADからSTEPを書き出し直してみてください。")

    def received(self, key, ok, result):
        if key[0] == "load":
            if not ok:
                self.path = None
                self.file_label.configure(text="ファイルが開かれていません")
                self.refresh()
                messagebox.showerror("開けませんでした", f"{Path(key[1]).name}\n\n{result}")
                return
            self.bounds = result
            size = " × ".join(f"{result[i + 3] - result[i]:.2f}" for i in range(3))
            self.file_label.configure(text=f"{self.path.name}\n{size} mm")
            self.section_centre()
            return
        self.cache[key] = (ok, result)
        self.refresh()

    # ---- 操作

    def open(self):
        name = filedialog.askopenfilename(
            parent=self.root, title="STEPファイルを開く",
            filetypes=[("STEPファイル", "*.step *.stp *.STEP *.STP"), ("すべてのファイル", "*.*")])
        if name:
            self.load(name)

    def load(self, name):
        if self.waiting:            # 計算中なら打ち切って新しいファイルを優先する
            self.start_worker()
        self.path, self.bounds = Path(name).resolve(), None
        self.cache.clear()
        self.face_index, self.tree_key = 0, None
        self.file_label.configure(text=f"{self.path.name}\n読み込み中…")
        self.request(("load", str(self.path)))
        self.refresh()

    def pose_changed(self, changed):
        """上方向と正面が同じ軸になったら、もう一方を別の軸に直す"""
        if self.up.get()[1] == self.front.get()[1]:
            if changed is self.up:
                self.front.set({"Z": "-Y", "Y": "+Z", "X": "-Y"}[self.up.get()[1]])
            else:
                self.up.set({"Z": "+Y", "Y": "+Z", "X": "+Z"}[self.front.get()[1]])
        self.refresh()

    def section_range(self):
        i = "xyz".index(self.axis.get())
        return self.bounds[i], self.bounds[i + 3]

    def section_centre(self):
        if self.bounds:
            lo, hi = self.section_range()
            self.slider.configure(from_=lo, to=hi)
            self.range_label.configure(text=f"範囲 {lo:.3f} 〜 {hi:.3f} mm")
            self.set_position((lo + hi) / 2)
        self.refresh()

    def set_position(self, value):
        self.position.set(f"{value:.3f}".rstrip("0").rstrip("."))
        self.slider.configure(value=value)

    def slider_moved(self, value):
        if not self.bounds:
            return
        self.position.set(f"{float(value):.3f}".rstrip("0").rstrip("."))
        if self._section_later:
            self.root.after_cancel(self._section_later)
        self._section_later = self.root.after(60, self.refresh)

    def position_typed(self):
        if not self.bounds:
            return
        lo, hi = self.section_range()
        try:
            value = float(self.position.get())
        except ValueError:
            value = float(self.slider.get())
        self.set_position(min(max(value, lo), hi))
        self.refresh()

    def pick_face(self, index):
        self.face_index = index
        self.refresh()

    def tree_selected(self, _event):
        chosen = self.tree.selection()
        if chosen and int(chosen[0]) != self.face_index:
            self.face_index = int(chosen[0])
            self.turn_to_face()
            self.refresh()

    def turn_to_face(self):
        """選んだ面が見える側に、面選びの図を回す"""
        toward = dot(self.face_list()[self.face_index]["normal"], self.iso_axes(False)[0])
        if abs(toward) > 1e-6:
            self.back.set(toward < 0)

    # ---- 表示の更新

    def pose(self):
        return AXIS_LABELS[self.up.get()], AXIS_LABELS[self.front.get()]

    def axes(self):
        import step2dxf as core
        up, front = self.pose()
        return core.view_axes(front, up)

    def iso_axes(self, back):
        return self.axes()["iso_back" if back else "iso"]

    def face_list(self):
        ok, result = self.cache.get(("faces", *self.pose()), (False, None))
        return result if ok else []

    def wanted(self):
        """(プレビューに必要な計算, 左側の小さな図に必要な計算)"""
        pose, mode = self.pose(), self.mode.get()
        if mode == "views":
            return [("view", name, *pose, self.tangent.get())
                    for name in VIEW_LABELS if self.views[name].get()], []
        if mode == "section":
            value = round(float(self.slider.get()), 3)
            return [("section", self.axis.get(), value, *pose)], [("view", "iso", *pose, False)]
        return [("faces", *pose)], [("view", "iso_back" if self.back.get() else "iso", *pose, False)]

    def refresh(self):
        self._section_later = None
        mode = self.mode.get()
        for name, panel in (("views", self.views_panel), ("section", self.section_panel),
                            ("face", self.face_panel)):
            if name == mode and not panel.winfo_ismapped():
                panel.pack(fill="both", expand=True)
            elif name != mode:
                panel.pack_forget()
        for name, button in self.view_buttons.items():
            cell = VIEW_CELLS[SWAP.get(name, name) if self.angle.get() == "first" else name]
            button.grid(row=cell[0], column=cell[1], sticky="ew", padx=1, pady=1)

        self.output = None
        keys, extra = self.wanted() if self.bounds else ([], [])
        needed = [k for k in keys if k not in self.cache]
        missing = needed + [k for k in extra if k not in self.cache]
        if missing:
            self.request(missing[0])
        busy = self.waiting is not None
        if busy and not self.progress.winfo_ismapped():
            self.progress.pack(side="left", padx=10)
            self.progress.start(12)
        elif not busy and self.progress.winfo_ismapped():
            self.progress.stop()
            self.progress.pack_forget()

        if not self.bounds:
            self.status.configure(text="")
            text = "読み込み中…" if self.path else "STEPファイルを開くと、ここにプレビューが表示されます"
            self.preview.show([], message=text)
            self.picker.clear()
            self.locator.clear()
        elif needed:
            done = len(keys) - len(needed)
            self.status.configure(text="計算中…" + (f" {done}/{len(keys)}" if len(keys) > 1 else ""))
        else:
            self.draw(mode, keys)
        if self.bounds and extra:
            self.draw_model(mode, extra[0])
        self.save_button.configure(state="normal" if self.output else "disabled")

    def draw(self, mode, keys):
        import step2dxf as core
        weight = float(self.weight.get())
        errors = [result for ok, result in map(self.cache.get, keys) if not ok]
        if errors or not keys:
            self.status.configure(text="")
            self.preview.show([], message=errors[0] if errors else "出力する面を1つ以上選んでください")
            return

        labels = []
        if mode == "views":
            views = {}
            for key in keys:
                lines = [i for i in self.cache[key][1] if self.hidden.get() or i[0] != "HIDDEN"]
                if lines:
                    views[key[1]] = lines
            if not views:
                self.preview.show([], message="描ける線がありませんでした")
                return
            items = core.layout(views, self.angle.get())
            for name, (dx, dy) in core.arrange(views, self.angle.get()).items():
                x0, y0, x1, _ = core.bounds2d([p for _, p in views[name]])
                labels.append((VIEW_LABELS[name], (x0 + x1) / 2 + dx, y0 + dy))
            frame = None
        elif mode == "section":
            lines = self.cache[keys[0]][1]
            items = core.layout({"front": lines})
            # プレビューはモデル全体が入る枠で固定し、位置を動かしても図が動かないようにする
            shift = core.arrange({"front": lines})["front"]
            frame = self.section_frame(shift)
        else:
            faces = self.face_list()
            self.face_index = min(self.face_index, len(faces) - 1)
            face = faces[self.face_index]
            items, frame = core.layout({"front": face["outline"]}), None
            self.fill_tree(keys[0], faces)

        boxes = [(core.prim_box(p), d) for _, p, d in items]
        x0, y0 = (min(b[i] + d[i] for b, d in boxes) for i in (0, 1))
        x1, y1 = (max(b[i + 2] + d[i] for b, d in boxes) for i in (0, 1))
        self.preview.show(items, labels, frame or (x0, y0, x1, y1), weight)
        self.status.configure(text=f"出力サイズ {x1 - x0:.2f} × {y1 - y0:.2f} mm / 図形 {len(items)} 個")
        self.output = items

    def draw_model(self, mode, key):
        """左側の小さな図: 面選びの図、または断面の切断位置"""
        ok, lines = self.cache.get(key, (False, None))
        if not ok:
            return
        lines = [i for i in lines if i[0] != "HIDDEN"]
        if mode == "face":
            self.picker.show(self.face_list(), lines, *self.iso_axes(self.back.get()), self.face_index)
            return
        i = "xyz".index(self.axis.get())
        b, (j, k) = self.bounds, [a for a in range(3) if a != i]
        plane = []
        for u, v in ((j, k), (j + 3, k), (j + 3, k + 3), (j, k + 3)):
            p = [0.0] * 3
            p[i], p[j], p[k] = float(self.slider.get()), b[u], b[v]
            plane.append(tuple(p))
        self.locator.show([{"polygons": [plane]}], lines, *self.iso_axes(False), 0, self.corners())

    def corners(self):
        b = self.bounds
        return [(x, y, z) for x in (b[0], b[3]) for y in (b[1], b[4]) for z in (b[2], b[5])]

    def section_frame(self, shift):
        axes, axis = self.axes(), "xyz".index(self.axis.get())
        normal, xdir = next(axes[v] for v in ("front", "top", "right") if axes[v][0][axis] != 0)
        ydir = (normal[1] * xdir[2] - normal[2] * xdir[1], normal[2] * xdir[0] - normal[0] * xdir[2],
                normal[0] * xdir[1] - normal[1] * xdir[0])
        xs = [dot(c, xdir) + shift[0] for c in self.corners()]
        ys = [dot(c, ydir) + shift[1] for c in self.corners()]
        return min(xs), min(ys), max(xs), max(ys)

    def fill_tree(self, key, faces):
        if self.tree_key != key:
            self.tree_key = key
            self.tree.delete(*self.tree.get_children())
            for i, face in enumerate(faces):
                side = VIEW_LABELS[face["facing"]] if face["facing"] else "斜め"
                w, h = face["size"]
                self.tree.insert("", "end", iid=str(i),
                                 values=(side, f"{w:.2f} × {h:.2f}", f"{face['area']:.1f}"))
            self.turn_to_face()
            self.root.after_idle(self.refresh)
        chosen = str(self.face_index)
        if self.tree.selection() != (chosen,):
            self.tree.selection_set(chosen)
            self.tree.see(chosen)

    # ---- 書き出し

    def default_name(self):
        stem, mode = self.path.stem, self.mode.get()
        if mode == "section":
            return f"{stem}_{self.axis.get()}{self.position.get()}.dxf"
        if mode == "face":
            return f"{stem}_face{self.face_index + 1}.dxf"
        return f"{stem}.dxf"

    def save(self):
        if not self.output:
            return
        items = self.output
        name = filedialog.asksaveasfilename(
            parent=self.root, title="DXFに書き出す", defaultextension=".dxf",
            initialdir=self.path.parent, initialfile=self.default_name(),
            filetypes=[("DXFファイル", "*.dxf")])
        if name:
            self.write(items, name)

    def write(self, items, name):
        import step2dxf as core
        try:
            core.write_dxf(items, name, float(self.weight.get()))
        except PermissionError:
            messagebox.showerror("保存できませんでした",
                                 f"{name}\n\n書き込めません。CADでこのファイルを開いている場合は閉じてください。")
        except (OSError, core.ConvertError) as e:
            messagebox.showerror("保存できませんでした", f"{name}\n\n{e}")
        else:
            self.status.configure(text=f"保存しました: {name}")

    def close(self):
        self.stop_worker()
        self.root.destroy()


def main():
    mp.freeze_support()
    if sys.platform == "win32":     # 高解像度画面で文字や線がぼやけないようにする
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    try:
        import step2dxf  # noqa: F401
    except ModuleNotFoundError as e:
        root.withdraw()
        messagebox.showerror("起動できませんでした",
                             f"必要なライブラリがありません: {e.name}\n"
                             "README.md の「インストール」を見てください。")
        return 1
    App(root, sys.argv[1] if len(sys.argv) > 1 else None)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
