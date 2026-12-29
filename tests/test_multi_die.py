"""Multi-die project geometry must retain every independently powered region."""
import pytest
import json
from pathlib import Path
import shutil
import subprocess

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


@needs_gmsh
def test_overlapping_regions_can_be_inspected_but_not_simulated(tmp_path, monkeypatch):
    from kitherm import parts3d as X
    from kitherm.parts3d import analyse

    monkeypatch.setattr(analyse, 'CACHE', tmp_path / 'cache')
    gmsh = gmsh_or_none()
    gmsh.initialize(readConfigFiles=False, interruptible=False)
    try:
        gmsh.option.setNumber('General.Terminal', 0)
        gmsh.model.add('package')
        gmsh.model.occ.addBox(-3, -3, 0, 6, 6, 1)
        gmsh.model.occ.synchronize()
        step = tmp_path / 'package.step'
        gmsh.write(str(step))
    finally:
        gmsh.finalize()
    region = dict(x=0, y=0, z=0, w=.5, l=.5, t=.25)
    split = dict(dies=[dict(id='die1', w=2, l=2, t=.25, regions=[
        dict(region, id='region1', name='Region 1'), dict(region, id='region2', name='Region 2')])])
    info = analyse.inspect(step, 'overlap-test', split, log=lambda *a: None)
    by = {r['id']: r for r in info['rows']}
    assert by['die1_region_region1']['overlaps'] == ['die1_region_region2']
    assert by['die1_region_region2']['overlaps'] == ['die1_region_region1']
    assert by['die1_region_region2']['ntri'] > 0
    gmsh.initialize(readConfigFiles=False, interruptible=False)
    try:
        gmsh.option.setNumber('General.Terminal', 0)
        gmsh.model.add('strict')
        with pytest.raises(ValueError, match='overlap'):
            X.load_shapes(gmsh, step, split)
        gmsh.clear()
        gmsh.model.add('resolved')
        split['dies'][0]['regions'][1]['x'] = .5  # shared face is allowed
        rows = X.load_shapes(gmsh, step, split)
        assert not any(r.get('overlaps') for r in rows)
        assert sum(gmsh.model.occ.getMass(3, v) for r in rows for v in r['vols']) == pytest.approx(36)
    finally:
        gmsh.finalize()
    resolved = analyse.inspect(step, 'overlap-test', split, log=lambda *a: None)
    assert not any(r.get('overlaps') for r in resolved['rows'])


@needs_gmsh
@pytest.mark.parametrize('on', ['height', 'substrate', 'tab'])
@pytest.mark.parametrize('offset', [0, .5])
def test_die_overlap_preview_preserves_both_dies_and_clears_after_moving(tmp_path, monkeypatch, on, offset):
    from kitherm import parts3d as X
    from kitherm.parts3d import analyse

    monkeypatch.setattr(analyse, 'CACHE', tmp_path / 'cache')
    gmsh = gmsh_or_none()
    gmsh.initialize(readConfigFiles=False, interruptible=False)
    try:
        gmsh.option.setNumber('General.Terminal', 0)
        gmsh.model.add('package')
        gmsh.model.occ.addBox(-3, -3, 0, 6, 6, 6)
        if on == 'tab':
            gmsh.model.occ.addBox(-3.2, -2, 0, .2, 4, 5)
        gmsh.model.occ.synchronize()
        step = tmp_path / 'package.step'
        gmsh.write(str(step))
    finally:
        gmsh.finalize()
    base = dict(w=1.5, l=1.5, t=.25, attach_t=.025, on=on, dx=-.75)
    split = dict(dies=[dict(base, id='die1', name='Controller', regions=[
        dict(id='region1', x=0, y=0, z=0, w=.25, l=.25, t=.25)]),
        dict(base, id='die2', name='Power die', dx=-.75 + offset)])
    if on == 'substrate':
        split['substrate'] = dict(t=.2, z=.1)
    info = analyse.inspect(step, 'die-overlap', split, log=lambda *a: None)
    by = {r['id']: r for r in info['rows']}
    for ident, other in [('die1', 'die2'), ('die2', 'die1')]:
        assert by[ident]['overlaps'] == [other]
        assert by[ident]['ntri'] > 0
        assert by[ident]['size'] == [1.5, 1.5, .25]
    assert by['die1_region_region1']['overlaps'] == ['die2']
    assert by['die1_attach']['overlaps'] == ['die2']
    assert by['die2_attach']['overlaps'] == ['die1']
    assert by['die1']['volume'] + by['die1_region_region1']['volume'] == pytest.approx(1.5 * 1.5 * .25)
    assert by['die2']['volume'] == pytest.approx(1.5 * 1.5 * .25)
    gmsh.initialize(readConfigFiles=False, interruptible=False)
    try:
        gmsh.option.setNumber('General.Terminal', 0)
        gmsh.model.add('strict')
        with pytest.raises(ValueError, match="Controller.*Power die.*overlap"):
            X.load_shapes(gmsh, step, split)
        gmsh.clear()
        gmsh.model.add('resolved')
        split['dies'][1]['dx'] = .75  # touching faces are allowed
        rows = X.load_shapes(gmsh, step, split)
        assert not any(r.get('overlaps') for r in rows)
        assert not any('_die_frames' in r for r in rows)
    finally:
        gmsh.finalize()
    resolved = analyse.inspect(step, 'die-overlap', split, log=lambda *a: None)
    assert not any(r.get('overlaps') for r in resolved['rows'])


