import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
import json, os, time, threading
import numpy as np

from utils import (
    load_asc, load_polygon_xy, save_polygon_xy,
    polygon_self_intersects, repair_polygon_order
)
from compute import (
    compute_volumes, VolumeParams,
    compute_remainder_polygon, RemainderParams,
    compute_difference_in_polygon, DiffPolygonParams
)
from report import (
    build_pdf, build_pdf_remainder, build_pdf_diff_polygon
)

# ---------------------- Редактор рисования полигона ----------------------
class PolygonEditor(tk.Toplevel):
    """Простой редактор: рисование полилинии кликами в произвольных местах."""
    def __init__(self, master, initial_points=None, title="Редактор полигона"):
        super().__init__(master)
        self.title(title)
        self.geometry("900x700")
        self.points = [] if initial_points is None else [tuple(p) for p in initial_points]
        self.closed = False

        import matplotlib
        matplotlib.use("TkAgg")
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        import matplotlib.pyplot as plt

        self.plt = plt
        self.fig, self.ax = plt.subplots(figsize=(7.5, 6))
        self.canvas = FigureCanvasTkAgg(self.fig, master=self)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        btns = tk.Frame(self); btns.pack(fill=tk.X, padx=8, pady=6)
        tk.Button(btns, text="Отменить точку", command=self.undo_point).pack(side=tk.LEFT)
        self.btn_close = tk.Button(btns, text="Замкнуть", command=self.toggle_close); self.btn_close.pack(side=tk.LEFT, padx=6)
        tk.Button(btns, text="Очистить", command=self.clear).pack(side=tk.LEFT, padx=6)
        tk.Button(btns, text="Сохранить как…", command=self.save_as).pack(side=tk.LEFT, padx=6)
        tk.Button(btns, text="Закрыть", command=self.destroy).pack(side=tk.RIGHT)

        self.status = tk.Label(self, anchor="w"); self.status.pack(fill=tk.X, padx=8, pady=(0,8))

        self.cid_click = self.canvas.mpl_connect("button_press_event", self.on_click)
        self.cid_move  = self.canvas.mpl_connect("motion_notify_event", self.on_move)

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.redraw()

    def destroy(self):
        try:
            if hasattr(self, "canvas"):
                for cid in (getattr(self, "cid_click", None),
                            getattr(self, "cid_move", None)):
                    if cid is not None:
                        self.canvas.mpl_disconnect(cid)
        except Exception:
            pass
        try:
            super().destroy()
        except Exception:
            pass

    def on_click(self, event):
        if event.inaxes != self.ax: return
        if event.button == 1:
            self.points.append((event.xdata, event.ydata))
            self.redraw()
        elif event.button == 3:
            self.toggle_close()

    def on_move(self, event):
        if not self.winfo_exists(): return
        if event.inaxes == self.ax:
            try:
                self.status.config(
                    text=f"X={event.xdata:.3f}, Y={event.ydata:.3f} | вершин: {len(self.points)} | {'замкнут' if self.closed else 'разомкнут'}"
                )
            except tk.TclError:
                return

    def undo_point(self):
        if self.points:
            self.points.pop()
            if len(self.points) < 3: self.closed = False
            self.redraw()

    def toggle_close(self):
        if len(self.points) >= 3:
            self.closed = not self.closed
            self.btn_close.config(text=("Разомкнуть" if self.closed else "Замкнуть"))
            self.redraw()

    def clear(self):
        self.points.clear(); self.closed = False
        self.btn_close.config(text="Замкнуть"); self.redraw()

    def save_as(self):
        if len(self.points) < 2:
            messagebox.showerror("Сохранение", "Недостаточно точек для сохранения.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".txt",
                                            filetypes=[("TXT/ASC", "*.txt *.asc"), ("Все файлы", "*.*")],
                                            initialfile="polygon.txt",
                                            title="Сохранить полигон (X;Y)")
        if not path: return
        pts = np.array(self.points, dtype=float)
        save_polygon_xy(path, pts, closed=self.closed)
        messagebox.showinfo("Сохранено", f"Полигон сохранён:\n{path}")

    def redraw(self):
        self.ax.clear(); self.ax.grid(True, alpha=0.3); self.ax.set_aspect("equal", adjustable="datalim")
        if self.points:
            xs, ys = zip(*self.points)
            self.ax.plot(xs, ys, "-o", lw=1.8)
            if self.closed and len(self.points) >= 3:
                self.ax.plot([xs[-1], xs[0]], [ys[-1], ys[0]], "-")
            xmin, xmax = min(xs), max(xs); ymin, ymax = min(ys), max(ys)
            dx = (xmax - xmin)*0.05 if xmax > xmin else 1.0
            dy = (ymax - ymin)*0.05 if ymax > ymin else 1.0
            self.ax.set_xlim(xmin - dx, xmax + dx); self.ax.set_ylim(ymin - dy, ymax + dy)
        self.ax.set_title(f"Редактор полигона — вершин: {len(self.points)} ({'замкнут' if self.closed else 'разомкнут'})")
        self.ax.set_xlabel("X"); self.ax.set_ylabel("Y")
        self.canvas.draw_idle()

