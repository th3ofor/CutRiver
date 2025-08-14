import numpy as np
from dataclasses import dataclass
from typing import Tuple, Literal, Callable, Optional
from scipy.spatial import Delaunay
from scipy.interpolate import LinearNDInterpolator
from utils import polygon_mask_on_grid

# ====================== РАСЧЁТ ОБЪЁМОВ ======================

AggMode     = Literal["mean", "min", "p10"]
CoverMode   = Literal["intersection", "union_idw"]
SurfaceMode = Literal["grid", "tin"]

@dataclass
class VolumeParams:
    cell_size: float
    project_level: float                  # Hпр, м
    # grid-mode only
    agg_mode: AggMode = "mean"            # "mean" | "min" | "p10"
    # global options
    surface_mode: SurfaceMode = "grid"    # "grid" | "tin"
    cover_mode: CoverMode   = "intersection"
    # IDW (используется в режиме union_idw)
    idw_k: int = 12
    idw_power: float = 2.0

@dataclass
class VolumeResult:
    # размеры/параметры
    area_valid: float                 # м²
    cell_size: float
    project_level: float
    agg_mode: AggMode
    surface_mode: SurfaceMode
    cover_mode: CoverMode
    idw_k: int
    idw_power: float
    grid_shape: Tuple[int, int]       # (ny, nx)
    bbox: Tuple[float, float, float, float]  # xmin, ymin, xmax, ymax

    # объёмы
    volume_total_incl_overcut: float  # м³, (Zдо - Zпосле)+
    volume_to_project: float          # м³, до Hпр
    volume_overcut_any: float         # м³, перекоп (ниже Hпр)
    max_removed_thickness: float      # м

    # карты
    Z0: np.ndarray
    Z1: np.ndarray
    T_total: np.ndarray               # (Z0-Z1)+
    T_to_project: np.ndarray          # max(0, Z0 - max(Z1, Hпр))
    T_overcut_any: np.ndarray         # min((Z0-Z1)+, max(0, Hпр - Z1))
    valid_mask: np.ndarray

# --------- вспомогательные функции ---------

def _grid_extent(a_min: float, a_max: float, step: float):
    if a_max < a_min:
        a_min, a_max = a_max, a_min
    n = int(np.floor((a_max - a_min) / step)) + 1
    coords = a_min + np.arange(n) * step
    return coords, n

def _bin_reduce(points: np.ndarray, xmin: float, ymin: float, step: float, nx: int, ny: int, mode: AggMode) -> np.ndarray:
    """
    Редукция точек в регулярную сетку (ny, nx) с агрегацией по ячейке.
    Возвращает Z (ny, nx) с NaN там, где нет точек.
    """
    x, y, z = points[:,0], points[:,1], points[:,2]
    ix = np.floor((x - xmin) / step).astype(int)
    iy = np.floor((y - ymin) / step).astype(int)
    mask = (ix >= 0) & (iy >= 0) & (ix < nx) & (iy < ny)
    ix, iy, z = ix[mask], iy[mask], z[mask]
    if z.size == 0:
        return np.full((ny, nx), np.nan, dtype=float)

    flat = iy * nx + ix

    if mode == "mean":
        sum_grid = np.zeros((ny, nx), dtype=float)
        cnt_grid = np.zeros((ny, nx), dtype=int)
        np.add.at(sum_grid.ravel(), flat, z)
        np.add.at(cnt_grid.ravel(), flat, 1)
        grid = np.full((ny, nx), np.nan, dtype=float)
        nz = cnt_grid > 0
        grid[nz] = sum_grid[nz] / cnt_grid[nz]
        return grid

    if mode == "min":
        min_grid = np.full((ny, nx), np.inf, dtype=float)
        np.minimum.at(min_grid.ravel(), flat, z)
        grid = min_grid
        grid[~np.isfinite(grid)] = np.nan
        return grid

    if mode == "p10":
        order = np.argsort(flat, kind="mergesort")
        flat_sorted = flat[order]
        z_sorted = z[order]
        unique, start_idx = np.unique(flat_sorted, return_index=True)
        end_idx = np.r_[start_idx[1:], flat_sorted.size]
        grid = np.full((ny, nx), np.nan, dtype=float)
        for f, i0, i1 in zip(unique, start_idx, end_idx):
            vals = z_sorted[i0:i1]
            p = float(np.percentile(vals, 10)) if vals.size > 1 else float(vals[0])
            grid.flat[f] = p
        return grid

    raise ValueError(f"Неизвестный режим агрегации: {mode}")

