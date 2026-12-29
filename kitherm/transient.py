"""Transient conduction on solved mesh and voxel cases, in SI units.

Backward Euler with lumped heat capacity; radiation is implicit, natural
convection uses the previous step's surface temperature (quasi-steady air).
No steady-state result or project powers are changed by a study.
"""
from __future__ import annotations

import copy
from bisect import bisect_left, bisect_right
import math
import time
import uuid
from functools import lru_cache

# Estimates, not package characterisation. Override by kind or volume name.
# Each pair is density (kg/m3), specific heat (J/kg/K).
MATERIALS = {"copper": (8960., 385.), "dielectric": (1850., 1200.),
             "source": (2000., 1000.), "attach": (7400., 230.),
             "via_fill": (1.2, 1005.)}
MAX_STEPS = 10000


def options(project):
    raw = (((project.get("solver") or {}).get("study") or {}).get("transient") or {})
    o = dict(duration_s=300., time_step_s=1., initial_C=project.get("ambient_C", 25.),
             schedule=[dict(time_s=0., factor=1.)], interpolation="step", source_schedules={}, materials={}, bodies={})
    o.update(raw)
    for k in ("duration_s", "time_step_s", "initial_C"):
        o[k] = float(o[k])
        if not math.isfinite(o[k]):
            raise ValueError(f"Transient: {k} must be finite")
    if o["duration_s"] <= 0 or o["time_step_s"] <= 0 or o["initial_C"] <= -273.15:
        raise ValueError("Transient: duration and time step must be positive; initial temperature must exceed absolute zero")
    if math.ceil(o["duration_s"] / o["time_step_s"]) > MAX_STEPS:
        raise ValueError(f"Transient: at most {MAX_STEPS} time steps; increase the time step")
    validate_schedule(o, o["duration_s"])
    if not isinstance(o["source_schedules"], dict):
        raise ValueError("Transient: source schedules must be a mapping")
    refs = {s["ref"] for s in project.get("sources") or []}
    for ref, schedule in o["source_schedules"].items():
        if ref not in refs:
            raise ValueError(f"Transient: power schedule references unknown source {ref!r}")
        validate_schedule(schedule, o["duration_s"])
    for field in ("materials", "bodies"):
        if not isinstance(o[field], dict):
            raise ValueError(f"Transient: {field} must be a mapping")
        for name, pair in o[field].items():
            if field == "materials" and name not in MATERIALS:
                raise ValueError(f"Transient: unknown material kind {name!r}")
            if not isinstance(pair, (list, tuple)) or len(pair) != 2 or any(
                    not math.isfinite(float(v)) or float(v) <= 0 for v in pair):
                raise ValueError(f"Transient: {name} needs positive density and specific heat")
    return o


def validate_schedule(schedule, duration):
    if not isinstance(schedule, dict) or schedule.get("interpolation", "step") not in ("step", "linear"):
        raise ValueError("Transient: power interpolation must be step or linear")
    events = schedule.get("schedule")
    if not isinstance(events, list) or not events or len(events) > 1000:
        raise ValueError("Transient: give 1 to 1000 power events, starting at time 0")
    previous = -1.
    for event in events:
        t, p = float(event["time_s"]), float(event["factor"])
        if not math.isfinite(t) or not math.isfinite(p) or t <= previous or not 0 <= t <= duration or p < 0:
            raise ValueError("Transient: power events must have increasing times within the duration and finite nonnegative factors")
        if event.get("interpolation", "step") not in ("step", "linear"):
            raise ValueError("Transient: power interpolation must be step or linear")
        previous = t
    if float(events[0]["time_s"]) != 0:
        raise ValueError("Transient: the first power event must be at time 0")


def power_factor(o, ref, t, before=False):
    """Right-continuous power, or the left limit at a schedule breakpoint."""
    schedule = o["source_schedules"].get(ref, o)
    events = schedule["schedule"]
    index = max(0, (bisect_left if before else bisect_right)(events, t, key=lambda e: float(e["time_s"])) - 1)
    e = events[index]
    factor = float(e["factor"])
    if index + 1 < len(events) and e.get("interpolation", schedule.get("interpolation", "step")) == "linear":
        nxt = events[index + 1]
        fraction = (t - float(e["time_s"])) / (float(nxt["time_s"]) - float(e["time_s"]))
        factor += fraction * (float(nxt["factor"]) - factor)
    return float(factor)


