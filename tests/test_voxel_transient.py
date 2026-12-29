"""Transient voxel conservation, GPU stepping and complete saved-case views."""
import numpy as np
import pytest

from kitherm.voxel import transient as vt
from kitherm.voxel.fv import Operator
from kitherm.voxel.linalg import direct_solve


def direct(op, b, x0, tol):
    return direct_solve(op, b)


def operator(anchor=0.):
    shape = (3, 4, 5)
    return Operator(np.ones((3, 4, 4)), np.ones((3, 3, 5)), np.ones((2, 4, 5)),
                    np.full(shape, anchor), np.ones(shape, bool))


def test_uniform_rc_and_changed_time_step():
    op = operator(2.)
    C = np.full(op.active.shape, 3.)
    stepper = vt.Stepper(C, direct)
    old = np.zeros_like(C)
    expected = 0.
    for dt in (.1, .1, .35, 2.):
        expected = (3 * expected + dt * 10) / (3 + dt * 2)
        old = stepper.step(op, np.full_like(C, 10), old, dt)
        assert old == pytest.approx(np.full_like(C, expected), abs=1e-12)


def test_insulated_energy_and_power_pulse():
    op = operator()
    C = np.linspace(1., 3., op.active.size).reshape(op.active.shape)
    theta = np.zeros_like(C)
    power = np.zeros_like(C)
    power[1, 2, 3] = 4.
    stepper = vt.Stepper(C, direct)
    energy = 0.
    for dt, factor in ((.1, 1), (.4, 1), (.3, 0), (1., 0)):
        energy += dt * factor * power.sum()
        theta = stepper.step(op, factor * power, theta, dt)
        assert np.sum(C * theta) == pytest.approx(energy, abs=1e-11)


@pytest.mark.parametrize("backend", ["cuda", "opencl"])
def test_native_transient_reuses_hierarchy_matches_direct(backend):
    from kitherm.voxel import native, VoxelUnavailable
    try:
        device = native.backend(backend)
    except (VoxelUnavailable, ImportError) as e:
        pytest.skip(str(e))
    op = operator(.02)
    C = np.full(op.active.shape, .3)
    rhs = np.zeros_like(C)
    rhs[1, 2, 3] = 1.
    stepper = vt.Stepper(C, device)
    reference = vt.Stepper(C, direct)
    x = y = np.zeros_like(C)
    previous = None
    for dt in (.1, .1, .3):
        x = stepper.step(op, rhs, x, dt)
        y = reference.step(op, rhs, y, dt)
        assert x == pytest.approx(y, abs=1e-8)
        if dt == .1 and previous is not None:
            assert stepper.gmg is previous
        previous = stepper.gmg


@pytest.fixture
def project(tmp_path):
    import kt_project as board
    return board.load(board.make_project(tmp_path, method="voxel",
        voxel={"cell_mm": 2., "dz_part_mm": 1., "dz_dielectric_mm": .8}))


def test_capacity_assignments_preserve_conductivity_and_scale_storage(project):
    from kitherm.voxel import raster, solve
    args = solve.build_args(solve.settings(project))
    cold = raster.build(project, log=lambda _: None, **args)
    warm = raster.build(project, heat_capacity=True, log=lambda _: None, **args)
    assert warm.model.kx == pytest.approx(cold.model.kx)
    assert warm.model.q == pytest.approx(cold.model.q)
    assert np.all(warm.model.capacity[warm.model.active] > 0)
    assert np.all(warm.model.capacity[~warm.model.active] == 0)
    heat = np.zeros_like(warm.model.q)
    for source in warm.sources.values():
        ix, values = source["heat_load"]
        heat.ravel()[ix] += values
        assert values.sum() == pytest.approx(source["power"])
    assert heat == pytest.approx(warm.model.q)
    # Double every material's density: total storage must double, including
    # partially filled copper/attach cells and homogenised plated vias.
    from kitherm.materials import capacity
    m = project["materials"]
    assignments = [("copper", "copper", None, m["copper_k"]),
                   ("via_fill", "via_fill", None, m["via_fill_k"]),
                   ("pth_fill", "pth_fill", None, m["pth_fill_k"])]
    assignments += [("dielectric:" + layer, "dielectric", None, k)
                    for layer, k in m["dielectric_k"].items()]
    for src in project["sources"]:
        assignments += [(kind + ":" + src["ref"], kind, src[field], src[field]["k"])
                        for kind, field in (("source", "body"), ("attach", "attach"))]
    m["heat_capacity"] = {key: {"density": 2 * capacity(project, key, kind, target, k), "specific_heat": 1.}
                          for key, kind, target, k in assignments}
    doubled = raster.build(project, heat_capacity=True, log=lambda _: None, **args)
    assert doubled.model.capacity.sum() == pytest.approx(2 * warm.model.capacity.sum(), rel=1e-12)