def _idw_fill_grid(target_Z: np.ndarray,
                   xmin: float, ymin: float, step: float,
                   nx: int, ny: int,
                   source_points: np.ndarray,
                   k: int = 12, power: float = 2.0,
                   fill_mask: np.ndarray | None = None) -> np.ndarray:
    """
    Заполняет NaN в target_Z значениями IDW от исходных точек (x,y,z).
    k — число ближайших точек, power — степень IDW.
    fill_mask: булев (ny,nx), True — ячейки разрешено заполнять.
    """
    Z = target_Z.copy()
    to_fill = np.isnan(Z)
    if fill_mask is not None:
        to_fill &= fill_mask
    if not np.any(to_fill):
        return Z

    pts = source_points
    px, py, pz = pts[:,0], pts[:,1], pts[:,2]
    jj, ii = np.nonzero(to_fill)
    cx = xmin + ii * step
    cy = ymin + jj * step

    for idx in range(cx.size):
        x0, y0 = cx[idx], cy[idx]
        dx = px - x0; dy = py - y0
        d2 = dx*dx + dy*dy
        if d2.size == 0:
            continue
        if d2.size > k:
            kk = np.argpartition(d2, k)[:k]
            w = 1.0 / (d2[kk]**(power/2) + 1e-12)
            Z[jj[idx], ii[idx]] = np.sum(w * pz[kk]) / np.sum(w)
        else:
            w = 1.0 / (d2**(power/2) + 1e-12)
            Z[jj[idx], ii[idx]] = np.sum(w * pz) / np.sum(w)

    return Z

def _tin_grid(points: np.ndarray, xmin: float, ymin: float, xmax: float, ymax: float, step: float):
    xs, nx = _grid_extent(xmin, xmax, step)
    ys, ny = _grid_extent(ymin, ymax, step)
    Xg, Yg = np.meshgrid(xs, ys)
    tri = Delaunay(points[:, :2])
    lin = LinearNDInterpolator(tri, points[:, 2])
    Z = lin(Xg, Yg)  # NaN вне выпуклой оболочки
    return Z, nx, ny

# --- основной расчёт (две поверхности) ---

