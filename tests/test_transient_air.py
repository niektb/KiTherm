"""Conservation, reference-flow persistence and thermal airflow playback."""
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.sparse.linalg import spsolve

from kitherm.voxel.transient_air import EnergyStepper


def direct(A, b, x0, tol):
    return spsolve(A, b.ravel()), {}


def channel(open_ends=True):
    from kitherm.voxel.grid import Grid
    from kitherm.voxel.fv import Model, face_conductances
    g = Grid(np.linspace(0, .02, 13), np.linspace(0, .004, 5), np.linspace(0, .004, 5))
    solid = np.zeros(g.shape, bool)
    solid[0, :, 3:6] = True
    fluid = ~solid
    k = np.where(solid, 1., .0263)
    capacity = np.where(solid, 2e6 * g.volumes(), 0.)
    u = np.full((4, 4, 13), .02 if open_ends else 0.)
    u[0, :, 3:7] = 0.
    # A divergence-free flow: leave the entire bottom layer stagnant.
    u[0] = 0.
    flow = (u, np.zeros((4, 5, 12)), np.zeros((5, 4, 12)))
    dom = dict(grid=g, G=face_conductances(Model(g, k, k, k, np.zeros(g.shape))),
        k=(k, k, k), fluid=fluid, solid=solid, blocked=np.zeros(g.shape, bool),
        kinds={"-x": "inlet", "+x": "outlet"} if open_ends else {},
        bc_diag=np.zeros(g.shape), bc_rhs=np.zeros(g.shape), rad_faces=[],
        T_in=25., ambient=25., raster=SimpleNamespace(model=SimpleNamespace(capacity=capacity)))
    heat = np.where(solid, .05 / solid.sum(), 0.)
    return dom, flow, heat


def test_closed_air_and_solid_conserve_pulse_energy():
    dom, flow, heat = channel(False)
    stepper = EnergyStepper(dom, flow, direct)
    theta = np.zeros(dom["grid"].shape)
    energy = 0.
    for dt, factor in ((.1, 1), (.3, 1), (2., 0), (.7, 0)):
        theta = stepper.step(theta, dt, factor * heat)
        energy += dt * factor * heat.sum()
        assert np.sum(stepper.capacity * theta) == pytest.approx(energy, abs=1e-12)
    assert theta[dom["fluid"]].max() > 0


def test_open_air_storage_plus_outflow_balances_and_cools():
    from kitherm.voxel import energy as E
    dom, flow, heat = channel()
    st = EnergyStepper(dom, flow, direct)
    A = E.to_csr(sum(st.a) + st.ex0, st.a)
    steady = spsolve(A, heat.ravel()).reshape(heat.shape)
    theta = np.zeros_like(heat)
    for i in range(50):
        old = theta
        dt = .1 if i < 2 else 100.
        theta = st.step(old, dt, heat)
        storage = np.sum(st.capacity * (theta - old)) / dt
        losses = np.sum(A @ theta.ravel())
        assert storage + losses == pytest.approx(heat.sum(), abs=1e-11)
    assert theta == pytest.approx(steady, abs=1e-6)
    assert theta[dom["fluid"]][:].max() > 0
    cold = st.step(theta, 100., np.zeros_like(heat))
    assert cold.max() < theta.max()
    # Backward Euler converges as the physical time step is reduced.
    def at_time(dt):
        x = np.zeros_like(heat)
        for _ in range(round(1 / dt)):
            x = st.step(x, dt, heat)
        return x
    ref = at_time(.00625)
    assert np.linalg.norm(at_time(.05) - ref) < np.linalg.norm(at_time(.1) - ref)


