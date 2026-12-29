"""Independent thermal balances, analytic RC responses and mesh-study integration."""
import copy
import os

import numpy as np
import pytest
from scipy import sparse
from scipy.sparse.linalg import spsolve

from kitherm import fem, transient as tr


def opts(**values):
    return tr.options({"solver": {"study": {"transient": values}}})


def advance(K, C, f, old, dt, fixed=None, prescribed=None, rad=(), stepper=None):
    n = len(old)
    return (stepper or tr.Stepper(C)).step(K, f, np.zeros(n, bool) if fixed is None else fixed,
        np.zeros(n) if prescribed is None else prescribed, rad, np.asarray(old, float), dt)


def test_rc_backward_euler_and_factor_reuse():
    K, C = sparse.csr_matrix([[2.]]), np.array([4.])
    solver = tr.Stepper(C)
    T = np.array([300.])
    # C dT/dt + G(T-300) = 10 W. BE has closed discrete response.
    for i in range(1, 21):
        T = advance(K, C, np.array([610.]), T, .2, stepper=solver)
        assert T[0] == pytest.approx(305. - 5. * (1 + .2 / 2.) ** -i)
        if i == 1:
            factor = solver.factor
        assert solver.factor is factor
    advance(K, C, np.array([610.]), T, .1, stepper=solver)
    assert solver.factor is not factor


def test_time_refinement_approaches_analytic_rc_response():
    errors = []
    K, C = sparse.csr_matrix([[2.]]), np.array([4.])
    for dt in (1., .5, .25):
        T, solver = np.array([300.]), tr.Stepper(C)
        for _ in range(round(4 / dt)):
            T = advance(K, C, np.array([610.]), T, dt, stepper=solver)
        errors.append(abs(T[0] - (305. - 5 * np.exp(-2))))
    assert errors[1] < .6 * errors[0]
    assert errors[2] < .6 * errors[1]


def test_pulse_energy_and_non_grid_event():
    o = opts(duration_s=3.1, time_step_s=1., schedule=[{"time_s": 0, "factor": 1}, {"time_s": .35, "factor": 0}])
    times = tr.timeline(o)
    assert times == pytest.approx([0, .35, 1, 2, 3, 3.1])
    C, T, K = np.array([2.]), np.array([300.]), sparse.csr_matrix((1, 1))
    for left, right in zip(times[:-1], times[1:]):
        power = 10. if left < .35 else 0.
        T = advance(K, C, np.array([power]), T, right-left)
    assert C @ (T-300) == pytest.approx(3.5)


def test_independent_ramps_and_steps_conserve_energy_in_both_solvers():
    from kitherm.voxel.transient import Stepper as VoxelStepper
    from kitherm.voxel.fv import Operator
    from kitherm.voxel.linalg import direct_solve
    o = tr.options({"sources": [{"ref": "A"}, {"ref": "B"}], "solver": {"study": {"transient": {
        "duration_s": 4., "time_step_s": 1., "schedule": [{"time_s": 0, "factor": .5}],
        "source_schedules": {
            "A": {"interpolation": "linear", "schedule": [{"time_s": 0, "factor": 0}, {"time_s": 2.5, "factor": 1}]},
            "B": {"schedule": [{"time_s": 0, "factor": 1}, {"time_s": 1.5, "factor": 0}]}}}}}})
    times = tr.timeline(o)
    assert times == pytest.approx([0, 1, 1.5, 2, 2.5, 3, 4])
    # A and B share a node, C follows the shared schedule. Boundary flux is constant.
    loads = {"A": (np.array([0, 1]), np.array([1., 3.])),
             "B": (np.array([1]), np.array([2.])), "C": (np.array([2]), np.array([6.]))}
    base = np.array([1., 5., 6.])
    capacity, old = np.array([2., 3., 4.]), np.full(3, 300.)
    mesh = tr.Stepper(capacity)
    shape = (1, 1, 3)
    op = Operator(np.ones((1, 1, 2)), np.zeros((1, 0, 3)), np.zeros((0, 1, 3)), np.zeros(shape), np.ones(shape, bool))
    voxel = VoxelStepper(capacity.reshape(shape), lambda op, b, x, tol: direct_solve(op, b))
    theta = np.zeros(shape)
    injected = 0.
    for left, right in zip(times[:-1], times[1:]):
        heat = tr.scheduled_load(base, loads, o, left, right)
        injected += heat.sum() * (right - left)
        # Add an independent constant boundary heat input.
        flux = np.array([.5, 0, 0])
        old = advance(sparse.csr_matrix((3, 3)), capacity, heat + flux, old, right - left, stepper=mesh)
        theta = voxel.step(op, (heat + flux).reshape(shape), theta, right - left)
        assert capacity @ (old - 300.) == pytest.approx(injected + .5 * right, abs=1e-10)
        assert np.sum(voxel.capacity * theta) == pytest.approx(injected + .5 * right, abs=1e-10)
    # A: triangular 5 J + 6 J hold; B: 3 J; C: 12 J.
    assert injected == pytest.approx(26.)
    row = tr.power_history(o, {"A": 4., "B": 2., "C": 6.}, 1.5)
    assert row["source_power_W"] == pytest.approx({"A": 2.4, "B": 0., "C": 3.})
    assert row["source_power_before_W"]["B"] == 2.
    assert base == pytest.approx([1., 5., 6.])