def compute_volumes(initial_pts: np.ndarray,
                    final_pts: np.ndarray,
                    params: VolumeParams) -> VolumeResult:
    xmin = float(min(initial_pts[:,0].min(), final_pts[:,0].min()))
    xmax = float(max(initial_pts[:,0].max(), final_pts[:,0].max()))
    ymin = float(min(initial_pts[:,1].min(), final_pts[:,1].min()))
    ymax = float(max(initial_pts[:,1].max(), final_pts[:,1].max()))

    xs, nx = _grid_extent(xmin, xmax, params.cell_size)
    ys, ny = _grid_extent(ymin, ymax, params.cell_size)

    if params.surface_mode == "grid":
        Z0 = _bin_reduce(initial_pts, xmin, ymin, params.cell_size, nx, ny, params.agg_mode)
        Z1 = _bin_reduce(final_pts,   xmin, ymin, params.cell_size, nx, ny, params.agg_mode)
    else:  # 'tin'
        Z0, _, _ = _tin_grid(initial_pts, xmin, ymin, xmax, ymax, params.cell_size)
        Z1, _, _ = _tin_grid(final_pts,   xmin, ymin, xmax, ymax, params.cell_size)

    have0 = ~np.isnan(Z0)
    have1 = ~np.isnan(Z1)

    if params.cover_mode == "intersection":
        valid = have0 & have1
    else:
        union_mask = have0 | have1
        Z0 = _idw_fill_grid(Z0, xmin, ymin, params.cell_size, nx, ny,
                            initial_pts, k=params.idw_k, power=params.idw_power,
                            fill_mask=union_mask & ~have0)
        Z1 = _idw_fill_grid(Z1, xmin, ymin, params.cell_size, nx, ny,
                            final_pts,   k=params.idw_k, power=params.idw_power,
                            fill_mask=union_mask & ~have1)
        valid = ~np.isnan(Z0) & ~np.isnan(Z1)

    if not np.any(valid):
        raise ValueError("Нет валидных ячеек для расчёта (проверьте покрытие/данные).")

    z0 = Z0[valid]; z1 = Z1[valid]; pl = params.project_level
    cell_area = params.cell_size ** 2

    # толщины
    T_total = np.maximum(0.0, z0 - z1)                      # фактическая выемка
    T_to_project = np.maximum(0.0, z0 - np.maximum(z1, pl)) # полезная до Hпр
    d_proj = np.maximum(0.0, pl - z1)                       # ниже Hпр
    T_over = np.minimum(T_total, d_proj)                    # перекоп

    # объёмы
    V_total = float(np.sum(T_total) * cell_area)
    V_to_pr = float(np.sum(T_to_project) * cell_area)
    V_over  = float(np.sum(T_over) * cell_area)

    max_removed = float(np.nanmax(T_total)) if np.any(T_total > 0) else 0.0
    area_valid = float(valid.sum()) * cell_area

    # полные карты
    T_total_full = np.full_like(Z0, np.nan);        T_total_full[valid] = T_total
    T_to_project_full = np.full_like(Z0, np.nan);   T_to_project_full[valid] = T_to_project
    T_over_full = np.full_like(Z0, np.nan);         T_over_full[valid] = T_over

    return VolumeResult(
        area_valid=area_valid,
        cell_size=params.cell_size,
        project_level=params.project_level,
        agg_mode=params.agg_mode,
        surface_mode=params.surface_mode,
        cover_mode=params.cover_mode,
        idw_k=params.idw_k,
        idw_power=params.idw_power,
        grid_shape=(ny, nx),
        bbox=(xmin, ymin, xmax, ymax),
        volume_total_incl_overcut=V_total,
        volume_to_project=V_to_pr,
        volume_overcut_any=V_over,
        max_removed_thickness=max_removed,
        Z0=Z0, Z1=Z1,
        T_total=T_total_full,
        T_to_project=T_to_project_full,
        T_overcut_any=T_over_full,
        valid_mask=valid
    )

# -------------------- Остаток выемки по полигону --------------------

@dataclass
class RemainderParams:
    cell_size: float
    project_level: float             # Hпр, м
    agg_mode: AggMode = "mean"       # mean|min|p10

@dataclass
class RemainderResult:
    area_polygon: float              # м² (площадь полигона по сетке)
    cell_size: float
    project_level: float
    agg_mode: AggMode
    grid_shape: Tuple[int, int]
    bbox: Tuple[float, float, float, float]
    volume_remainder: float          # м³ — сколько осталось выбрать до Hпр
    avg_remainder_thickness: float   # м
    max_remainder_thickness: float   # м
    Z: np.ndarray                    # модель на сетке
    mask_poly: np.ndarray            # ячейки полигона
    valid_mask: np.ndarray           # валидные ячейки (Z не NaN) внутри полигона