@pytest.mark.parametrize("backend", ["direct", "cuda"])
def test_radiation_and_held_boundaries_balance_storage(backend):
    from kitherm.voxel import airdomain as AD, energy as E, native, VoxelUnavailable
    from kitherm.voxel.fv import Faces
    if backend == "direct":
        solver = direct
    else:
        try:
            solver = native.backend(backend)
        except (VoxelUnavailable, ImportError) as e:
            pytest.skip(str(e))
    dom, flow, heat = channel(False)
    cells = np.flatnonzero(dom["solid"])
    def face(cell, resistance):
        return Faces("-z", np.array([cell]), np.array([1e-5]), np.array([resistance]),
                     np.zeros(1), np.zeros(1), np.zeros(1))
    radiating = face(cells[0], 0.)
    held = [{"faces": face(cells[1], .01), "kind": "fixed", "R": .02, "theta": 5.},
            {"faces": face(cells[2], .01), "kind": "flux", "q": 100.}]
    dom["bc_diag"], dom["bc_rhs"] = AD.held_terms(held, heat.shape)
    dom["rad_faces"] = [(radiating, .9, "test")]
    st = EnergyStepper(dom, flow, solver)
    theta = np.zeros_like(heat)
    for dt in (1., 10., 10., 100.):
        old = theta
        theta = st.step(old, dt, heat)
        storage = np.sum(st.capacity * (theta - old)) / dt
        held_loss = sum(q.sum() for _, q, _ in AD.held_heat(held, theta))
        temperature = theta.ravel()[radiating.cell] + dom["T_in"] + 273.15
        radiation = np.sum(.9 * E.SIGMA * radiating.area *
                           (temperature ** 4 - (dom["ambient"] + 273.15) ** 4))
        assert storage + held_loss + radiation == pytest.approx(heat.sum(), abs=1e-8)


@pytest.mark.parametrize("backend", ["cuda", "opencl"])
def test_air_gpu_matches_direct_and_reuses_multigrid(backend):
    from kitherm.voxel import native, VoxelUnavailable
    try:
        device = native.backend(backend)
    except (VoxelUnavailable, ImportError) as e:
        pytest.skip(str(e))
    dom, flow, heat = channel()
    st, ref = EnergyStepper(dom, flow, device), EnergyStepper(dom, flow, direct)
    x = y = np.zeros_like(heat)
    assert st.step(x, .1, np.zeros_like(heat)) == pytest.approx(x, abs=1e-12)
    mg = None
    for dt in (.1, .1, .4):
        x, y = st.step(x, dt, heat), ref.step(y, dt, heat)
        assert x == pytest.approx(y, abs=1e-7)
        if dt == .1 and mg is not None:
            assert st.mg is mg
        elif mg is not None:
            assert st.mg is not mg
        mg = st.mg


@pytest.fixture(scope="module")
def mesh_air(tmp_path_factory):
    from kitherm.gmsh_loader import import_gmsh
    try:
        import_gmsh()
    except Exception:
        pytest.skip("Gmsh unavailable")
    import kt_project as board
    from kitherm import model, airbox, settings
    directory = tmp_path_factory.mktemp("transient_air")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("KT_LINEAR", "direct")
        mp.setenv("KT_SPARTA_AUTOFETCH", "0")
        mp.setattr(settings, "SETTINGS", directory / "settings.json")
        p = board.load(board.make_project(directory, airflow=True, solver={"engine": "own"}))
        model.build(p, log=lambda _: None)
        airbox.run_board_loop(p, "baseline", log=lambda _: None)
    return p