def test_mixed_ramp_and_step_transitions_and_last_point_hold():
    o = opts(duration_s=4., interpolation="linear", schedule=[
        {"time_s": 0, "factor": 0}, {"time_s": 1, "factor": 2, "interpolation": "step"},
        {"time_s": 2, "factor": 0}, {"time_s": 3, "factor": 1}])
    assert [tr.power_factor(o, "Q1", t) for t in (.5, 1.5, 2.5, 4)] == pytest.approx([1, 2, .5, 1])
    assert tr.power_factor(o, "Q1", 2, before=True) == 2
    assert tr.power_factor(o, "Q1", 2) == 0


@pytest.mark.parametrize("schedule", [
    {"interpolation": "cubic", "schedule": [{"time_s": 0, "factor": 1}]},
    {"schedule": []}, {"schedule": [{"time_s": 1, "factor": 1}]},
    {"schedule": [{"time_s": 0, "factor": -1}]},
    {"schedule": [{"time_s": 0, "factor": float("inf")}]},
    {"schedule": [{"time_s": 0, "factor": 1, "interpolation": "bad"}]},
    {"schedule": [{"time_s": 0, "factor": 1}, {"time_s": 301, "factor": 0}]},
])
def test_invalid_independent_schedule(schedule):
    with pytest.raises(ValueError, match="Transient:"):
        tr.options({"sources": [{"ref": "Q1"}], "solver": {"study": {"transient": {"source_schedules": {"Q1": schedule}}}}})


def test_schedule_rejects_missing_source():
    with pytest.raises(ValueError, match="unknown source"):
        opts(source_schedules={"missing": {"schedule": [{"time_s": 0, "factor": 1}]}})


def test_fixed_nodes_and_all_fixed():
    K = sparse.csr_matrix([[2., -2.], [-2., 2.]])
    fixed, prescribed = np.array([True, False]), np.array([300., 0.])
    T = advance(K, np.ones(2), np.array([0., 10.]), [999., 300.], .5, fixed, prescribed)
    assert T == pytest.approx([300., 302.5])
    assert advance(K, np.ones(2), np.zeros(2), T, 1., np.ones(2, bool), np.array([290., 310.])) == pytest.approx([290., 310.])


def tet_problem(bcs=(), q=0.):
    X = np.array([[0, 0, 0], [.01, 0, 0], [0, .01, 0], [0, 0, .01]])
    tet = np.array([[0, 1, 2, 3]])
    tri = np.array([[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]])
    setup = dict(k={1: np.eye(3)}, q={1: q}, bcs=list(bcs), sigma=5.670374419e-8)
    K, f, fixed, tf, rad, d = fem.assemble(X, tet, np.ones(1, int), tri, np.ones(4, int), setup)
    C = tr.lumped_capacity(tet, d["V"], ["a"], {"a": 2e6}, 4)
    return K, f, fixed, tf, rad, C, setup["sigma"]


