"""Conjugate thermal transients with the reference flow held fixed.

Both air and solids store heat. Momentum, buoyancy and eddy viscosity are
frozen at the reference solution; this is not physical-time CFD.
"""
from __future__ import annotations

import numpy as np

from . import airdomain as AD, energy as E


class EnergyStepper:
    """Backward Euler, retaining GPU multigrid for an unchanged time step."""

    def __init__(self, dom, flow, solver, tol=1e-8):
        self.dom, self.solver, self.tol = dom, solver, tol
        rhoc = AD.AIR["rho"] * AD.AIR["cp"]
        self.capacity = dom["raster"].model.capacity + rhoc * dom["grid"].volumes() * dom["fluid"]
        self.cond, self.adv, self.ex0 = E.energy_coeffs(
            dom["grid"], dom["G"], dom["k"], dom["fluid"], flow, rhoc, dom["kinds"])
        self.ex0[dom["blocked"]] = 1.
        self.ex0 += dom["bc_diag"]
        self.a = [c + a for c, a in zip(self.cond, self.adv)]
        self.key = None
        self.mg = self.gm = None
        self.info = {}

    def step(self, old, dt, heat):
        d = self.dom
        mass = self.capacity / dt
        rhs0 = heat + d["bc_rhs"] + mass * old
        theta = old.copy()
        key = float(f"{dt:.12g}")
        if key != self.key:
            self.mg = self.gm = None
            self.key = key
        for _ in range(40):
            diag, rhs = self.ex0 + mass, rhs0.copy()
            for f, eps, _ in d["rad_faces"]:
                g, tref = E._rad(f, eps, theta.ravel(), d["T_in"], d["ambient"] + 273.15)
                np.add.at(diag.ravel(), f.cell, g)
                np.add.at(rhs.ravel(), f.cell, g * tref)
            D = sum(self.a) + diag
            if callable(self.solver):
                new, info = self.solver(E.to_csr(D, self.a), rhs, theta, self.tol)
                new = np.asarray(new).reshape(old.shape)
            else:
                if self.mg is None:
                    self.mg = E.DevMG7(self.cond, self.adv, diag, self.solver)
                    self.gm = E.FGMRES(self.mg)
                new, info = E.solve7(self.cond, self.adv, diag, rhs, self.mg, self.gm,
                                    x0=theta, tol=self.tol, exact=False)
            residual = np.linalg.norm(E.apply_np(D, self.a, new) - rhs) / max(np.linalg.norm(rhs), 1e-300)
            if not np.all(np.isfinite(new)) or residual > max(10 * self.tol, 1e-8):
                raise RuntimeError(f"Transient airflow: energy solver did not converge (residual {residual:.2e})")
            self.info = {k: v for k, v in info.items() if isinstance(v, (int, float, str))}
            self.info["residual"] = float(residual)
            change = float(np.max(np.abs(new - theta)))
            theta = new
            if not d["rad_faces"] or change < 1e-6:
                break
        else:
            raise RuntimeError("Transient airflow: radiation did not converge; reduce the time step")
        if np.any(theta[d["solid"] | d["fluid"]] + d["T_in"] <= -273.15):
            raise RuntimeError("Transient airflow: temperature must exceed absolute zero")
        return theta


def restore(project, case, solver, log=print):
    """Rebuild the reference air grid, including its saved turbulent conductivity."""
    from . import air
    from .. import airbox
    dom = AD.build(project, heat_capacity=True, log=log, **air.grid_args(air.settings(project)))
    path = case.dir / "air.npz"
    if not path.exists():
        raise ValueError("Transient airflow: solve the airflow reference again (saved flow is missing)")
    with np.load(path, allow_pickle=False) as z:
        if not all("flow_" + a in z for a in "uvw"):
            raise ValueError("Transient airflow: solve the airflow reference again to save face velocities")
        flow = tuple(z["flow_" + a].copy() for a in "uvw")
        nz, ny, nx = dom["grid"].shape
        expected = ((nz, ny, nx + 1), (nz, ny + 1, nx), (nz + 1, ny, nx))
        if any(a.shape != b or not np.all(np.isfinite(a)) for a, b in zip(flow, expected)):
            raise ValueError("Transient airflow: saved velocity differs from the reference grid; solve again")
        if not np.array_equal(z["blocked"], dom["blocked"]):
            raise ValueError("Transient airflow: obstacles differ from the reference; solve again")
        nut = z["nut"]
        if nut.size:
            if nut.shape != dom["grid"].shape or not np.all(np.isfinite(nut)) or np.any(nut < 0):
                raise ValueError("Transient airflow: invalid saved eddy viscosity; solve the reference again")
            kt = AD.AIR["rho"] * AD.AIR["cp"] * nut / airbox.PR_T * dom["fluid"]
            k3 = tuple(a + kt for a in dom["k"])
            G, _ = AD.conductances(dom["grid"], k3, dom["masked"], dom["G_over"],
                                  dom["solid"], dom.get("insulated"))
            AD.close_blocked(G, dom["blocked"])
            dom = dict(dom, k=k3, G=G)
    return AirEvolution(dom, flow, solver)


class AirEvolution:
    def __init__(self, dom, flow, solver):
        self.dom, self.raster = dom, dom["raster"]
        self.ta = float(dom["T_in"])
        self.natural = False
        self.radiation = bool(dom["rad_faces"])
        self.stepper = EnergyStepper(dom, flow, solver)

    def initial_records(self, theta):
        # Air cases store solid-side cell temperatures on their surface faces,
        # as the steady airflow writer does. Held temperatures retain their BC.
        self.recs = [(f, "flux", {}, None) for f in self.dom["groups"].values()]

    def face_values(self, case, theta):
        from .transient import face_values
        values = face_values(case, theta, self.recs, self.ta)
        keys = case.fcell.astype(np.int64) * 8 + case.fdir
        if not len(keys):
            return values
        order = np.argsort(keys)
        for d, _, tf in AD.held_heat(self.dom["held"], theta):
            f = d["faces"]
            pos = np.searchsorted(keys[order], f.cell.astype(np.int64) * 8 + f.dirs)
            valid = (pos < len(keys)) & (f.dirs >= 0)
            valid &= keys[order[np.minimum(pos, len(keys) - 1)]] == f.cell * 8 + f.dirs
            values[order[pos[valid]]] = tf[valid] + self.ta
        return values

    def step(self, old, dt, heat):
        return self.stepper.step(old, dt, heat)