def test_mesh_air_history_and_saved_h(mesh_air, monkeypatch):
    from kitherm import transient as TR, airbox, results, project as P
    from kitherm.server.api_views import ViewApi
    import json, struct
    monkeypatch.setenv("KT_LINEAR", "direct")
    mesh_air["solver"]["study"] = {"type": "transient", "transient": {
        "duration_s": 2000., "time_step_s": 100., "initial_C": 25.}}
    c = results.open_case(P.output_dir(mesh_air), "baseline")
    reference = (c.dir / "air_field.npz").read_bytes()
    data = TR.run(mesh_air, "baseline", log=lambda _: None)
    assert data["airflow_model"] == "fixed_h_transient_air"
    assert data["air_capacity_J_K"] > 0
    assert data["air_cells"] > 0
    assert data["rows"][1]["T_max_C"] > 25.
    assert data["final_reference_difference_K"] < .05
    assert data["rows"][-1]["T_max_C"] == pytest.approx(data["rows"][-2]["T_max_C"], abs=.01)
    payloads = []
    for index in (0, len(data["frame_times_s"]) - 1):
        payload = TR.air_payload(mesh_air, "baseline", index, plane="level", pos=1)
        size = struct.unpack_from("<I", payload)[0]
        head = json.loads(payload[4:4 + size])
        assert head["time_s"] == data["frame_times_s"][index]
        assert head["air_temperature_range_C"] == data["air_temperature_range_C"]
        if index == 0:
            assert head["T_max"] == pytest.approx(25.)
        else:
            assert head["T_max"] > 25.
        content_type, served = ViewApi().api_air3d(dict(project=str(mesh_air["_path"]), case="baseline",
            transient_index=str(index), plane="level", pos="1", field="T", frame="board"), {})
        assert content_type == "application/octet-stream"
        assert served == payload
        payloads.append(payload)
        # Appending air nodes must not corrupt board playback or cross sections.
        for side in ("top", "bottom", "slice"):
            view = TR.frame(mesh_air, "baseline", index, side)
            temperatures = np.concatenate(view["T"]) if side == "slice" else np.asarray(view["T"])
            assert np.isfinite(temperatures).all()
        assert TR.surface3d(mesh_air, "baseline", index)
        assert len(TR.frame_case(mesh_air, "baseline", index)[0].temp) == len(c.X)
    assert payloads[0] != payloads[1]
    assert (c.dir / "air_field.npz").read_bytes() == reference
    assert data["air_temperature_range_C"][1] > 25.
    frozen = dict(mesh_air, airflow=dict(mesh_air["airflow"], method="frozen", frozen_case="baseline"))
    airbox.run_frozen(frozen, "frozen", log=lambda _: None)
    data = TR.run(frozen, "frozen", log=lambda _: None)
    assert data["airflow_model"] == "fixed_h_transient_air"
    assert data["air_capacity_J_K"] > 0
    assert data["final_reference_difference_K"] < .05


@pytest.mark.parametrize("backend", ["cpu", "gpu"])
def test_mesh_air_storage_cooling_and_sparta(mesh_air, backend):
    from kitherm import results, project as P, fem, airflow as A
    from kitherm.airbox.transient import AirHistory
    from kitherm.sparta_loader import import_sparta
    try:
        sparta = import_sparta()
    except ImportError as e:
        pytest.skip(str(e))
    if backend == "gpu" and not sparta.gpu_available():
        pytest.skip(sparta.gpu_status())
    c = results.open_case(P.output_dir(mesh_air), "baseline")
    direct = AirHistory(c, mesh_air, 25., "scipy-direct", log=lambda _: None)
    fast = AirHistory(c, mesh_air, 25., "sparta", backend, log=lambda _: None)
    assert not fast.stepper.linear.symmetric  # advection requires the full matrix
    assert np.max(abs((direct.K - direct.K.T).data)) > 1e-8
    free = ~direct.fixed
    assert free.any()
    # Independent geometric check of rho cp times total air volume.
    from kitherm import airview
    _, field = airview.load_field(c.dir)
    mesh, _ = airview.air_mesh(c.dir.parent, field["key"])
    volumes = fem.tet_geometry(mesh["X"] * .001, mesh["bulk"])[0]
    assert direct.capacity.sum() == pytest.approx(volumes.sum() * A.AIR["rho"] * A.AIR["cp"])
    # An unheated board and air at the inlet temperature are an equilibrium.
    cold = np.full(len(c.X), 298.15)
    assert fast.step(cold, .001) == pytest.approx(298.15, abs=1e-7)
    hot = np.full(len(c.X), 313.15)
    for dt in (.001, .001, .01, 1.):
        actual = fast.step(hot, dt)
        expected = direct.step(hot, dt)
        assert actual == pytest.approx(expected, abs=1e-6)
        if dt == .001:
            if "factor" in locals():
                assert fast.stepper.factor is factor
            factor = fast.stepper.factor
    stored = np.dot(direct.capacity[free], direct.T[free] - 298.15)
    assert stored > 0
    # Cooling starts from retained heat, rather than a rescaled reference field.
    for dt in (.001, 1., 10.):
        assert fast.step(cold, dt) == pytest.approx(direct.step(cold, dt), abs=1e-6)
    assert np.dot(direct.capacity[free], direct.T[free] - 298.15) < stored