# ----------- Редактор упорядочивания точек из файла -----------
class OrderPointsEditor(tk.Toplevel):
    """
    Выбор порядка по существующим точкам:
    - ЛКМ по точке: добавить её в путь (повтор не допускается).
    - ПКМ: замкнуть/разомкнуть путь.
    - Кнопки: Отменить точку, Очистить выбор, Открыть другой файл, Сохранить как...
    """
    def __init__(self, master, file_path: str):
        super().__init__(master)
        self.title("Упорядочить точки полигона")
        self.geometry("980x740")
        self.file_path = file_path
        self.closed = False
        self.points_all = None
        self.selected_idx = []

        import matplotlib
        matplotlib.use("TkAgg")
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        import matplotlib.pyplot as plt

        self.plt = plt
        self.fig, self.ax = plt.subplots(figsize=(8, 6.5))
        self.canvas = FigureCanvasTkAgg(self.fig, master=self)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        bar = tk.Frame(self); bar.pack(fill=tk.X, padx=8, pady=6)
        tk.Button(bar, text="Отменить точку", command=self.undo).pack(side=tk.LEFT)
        self.btn_close = tk.Button(bar, text="Замкнуть", command=self.toggle_close); self.btn_close.pack(side=tk.LEFT, padx=6)
        tk.Button(bar, text="Очистить выбор", command=self.clear_sel).pack(side=tk.LEFT, padx=6)
        tk.Button(bar, text="Открыть другой файл…", command=self.open_other).pack(side=tk.LEFT, padx=6)
        tk.Button(bar, text="Сохранить как…", command=self.save_as).pack(side=tk.LEFT, padx=6)
        tk.Button(bar, text="Закрыть", command=self.destroy).pack(side=tk.RIGHT)

        self.status = tk.Label(self, anchor="w"); self.status.pack(fill=tk.X, padx=8, pady=(0,8))

        self.cid_pick  = self.canvas.mpl_connect("pick_event", self.on_pick)
        self.cid_move  = self.canvas.mpl_connect("motion_notify_event", self.on_move)
        self.cid_click = self.canvas.mpl_connect("button_press_event", self.on_click)

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._load_points(self.file_path)

    def destroy(self):
        try:
            if hasattr(self, "canvas"):
                for cid in (getattr(self, "cid_pick", None),
                            getattr(self, "cid_move", None),
                            getattr(self, "cid_click", None)):
                    if cid is not None:
                        self.canvas.mpl_disconnect(cid)
        except Exception:
            pass
        try:
            super().destroy()
        except Exception:
            pass

    def _load_points(self, path):
        try:
            arr = load_asc(path)[:, :2]
            if arr.shape[0] < 2:
                raise ValueError("В файле должно быть минимум 2 точки.")
            self.points_all = arr
            self.selected_idx.clear(); self.closed = False
            self.btn_close.config(text="Замкнуть")
            self._redraw()
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось загрузить точки:\n{e}")

    def _redraw(self):
        self.ax.clear()
        self.ax.grid(True, alpha=0.3)
        self.ax.set_aspect("equal", adjustable="datalim")
        sc = self.ax.scatter(self.points_all[:,0], self.points_all[:,1], s=25, c="#444444", picker=5, label="точки")
        for i, (x, y) in enumerate(self.points_all):
            self.ax.text(x, y, f"{i+1}", fontsize=8, color="#666666", va="bottom", ha="right")
        if self.selected_idx:
            sel = self.points_all[self.selected_idx]
            self.ax.plot(sel[:,0], sel[:,1], "-o", lw=2.0, label="выбранный порядок")
            if self.closed and len(self.selected_idx) >= 3:
                self.ax.plot([sel[-1,0], sel[0,0]], [sel[-1,1], sel[0,1]], "-")
            self.ax.scatter(sel[:,0], sel[:,1], s=45, c="#1f77b4", zorder=3)
        xmin, xmax = np.min(self.points_all[:,0]), np.max(self.points_all[:,0])
        ymin, ymax = np.min(self.points_all[:,1]), np.max(self.points_all[:,1])
        dx = (xmax - xmin)*0.05 if xmax > xmin else 1.0
        dy = (ymax - ymin)*0.05 if ymax > ymin else 1.0
        self.ax.set_xlim(xmin - dx, xmax + dx)
        self.ax.set_ylim(ymin - dy, ymax + dy)
        self.ax.set_title(self._title_text())
        self.ax.legend(loc="upper right")
        self.ax.set_xlabel("X"); self.ax.set_ylabel("Y")
        self.canvas.draw_idle()

    def _title_text(self):
        n_all = self.points_all.shape[0] if self.points_all is not None else 0
        n_sel = len(self.selected_idx)
        return f"Упорядочивание точек — выбрано {n_sel} из {n_all}  |  {'замкнут' if self.closed else 'разомкнут'}"

    def on_pick(self, event):
        if not self.winfo_exists(): return
        if event.artist is None or self.points_all is None:
            return
        inds = event.ind
        if len(inds) == 0: return
        i = int(inds[0])
        if i in self.selected_idx:
            return
        self.selected_idx.append(i)
        self._redraw()

    def on_move(self, event):
        if not self.winfo_exists(): return
        if event.inaxes == self.ax:
            try:
                self.status.config(text=f"X={event.xdata:.3f}, Y={event.ydata:.3f} | выбрано: {len(self.selected_idx)}")
            except tk.TclError:
                return

    def on_click(self, event):
        if not self.winfo_exists(): return
        if event.button == 3:
            self.toggle_close()

    def toggle_close(self):
        if len(self.selected_idx) >= 3:
            self.closed = not self.closed
            self.btn_close.config(text=("Разомкнуть" if self.closed else "Замкнуть"))
            self._redraw()

    def undo(self):
        if self.selected_idx:
            self.selected_idx.pop()
            if len(self.selected_idx) < 3: self.closed = False
            self._redraw()

    def clear_sel(self):
        self.selected_idx.clear(); self.closed = False
        self.btn_close.config(text="Замкнуть")
        self._redraw()

    def open_other(self):
        p = filedialog.askopenfilename(
            title="Выбрать файл с точками (X;Y или X;Y;Z)",
            filetypes=[("ASC/TXT", "*.asc *.txt"), ("Все файлы", "*.*")])
        if p:
            self.file_path = p
            self._load_points(p)

    def save_as(self):
        if len(self.selected_idx) < 2:
            messagebox.showerror("Сохранение", "Выберите минимум 2 точки.")
            return
        pts = self.points_all[self.selected_idx]
        path = filedialog.asksaveasfilename(defaultextension=".txt",
                                            filetypes=[("TXT/ASC", "*.txt *.asc"), ("Все файлы", "*.*")],
                                            initialfile="polygon_ordered.txt",
                                            title="Сохранить полигон (X;Y) в выбранном порядке")
        if not path: return
        save_polygon_xy(path, pts, closed=self.closed)
        messagebox.showinfo("Сохранено", f"Полигон сохранён:\n{path}")

