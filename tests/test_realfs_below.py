import os
import sys
from pathlib import PurePosixPath, PureWindowsPath

import pytest

from marshalyard import realfs
from marshalyard.filesystem import NoReplaceUnsupported, UnsafePath
from marshalyard.realfs import RealFileSystem

fs = RealFileSystem()
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the descriptor walk is Linux-only")


def anchor(path):
    return (PureWindowsPath if os.name == "nt" else PurePosixPath)(str(path.resolve()))


@linux_only
def test_the_descriptor_walk_is_used_on_linux():
    assert realfs._can_walk_by_descriptor() is True


@linux_only
def test_a_destination_directory_swapped_after_the_walk_cannot_redirect_the_move(tmp_path, monkeypatch):
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "in" / "a").write_bytes(b"x")
    original = realfs._open_chain
    opened = []

    def swapping(root_path, parts, where):
        fd = original(root_path, parts, where)
        opened.append(parts)
        if len(opened) == 2:  # the destination chain has just been opened
            os.rename(tmp_path / "out", tmp_path / "moved-aside")
            os.symlink(tmp_path / "elsewhere", tmp_path / "out")
        return fd

    monkeypatch.setattr(realfs, "_open_chain", swapping)
    root = anchor(tmp_path)
    fs.move_no_clobber_below(root, root / "in" / "a", root, root / "out" / "a")
    assert (tmp_path / "moved-aside" / "a").read_bytes() == b"x"  # landed in the directory we opened
    assert not (tmp_path / "elsewhere" / "a").exists()  # not where the swapped link points


@linux_only
def test_a_source_directory_swapped_after_the_walk_cannot_redirect_the_read(tmp_path, monkeypatch):
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "in" / "a").write_bytes(b"mine")
    (tmp_path / "elsewhere" / "a").write_bytes(b"decoy")
    original = realfs._open_chain
    opened = []

    def swapping(root_path, parts, where):
        fd = original(root_path, parts, where)
        opened.append(parts)
        if len(opened) == 1:  # the source chain has just been opened
            os.rename(tmp_path / "in", tmp_path / "moved-aside")
            os.symlink(tmp_path / "elsewhere", tmp_path / "in")
        return fd

    monkeypatch.setattr(realfs, "_open_chain", swapping)
    root = anchor(tmp_path)
    fs.move_no_clobber_below(root, root / "in" / "a", root, root / "out" / "a")
    assert (tmp_path / "out" / "a").read_bytes() == b"mine"
    assert (tmp_path / "elsewhere" / "a").read_bytes() == b"decoy"  # the decoy was never touched


@linux_only
def test_descriptors_are_not_leaked(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    (tmp_path / "in" / "a").write_bytes(b"x")
    root = anchor(tmp_path)
    before = len(os.listdir("/proc/self/fd"))
    fs.move_no_clobber_below(root, root / "in" / "a", root, root / "out" / "a")
    with pytest.raises(UnsafePath):
        fs.move_no_clobber_below(root, root / "gone" / "a", root, root / "out" / "b")
    assert len(os.listdir("/proc/self/fd")) == before


@linux_only
def test_a_missing_renameat2_uses_the_fallback_and_fails_closed(tmp_path, monkeypatch):
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    (tmp_path / "in" / "a").write_bytes(b"x")
    monkeypatch.setattr(realfs, "_renameat2", lambda: None)
    root = anchor(tmp_path)
    with pytest.raises(NoReplaceUnsupported):
        fs.move_no_clobber_below(root, root / "in" / "a", root, root / "out" / "a")
    assert (tmp_path / "in" / "a").exists() and not (tmp_path / "out" / "a").exists()