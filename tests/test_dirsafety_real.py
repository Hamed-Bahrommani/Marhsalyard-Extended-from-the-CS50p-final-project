import os
import subprocess
import sys
from pathlib import PurePosixPath, PureWindowsPath

import pytest

from marshalyard import realfs
from marshalyard.dirsafety import UnsafePath, ensure_directories, verify_chain
from marshalyard.realfs import RealFileSystem

fs = RealFileSystem()


def anchor(path):
    path_type = PureWindowsPath if os.name == "nt" else PurePosixPath
    return path_type(str(path.resolve()))


@pytest.mark.skipif(os.name != "nt", reason="junctions exist only on Windows")
def test_a_junction_in_a_chain_is_unsafe(tmp_path):
    root = tmp_path / "root"
    target = tmp_path / "elsewhere"
    root.mkdir()
    target.mkdir()
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(root / "j"), str(target)], capture_output=True
    )
    if result.returncode != 0:
        pytest.skip("could not create a junction")
    real_root = anchor(root)
    with pytest.raises(UnsafePath):
        ensure_directories(fs, real_root, real_root / "j" / "x")
    with pytest.raises(UnsafePath):
        verify_chain(fs, real_root, real_root / "j")
    assert not (target / "x").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows always has os.rename")
def test_windows_always_supports_no_replace():
    assert fs.supports_no_replace is True


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="renameat2 is Linux-only")
def test_a_missing_renameat2_means_no_support(monkeypatch):
    monkeypatch.setattr(realfs, "_renameat2", lambda: None)
    assert fs.supports_no_replace is False