def interval_factor(o, ref, left, right):
    """Exact mean input on a step split at every schedule breakpoint."""
    return .5 * (power_factor(o, ref, left) + power_factor(o, ref, right, before=True))


def power_history(o, powers, t):
    now = {r: p * power_factor(o, r, t) for r, p in powers.items()}
    before = {r: p * power_factor(o, r, t, before=True) for r, p in powers.items()}
    return dict(power_W=sum(now.values()), source_power_W=now,
                power_before_W=sum(before.values()), source_power_before_W=before)


def validate(project):
    from .materials import validate as validate_materials
    errors = validate_materials(project)
    try:
        options(project)
    except (ValueError, TypeError, KeyError, OverflowError) as e:
        errors.append(str(e) if str(e).startswith("Transient:") else "Transient: invalid settings (duration, step, power schedule or heat capacity)")
    return errors


def timeline(o):
    """Regular steps split exactly at power changes, including the final time."""
    import numpy as np
    end, dt = o["duration_s"], o["time_step_s"]
    # Round-off close to a grid point must not produce an almost-zero step.
    events = sorted({float(e["time_s"]) for schedule in [o, *o["source_schedules"].values()] for e in schedule["schedule"]})
    if len(events) > MAX_STEPS + 1:
        raise ValueError(f"Transient: power events and time steps exceed {MAX_STEPS} steps")
    grid = [min(i * dt, end) for i in range(math.ceil(end / dt) + 1)]
    def near_event(t):
        j = bisect_left(events, t)
        return any(abs(t - e) <= 1e-12 * max(1., end) for e in events[max(0, j-1):j+1])
    grid = [t for t in grid if not near_event(t)]
    ts = np.array(sorted(set(grid + events + [end])))
    if len(ts) - 1 > MAX_STEPS:
        raise ValueError(f"Transient: power events and time steps exceed {MAX_STEPS} steps")
    return ts


def capacities(model, project, o):
    """Volumetric capacity (J/m3/K), including homogenised plated vias."""
    from .materials import capacity
    mat = project.get("materials") or {}
    def cv(key, kind, target=None, k=None):
        return capacity(project, key, kind, target, k, o["materials"])
    copper = cv("copper", "copper", k=mat.get("copper_k"))
    dk = mat.get("dielectric_k") or {}
    laminate = [cv("dielectric:" + layer, "dielectric", k=k) for layer, k in dk.items()]
    laminate = sum(laminate) / len(laminate) if laminate else cv("dielectric", "dielectric")
    sources = {s["ref"]: s for s in project.get("sources") or []}
    out = {}
    for name, v in model["volumes"].items():
        kind = v["kind"]
        if name in o["bodies"]:
            pair = o["bodies"][name]
            out[name] = float(pair[0]) * float(pair[1])
        elif kind == "via":
            d, plating = float(v["drill"]), float(mat["via_plating"])
            # Match model.vias.via_k_eff: plating occupies the drill cylinder.
            fraction = 1. - (max(0., d - 2 * plating) / d) ** 2
            fill = "pth_fill" if v.get("pth") else "via_fill"
            via = fraction * copper + (1 - fraction) * cv(fill, fill, k=mat.get(fill + "_k"))
            if v.get("block"):
                phi = min(1., float(v["count"]) * math.pi * d ** 2 / (4 * float(v["area"])))
                via = phi * via + (1 - phi) * laminate
            out[name] = via
        elif kind == "copper":
            out[name] = copper
        elif kind == "dielectric":
            layer = v.get("layer", "")
            out[name] = cv("dielectric:" + layer if layer else "dielectric", kind, k=dk.get(layer))
        elif kind in ("source", "attach"):
            ref = v.get("ref", "")
            src = sources.get(ref) or {}
            if kind == "source" and v.get("solid"):
                target = next((r for r in (src.get("body_model") or {}).get("solids", []) if r["id"] == v["solid"]), {})
                key = f"solid:{ref}:{v['solid']}"
            else:
                target = src.get("body" if kind == "source" else "attach") or {}
                key = f"{kind}:{ref}"
            out[name] = cv(key, kind, target, target.get("k"))
        else:
            raise ValueError(f"Transient: no heat capacity for {name} ({kind}); provide a body override")
    unknown = set(o["bodies"]) - set(out)
    if unknown:
        raise ValueError(f"Transient: heat capacity overrides reference missing volumes: {', '.join(sorted(unknown))}")
    return out


