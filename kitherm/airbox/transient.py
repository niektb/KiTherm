"""Transient air heat transport driven by a mesh board's surface temperatures.

This is a one-way thermal reconstruction: the board retains its reference
Robin coefficients. Air heat capacity and transport evolve in physical time;
velocity and turbulent conductivity retain their reference values.
"""
from __future__ import annotations

import json

import numpy as np
from scipy import sparse
from scipy.spatial import cKDTree

from .. import airflow as A, airview, fem
from ..transient import Stepper
from .airsolve import air_k
from .config import settings
from .tiles import is_tile, tiling


class AirHistory:
    def __init__(self, case, project, initial_C, kind, backend=None, log=print):
        out = case.dir.parent
        reference, field = airview.load_field(case.dir)
        if reference is None:
            raise ValueError("No reference mesh air field; run General solve with simulated airflow again")
        raw, meta = airview.air_mesh(out, field["key"])
        st = settings(project, case.model)
        mesh = A.retag(raw, tiling(meta, float(st["tile_mm"])))
        X, tet, tri = mesh["X"] * .001, mesh["bulk"], mesh["bnd"]
        flow_dir = out / field["flow_dir"]
        vel = airview.velocity(flow_dir, mesh["bnd_id"])
        n = len(X)
        if len(reference) != n or len(vel) != n:
            raise ValueError("The reference air mesh changed; run General solve again")
        rho_cp = A.AIR["rho"] * A.AIR["cp"]
        self.K = fem.assemble_advection(X, tet, vel, air_k(flow_dir), rho_cp, conservative=True, tri=tri)
        V, _, _ = fem.tet_geometry(X, tet)
        self.capacity = np.bincount(tet.ravel(), weights=np.repeat(V * rho_cp / 4., 4), minlength=n)
        self.Tin = float(field["T_in_C"]) + A.K0
        # Conservative advection acts on temperature rise above the inlet.
        self.load = self.K @ np.full(n, self.Tin)
        self.T = np.full(n, initial_C + A.K0)
        self.stepper = Stepper(self.capacity, kind=kind, backend=backend, log=log, symmetric=False)
        self.fixed = np.zeros(n, bool)
        self.wall = []
        flow_meta = flow_dir / "flow.json"
        ambient = (json.loads(flow_meta.read_text()).get("ambient") if flow_meta.exists() else None) or ["inlet"]
        for name in ambient:
            if name in mesh["boundaries"]:
                self.fixed[np.unique(tri[mesh["bnd_id"] == mesh["boundaries"][name]])] = True
        self.T[self.fixed] = self.Tin
        # Solid tile names retain their original boundary group after '@'.
        # Match exact air tiles first, as the steady board/air loop does.
        tiles = [name for name in mesh["boundaries"] if is_tile(name)]
        if not tiles:
            raise ValueError("No air wall tiles; run General solve again")
        air_faces = [tri[mesh["bnd_id"] == mesh["boundaries"][name]] for name in tiles]
        centroids = []
        for faces in air_faces:
            p = mesh["X"][faces]
            area = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
            centroids.append(np.average(p.mean(axis=1), weights=area, axis=0))
        tree = cKDTree(centroids)
        matched = {name: [] for name in tiles}
        bc_by_group = {g: bc for bc in case.meta["bcs"] for g in bc.get("groups", [])}
        for group in np.unique(case.tri_group):
            bc = bc_by_group.get(group, {})
            if bc.get("type") != "convection" or float(bc.get("h") or 0.) <= 0:
                continue  # insulated/covered/fixed faces do not drive air walls
            faces = np.flatnonzero(case.tri_group == group)
            centroid = np.average(case.X[case.tri[faces]].mean(axis=1), weights=case.tri_area[faces], axis=0)
            name = str(group).split("@")[0]
            if name not in matched:
                name = tiles[int(tree.query(centroid)[1])]
            matched[name].append((faces, bc, centroid))
        available = [entry for entries in matched.values() for entry in entries]
        if not available:
            raise ValueError("No board surfaces match the air walls; run General solve again")
        board_tree = cKDTree([entry[2] for entry in available])
        rows, cols, weights, offsets = [], [], [], []
        for i, (name, faces) in enumerate(zip(tiles, air_faces)):
            entries = matched[name] or [available[int(board_tree.query(centroids[i])[1])]]
            total = sum(case.tri_area[mask].sum() for mask, _, _ in entries)
            offset = 0.
            for mask, bc, _ in entries:
                area = case.tri_area[mask] / total
                # The air touches the mask's outer surface, not the copper below.
                ratio = 1. / (1. + float(bc.get("h_air") or 0.) * float(bc.get("R_mask") or 0.))
                nodes = case.tri[mask].ravel()
                rows.extend(np.full(len(nodes), i))
                cols.extend(nodes)
                weights.extend(np.repeat(area * ratio / 3., 3))
                offset += area.sum() * (1. - ratio) * (float(bc.get("T", self.Tin - A.K0)) + A.K0)
            offsets.append(offset)
            nodes = np.unique(faces)
            nodes = nodes[~self.fixed[nodes]]  # ambient has priority at shared edges
            self.wall.append(nodes)
        self.projection = sparse.csr_matrix((weights, (rows, cols)), shape=(len(tiles), len(case.X)))
        self.offset = np.asarray(offsets)
        for nodes in self.wall:
            self.fixed[nodes] = True

    def step(self, board_temperature_K, dt):
        wall_T = self.projection @ board_temperature_K + self.offset
        # At a shared wall edge, use the mean of adjoining tile temperatures.
        prescribed, count = np.zeros(len(self.T)), np.zeros(len(self.T))
        for nodes, temperature in zip(self.wall, wall_T):
            prescribed[nodes] += temperature
            count[nodes] += 1
        prescribed = np.divide(prescribed, count, out=np.full(len(self.T), self.Tin), where=count > 0)
        self.T = self.stepper.step(self.K, self.load, self.fixed, prescribed, (), self.T, dt)
        return self.T