@needs_gmsh
@pytest.mark.skipif(shutil.which('node') is None, reason='Node is needed for placement interaction')
@pytest.mark.parametrize('library_model', [False, True], ids=['minimal-package', 'TDSON-8-1'])
def test_add_die_uses_actual_off_centre_paddle_frame(tmp_path, library_model):
    from kitherm import parts3d as X
    gmsh = gmsh_or_none()
    gmsh.initialize(readConfigFiles=False, interruptible=False)
    try:
        gmsh.option.setNumber('General.Terminal', 0)
        gmsh.model.add('package')
        gmsh.model.occ.addBox(-2.95, -2.575, .2, 5.9, 5.15, .8)
        gmsh.model.occ.addBox(-2.95, -2, 0, 4.58, 4, .2)
        gmsh.model.occ.synchronize()
        if library_model:
            step = Path(r'C:\Program Files\KiCad\10.0\share\kicad\3dmodels\Package_TO_SOT_SMD.3dshapes\TDSON-8-1.step')
            if not step.exists():
                pytest.skip('KiCad TDSON library model is not installed')
            split = {'1': ['d2d1c7']}
        else:
            step = tmp_path / 'offset-paddle.step'
            gmsh.write(str(step))
            split = {}
        gmsh.clear()
        gmsh.model.add('reference')
        original = X.load_shapes(gmsh, step, split)
        original_volume = sum(gmsh.model.occ.getMass(3, v) for r in original for v in r['vols'])
        gmsh.clear()
        gmsh.model.add('old-placement')
        with pytest.raises(ValueError, match='goes outside'):
            X.load_shapes(gmsh, step, dict(split, dies=[dict(id='die1', w=2.065, l=1, dx=-1.77)]))
        gmsh.clear()
        gmsh.model.add('new-placement')
        first = dict(id='die1', w=2.065, l=1)
        rows = X.load_shapes(gmsh, step, dict(split, dies=[first]))
        for r in rows:
            r['bbox'] = X._rows_bbox(gmsh, r['vols'])
            r['volume'] = sum(gmsh.model.occ.getMass(3, v) for v in r['vols'])
        die = next(r for r in rows if r.get('added') == 'die')
        assert die['placement']['origin'] == pytest.approx([-.66, 0], abs=.003 if library_model else 1e-5)
        js = '''const fs = require('fs'), vm = require('vm');
          const c = vm.createContext({S: {}, $: () => ({addEventListener() {}}), $$: () => []});
          vm.runInContext(fs.readFileSync('kitherm/web/partmodels.js', 'utf8'), c);
          const input = JSON.parse(fs.readFileSync(0, 'utf8'));
          console.log(JSON.stringify(c.pmNewDie(input.dies, input.info, 'die2', 'Die 2')));'''
        result = subprocess.run([shutil.which('node'), '-e', js],
                                input=json.dumps(dict(dies=[first], info=dict(rows=rows))),
                                capture_output=True, text=True, timeout=30, cwd=Path(__file__).resolve().parents[1])
        assert result.returncode == 0, result.stderr
        second = json.loads(result.stdout)
        assert second is not None
        gmsh.clear()
        gmsh.model.add('pair')
        rows = X.load_shapes(gmsh, step, dict(split, dies=[first, second]))
        assert {'die1', 'die2', 'die1_attach', 'die2_attach'} <= {r['id'] for r in rows}
        assert sum(gmsh.model.occ.getMass(3, v) for r in rows for v in r['vols']) == pytest.approx(original_volume, rel=1e-5)
    finally:
        gmsh.finalize()
