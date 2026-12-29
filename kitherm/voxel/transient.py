"""Backward Euler conduction on voxel grids using the selected native backend.

Heat storage is cell centred. The existing surface model handles half-cell
resistance, mask, fixed temperatures, flux and implicit radiation. Natural
convection uses the preceding step's surface temperatures (quasi-steady air).
"""
from __future__ import annotations

import copy
import math
import time
import uuid

import numpy as np

from . import solve as S, surfaces as SU
from .fv import Operator, assemble


class Stepper:
    """Reuse a native multigrid hierarchy while the operator and dt match."""

    def __init__(self, capacity, solver=None, tol=1e-9):
        self.capacity, self.solver, self.tol = capacity, solver, tol
        self.key = None
        self.gmg = None
        self.info = {}

    def step(self, op, b, old, dt):
        key = (id(op), float(f"{dt:.12g}"))
        if key != self.key:
            self.op = Operator(op.Gx, op.Gy, op.Gz, op.Gb + self.capacity / dt, op.active)
            self.base = op  # retain identity while cached
            self.gmg = None
            self.key = key
        rhs = b + self.capacity / dt * old
        rhs = np.where(op.active, rhs, 0.)
        if callable(self.solver):
            x, info = self.solver(self.op, rhs, old, self.tol)
        else:
            from .native import NativeGMG, solve_refined_native, backend
            if self.gmg is None:
                self.gmg = NativeGMG(self.op, backend=self.solver if self.solver is not None else backend("auto"), pre=2, post=2)
            x, info = solve_refined_native(self.op, rhs, x0=old, tol=self.tol, gmg=self.gmg)
        residual = np.linalg.norm((self.op.apply(x) - rhs)[op.active]) / max(np.linalg.norm(rhs), 1e-300)
        if not np.all(np.isfinite(x)) or residual > max(10 * self.tol, 1e-8):
            raise RuntimeError(f"Transient voxel: linear solver did not converge (residual {residual:.2e})")
        self.info = {k: v for k, v in info.items() if isinstance(v, (int, float, str))}
        self.info["residual"] = float(residual)
        return x


class Evolution:
    def __init__(self, project, raster, solver=None):
        self.project, self.raster = project, raster
        groups = SU.classify(raster)
        self.groups, self.split, self.mask = SU.split_mask(groups, project, raster.frame, log=lambda _: None)
        self.board = SU.board_info(raster, project)
        self.ta = float(project.get("ambient_C", 25.))
        self.stepper = Stepper(raster.model.capacity, solver)
        self.natural = any(p.get("nat_key") for p in self.parts())
        self.radiation = any(float(p.get("emissivity") or 0.) > 0 for p in self.parts())
        self.op = None

    def parts(self, natural_h=None):
        return SU.parts(self.project, self.groups, self.split, self.mask, self.board, natural_h)

    def boundaries(self, theta, natural_h=None):
        parts = self.parts(natural_h)
        tf = {}
        for ip, p in enumerate(parts):
            for name in p["groups"]:
                if name in self.groups:
                    f = self.groups[name]
                    tf[ip, name] = theta.ravel()[f.cell] + self.ta + 273.15
        return parts, tf

    def initial_records(self, theta):
        parts, tf = self.boundaries(theta)
        _, _, self.recs = assemble(self.raster.model, S.boundary_conditions(self.groups, parts, self.ta, tf))

    def step(self, old, dt, power_factor):
        natural_h = None
        if self.natural:
            from .. import natural as N
            temps = S.group_surface_temps(self.recs, old, self.ta)
            natural_h = {}
            for p in self.parts():
                if not p.get("nat_key"):
                    continue
                name = p["nat_key"].split(":", 1)[1]
                kind, length = N.group_geometry(name, self.project, self.board)
                natural_h[p["nat_key"]] = N.mixed(N.h_value(kind, length, temps.get(name, self.ta) - self.ta,
                                                          self.ta), p.get("h_forced"))
        parts, tf = self.boundaries(old, natural_h)
        theta = old
        for _ in range(40):
            if self.op is None or self.natural or self.radiation:
                bcs = S.boundary_conditions(self.groups, parts, self.ta, tf)
                self.op, self.b, self.recs = assemble(self.raster.model, bcs)
            # Scalar factors remain useful to callers exercising the stepper.
            heat = power_factor * self.raster.model.q if np.isscalar(power_factor) else power_factor
            rhs = self.b + heat - self.raster.model.q
            theta = self.stepper.step(self.op, rhs, old, dt)
            if not self.radiation:
                break
            worst = 0.
            for f, kind, p, _ in self.recs:
                if kind == "conv" and p.get("eps", 0.) > 0:
                    new = S.face_theta(f, theta, p) + self.ta + 273.15
                    worst = max(worst, float(np.max(np.abs(new - tf[p["key"]]))))
                    tf[p["key"]] = new
            if worst < 1e-6:
                break
        else:
            raise RuntimeError("Transient voxel: radiation did not converge; reduce the time step")
        if np.any(theta[self.raster.model.active] + self.ta <= -273.15):
            raise RuntimeError("Transient voxel: temperature must exceed absolute zero")
        return theta