def lumped_capacity(tet, volumes, body, volumetric, n):
    import numpy as np
    C = np.zeros(n)
    c = np.array([volumetric[b] for b in body]) * volumes
    np.add.at(C, tet.ravel(), np.repeat(c / 4., 4))
    if not np.all(np.isfinite(C)) or np.any(C <= 0):
        raise ValueError("Transient: every mesh node needs positive heat capacity; check material data and mesh")
    return C


def mesh_source_loads(tet, volumes, body, setup, model, body_ids):
    """Sparse nodal loads per source, preserving each solid's power share."""
    import numpy as np
    refs = {}
    for name, v in model["volumes"].items():
        if v.get("kind") == "source":
            refs.setdefault(v.get("ref") or name.removeprefix("src_"), []).append(name)
    loads = {}
    for ref, names in refs.items():
        mask = np.isin(body, names)
        nodes, inverse = np.unique(tet[mask].ravel(), return_inverse=True)
        q = np.array([setup["q"].get(body_ids[b], 0.) for b in body[mask]])
        values = np.bincount(inverse, weights=np.repeat(q * volumes[mask] / 4., 4), minlength=len(nodes))
        loads[ref] = nodes, values
    return loads


def scheduled_load(base, loads, o, left, right):
    """Replace source loads only; boundary heat flux and other loads stay fixed."""
    out = base.copy()
    for ref, (indices, values) in loads.items():
        out.ravel()[indices] += (interval_factor(o, ref, left, right) - 1.) * values
    return out


class RobinBoundary:
    """Precompute the face operators; changing h never reassembles the bulk."""
    def __init__(self, tri, area, n):
        import numpy as np
        from scipy import sparse
        indices = (np.repeat(tri, 3, axis=1).ravel(), np.tile(tri, (1, 3)).ravel())
        mass = (np.ones((3, 3)) + np.eye(3)) / 12.
        self.consistent = sparse.csr_matrix(((area[:, None, None] * mass).ravel(), indices), shape=(n, n))
        self.load = np.zeros(n)
        np.add.at(self.load, tri.ravel(), np.repeat(area / 3., 3))
        self.lumped = sparse.diags(self.load, format="csr")

    def matrix(self, h):
        from .fem import ROBIN_LUMP_H
        return h * (self.lumped if h >= ROBIN_LUMP_H else self.consistent)


class Stepper:
    """Implicit thermal step with fixed-node elimination and radiation Newton.

    A factorisation is reused for identical K and dt. The public step returns
    temperatures in kelvin and checks the nonlinear residual before accepting.
    """
    def __init__(self, capacity, sigma=5.670374419e-8, kind="scipy-direct", backend=None, log=None,
                 symmetric=True):
        from .fem import Linear
        self.linear = Linear(kind, backend=backend, log=log, symmetric=symmetric)
        self.capacity, self.sigma = capacity, sigma
        self.key = None
        self.factor = None

    def step(self, K, f, fixed, Tfix, radiation, old, dt):
        import numpy as np
        from scipy import sparse
        free = ~fixed
        T = np.where(fixed, Tfix, old).copy()
        if not free.any():
            return T
        # A rounded key avoids refactoring for 1 s +/- accumulated roundoff.
        key = (id(K), float(f"{dt:.12g}"), fixed.tobytes())
        if key != self.key:
            A = K + sparse.diags(self.capacity / dt)
            self.A = A[free][:, free].tocsc()
            self.cross = A[free][:, fixed]
            self.key = key
            self.K = K  # keep identity alive while the factorisation is cached
        rhs = (f + self.capacity / dt * old)[free] - self.cross @ Tfix[fixed]
        if not radiation:
            T[free] = self.linear.solve_reused(self.A, rhs, T[free])
            self.factor = self.linear.F
        else:
            for _ in range(40):
                r = self.A @ T[free] - rhs
                J = self.A.copy()
                for R in radiation:
                    ri, Ji = R.terms(T, self.sigma)
                    r += ri[free]
                    J = J + Ji[free][:, free]
                if np.linalg.norm(r, np.inf) <= 1e-9 * max(1., np.linalg.norm(rhs, np.inf)):
                    break
                delta = self.linear.solve_reused(J.tocsc(), -r)
                # Stay above absolute zero during large cooling steps.
                alpha = 1.
                while np.any(T[free] + alpha * delta <= 0) and alpha > 1e-8:
                    alpha *= .5
                T[free] += alpha * delta
            else:
                raise RuntimeError("Transient: radiation did not converge; reduce the time step")
        if not np.all(np.isfinite(T)) or np.any(T <= 0):
            raise RuntimeError("Transient: invalid temperature; check the mesh, settings and time step")
        return T