def compute_remainder_polygon(model_points: np.ndarray,
                              polygon_xy: np.ndarray,
                              params: RemainderParams,
                              progress: Optional[Callable[[int], None]] = None) -> RemainderResult:
    if progress: progress(5)

    xmin = float(model_points[:,0].min()); xmax = float(model_points[:,0].max())
    ymin = float(model_points[:,1].min()); ymax = float(model_points[:,1].max())

    xs, nx = _grid_extent(xmin, xmax, params.cell_size)
    ys, ny = _grid_extent(ymin, ymax, params.cell_size)

    if progress: progress(20)
    Z = _bin_reduce(model_points, xmin, ymin, params.cell_size, nx, ny, params.agg_mode)

    if progress: progress(45)
    mask_poly = polygon_mask_on_grid(xs, ys, polygon_xy)

    if progress: progress(65)
    inside = mask_poly & (~np.isnan(Z))
    S = params.cell_size ** 2
    T_rem = np.zeros_like(Z)
    T_rem[inside] = np.maximum(0.0, Z[inside] - params.project_level)

    if progress: progress(85)
    vol = float(np.sum(T_rem[inside]) * S)
    area = float(inside.sum()) * S
    avg_thick = float(np.mean(T_rem[inside])) if np.any(inside) else 0.0
    max_thick = float(np.max(T_rem[inside])) if np.any(inside) else 0.0

    if progress: progress(100)

    return RemainderResult(
        area_polygon=area,
        cell_size=params.cell_size,
        project_level=params.project_level,
        agg_mode=params.agg_mode,
        grid_shape=(ny, nx),
        bbox=(xmin, ymin, xmax, ymax),
        volume_remainder=vol,
        avg_remainder_thickness=avg_thick,
        max_remainder_thickness=max_thick,
        Z=Z,
        mask_poly=mask_poly,
        valid_mask=inside
    )

# -------------------- НОВОЕ: Разница двух моделей в пределах полигона --------------------

@dataclass
class DiffPolygonParams:
    cell_size: float
    agg_mode: AggMode = "mean"   # mean|min|p10

@dataclass
class DiffPolygonResult:
    area_polygon: float              # м² (по валидным ячейкам внутри полигона)
    cell_size: float
    agg_mode: AggMode
    grid_shape: Tuple[int, int]
    bbox: Tuple[float, float, float, float]
    volume_difference: float         # м³ = sum((Z0 - Z1) * S²) по полигона
    mean_difference: float           # м = mean(Z0 - Z1) по ячейкам полигона
    valid_mask: np.ndarray           # (ny, nx) валид внутри полигона

def compute_difference_in_polygon(model0_points: np.ndarray,
                                  model1_points: np.ndarray,
                                  polygon_xy: np.ndarray,
                                  params: DiffPolygonParams,
                                  progress: Optional[Callable[[int], None]] = None) -> DiffPolygonResult:
    """
    Разница по сетке внутри полигона: dZ = Z0 - Z1. Объём = sum(dZ * S^2).
    Знаки сохраняются: подъём (Z1>Z0) даёт отрицательный вклад.
    """
    if progress: progress(5)

    xmin = float(min(model0_points[:,0].min(), model1_points[:,0].min()))
    xmax = float(max(model0_points[:,0].max(), model1_points[:,0].max()))
    ymin = float(min(model0_points[:,1].min(), model1_points[:,1].min()))
    ymax = float(max(model0_points[:,1].max(), model1_points[:,1].max()))

    xs, nx = _grid_extent(xmin, xmax, params.cell_size)
    ys, ny = _grid_extent(ymin, ymax, params.cell_size)

    if progress: progress(20)
    Z0 = _bin_reduce(model0_points, xmin, ymin, params.cell_size, nx, ny, params.agg_mode)
    if progress: progress(40)
    Z1 = _bin_reduce(model1_points, xmin, ymin, params.cell_size, nx, ny, params.agg_mode)

    mask_poly = polygon_mask_on_grid(xs, ys, polygon_xy)
    if progress: progress(60)

    valid = mask_poly & (~np.isnan(Z0)) & (~np.isnan(Z1))
    if not np.any(valid):
        raise ValueError("Нет валидных ячеек внутри полигона (проверьте покрытие/шаг).")

    dZ = Z0 - Z1
    S2 = params.cell_size ** 2
    volume = float(np.sum(dZ[valid]) * S2)
    mean_d = float(np.mean(dZ[valid]))
    area = float(valid.sum()) * S2

    if progress: progress(100)

    return DiffPolygonResult(
        area_polygon=area,
        cell_size=params.cell_size,
        agg_mode=params.agg_mode,
        grid_shape=(ny, nx),
        bbox=(xmin, ymin, xmax, ymax),
        volume_difference=volume,
        mean_difference=mean_d,
        valid_mask=valid
    )