def test_saved_voxel_history_views_and_failure_preservation(project, monkeypatch):
    from kitherm import transient as tr, analysis, project as P, results
    from kitherm.voxel import solve
    solve.run(project, solver=direct, log=lambda _: None)
    case = project.get("case") or "baseline"
    c = results.open_case(P.output_dir(project), case)
    before = c.vtu.read_bytes()
    project["solver"]["study"] = {"type": "transient", "transient": {
        "duration_s": 1000., "time_step_s": 10., "initial_C": 25.}}
    # Exercise public dispatch with a portable reference linear solver.
    real_run = vt.run
    monkeypatch.setattr(vt, "run", lambda p, c, log: real_run(p, c, log=log, solver=direct))
    data = tr.run(project, case, log=lambda _: None)
    assert data["method"] == "voxel"
    assert data["rows"][1]["T_max_C"] > 25.
    assert data["final_reference_difference_K"] < .01
    for index in (0, len(data["frame_times_s"]) - 1):
        for axis in ("x", "y"):
            section = tr.frame(project, case, index, "slice", axis)
            assert section["polys"] and section["time_s"] == data["frame_times_s"][index]
            values = np.concatenate(section["T"])
            assert np.all(np.isfinite(values))
            assert np.max(values) == pytest.approx(25) if index == 0 else np.max(values) > 25
        for side in ("top", "bottom"):
            frame = tr.frame(project, case, index, side)
            assert len(frame["xy"]) == 2 * len(frame["T"])
            assert np.all(np.isfinite(frame["T"]))
        import json, struct
        payload = tr.surface3d(project, case, index)
        size = struct.unpack_from("<I", payload)[0]
        head = json.loads(payload[4:4+size])
        values = np.frombuffer(payload, dtype="<f4", count=head["nodes"], offset=4+size+head["nodes"]*12)
        assert np.array_equal(np.frombuffer(tr.surface_temperatures(project, case, index), dtype="<f4"), values)
    assert np.nanmax(tr.frame_case(project, case, 0)[0].Tc) == 25.
    assert before == c.vtu.read_bytes()
    directory = analysis.adir(project, case)
    ramp = {"interpolation": "linear", "schedule": [
        {"time_s": 0, "factor": 0}, {"time_s": 3.5, "factor": 1}]}
    o = project["solver"]["study"]["transient"]
    o.update(duration_s=5., time_step_s=1., **ramp)
    shared = tr.run(project, case, log=lambda _: None)
    o.update(schedule=[{"time_s": 0, "factor": 0}], source_schedules={"Q1": ramp})
    independent = tr.run(project, case, log=lambda _: None)
    assert independent["rows"] == shared["rows"]
    assert independent["rows"][2]["source_power_W"]["Q1"] == pytest.approx(2 / 3.5)
    assert independent["rows"][-1]["power_W"] == pytest.approx(1.)
    saved = (directory / "transient.json").read_bytes()
    frames = set(directory.glob("transient_*.npy"))
    monkeypatch.setattr(vt.Evolution, "step", lambda *a: (_ for _ in ()).throw(RuntimeError("failed step")))
    with pytest.raises(RuntimeError, match="failed step"):
        tr.run(project, case, log=lambda _: None)
    assert (directory / "transient.json").read_bytes() == saved
    assert set(directory.glob("transient_*.npy")) == frames
    assert before == c.vtu.read_bytes()


@pytest.mark.parametrize("radiation,natural", [(True, False), (False, True)])
def test_surface_models_converge_to_steady(project, radiation, natural):
    from kitherm.voxel import solve, raster
    project["boundaries"] = [{"name": "air", "type": "convection", "h": 10.,
        "T": 25., "emissivity": .8 if radiation else 0.,
        "h_mode": "natural" if natural else "fixed",
        "surfaces": ["top_cu", "top_bare", "bottom_cu", "bottom_bare", "edges"]}]
    res, r, steady, recs, parts = solve.solve_project(project, solver=direct, log=lambda _: None)
    r = raster.build(project, heat_capacity=True, log=lambda _: None,
                     **solve.build_args(solve.settings(project)))
    evolution = vt.Evolution(project, r, direct)
    assert evolution.natural == natural
    assert evolution.radiation == radiation
    theta = np.zeros_like(r.model.q)
    evolution.initial_records(theta)
    for _ in range(30):
        previous = theta
        theta = evolution.step(theta, 1000., 1.)
    assert theta[r.model.active] == pytest.approx(previous[r.model.active], abs=1e-5)
    # The steady natural-convection loop accepts a 1% change in h.
    assert theta[r.model.active] == pytest.approx(steady[r.model.active], abs=.25 if natural else .03)