# ----------------------- основная программа ------------------------
CONFIG_FILE = "config.json"

def save_config(data):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Расчёт объёмов дноуглубления (Grid/TIN) + расчёты по полигонам")
        self.geometry("1100x780")

        self.cfg = load_config()
        # вкладка «две поверхности»
        self.path_initial  = tk.StringVar(value=self.cfg.get("initial_file", ""))
        self.path_final    = tk.StringVar(value=self.cfg.get("final_file", ""))
        self.project_level = tk.StringVar(value=str(self.cfg.get("project_level", "61.000")))
        self.cell_size     = tk.StringVar(value=str(self.cfg.get("cell_size", "1.0")))
        self.surface_mode  = tk.StringVar(value=self.cfg.get("surface_mode", "grid"))
        self.agg_mode      = tk.StringVar(value=self.cfg.get("agg_mode", "mean"))
        self.cover_mode    = tk.StringVar(value=self.cfg.get("cover_mode", "intersection"))
        self.idw_k         = tk.StringVar(value=str(self.cfg.get("idw_k", 12)))
        self.idw_power     = tk.StringVar(value=str(self.cfg.get("idw_power", 2.0)))
        # вкладка «остаток по полигону»
        self.path_model_one = tk.StringVar(value=self.cfg.get("model_one", ""))
        self.path_polygon   = tk.StringVar(value=self.cfg.get("polygon_file", ""))
        self.project_level_poly = tk.StringVar(value=str(self.cfg.get("project_level_poly", "61.000")))
        self.cell_size_poly     = tk.StringVar(value=str(self.cfg.get("cell_size_poly", "1.0")))
        self.agg_mode_poly      = tk.StringVar(value=self.cfg.get("agg_mode_poly", "mean"))
        # блок «расчёты по полигонам»: разница моделей в полигоне
        self.path_diff_initial  = tk.StringVar(value=self.cfg.get("diff_initial", ""))
        self.path_diff_final    = tk.StringVar(value=self.cfg.get("diff_final", ""))
        self.path_diff_polygon  = tk.StringVar(value=self.cfg.get("diff_polygon", ""))
        self.cell_size_diff     = tk.StringVar(value=str(self.cfg.get("cell_size_diff", "1.0")))
        self.agg_mode_diff      = tk.StringVar(value=self.cfg.get("agg_mode_diff", "mean"))

        self._build_ui()

    # ------------------ UI ------------------
    def _build_ui(self):
        pad = 8
        nb = ttk.Notebook(self); nb.pack(fill=tk.BOTH, expand=True)

        # TAB1: две поверхности
        tab1 = tk.Frame(nb); nb.add(tab1, text="Две поверхности")
        f_files = tk.LabelFrame(tab1, text="Файлы моделей (ASC: X;Y;Z)")
        f_files.pack(fill=tk.X, padx=pad, pady=pad)
        r1 = tk.Frame(f_files); r1.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(r1, text="Исходная:").pack(side=tk.LEFT)
        tk.Entry(r1, textvariable=self.path_initial).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        tk.Button(r1, text="Обзор…", command=self._pick_initial).pack(side=tk.LEFT)
        r2 = tk.Frame(f_files); r2.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(r2, text="Повторная:").pack(side=tk.LEFT)
        tk.Entry(r2, textvariable=self.path_final).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        tk.Button(r2, text="Обзор…", command=self._pick_final).pack(side=tk.LEFT)

        f_params = tk.LabelFrame(tab1, text="Параметры расчёта")
        f_params.pack(fill=tk.X, padx=pad, pady=pad)
        rp1 = tk.Frame(f_params); rp1.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(rp1, text="Hпр (м):").pack(side=tk.LEFT)
        tk.Entry(rp1, width=10, textvariable=self.project_level).pack(side=tk.LEFT, padx=6)
        tk.Label(rp1, text="Шаг сетки (м):").pack(side=tk.LEFT)
        tk.Entry(rp1, width=10, textvariable=self.cell_size).pack(side=tk.LEFT, padx=6)
        rp2 = tk.Frame(f_params); rp2.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(rp2, text="Метод поверхности:").pack(side=tk.LEFT)
        tk.OptionMenu(rp2, self.surface_mode, "grid", "tin", command=self._toggle_agg).pack(side=tk.LEFT, padx=6)
        self.lbl_agg = tk.Label(rp2, text="Агрегатор (для Grid):"); self.lbl_agg.pack(side=tk.LEFT, padx=(16,2))
        self.opt_agg = tk.OptionMenu(rp2, self.agg_mode, "mean", "min", "p10"); self.opt_agg.pack(side=tk.LEFT)

        f_cover = tk.LabelFrame(tab1, text="Покрытие и интерполяция")
        f_cover.pack(fill=tk.X, padx=pad, pady=pad)
        ra = tk.Frame(f_cover); ra.pack(fill=tk.X, padx=pad, pady=4)
        tk.Radiobutton(ra, text="Пересечение покрытий", variable=self.cover_mode, value="intersection").pack(side=tk.LEFT)
        tk.Radiobutton(ra, text="Объединение покрытий с IDW", variable=self.cover_mode, value="union_idw").pack(side=tk.LEFT, padx=12)
        rb = tk.Frame(f_cover); rb.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(rb, text="IDW: k ближайших").pack(side=tk.LEFT)
        tk.Entry(rb, width=6, textvariable=self.idw_k).pack(side=tk.LEFT, padx=6)
        tk.Label(rb, text="степень p").pack(side=tk.LEFT)
        tk.Entry(rb, width=6, textvariable=self.idw_power).pack(side=tk.LEFT, padx=6)

        self.pb1 = ttk.Progressbar(tab1, orient="horizontal", mode="determinate", maximum=100)
        self.pb1.pack(fill=tk.X, padx=pad, pady=(0, pad))
        rb2 = tk.Frame(tab1); rb2.pack(fill=tk.X, padx=pad, pady=pad)
        tk.Button(rb2, text="Рассчитать и сохранить PDF (две поверхности)…", command=self._compute_full).pack(side=tk.LEFT)

        f_log1 = tk.LabelFrame(tab1, text="Лог")
        f_log1.pack(fill=tk.BOTH, expand=True, padx=pad, pady=pad)
        self.log1 = scrolledtext.ScrolledText(f_log1, height=14, wrap="word")
        self.log1.pack(fill=tk.BOTH, expand=True, padx=pad, pady=pad)
        self._toggle_agg(self.surface_mode.get())

        # TAB2: расчёты по полигонам
        tab2 = tk.Frame(nb); nb.add(tab2, text="Расчёты по полигонам")

        # Блок А: Остаток по полигону
        f_files2 = tk.LabelFrame(tab2, text="А. Остаток до Hпр по полигону")
        f_files2.pack(fill=tk.X, padx=pad, pady=pad)
        rr1 = tk.Frame(f_files2); rr1.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(rr1, text="Модель (ASC X;Y;Z):").pack(side=tk.LEFT)
        tk.Entry(rr1, textvariable=self.path_model_one).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        tk.Button(rr1, text="Обзор…", command=self._pick_model_one).pack(side=tk.LEFT)
        rr2 = tk.Frame(f_files2); rr2.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(rr2, text="Полигон (X;Y или X;Y;Z):").pack(side=tk.LEFT)
        tk.Entry(rr2, textvariable=self.path_polygon).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        tk.Button(rr2, text="Обзор…", command=self._pick_polygon).pack(side=tk.LEFT)
        tk.Button(rr2, text="Показать полигон", command=self._show_polygon_for_remainder).pack(side=tk.LEFT, padx=6)
        tk.Button(rr2, text="Нарисовать/редактировать полигон…", command=self._edit_polygon).pack(side=tk.LEFT, padx=6)
        tk.Button(rr2, text="Упорядочить точки из файла…", command=self._order_points_dialog).pack(side=tk.LEFT, padx=6)

        f_params2 = tk.LabelFrame(tab2, text="Параметры (остаток)")
        f_params2.pack(fill=tk.X, padx=pad, pady=pad)
        rp3 = tk.Frame(f_params2); rp3.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(rp3, text="Hпр (м):").pack(side=tk.LEFT)
        tk.Entry(rp3, width=10, textvariable=self.project_level_poly).pack(side=tk.LEFT, padx=6)
        tk.Label(rp3, text="Шаг сетки (м):").pack(side=tk.LEFT)
        tk.Entry(rp3, width=10, textvariable=self.cell_size_poly).pack(side=tk.LEFT, padx=6)
        tk.Label(rp3, text="Агрегатор:").pack(side=tk.LEFT, padx=(12,2))
        tk.OptionMenu(rp3, self.agg_mode_poly, "mean", "min", "p10").pack(side=tk.LEFT)

        self.pb2 = ttk.Progressbar(tab2, orient="horizontal", mode="determinate", maximum=100)
        self.pb2.pack(fill=tk.X, padx=pad, pady=(0, pad))
        rr3 = tk.Frame(tab2); rr3.pack(fill=tk.X, padx=pad, pady=pad)
        tk.Button(rr3, text="Рассчитать остаток и сохранить PDF…", command=self._compute_remainder).pack(side=tk.LEFT)

        # Блок Б: НОВОЕ — Разница двух моделей в пределах полигона
        f_diff = tk.LabelFrame(tab2, text="Б. Разница моделей в пределах полигона (по сетке)")
        f_diff.pack(fill=tk.X, padx=pad, pady=pad)

        d1 = tk.Frame(f_diff); d1.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(d1, text="Модель 1 (Z₀):").pack(side=tk.LEFT)
        tk.Entry(d1, textvariable=self.path_diff_initial).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        tk.Button(d1, text="Обзор…", command=self._pick_diff_initial).pack(side=tk.LEFT)

        d2 = tk.Frame(f_diff); d2.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(d2, text="Модель 2 (Z₁):").pack(side=tk.LEFT)
        tk.Entry(d2, textvariable=self.path_diff_final).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        tk.Button(d2, text="Обзор…", command=self._pick_diff_final).pack(side=tk.LEFT)

        d3 = tk.Frame(f_diff); d3.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(d3, text="Полигон:").pack(side=tk.LEFT)
        tk.Entry(d3, textvariable=self.path_diff_polygon).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        tk.Button(d3, text="Обзор…", command=self._pick_diff_polygon).pack(side=tk.LEFT)
        tk.Button(d3, text="Показать", command=self._show_polygon_for_diff).pack(side=tk.LEFT, padx=6)

        d4 = tk.Frame(f_diff); d4.pack(fill=tk.X, padx=pad, pady=4)
        tk.Label(d4, text="Шаг сетки (м):").pack(side=tk.LEFT)
        tk.Entry(d4, width=10, textvariable=self.cell_size_diff).pack(side=tk.LEFT, padx=6)
        tk.Label(d4, text="Агрегатор:").pack(side=tk.LEFT, padx=(12,2))
        tk.OptionMenu(d4, self.agg_mode_diff, "mean", "min", "p10").pack(side=tk.LEFT)

        self.pb3 = ttk.Progressbar(tab2, orient="horizontal", mode="determinate", maximum=100)
        self.pb3.pack(fill=tk.X, padx=pad, pady=(0, pad))

        d5 = tk.Frame(tab2); d5.pack(fill=tk.X, padx=pad, pady=pad)
        tk.Button(d5, text="Рассчитать разницу и сохранить PDF…", command=self._compute_diff_polygon).pack(side=tk.LEFT)

        # Общий лог для вкладки 2
        f_log2 = tk.LabelFrame(tab2, text="Лог (полигоны)")
        f_log2.pack(fill=tk.BOTH, expand=True, padx=pad, pady=pad)
        self.log2 = scrolledtext.ScrolledText(f_log2, height=16, wrap="word")
        self.log2.pack(fill=tk.BOTH, expand=True, padx=pad, pady=pad)

        # Подсказки
        self.log1.insert(tk.END, "Выберите две модели (*.asc), задайте параметры и нажмите расчёт.\n")
        self.log2.insert(tk.END, "А: Остаток — модель + полигон. Б: Разница — две модели + полигон. Всё по сетке.\n")

    def _toggle_agg(self, mode):
        state = tk.NORMAL if mode == "grid" else tk.DISABLED
        self.lbl_agg.configure(state=state)
        self.opt_agg.configure(state=state)

    # ------ pickers: tab1 ------
    def _pick_initial(self):
        p = filedialog.askopenfilename(title="Исходная модель", filetypes=[("ASC", "*.asc"), ("Все файлы", "*.*")])
        if p: self.path_initial.set(p); self._save_cfg()
    def _pick_final(self):
        p = filedialog.askopenfilename(title="Повторная модель", filetypes=[("ASC", "*.asc"), ("Все файлы", "*.*")])
        if p: self.path_final.set(p); self._save_cfg()

    # ------ pickers: remainder ------
    def _pick_model_one(self):
        p = filedialog.askopenfilename(title="Модель (ASC)", filetypes=[("ASC", "*.asc"), ("Все файлы", "*.*")])
        if p: self.path_model_one.set(p); self._save_cfg()
    def _pick_polygon(self):
        p = filedialog.askopenfilename(title="Полигон (X;Y или X;Y;Z)", filetypes=[("ASC/TXT", "*.asc *.txt"), ("Все файлы", "*.*")])
        if p: self.path_polygon.set(p); self._save_cfg()

    # ------ pickers: diff in polygon ------
    def _pick_diff_initial(self):
        p = filedialog.askopenfilename(title="Модель 1 (Z₀)", filetypes=[("ASC", "*.asc"), ("Все файлы", "*.*")])
        if p: self.path_diff_initial.set(p); self._save_cfg()
    def _pick_diff_final(self):
        p = filedialog.askopenfilename(title="Модель 2 (Z₁)", filetypes=[("ASC", "*.asc"), ("Все файлы", "*.*")])
        if p: self.path_diff_final.set(p); self._save_cfg()
    def _pick_diff_polygon(self):
        p = filedialog.askopenfilename(title="Полигон (X;Y или X;Y;Z)", filetypes=[("ASC/TXT", "*.asc *.txt"), ("Все файлы", "*.*")])
        if p: self.path_diff_polygon.set(p); self._save_cfg()

    def _save_cfg(self):
        cfg = {
            "initial_file": self.path_initial.get(),
            "final_file":   self.path_final.get(),
            "project_level": self.project_level.get(),
            "cell_size":     self.cell_size.get(),
            "surface_mode":  self.surface_mode.get(),
            "agg_mode":      self.agg_mode.get(),
            "cover_mode":    self.cover_mode.get(),
            "idw_k":         int(self.idw_k.get() or 12),
            "idw_power":     float(self.idw_power.get() or 2.0),
            "model_one":     self.path_model_one.get(),
            "polygon_file":  self.path_polygon.get(),
            "project_level_poly": self.project_level_poly.get(),
            "cell_size_poly":     self.cell_size_poly.get(),
            "agg_mode_poly":      self.agg_mode_poly.get(),
            "diff_initial": self.path_diff_initial.get(),
            "diff_final":   self.path_diff_final.get(),
            "diff_polygon": self.path_diff_polygon.get(),
            "cell_size_diff": self.cell_size_diff.get(),
            "agg_mode_diff":  self.agg_mode_diff.get(),
        }
        save_config(cfg)

    # ------------------ расчёт: две поверхности ------------------
    def _compute_full(self):
        def run():
            try:
                pl = float(self.project_level.get().replace(",", "."))
                cs = float(self.cell_size.get().replace(",", "."))
                surf = self.surface_mode.get()
                agg = self.agg_mode.get()
                cover = self.cover_mode.get()
                k = int(self.idw_k.get() or 12)
                p = float(self.idw_power.get() or 2.0)
            except Exception:
                self._msg("Ошибка", "Проверьте Hпр/шаг/метод/агрегатор/IDW."); return

            p0 = self.path_initial.get().strip()
            p1 = self.path_final.get().strip()
            if not (p0 and os.path.isfile(p0) and p1 and os.path.isfile(p1)):
                self._msg("Ошибка", "Проверьте пути к файлам моделей."); return

            self._set_pb(self.pb1, 5)
            try:
                init = load_asc(p0); fin = load_asc(p1)
                vp = VolumeParams(cell_size=cs, project_level=pl, agg_mode=agg, surface_mode=surf,
                                  cover_mode=cover, idw_k=k, idw_power=p)
                self._set_pb(self.pb1, 25)
                res = compute_volumes(init, fin, vp)
                self._set_pb(self.pb1, 75)
            except Exception as e:
                self._msg("Сбой расчёта", str(e)); self._set_pb(self.pb1, 0); return

            def f3(v): return f"{v:,.2f}".replace(",", " ")
            self.log1.insert(tk.END, "\n=== Результаты (две поверхности) ===\n")
            self.log1.insert(tk.END, f"Площадь: {f3(res.area_valid)} м²\n")
            self.log1.insert(tk.END, f"Общий объём: {f3(res.volume_total_incl_overcut)} м³\n")
            self.log1.insert(tk.END, f"До Hпр={pl:.3f}: {f3(res.volume_to_project)} м³\n")
            self.log1.insert(tk.END, f"Перекоп: {f3(res.volume_overcut_any)} м³\n")
            self.log1.insert(tk.END, f"Макс. толщина снятия: {res.max_removed_thickness:.3f} м\n")

            stamp = time.strftime("%Y-%m-%d_%H-%M")
            base_name = f"Отчёт_{stamp}_Hpr{pl:.2f}_{surf}_{cover}.pdf"
            out = filedialog.asksaveasfilename(defaultextension=".pdf",
                                               initialfile=base_name,
                                               filetypes=[("PDF", "*.pdf")],
                                               title="Сохранить PDF-отчёт")
            if out:
                try:
                    build_pdf(res, p0, p1, out)
                    self._msg("Готово", f"PDF сохранён:\n{out}")
                except Exception as e:
                    self._msg("Ошибка PDF", str(e))
            self._set_pb(self.pb1, 100); self.after(500, lambda: self._set_pb(self.pb1, 0))
        threading.Thread(target=run, daemon=True).start()

    # ------------------ расчёт: остаток по полигону ------------------
    def _compute_remainder(self):
        def run():
            try:
                pl = float(self.project_level_poly.get().replace(",", "."))
                cs = float(self.cell_size_poly.get().replace(",", "."))
                agg = self.agg_mode_poly.get()
                if cs <= 0: raise ValueError
            except Exception:
                self._msg("Ошибка", "Проверьте Hпр/шаг/агрегатор."); return

            pm = self.path_model_one.get().strip()
            pg = self.path_polygon.get().strip()
            if not (pm and os.path.isfile(pm) and pg and os.path.isfile(pg)):
                self._msg("Ошибка", "Проверьте путь к модели и полигону."); return

            self._set_pb(self.pb2, 1)
            try:
                model = load_asc(pm); self._set_pb(self.pb2, 10)
                poly = load_polygon_xy(pg, auto_repair=True); self._set_pb(self.pb2, 15)
                rr = RemainderParams(cell_size=cs, project_level=pl, agg_mode=agg)
                res = compute_remainder_polygon(model, poly, rr, progress=lambda v: self._set_pb(self.pb2, v))
            except Exception as e:
                self._msg("Сбой расчёта", str(e)); self._set_pb(self.pb2, 0); return

            def f3(v): return f"{v:,.2f}".replace(",", " ")
            self.log2.insert(tk.END, "\n=== А. Остаток по полигону ===\n")
            self.log2.insert(tk.END, f"Площадь полигона: {f3(res.area_polygon)} м²\n")
            self.log2.insert(tk.END, f"Объём остатка до Hпр={pl:.3f}: {f3(res.volume_remainder)} м³\n")
            self.log2.insert(tk.END, f"Средняя толщина: {res.avg_remainder_thickness:.3f} м\n")
            self.log2.insert(tk.END, f"Макс. толщина: {res.max_remainder_thickness:.3f} м\n")

            stamp = time.strftime("%Y-%m-%d_%H-%M")
            base_name = f"Остаток_{stamp}_Hpr{pl:.2f}_{agg}.pdf"
            out = filedialog.asksaveasfilename(defaultextension=".pdf",
                                               initialfile=base_name,
                                               filetypes=[("PDF", "*.pdf")],
                                               title="Сохранить PDF-отчёт")
            if out:
                try:
                    build_pdf_remainder(res, pm, pg, out)
                    self._msg("Готово", f"PDF сохранён:\n{out}")
                except Exception as e:
                    self._msg("Ошибка PDF", str(e))

            self._set_pb(self.pb2, 100); self.after(500, lambda: self._set_pb(self.pb2, 0))
        threading.Thread(target=run, daemon=True).start()

    # ------------------ НОВОЕ: расчёт разницы моделей в полигоне ------------------
    def _compute_diff_polygon(self):
        def run():
            try:
                cs = float(self.cell_size_diff.get().replace(",", "."))
                agg = self.agg_mode_diff.get()
                if cs <= 0: raise ValueError
            except Exception:
                self._msg("Ошибка", "Проверьте шаг сетки и агрегатор."); return

            p0 = self.path_diff_initial.get().strip()
            p1 = self.path_diff_final.get().strip()
            pg = self.path_diff_polygon.get().strip()
            if not (p0 and os.path.isfile(p0) and p1 and os.path.isfile(p1) and pg and os.path.isfile(pg)):
                self._msg("Ошибка", "Проверьте пути: модель 1, модель 2, полигон."); return

            self._set_pb(self.pb3, 1)
            try:
                m0 = load_asc(p0); self._set_pb(self.pb3, 10)
                m1 = load_asc(p1); self._set_pb(self.pb3, 20)
                poly = load_polygon_xy(pg, auto_repair=True); self._set_pb(self.pb3, 25)
                dp = DiffPolygonParams(cell_size=cs, agg_mode=agg)
                res = compute_difference_in_polygon(m0, m1, poly, dp, progress=lambda v: self._set_pb(self.pb3, v))
            except Exception as e:
                self._msg("Сбой расчёта", str(e)); self._set_pb(self.pb3, 0); return

            def f3(v): return f"{v:,.2f}".replace(",", " ")
            self.log2.insert(tk.END, "\n=== Б. Разница моделей в полигоне ===\n")
            self.log2.insert(tk.END, f"Площадь полигона: {f3(res.area_polygon)} м²\n")
            self.log2.insert(tk.END, f"Разница объёмов (Z₀−Z₁): {f3(res.volume_difference)} м³\n")
            self.log2.insert(tk.END, f"Средняя разница отметок: {res.mean_difference:.4f} м\n")

            stamp = time.strftime("%Y-%m-%d_%H-%M")
            base_name = f"Разница_в_полигоне_{stamp}_{agg}.pdf"
            out = filedialog.asksaveasfilename(defaultextension=".pdf",
                                               initialfile=base_name,
                                               filetypes=[("PDF", "*.pdf")],
                                               title="Сохранить PDF-отчёт")
            if out:
                try:
                    build_pdf_diff_polygon(res, p0, p1, pg, out)
                    self._msg("Готово", f"PDF сохранён:\n{out}")
                except Exception as e:
                    self._msg("Ошибка PDF", str(e))

            self._set_pb(self.pb3, 100); self.after(500, lambda: self._set_pb(self.pb3, 0))
        threading.Thread(target=run, daemon=True).start()

    # ------------------ показать полигоны ------------------
    def _show_polygon_generic(self, path_poly: str, title: str):
        if not (path_poly and os.path.isfile(path_poly)):
            self._msg("Ошибка", "Сначала выберите файл полигона."); return
        try:
            import matplotlib.pyplot as plt
            raw = load_asc(path_poly)[:, :2]
            fixed = repair_polygon_order(raw)
            raw_closed = raw if (np.isclose(raw[0,0], raw[-1,0]) and np.isclose(raw[0,1], raw[-1,1])) else np.vstack([raw, raw[0]])
            fig, ax = plt.subplots(figsize=(7, 6))
            ax.plot(raw_closed[:,0], raw_closed[:,1], "--", lw=1.2, color="0.6", label="как в файле")
            ax.plot(raw_closed[:,0], raw_closed[:,1], "o", ms=3, color="0.6")
            ax.plot(fixed[:,0], fixed[:,1], "-", lw=1.8, label="исправленный (замкнут)")
            ax.plot(fixed[:,0], fixed[:,1], "o", ms=3)
            bad = polygon_self_intersects(raw_closed)
            ax.set_title(f"{title}: {os.path.basename(path_poly)} | вершин: {raw_closed.shape[0]-1} | {'самопересечения' if bad else 'ок'}")
            ax.set_aspect("equal", adjustable="datalim"); ax.grid(True, alpha=0.3)
            ax.legend(); ax.set_xlabel("X"); ax.set_ylabel("Y")
            plt.show()
        except Exception as e:
            self._msg("Ошибка", str(e))

    def _show_polygon_for_remainder(self):
        self._show_polygon_generic(self.path_polygon.get().strip(), "Полигон (остаток)")

    def _show_polygon_for_diff(self):
        self._show_polygon_generic(self.path_diff_polygon.get().strip(), "Полигон (разница)")

    # ------------------ редакторы ------------------
    def _edit_polygon(self):
        init_pts = None
        pg = self.path_polygon.get().strip()
        if pg and os.path.isfile(pg):
            try:
                init_pts = load_asc(pg)[:, :2]
            except Exception:
                init_pts = None
        PolygonEditor(self, initial_points=init_pts)

    def _order_points_dialog(self):
        pg = self.path_polygon.get().strip()
        if not (pg and os.path.isfile(pg)):
            pg = filedialog.askopenfilename(title="Выберите файл с точками (X;Y или X;Y;Z)",
                                            filetypes=[("ASC/TXT", "*.asc *.txt"), ("Все файлы", "*.*")])
            if not pg: return
            self.path_polygon.set(pg)
        OrderPointsEditor(self, file_path=pg)

    # ------------------ helpers ------------------
    def _set_pb(self, pb: ttk.Progressbar, value: int):
        pb["value"] = int(max(0, min(100, value))); pb.update_idletasks()

    def _msg(self, title, text):
        self.after(0, lambda: messagebox.showinfo(title, text))

if __name__ == "__main__":
    App().mainloop()