def run(project, case, log=print):
    import numpy as np
    from . import analysis, fem, results, natural
    errors = validate(project)
    if errors:
        raise ValueError("\n".join(errors))
    from .voxel.case import is_voxel
    if is_voxel(analysis.P.output_dir(project) / case):
        from .voxel.transient import run as voxel_run
        return voxel_run(project, case, log=log)
    o = options(project)
    times = timeline(o)
    c = results.Case(analysis.P.output_dir(project), case)
    physical = c.meta.get("project") or project
    errors = validate(dict(physical, solver={"study": {"transient": o}}))
    if errors:
        raise ValueError("\n".join(errors))
    setup = fem.case_setup(fem.parse_sif(c.dir / "case.sif"))
    if setup.get("axisym"):
        raise ValueError("Transient: only Cartesian tetrahedral cases are supported")
    X, tet, tri = c.X * .001, c.T, c.tri
    body = np.array([c.meta["bodies"][b] for b in c.body])
    bnd = np.array([c.meta["boundaries"][g] for g in c.tri_group])
    af = physical.get("airflow") or {}
    K, f, fixed, Tfix, rad, diag = fem.assemble(X, tet, body, tri, bnd, setup)
    capacity_project = copy.deepcopy(physical)
    capacity_project.setdefault("materials", {})["heat_capacity"] = (project.get("materials") or {}).get("heat_capacity") or {}
    cv = capacities(c.model, capacity_project, o)
    C = lumped_capacity(tet, diag["V"], c.body, cv, len(X))
    loads = mesh_source_loads(tet, diag["V"], c.body, setup, c.model, c.meta["bodies"])
    powers = {ref: float(values.sum()) for ref, (_, values) in loads.items()}
    T = np.full(len(C), o["initial_C"] + 273.15)
    T[fixed] = Tfix[fixed]
    from .elmer import own_backend
    stepper = Stepper(C, setup["sigma"], kind=fem._default_kind(None), backend=own_backend(project), log=log)
    air = None
    if af.get("enabled") and (c.dir / "air_field.npz").exists():
        from .airbox.transient import AirHistory
        air = AirHistory(c, physical, o["initial_C"], stepper.linear.kind, own_backend(project), log)
        log("Transient mesh air: heat transport follows board surface temperatures; "
            "board cooling coefficients, velocity and turbulence held fixed")
    air_range = [float(air.T.min() - 273.15), float(air.T.max() - 273.15)] if air else None
    natural_bcs = [b for b in c.meta["bcs"] if b.get("nat_key")]
    groups = []
    base_K, base_f = K, f.copy()
    for b in natural_bcs:
        g = b["nat_key"].split(":", 1)[1]
        bc = next((bc for bc in setup["bcs"] if bc["name"] == b.get("name") and bc["ids"] == b["ids"]), None)
        if bc is None or bc["type"] != "convection":
            raise ValueError(f"Transient: missing natural convection boundary {b.get('name')}")
        m = np.isin(bnd, bc["ids"])
        if not m.any():
            continue
        kind, length = natural.group_geometry(g, physical, c.model)
        boundary = RobinBoundary(tri[m], c.tri_area[m] * 1e-6, len(C))
        base_K = base_K - boundary.matrix(bc["h"])
        base_f -= bc["h"] * bc["Te"] * boundary.load
        groups.append((b, bc, m, kind, length, boundary))
    refs = {}
    for name, v in c.model["volumes"].items():
        if v.get("kind") == "source":
            ref = v.get("ref") or name.removeprefix("src_")
            refs.setdefault(ref, []).append(name)
    nodes = {r: np.unique(tet[np.isin(c.body, names)].ravel()) for r, names in refs.items()}
    rows, frame_times = [], []
    stride = max(1, math.ceil((len(times) - 1) / 200))
    indices = sorted(set(range(0, len(times), stride)) | {len(times) - 1})
    directory = analysis.adir(project, case)
    previous = analysis.load(project, case, "transient").get("transient", {}).get("frames_file", "")
    filename = f"transient_{uuid.uuid4().hex}.npy"
    path = directory / filename
    frames = np.lib.format.open_memmap(path, mode="w+", dtype="float32",
                                     shape=(len(indices), len(X) + (len(air.T) if air else 0)))
    start, frame_index = time.perf_counter(), 0
    log(f"Transient: {len(times)-1} implicit steps, {len(X)} nodes; "
        f"{stepper.linear.kind} {stepper.linear.backend or 'CPU'}")
    try:
        for i, t in enumerate(times):
            if i:
                left = times[i - 1]
                if groups:
                    K, f = base_K, base_f.copy()
                    for b, bc, m, kind, length, boundary in groups:
                        temp = float(np.average(T[tri[m]].mean(axis=1), weights=c.tri_area[m])) - 273.15
                        ambient = float(b.get("T", c.meta["ambient_C"]))
                        h = natural.mixed(natural.h_value(kind, length, temp - ambient, ambient), b.get("h_forced"))
                        rm = float(b.get("R_mask") or 0.)
                        h = h / (1. + h * rm)
                        K = K + boundary.matrix(h)
                        f += h * bc["Te"] * boundary.load
                T = stepper.step(K, scheduled_load(f, loads, o, left, t), fixed, Tfix, rad, T, float(t - left))
                if air:
                    air.step(T, float(t - left))
                    air_range[0] = min(air_range[0], float(air.T.min() - 273.15))
                    air_range[1] = max(air_range[1], float(air.T.max() - 273.15))
            solid_T = T[:len(X)]
            rows.append(dict(time_s=float(t), **power_history(o, powers, t),
                             T_min_C=float(solid_T.min() - 273.15), T_max_C=float(solid_T.max() - 273.15),
                             T_mean_C=float(np.average(solid_T, weights=C) - 273.15),
                             energy_J=float(C @ (T - (o["initial_C"] + 273.15))),
                             sources={r: float(T[n].max() - 273.15) for r, n in nodes.items() if len(n)}))
            if i in indices:
                frames[frame_index, :len(X)] = solid_T - 273.15
                if air:
                    frames[frame_index, len(X):] = air.T - 273.15
                frame_times.append(float(t))
                frame_index += 1
            if i and (i % max(1, (len(times) - 1) // 20) == 0 or i == len(times) - 1):
                log(f"  {t:g} / {times[-1]:g} s: Tmax {T.max()-273.15:.3f} C")
        frames.flush()
        frames = None  # close the memory map before publishing the metadata
        data = analysis.save(project, case, "transient", dict(options=o, rows=rows, frame_times_s=frame_times,
            frames_file=filename, nodes=len(X), capacity_J_K=float(C.sum()), volumetric_capacity_J_m3K=cv,
            airflow_model="fixed_h_transient_air" if air else "fixed_h" if af.get("enabled") else None,
            air_view=(c.dir / "air_field.npz").exists(),
            air_cells=len(air.T) if air else 0,
            air_capacity_J_K=float(air.capacity.sum()) if air else 0.,
            air_temperature_range_C=air_range,
            solver=stepper.linear.kind, linear_info=stepper.linear.info,
            seconds=time.perf_counter()-start, natural=bool(groups), radiation=bool(rad),
            reference_T_max_C=float(c.temp.max()), final_reference_difference_K=float(np.max(np.abs(solid_T-273.15-c.temp))),
            temperature_range_C=[min(r["T_min_C"] for r in rows), max(r["T_max_C"] for r in rows)]))
    except BaseException:
        del frames
        path.unlink(missing_ok=True)
        raise
    log(f"Transient saved: {directory / 'transient.json'}")
    if previous.startswith("transient_") and previous.endswith(".npy") and "/" not in previous and "\\" not in previous:
        try:
            (directory / previous).unlink(missing_ok=True)
        except OSError:
            pass  # a concurrent frame reader may still hold the old map on Windows
    return data


# Keep the expensive mesh/grid reader and surface ordering between frame requests.
# Reference objects are read-only; frame_case takes a shallow copy before replacing fields.
@lru_cache(maxsize=1)
def _playback_reference(out_dir, case, stamp):
    from . import results
    c = results.open_case(out_dir, case)
    return c, c.surface_temperature_indices()


@lru_cache(maxsize=2)
def _playback_metadata(path, mtime_ns, size):
    import json
    return json.loads(path.read_text())


def _frame_data(project, case, index):
    import numpy as np
    from . import analysis
    path = analysis.adir(project, case) / "transient.json"
    if not path.exists():
        raise ValueError("Run a transient study first")
    stat = path.stat()
    r = _playback_metadata(path, stat.st_mtime_ns, stat.st_size)
    stamp = analysis.solve_stamp(project, case)
    if r.get("solve_stamp") != stamp:
        raise ValueError("The reference case changed; run the transient study again")
    if not 0 <= int(index) < len(r["frame_times_s"]):
        raise ValueError("Invalid transient frame or side")
    filename = r["frames_file"]
    if not filename.startswith("transient_") or "/" in filename or "\\" in filename:
        raise ValueError("Invalid transient frame file")
    c, indices = _playback_reference(analysis.P.output_dir(project), case, stamp)
    values = np.load(path.parent / filename, mmap_mode="r", allow_pickle=False)
    width = c.Tc.size + len(c.fT) if hasattr(c, "Tc") else len(c.X)
    width += r.get("air_cells", 0)
    if values.shape != (len(r["frame_times_s"]), width):
        raise ValueError("Transient frame mesh differs; run the study again")
    return r, c, indices, values


def surface_temperatures(project, case, index):
    """Only float32 temperatures, in surface3d vertex order; geometry is unchanged."""
    import numpy as np
    _, _, indices, values = _frame_data(project, case, index)
    return np.asarray(values[int(index), indices], dtype="<f4").tobytes()


def frame_case(project, case, index):
    import numpy as np
    r, reference, _, values = _frame_data(project, case, index)
    c = copy.copy(reference)
    voxel = hasattr(c, "Tc")
    if voxel:
        row = values[int(index)]
        c.Tc = row[:c.Tc.size].reshape(c.Tc.shape)
        c.fT = row[c.Tc.size:c.Tc.size + len(c.fT)]
        c.T_min, c.T_max = float(np.nanmin(c.Tc)), float(np.nanmax(c.Tc))
    else:
        c.temp = values[int(index), :len(c.X)]
    return c, r["frame_times_s"][int(index)]


def frame(project, case, index, side="top", axis="x", pos=None):
    if side not in ("top", "bottom", "slice"):
        raise ValueError("Invalid transient frame or side")
    if axis not in ("x", "y"):
        raise ValueError("Invalid cross-section axis")
    if pos is not None:
        pos = float(pos)
        if not math.isfinite(pos):
            raise ValueError("Invalid cross-section position")
    c, time_s = frame_case(project, case, index)
    view = c.slice_view(axis, pos) if side == "slice" else c.surface_view(side)
    return dict(view, time_s=time_s)


def surface3d(project, case, index):
    c, _ = frame_case(project, case, index)
    return c.surface3d()


@lru_cache(maxsize=2)
def _saved_air_range(path, mtime_ns, size, offset):
    """Older air histories lack range metadata; scan their saved frames once."""
    import numpy as np
    values = np.load(path, mmap_mode="r", allow_pickle=False)
    air = values[:, offset:]
    return [float(air.min()), float(air.max())]


def air_payload(project, case, index, plane="along", pos=None, field="T", frame="board"):
    """Air at the selected thermal step, with the fixed reference velocity."""
    import numpy as np
    r, c, _, values = _frame_data(project, case, index)
    if not r.get("air_cells"):
        raise ValueError("Air temperatures were not saved; run General solve again")
    if not hasattr(c, "Tc"):
        from . import analysis, airview
        air_range = r.get("air_temperature_range_C")
        if air_range is None:
            path = analysis.adir(project, case) / r["frames_file"]
            stat = path.stat()
            air_range = _saved_air_range(path, stat.st_mtime_ns, stat.st_size, len(c.X))
        return airview.field_payload(analysis.P.output_dir(project), case, c.model, plane, pos, field, frame,
            temperatures=values[int(index), len(c.X):], time_s=r["frame_times_s"][int(index)],
            temperature_range=air_range)
    with np.load(c.air_file, allow_pickle=False) as z:
        temperatures = np.full(z["T"].shape, np.nan, dtype=np.float32)
        fluid = np.isfinite(z["T"])
    if int(fluid.sum()) != r["air_cells"]:
        raise ValueError("The air grid changed; run General solve again")
    temperatures[fluid] = values[int(index), c.Tc.size + len(c.fT):]
    air_range = r.get("air_temperature_range_C")
    if air_range is None:
        from . import analysis
        path = analysis.adir(project, case) / r["frames_file"]
        stat = path.stat()
        air_range = _saved_air_range(path, stat.st_mtime_ns, stat.st_size, c.Tc.size + len(c.fT))
    return c.air_payload(plane, pos, field, frame, temperatures=temperatures,
                         time_s=r["frame_times_s"][int(index)], temperature_range=air_range)
