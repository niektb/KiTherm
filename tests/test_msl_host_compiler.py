"""The CPU kernel shim must select a compiler that targets the host."""
from types import SimpleNamespace

import pytest

from kitherm.voxel import msl_host as host


@pytest.mark.parametrize("triple,expected", [
    ("arm-none-eabi", "cl.exe"),
    ("x86_64-linux-gnu", "cl.exe"),
    ("x86_64-w64-mingw32", "g++"),
    ("x86_64-pc-windows-msvc", "g++"),
])
def test_windows_compiler_rejects_non_windows_targets(monkeypatch, triple, expected):
    monkeypatch.setattr(host, "os", SimpleNamespace(name="nt", environ={}, path=host.os.path))
    monkeypatch.setattr(host.shutil, "which", lambda name: name if name == "g++" else None)
    monkeypatch.setattr(host, "_msvc_environment", lambda: ("cl.exe", {}))

    def run(args, **kwargs):
        return SimpleNamespace(returncode=0, stdout=triple if args[-1] == "-dumpmachine" else "GCC")

    monkeypatch.setattr(host.subprocess, "run", run)
    assert host.compiler() == expected


def test_explicit_cross_compiler_reports_unusable(monkeypatch):
    monkeypatch.setattr(host, "os", SimpleNamespace(name="nt", environ={"CXX": "g++"}, path=host.os.path))
    monkeypatch.setattr(host.shutil, "which", lambda name: name)
    monkeypatch.setattr(host.subprocess, "run", lambda *a, **kw:
                        SimpleNamespace(returncode=0, stdout="arm-none-eabi"))
    with pytest.raises(RuntimeError, match="CXX is not usable"):
        host.compiler()
