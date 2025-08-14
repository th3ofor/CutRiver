import numpy as np
from matplotlib.path import Path

EPS = 1e-9

def load_asc(path: str) -> np.ndarray:
    """
    Загружает .asc в формате X;Y;Z.
    Поддерживает запятую как десятичный разделитель. Плохие строки пропускаются.
    Возвращает numpy.ndarray формы [N, 3].
    """
    data = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            parts = s.replace(",", ".").split(";")
            if len(parts) < 2:
                continue
            try:
                x = float(parts[0]); y = float(parts[1])
                z = float(parts[2]) if len(parts) > 2 and parts[2] != "" else np.nan
                data.append((x, y, z))
            except ValueError:
                continue
    arr = np.array(data, dtype=float)
    if arr.size == 0:
        raise ValueError(f"В файле {path} не найдено валидных строк X;Y(;Z)")
    return arr

# -------------------- Геом. утилиты для показа/проверки --------------------

def _ensure_closed(poly_xy: np.ndarray) -> np.ndarray:
    if poly_xy.shape[0] < 3:
        raise ValueError("В полигоне должно быть минимум 3 точки.")
    if not (np.isclose(poly_xy[0,0], poly_xy[-1,0]) and np.isclose(poly_xy[0,1], poly_xy[-1,1])):
        poly_xy = np.vstack([poly_xy, poly_xy[0]])
    return poly_xy

def _dedup_consecutive(poly_xy: np.ndarray) -> np.ndarray:
    keep = [0]
    for i in range(1, poly_xy.shape[0]):
        if not (np.isclose(poly_xy[i,0], poly_xy[i-1,0]) and np.isclose(poly_xy[i,1], poly_xy[i-1,1])):
            keep.append(i)
    return poly_xy[keep]

def _orient(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])

def _on_segment(a,b,c):
    return (min(a[0],b[0]) - EPS <= c[0] <= max(a[0],b[0]) + EPS and
            min(a[1],b[1]) - EPS <= c[1] <= max(a[1],b[1]) + EPS)

def _segments_intersect(a,b,c,d) -> bool:
    o1 = _orient(a,b,c); o2 = _orient(a,b,d)
    o3 = _orient(c,d,a); o4 = _orient(c,d,b)
    if (o1*o2 < -EPS) and (o3*o4 < -EPS):
        return True
    if abs(o1) <= EPS and _on_segment(a,b,c): return True
    if abs(o2) <= EPS and _on_segment(a,b,d): return True
    if abs(o3) <= EPS and _on_segment(c,d,a): return True
    if abs(o4) <= EPS and _on_segment(c,d,b): return True
    return False

def polygon_self_intersects(poly_xy: np.ndarray) -> bool:
    p = _ensure_closed(poly_xy.copy())
    n = p.shape[0] - 1
    for i in range(n):
        a, b = p[i], p[i+1]
        for j in range(i+1, n):
            if abs(i - j) <= 1 or (i == 0 and j == n-1):
                continue
            c, d = p[j], p[j+1]
            if _segments_intersect(a, b, c, d):
                return True
    return False

def repair_polygon_order(poly_xy: np.ndarray) -> np.ndarray:
    """Простая починка: снять подряд дубликаты и замкнуть (без агрессивной перестановки)."""
    p = _dedup_consecutive(poly_xy)
    return _ensure_closed(p)

def load_polygon_xy(path: str, *, auto_repair: bool = True) -> np.ndarray:
    """
    Загружает файл полигона (X;Y или X;Y;Z). Возвращает Nx2 (x,y).
    Если auto_repair=True — удаляет подряд идущие дубли и замыкает контур.
    """
    raw = load_asc(path)
    poly = raw[:, :2]
    if auto_repair:
        poly = repair_polygon_order(poly)
    return poly

def save_polygon_xy(path: str, poly_xy: np.ndarray, closed: bool = False) -> None:
    """
    Сохраняет полилинию/полигон в файл X;Y. Если closed=True — добавляет последнюю строку=первой точке.
    """
    pts = np.array(poly_xy, dtype=float)
    with open(path, "w", encoding="utf-8") as f:
        for x, y in pts:
            f.write(f"{x:.3f};{y:.3f}\n")
        if closed and pts.shape[0] >= 1:
            f.write(f"{pts[0,0]:.3f};{pts[0,1]:.3f}\n")

def polygon_mask_on_grid(xs: np.ndarray, ys: np.ndarray, polygon_xy: np.ndarray) -> np.ndarray:
    Xg, Yg = np.meshgrid(xs, ys)
    pts = np.vstack([Xg.ravel(), Yg.ravel()]).T
    path = Path(polygon_xy)
    inside = path.contains_points(pts)
    return inside.reshape(len(ys), len(xs))