def test_tetrahedral_lumped_capacity_conserves_input_energy():
    K, f, fixed, tf, rad, C, _ = tet_problem(q=6e6)
    assert C.sum() == pytest.approx(2e6 * .01 ** 3 / 6)
    T = np.full(4, 300.)
    for _ in range(10):
        T = advance(K, C, f, T, .2, fixed, tf, rad)
    assert C @ (T-300) == pytest.approx(2. * f.sum(), rel=1e-10)


def test_tetrahedral_final_state_matches_steady_solution_and_cools():
    bc = dict(type="convection", ids=[1], h=20., Te=300., eps=0., Tr=300.)
    K, f, fixed, tf, rad, C, _ = tet_problem([bc], q=6e6)
    reference = spsolve(K, f)
    T, solver = np.full(4, 300.), tr.Stepper(C)
    for _ in range(200):
        T = advance(K, C, f, T, 500., fixed, tf, rad, solver)
    assert T == pytest.approx(reference, abs=1e-8)
    f_off = np.full(4, 300.) @ K.toarray()  # constant ambient equilibrium
    cooler = advance(K, C, f_off, T, 5., fixed, tf, rad)
    assert np.all(cooler < T)


def test_implicit_radiation_obeys_energy_balance():
    bc = dict(type="convection", ids=[1], h=0., Te=300., eps=.9, Tr=300.)
    K, f, fixed, tf, rad, C, sigma = tet_problem([bc])
    old = np.full(4, 500.)
    new = advance(K, C, f, old, 100., fixed, tf, rad)
    assert np.all(new > 300.) and np.all(new < old)
    loss = sum(R.terms(new, sigma, jac=False)[0].sum() for R in rad)
    assert C @ (new-old) == pytest.approx(-100. * loss, abs=1e-7)


@pytest.mark.parametrize("h", [0., 12., fem.ROBIN_LUMP_H, 5000.])
def test_robin_update_matches_full_assembly(h):
    # Independent comparison checks consistent and lumped contact terms, units
    # and ambient loads used when natural h is updated during a run.
    X = np.array([[0, 0, 0], [.01, 0, 0], [0, .01, 0], [0, 0, .01]])
    tri = np.array([[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]])
    p = X[tri]
    area = np.linalg.norm(np.cross(p[:, 1]-p[:, 0], p[:, 2]-p[:, 0]), axis=1) / 2
    boundary = tr.RobinBoundary(tri, area, 4)
    base, f0, *_ = tet_problem(q=6e6)
    actual, f, *_ = tet_problem([dict(type="convection", ids=[1], h=h, Te=300., eps=0., Tr=300.)], q=6e6)
    assert (base + boundary.matrix(h)).toarray() == pytest.approx(actual.toarray(), abs=1e-14)
    assert f0 + h * 300. * boundary.load == pytest.approx(f)


@pytest.mark.parametrize("values", [
    {"duration_s": 0}, {"time_step_s": -1}, {"duration_s": float("inf")},
    {"initial_C": -273.15}, {"time_step_s": 1e-9}, {"schedule": []},
    {"schedule": [{"time_s": 1, "factor": 1}]},
    {"schedule": [{"time_s": 0, "factor": -1}]},
    {"schedule": [{"time_s": 0, "factor": float("nan")}]},
    {"schedule": [{"time_s": 0, "factor": 1}, {"time_s": 0, "factor": 0}]},
    {"schedule": [{"time_s": 0, "factor": 1}, {"time_s": 301, "factor": 0}]},
    {"materials": {"source": [1000, 0]}}, {"materials": {"typo": [1000, 1000]}},
    {"bodies": {"die": [float("nan"), 500]}},
])
def test_invalid_settings_are_rejected(values):
    project = {"solver": {"study": {"transient": values}}}
    assert tr.validate(project)


def test_timeline_has_no_roundoff_sliver_and_includes_exact_end():
    assert tr.timeline(opts(duration_s=.9, time_step_s=.1, schedule=[
        {"time_s": 0, "factor": 1}, {"time_s": .3, "factor": 0}])) == pytest.approx(np.arange(10) / 10)
    assert tr.timeline(opts(duration_s=.03, time_step_s=1)) == pytest.approx([0, .03])