@pytest.fixture(scope="module")
def voxel_air(tmp_path_factory):
    import kt_project as board
    from kitherm.voxel import air, native, VoxelUnavailable
    try:
        device = native.backend("cuda")
    except (VoxelUnavailable, ImportError) as e:
        pytest.skip(str(e))
    p = board.load(board.make_project(tmp_path_factory.mktemp("voxel_transient_air"),
        method="voxel", airflow=True, voxel={"air_cell_mm": 3., "air_dz_part_mm": 1., "backend": "cuda"}))
    air.run(p, "baseline", device, log=lambda _: None)
    return p, device


def test_voxel_air_reference_history_and_playback(voxel_air):
    from kitherm import transient as TR, results, project as P
    from kitherm.voxel import transient as VT
    p, device = voxel_air
    c = results.open_case(P.output_dir(p), "baseline")
    reference = c.vtu.read_bytes()
    with np.load(c.dir / "air.npz") as z:
        assert all("flow_" + a in z for a in "uvw")
    p["solver"]["study"] = {"type": "transient", "transient": {
        "duration_s": 2000., "time_step_s": 100., "initial_C": 25.}}
    data = VT.run(p, "baseline", solver=device, log=lambda _: None)
    assert data["airflow_model"] == "fixed_velocity"
    assert data["air_capacity_J_K"] > 0
    assert data["linear_info"]["residual"] < 1e-7
    assert data["final_reference_difference_K"] < .01
    assert data["rows"][1]["T_max_C"] > 25.
    air_reference = c.air_file.read_bytes()
    assert data["air_cells"] > 0
    for index in (0, len(data["frame_times_s"]) - 1):
        payload = TR.air_payload(p, "baseline", index, plane="level", pos=1)
        import json, struct
        size = struct.unpack_from("<I", payload)[0]
        head = json.loads(payload[4:4 + size])
        assert head["time_s"] == data["frame_times_s"][index]
        assert head["air_temperature_range_C"] == data["air_temperature_range_C"]
        assert head["air_temperature_range_C"][0] <= 25.
        assert head["air_temperature_range_C"][1] > 25.
        from kitherm.server.api_views import ViewApi
        content_type, served = ViewApi().api_air3d(dict(project=str(p["_path"]), case="baseline",
            transient_index=str(index), plane="level", pos="1", field="T", frame="board"), {})
        assert content_type == "application/octet-stream"
        assert served == payload
        if index == 0:
            assert head["T_min"] == pytest.approx(25.)
            assert head["T_max"] == pytest.approx(25.)
        else:
            assert head["T_max"] > 25.
    assert c.air_file.read_bytes() == air_reference
    with pytest.raises(ValueError, match="Invalid transient frame"):
        TR.air_payload(p, "baseline", -1)
    for index in (0, len(data["frame_times_s"]) - 1):
        for side in ("top", "bottom", "slice"):
            v = TR.frame(p, "baseline", index, side)
            assert v["time_s"] == data["frame_times_s"][index]
            values = np.concatenate(v["T"]) if side == "slice" else np.asarray(v["T"])
            assert np.isfinite(values).all()
        assert TR.surface3d(p, "baseline", index)
        assert np.isfinite(np.frombuffer(TR.surface_temperatures(p, "baseline", index), dtype="<f4")).all()
    p["solver"]["study"]["transient"].update(duration_s=500., time_step_s=20.,
        source_schedules={"Q1": {"schedule": [{"time_s": 0, "factor": 1}, {"time_s": 100, "factor": 0}]}})
    pulse = VT.run(p, "baseline", solver=device, log=lambda _: None)
    hot = next(row for row in pulse["rows"] if row["time_s"] == 100.)
    assert pulse["rows"][-1]["T_max_C"] < hot["T_max_C"]
    assert pulse["rows"][-1]["power_W"] == 0.
    assert reference == c.vtu.read_bytes()


