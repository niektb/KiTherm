"""Multi-die project geometry must retain every independently powered region."""
import pytest

from _need import gmsh_or_none, needs_gmsh


@needs_gmsh
def test_load_shapes_with_substrate_dies_and_heat_region(tmp_path):
    from kitherm import parts3d as X

    gmsh = gmsh_or_none()
    gmsh.initialize(readConfigFiles=False, interruptible=False)
    gmsh.option.setNumber('General.Terminal', 0)
    try:
        gmsh.model.add('package')
        gmsh.model.occ.addBox(-3, -3, 0, 6, 6, 1)
        gmsh.model.occ.synchronize()
        step = tmp_path / 'package.step'
        gmsh.write(str(step))
        gmsh.clear()
        gmsh.model.add('split')
        die = dict(w=1.5, l=3, t=0.25, attach_t=0.08, on='substrate')
        rows = X.load_shapes(gmsh, step, dict(
            substrate=dict(to_bottom=True, top_z=0.3),
            dies=[dict(die, id='die1', dx=-1),
                  dict(die, id='die2', dx=1, regions=[
                      dict(id='region1', x=0.3, y=0, z=0, w=0.375, l=0.75, t=0.25)])]))
        by = {r['id']: r for r in rows}
        assert set(by) == {'s1', 'substrate', 'die1', 'die1_attach',
                           'die2', 'die2_attach', 'die2_region_region1'}
        volume = lambda r: sum(gmsh.model.occ.getMass(3, v) for v in r['vols'])
        assert sum(volume(r) for r in rows) == pytest.approx(36, rel=1e-5)
        assert volume(by['die1']) == pytest.approx(1.5 * 3 * 0.25)
        assert volume(by['die2_region_region1']) == pytest.approx(0.375 * 0.75 * 0.25)
        assert volume(by['die2']) + volume(by['die2_region_region1']) == pytest.approx(volume(by['die1']))
        assert by['die2_region_region1']['added'] == 'die_region'
    finally:
        gmsh.finalize()