def test_capacity_overrides_and_via_mixture():
    model = {"volumes": {"cu": {"kind": "copper"}, "die": {"kind": "source"},
        "via": {"kind": "via", "drill": .2},
        "block": {"kind": "via", "drill": .2, "block": True, "count": 2, "area": 1}}}
    o = opts(bodies={"die": [2330, 700]})
    cv = tr.capacities(model, {"materials": {"via_plating": .025}}, o)
    assert cv["cu"] == 8960 * 385
    assert cv["die"] == 2330 * 700
    frac = 1 - (.15 / .2) ** 2
    via = frac * 8960 * 385 + (1-frac) * 1.2 * 1005
    assert cv["via"] == pytest.approx(via)
    phi = 2 * np.pi * .1 ** 2
    assert cv["block"] == pytest.approx(phi * via + (1-phi) * 1850 * 1200)
    with pytest.raises(ValueError, match="missing volumes"):
        tr.capacities(model, {"materials": {"via_plating": .025}}, opts(bodies={"typo": [1, 1]}))


def test_material_library_and_individual_assignments():
    from kitherm import materials as lib, project as P
    assert set(lib.HEAT_CAPACITY) == set(P.MATERIALS)
    assert all(rho > 0 and cp > 0 for rho, cp in lib.HEAT_CAPACITY.values())
    project = {"materials": {"dielectric_k": {"core": .3}, "via_plating": .025,
        "via_fill_k": 0, "pth_fill_k": 58,
        "heat_capacity": {"dielectric:core": {"density": 1000, "specific_heat": 900},
                          "solid:Q1:tab": {"density": 8000, "specific_heat": 400}}},
        "sources": [{"ref": "Q1", "body_model": {"solids": [
            {"id": "die", "material": "Silicon", "k": 149},
            {"id": "tab", "material": "Copper", "k": 398}]},
            "attach": {"material": "Silver epoxy", "k": 3}}]}
    volumes = {"core": {"kind": "dielectric", "layer": "core"},
        "die": {"kind": "source", "ref": "Q1", "solid": "die"},
        "tab": {"kind": "source", "ref": "Q1", "solid": "tab"},
        "attach": {"kind": "attach", "ref": "Q1"},
        "via": {"kind": "via", "drill": .2}, "hole": {"kind": "via", "drill": .2, "pth": True}}
    cv = tr.capacities({"volumes": volumes}, project, opts())
    assert cv["core"] == 1000 * 900
    assert cv["die"] == 2330 * 700
    assert cv["tab"] == 8000 * 400
    assert cv["attach"] == 3000 * 800
    plating = 1 - (.15 / .2) ** 2
    assert cv["hole"] - cv["via"] == pytest.approx((1-plating) * (7400*230 - 1.2*1005))
    assert lib.preset({}, 0, "pth_fill") == "Air (still)"
    # An explicit volume override takes precedence over its material assignment.
    cv = tr.capacities({"volumes": volumes}, project, opts(bodies={"tab": [2000, 1000]}))
    assert cv["tab"] == 2e6


@pytest.mark.parametrize("value", [None, [], {"density": 0, "specific_heat": 1},
    {"density": float("nan"), "specific_heat": 1}, {"density": 1, "specific_heat": float("inf")},
    {"density": 1}, {"density": "bad", "specific_heat": 1}])
def test_invalid_library_assignments(value):
    from kitherm import materials as lib
    project = {"materials": {"heat_capacity": {"source:Q1": value}}}
    assert lib.validate(project)


@pytest.mark.parametrize("mesh", ["mesh", "voxel"])
@pytest.mark.parametrize("method", ["simulation", "frozen", "quick"])
def test_airflow_transients_supported(mesh, method):
    assert not tr.validate({"method": mesh, "airflow": {"enabled": True, "method": method}})


@pytest.fixture(scope="module")
def board_case(tmp_path_factory):
    from kitherm.gmsh_loader import import_gmsh
    try:
        import_gmsh()
    except Exception:
        pytest.skip("Gmsh unavailable")
    import kt_project as board
    from kitherm import model, elmer, project as P, settings
    directory = tmp_path_factory.mktemp("transient")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "SETTINGS", directory / "settings.json")
        mp.setenv("KT_SPARTA_AUTOFETCH", "0")
        mp.setenv("KT_LINEAR", "direct")
        pp = board.make_project(directory, power=2., solver={"engine": "own"})
        proj = P.load(pp)
        model.build(proj, log=lambda _: None)
        elmer.solve(proj, "baseline", log=lambda _: None)
    return proj