def test_older_air_history_range_is_cached_and_invalidated(tmp_path):
    from kitherm import transient as TR
    path = tmp_path / "transient_air.npy"
    # Solid values must not affect the air's scale. Include a later cold
    # frame as well as a hot one to cover cooling schedules.
    np.save(path, np.array([[100., 25., 25.], [120., 27., 31.], [80., 23., 24.]], dtype="float32"))
    stat = path.stat()
    TR._saved_air_range.cache_clear()
    args = (path, stat.st_mtime_ns, stat.st_size, 1)
    assert TR._saved_air_range(*args) == [23., 31.]
    assert TR._saved_air_range(*args) == [23., 31.]
    assert TR._saved_air_range.cache_info().hits == 1
    np.save(path, np.array([[100., 20., 35.]], dtype="float32"))
    stat = path.stat()
    assert TR._saved_air_range(path, stat.st_mtime_ns, stat.st_size, 1) == [20., 35.]


def test_restore_turbulent_air_and_reject_old_or_changed_flow(voxel_air):
    from kitherm import project as P, results, airbox
    from kitherm.voxel import transient_air as TA, airdomain as AD
    p, device = voxel_air
    c = results.open_case(P.output_dir(p), "baseline")
    path = c.dir / "air.npz"
    with np.load(path) as z:
        saved = {k: z[k].copy() for k in z.files}
    original = path.read_bytes()
    try:
        base = TA.restore(p, c, device, log=lambda _: None)
        saved["nut"] = np.full(base.dom["grid"].shape, 1e-5)
        np.savez_compressed(path, **saved)
        warm = TA.restore(p, c, device, log=lambda _: None)
        dk = AD.AIR["rho"] * AD.AIR["cp"] * saved["nut"] / airbox.PR_T * base.dom["fluid"]
        assert warm.dom["k"][0] == pytest.approx(base.dom["k"][0] + dk)
        assert any(np.any(a > b) for a, b in zip(warm.dom["G"], base.dom["G"]))
        # A buoyant reference follows the same thermal path: no momentum
        # solver is called while stepping temperatures.
        warm.dom["buoyancy"] = True
        warm.step(np.zeros(warm.dom["grid"].shape), .1, warm.raster.model.q)
        saved["flow_u"] = saved["flow_u"][:, :, :-1]
        np.savez_compressed(path, **saved)
        with pytest.raises(ValueError, match="velocity differs"):
            TA.restore(p, c, device, log=lambda _: None)
        del saved["flow_u"]
        np.savez_compressed(path, **saved)
        with pytest.raises(ValueError, match="solve the airflow reference again"):
            TA.restore(p, c, device, log=lambda _: None)
    finally:
        path.write_bytes(original)


@pytest.mark.parametrize("method,air_method,stage", [
    ("mesh", "simulation", "all"), ("mesh", "simulation", "solve"),
    ("mesh", "frozen", "all"), ("mesh", "frozen", "solve"),
    ("voxel", "simulation", "all"), ("voxel", "simulation", "solve")])
def test_general_solve_dispatches_air_reference_then_transient(tmp_path, monkeypatch, method, air_method, stage):
    import kt_project as board
    from kitherm.server import api_run as API
    p = board.load(board.make_project(tmp_path, method=method, airflow={"method": air_method}))
    p["solver"]["study"] = {"type": "transient"}
    if air_method != "frozen":
        assert API.P.validate(p) == []
    jobs = []
    monkeypatch.setattr(API.JOB, "start", lambda stages, *a: jobs.append(stages))
    monkeypatch.setattr(API, "mesh_state", lambda p: {"fresh": True, "air": {"needed": True, "exists": True}})
    # Frozen-map validation requires an existing reference, separately
    # exercised by the mesh integration test above.
    monkeypatch.setattr(API.P, "validate", lambda p: [])
    r = API.RunApi().api_run({}, dict(project=p, project_path=str(p["_path"]), stage=stage))
    first = "solve" if method == "voxel" else "airflow-frozen" if air_method == "frozen" else "airflow-loop"
    assert r["started"] == [first, "report", "transient"]
    assert jobs == [r["started"]]