def face_values(case, theta, recs, ambient):
    """Surface values in the reference case's face order, including insulation."""
    values = theta.ravel()[case.fcell] + ambient
    keys = case.fcell.astype(np.int64) * 8 + case.fdir
    order = np.argsort(keys)
    sorted_keys = keys[order]
    if not len(keys):
        return values
    for f, kind, p, _ in recs:
        key = f.cell.astype(np.int64) * 8 + f.dirs
        pos = np.searchsorted(sorted_keys, key)
        valid = (f.dirs >= 0) & (pos < len(keys))
        valid &= sorted_keys[np.minimum(pos, len(keys) - 1)] == key
        t = (S.face_theta(f, theta, p) if kind == "conv" else
             np.full(len(f.cell), p["theta"]) if kind == "fixed" else theta.ravel()[f.cell])
        values[order[pos[valid]]] = t[valid] + ambient
    return values


def run(project, case, log=print, solver=None):
    from .. import analysis, results, transient as TR
    from . import raster as RA
    from .studies import case_grid
    errors = TR.validate(project)
    if errors:
        raise ValueError("\n".join(errors))
    c = results.open_case(analysis.P.output_dir(project), case)
    physical = copy.deepcopy(c.meta.get("project") or project)
    physical["_path"] = project["_path"]
    errors = TR.validate(physical)
    if errors:
        raise ValueError("\n".join(errors))
    physical.setdefault("materials", {})["heat_capacity"] = (project.get("materials") or {}).get("heat_capacity") or {}
    physical.setdefault("solver", {})["study"] = copy.deepcopy(project.get("solver", {}).get("study", {}))
    physical = case_grid(physical, c)
    if solver is None or isinstance(solver, str):
        from .native import backend
        voxel = physical.get("voxel") or {}
        solver = backend(solver or voxel.get("backend", "auto"), opencl_device=voxel.get("opencl_device"))
    coupled_air = bool((physical.get("airflow") or {}).get("enabled"))
    if coupled_air:
        from .transient_air import restore
        evolution = restore(physical, c, solver, log)
        r = evolution.raster
    else:
        settings = S.settings(physical, log=log)
        r = RA.build(physical, heat_capacity=True, log=log, **S.build_args(settings))
        evolution = Evolution(physical, r, solver)
    zshift = r.frame["z_shift"] * 1000 if coupled_air else 0.
    if r.model.grid.shape != c.Tc.shape or not all(np.allclose(a * 1000, b, rtol=0, atol=1e-7)
            for a, b in zip((r.model.grid.xf, r.model.grid.yf, r.model.grid.zf), (c.xf, c.yf, c.zf + zshift))):
        raise ValueError("Transient voxel: the grid differs from the reference; solve the reference again")
    if not np.array_equal(r.model.active, np.isfinite(c.Tc)):
        raise ValueError("Transient voxel: the material cells differ from the reference; solve the reference again")
    o = TR.options(project)
    times = TR.timeline(o)
    loads = {ref: s["heat_load"] for ref, s in r.sources.items()}
    powers = {ref: float(values.sum()) for ref, (_, values) in loads.items()}
    C, active = r.model.capacity, r.model.active
    thermal = (active | evolution.dom["fluid"]) if coupled_air else active
    theta = np.where(thermal, o["initial_C"] - evolution.ta, 0.)
    storage = evolution.stepper.capacity if coupled_air else C
    evolution.initial_records(theta)
    stride = max(1, math.ceil((len(times) - 1) / 200))
    indices = set(range(0, len(times), stride)) | {len(times) - 1}
    directory = analysis.adir(project, case)
    previous = analysis.load(project, case, "transient").get("transient", {}).get("frames_file", "")
    filename = f"transient_{uuid.uuid4().hex}.npy"
    path = directory / filename
    fluid = evolution.dom["fluid"] if coupled_air else np.zeros_like(active)
    air_cells = int(fluid.sum())
    solid_width = theta.size + len(c.fT)
    frames = np.lib.format.open_memmap(path, mode="w+", dtype="float32",
                                     shape=(len(indices), solid_width + air_cells))
    rows, frame_times, fi = [], [], 0
    air_range = [float("inf"), -float("inf")] if air_cells else None
    start = time.perf_counter()
    log(f"Transient voxel: {len(times)-1} implicit steps, {int(active.sum())} active cells; {getattr(solver, 'name', 'reference solver')}")
    try:
        for i, t in enumerate(times):
            if i:
                left = times[i - 1]
                heat = TR.scheduled_load(r.model.q, loads, o, left, t)
                theta = evolution.step(theta, float(t - left), heat)
            T = theta + evolution.ta
            if air_range is not None:
                air_range[0] = min(air_range[0], float(T[fluid].min()))
                air_range[1] = max(air_range[1], float(T[fluid].max()))
            rows.append(dict(time_s=float(t), **TR.power_history(o, powers, t),
                T_min_C=float(T[active].min()), T_max_C=float(T[active].max()),
                T_mean_C=float(np.sum(C * T) / C.sum()), energy_J=float(np.sum(storage * (T - o["initial_C"]))),
                sources={ref: float(T[s["body"]].max()) for ref, s in r.sources.items() if s["body"].any()}))
            if i in indices:
                frames[fi, :theta.size] = np.where(active, T, np.nan).ravel()
                frames[fi, theta.size:solid_width] = (evolution.face_values(c, theta) if coupled_air else
                                          face_values(c, theta, evolution.recs, evolution.ta))
                if coupled_air:
                    frames[fi, solid_width:] = T[fluid]
                frame_times.append(float(t))
                fi += 1
            if i and (i % max(1, (len(times) - 1) // 20) == 0 or i == len(times) - 1):
                log(f"  {t:g} / {times[-1]:g} s: Tmax {T[active].max():.3f} C")
        frames.flush()
        frames = None
        data = analysis.save(project, case, "transient", dict(method="voxel", options=o, rows=rows,
            frame_times_s=frame_times, frames_file=filename, cells=theta.size, faces=len(c.fT), air_cells=air_cells,
            air_temperature_range_C=air_range,
            capacity_J_K=float(storage.sum()), seconds=time.perf_counter()-start, natural=evolution.natural,
            airflow_model="fixed_velocity" if coupled_air else None, air_capacity_J_K=float(storage.sum() - C.sum()),
            radiation=evolution.radiation, solver="voxel", linear_info=evolution.stepper.info,
            reference_T_max_C=c.T_max, final_reference_difference_K=float(np.max(np.abs(T[active]-c.Tc[active]))),
            temperature_range_C=[min(row["T_min_C"] for row in rows), max(row["T_max_C"] for row in rows)]))
    except BaseException:
        del frames
        path.unlink(missing_ok=True)
        raise
    if previous.startswith("transient_") and previous.endswith(".npy") and "/" not in previous and "\\" not in previous:
        try:
            (directory / previous).unlink(missing_ok=True)
        except OSError:
            pass
    log(f"Transient saved: {directory / 'transient.json'}")
    return data