def test_mesh_independent_ramp_matches_shared_ramp(board_case, monkeypatch):
    monkeypatch.setenv("KT_LINEAR", "direct")
    proj = copy.deepcopy(board_case)
    ramp = {"interpolation": "linear", "schedule": [
        {"time_s": 0, "factor": 0}, {"time_s": 3.5, "factor": 1}, {"time_s": 5, "factor": 0}]}
    o = {"duration_s": 6., "time_step_s": 1., **ramp}
    proj["solver"]["study"] = {"type": "transient", "transient": o}
    shared = tr.run(proj, "baseline", log=lambda _: None)
    o.update(schedule=[{"time_s": 0, "factor": 0}], source_schedules={"Q1": ramp})
    independent = tr.run(proj, "baseline", log=lambda _: None)
    for actual, expected in zip(independent["rows"], shared["rows"]):
        for key in actual:
            assert actual[key] == pytest.approx(expected[key], abs=1e-8)
    assert independent["rows"][2]["source_power_W"]["Q1"] == pytest.approx(2 * 2 / 3.5)
    assert independent["rows"][-1]["source_power_W"]["Q1"] == 0
    assert independent["rows"][4]["power_W"] == pytest.approx(2.)
    assert independent["rows"][-1]["T_max_C"] < independent["rows"][4]["T_max_C"]


def test_mesh_study_persistence_frames_and_cli(board_case, monkeypatch, capsys):
    from kitherm import analysis, results, project as P, settings
    from kitherm.__main__ import main
    proj = copy.deepcopy(board_case)
    monkeypatch.setattr(settings, "SETTINGS", P.output_dir(proj) / "test_settings.json")
    proj["solver"]["study"] = {"type": "transient", "transient": {
        "duration_s": 20, "time_step_s": 2, "initial_C": 25,
        "schedule": [{"time_s": 0, "factor": 1}, {"time_s": 7, "factor": 0}]}}
    original = copy.deepcopy(proj)
    case = results.Case(P.output_dir(proj), "baseline")
    before = case.temp.copy()
    r = tr.run(proj, "baseline", log=lambda _: None)
    assert proj == original
    assert len(r["rows"]) == 12
    assert r["rows"][0]["T_max_C"] == pytest.approx(25)
    assert "Q1" in r["rows"][-1]["sources"]
    assert r["rows"][-1]["power_W"] == 0
    assert r["rows"][4]["time_s"] == 7
    assert r["rows"][-1]["T_max_C"] < r["rows"][4]["T_max_C"]
    assert not analysis.load(proj, "baseline")["transient"]["stale"]
    tr._playback_reference.cache_clear()
    real_open = results.open_case
    reads = []
    def counted_open(*args):
        reads.append(args)
        return real_open(*args)
    monkeypatch.setattr(results, "open_case", counted_open)
    for side in ("top", "bottom"):
        image = tr.frame(proj, "baseline", 0, side)
        assert image["time_s"] == 0 and image["xy"] and image["T"]
        assert max(image["T"]) == pytest.approx(25)
    for axis in ("x", "y"):
        section = tr.frame(proj, "baseline", 0, "slice", axis)
        assert section["polys"] and section["time_s"] == 0
        assert np.allclose(np.concatenate(section["T"]), 25)
        last = tr.frame(proj, "baseline", len(r["frame_times_s"]) - 1, "slice", axis)
        assert np.max(np.concatenate(last["T"])) > 25
    with pytest.raises(ValueError, match="cross-section axis"):
        tr.frame(proj, "baseline", 0, "slice", "z")
    with pytest.raises(ValueError, match="cross-section position"):
        tr.frame(proj, "baseline", 0, "slice", pos=float("nan"))
    # Decode the actual 3D payload: geometry and field must use the selected step.
    import json, struct
    for index in (0, len(r["frame_times_s"])-1):
        payload = tr.surface3d(proj, "baseline", index)
        size = struct.unpack_from("<I", payload)[0]
        header = json.loads(payload[4:4+size])
        values = np.frombuffer(payload, dtype="<f4", count=header["nodes"], offset=4+size+header["nodes"]*12)
        assert np.array_equal(np.frombuffer(tr.surface_temperatures(proj, "baseline", index), dtype="<f4"), values)
        assert values.max() == pytest.approx(header["T_max"])
        if index == 0:
            assert np.all(values == 25)
        else:
            assert values.max() > 25
    assert len(reads) == 1, "Playback must reuse the parsed reference across frames and views"
    with pytest.raises(ValueError, match="Invalid transient frame"):
        tr.surface3d(proj, "baseline", 9999)
    assert results.open_case(P.output_dir(proj), "baseline").temp == pytest.approx(before)
    with pytest.raises(ValueError, match="Invalid transient frame"):
        tr.frame(proj, "baseline", -1)
    P.save(proj, proj["_path"])
    monkeypatch.setenv("KT_NO_PY_SWITCH", "1")
    main(["transient", proj["_path"], "--case", "baseline"])
    assert "Transient saved" in capsys.readouterr().out
    assert len(list(analysis.adir(proj, "baseline").glob("transient_*.npy"))) == 1
    # Even a sub-second re-solve cannot use frames from old node numbering.
    stamp = case.vtu.stat().st_mtime
    os.utime(case.vtu, (stamp + .25, stamp + .25))
    try:
        assert analysis.load(proj, "baseline")["transient"]["stale"]
        with pytest.raises(ValueError, match="reference case changed"):
            tr.frame(proj, "baseline", 0)
    finally:
        os.utime(case.vtu, (stamp, stamp))


