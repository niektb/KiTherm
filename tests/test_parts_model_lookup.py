import pytest

from kitherm import kicad, models3d
from kitherm.parts3d.find import find_model


@pytest.mark.parametrize("suffix", [".step", ".STP"])
def test_existing_wrl_can_use_a_step_sibling_for_solids(tmp_path, suffix):
    models = tmp_path / "Connector.3dshapes"
    models.mkdir()
    wrl = models / "Socket.wrl"
    wrl.touch()
    (models / "AnotherSocket.step").touch()
    path = "${KICAD_MODELS}/Connector.3dshapes/Socket.wrl"
    variables = {"KICAD_MODELS": str(tmp_path)}
    model = {"path": path, "offset": (1, 2, 3), "scale": (1, 1, 1), "rotate": (0, 0, 90)}
    footprint = kicad.Footprint("Lib:Socket", "J1", "", "F.Cu", 0, 0, 0, models=[model])

    missing = find_model(None, tmp_path, footprint, vars_=variables)
    assert missing["file"] is None
    assert "only a VRML model was found" in missing["note"]

    step = wrl.with_suffix(suffix)
    step.touch()
    found = find_model(None, tmp_path, footprint, vars_=variables)
    assert found["file"] == step
    assert found["model"] is model
    assert found["path"] == path
    assert models3d.resolve(path, tmp_path, variables) == (wrl, "")