def test_playback_refreshes_when_history_is_replaced(board_case):
    proj = copy.deepcopy(board_case)
    settings = {"duration_s": 1, "time_step_s": 1, "initial_C": 25}
    proj["solver"]["study"] = {"type": "transient", "transient": settings}
    tr.run(proj, "baseline", log=lambda _: None)
    assert np.all(np.frombuffer(tr.surface_temperatures(proj, "baseline", 0), dtype="<f4") == 25)
    # The reference stamp stays the same, but the history file and its metadata change.
    settings["initial_C"] = 30
    tr.run(proj, "baseline", log=lambda _: None)
    assert np.all(np.frombuffer(tr.surface_temperatures(proj, "baseline", 0), dtype="<f4") == 30)


def test_board_converges_to_steady_reference(board_case):
    proj = copy.deepcopy(board_case)
    proj["solver"]["study"] = {"transient": {"duration_s": 2000, "time_step_s": 100}}
    r = tr.run(proj, "baseline", log=lambda _: None)
    assert r["final_reference_difference_K"] < 1e-4


def test_failed_study_preserves_previous_history(board_case, monkeypatch):
    from kitherm import analysis
    proj = copy.deepcopy(board_case)
    proj["solver"]["study"] = {"transient": {"duration_s": 2, "time_step_s": 1}}
    r = tr.run(proj, "baseline", log=lambda _: None)
    directory = analysis.adir(proj, "baseline")
    def fail(*args, **kwargs):
        raise RuntimeError("test interrupted solve")
    monkeypatch.setattr(tr.Stepper, "step", fail)
    with pytest.raises(RuntimeError, match="interrupted solve"):
        tr.run(proj, "baseline", log=lambda _: None)
    assert analysis.load(proj, "baseline")["transient"]["frames_file"] == r["frames_file"]
    assert [p.name for p in directory.glob("transient_*.npy")] == [r["frames_file"]]
    assert tr.frame(proj, "baseline", 0)["T_max"] == pytest.approx(25)


def test_natural_convection_updates_without_reassembling_bulk(board_case, monkeypatch):
    from kitherm import elmer, natural, project as P, settings
    proj = copy.deepcopy(board_case)
    monkeypatch.setattr(settings, "SETTINGS", P.output_dir(proj) / "test_settings.json")
    proj["boundaries"] = [dict(name="Air", type="convection", h_mode="natural", T=25., emissivity=.8,
        surfaces=["top_cu", "top_bare", "bottom_cu", "bottom_bare", "edges"])]
    elmer.solve(proj, "natural", log=lambda _: None)
    proj["solver"]["study"] = {"type": "transient", "transient": {"duration_s": 30, "time_step_s": 3}}
    calls, deltas = [], []
    assemble, h_value = fem.assemble, natural.h_value
    def tracked_assemble(*args, **kwargs):
        calls.append(True)
        return assemble(*args, **kwargs)
    def tracked_h(kind, length, delta, ambient):
        deltas.append(delta)
        return h_value(kind, length, delta, ambient)
    monkeypatch.setattr(fem, "assemble", tracked_assemble)
    monkeypatch.setattr(natural, "h_value", tracked_h)
    r = tr.run(proj, "natural", log=lambda _: None)
    assert len(calls) == 1
    assert min(deltas) == pytest.approx(0) and max(deltas) > .1
    assert r["natural"] and r["radiation"]
    assert r["rows"][-1]["T_max_C"] > 25
    assert r["rows"][-1]["energy_J"] > 0


@pytest.mark.parametrize("backend", ["cpu", "gpu"])
@pytest.mark.parametrize("radiation", [False, True])
def test_sparta_transient_matches_scipy(backend, radiation):
    from kitherm.sparta_loader import import_sparta
    try:
        sparta = import_sparta()
    except ImportError:
        pytest.skip("SPARTA unavailable")
    if backend == "gpu" and not sparta.gpu_available():
        pytest.skip("SPARTA GPU unavailable")
    bcs = [dict(ids=[1], type="convection", h=10., Te=298.15, Tr=298.15, eps=.8 if radiation else 0.)]
    K, f, fixed, tf, rad, C, sigma = tet_problem(bcs, q=1e5)
    fast = tr.Stepper(C, sigma, kind="sparta", backend=backend)
    ref = tr.Stepper(C, sigma)
    a = b = np.full(4, 310.)
    for dt in (1., 1., .3, .7, 1.):
        a = fast.step(K, f, fixed, tf, rad, a, dt)
        b = ref.step(K, f, fixed, tf, rad, b, dt)
        assert a == pytest.approx(b, abs=1e-6)
    assert fast.linear.info["backend"].startswith(backend)


def test_sparta_reuses_numeric_factor_and_reanalyzes_changed_pattern(monkeypatch):
    from kitherm.sparta_loader import import_sparta
    try:
        import_sparta()
    except ImportError:
        pytest.skip("SPARTA unavailable")
    lin = fem.Linear("sparta", backend="cpu")
    original = lin._analyze
    calls = []
    class Counted:
        def __init__(self, real): self.real = real
        def __getattr__(self, key): return getattr(self.real, key)
        def factorize(self, **kw):
            calls.append("factor")
            return self.real.factorize(**kw)
    def analyze(A):
        calls.append("analyze")
        return Counted(original(A))
    monkeypatch.setattr(lin, "_analyze", analyze)
    A = sparse.csc_matrix([[3., -1.], [-1., 3.]])
    for rhs in (np.array([1., 0.]), np.array([0., 2.])):
        assert lin.solve_reused(A, rhs) == pytest.approx(spsolve(A, rhs))
    assert calls == ["analyze", "factor"]
    B = A * 2
    lin.solve_reused(B, np.ones(2))
    assert calls == ["analyze", "factor", "factor"]
    D = sparse.eye(2, format="csc")
    assert lin.solve_reused(D, np.ones(2)) == pytest.approx(np.ones(2))
    assert calls == ["analyze", "factor", "factor", "analyze", "factor"]


def test_transient_default_solver_without_sparta(monkeypatch):
    from kitherm import sparta_loader
    monkeypatch.setattr(fem, "solver_memory", lambda: "direct")
    def missing(): raise ImportError("not installed")
    monkeypatch.setattr(sparta_loader, "import_sparta", missing)
    assert fem._default_kind(None) == "scipy-direct"
    solver = tr.Stepper(np.array([2.]), kind=fem._default_kind(None))
    assert advance(sparse.csr_matrix([[1.]]), np.array([2.]), np.array([1.]), [300.], 1., stepper=solver)[0] == pytest.approx(601/3)
