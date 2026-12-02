from pathlib import PurePosixPath as P

import pytest

from marshalyard.dirsafety import UnsafePath, ensure_directories, verify_chain
from marshalyard.filesystem import FsError, NoReplaceUnsupported
from marshalyard.memoryfs import MemoryFileSystem

ROOT = P("/base/root")


def fresh():
    fs = MemoryFileSystem()
    fs.add_dir(ROOT)
    return fs


def test_a_mkdir_race_that_leaves_a_real_directory_is_accepted():
    fs = fresh()
    seen = []
    fs.inject("make_directory", lambda f, p: f.add_dir(ROOT / "a"), path=ROOT / "a")
    assert ensure_directories(fs, ROOT, ROOT / "a" / "b", seen.append) == (ROOT / "a" / "b",)
    assert seen == [ROOT / "a" / "b"]  # the racing directory was not ours, so not recorded


def test_a_mkdir_race_that_leaves_a_link_is_refused():
    fs = fresh()
    fs.add_dir(P("/elsewhere"))

    def swap(f, p):
        f.add_symlink(ROOT / "a", P("/elsewhere"))

    fs.inject("make_directory", swap, path=ROOT / "a")
    with pytest.raises(UnsafePath):
        ensure_directories(fs, ROOT, ROOT / "a" / "b")
    assert fs.lstat(P("/elsewhere/b")) is None


def test_a_mkdir_race_that_leaves_a_file_is_refused():
    fs = fresh()
    fs.inject("make_directory", lambda f, p: f.add_file(ROOT / "a", b"x"), path=ROOT / "a")
    with pytest.raises(UnsafePath):
        ensure_directories(fs, ROOT, ROOT / "a" / "b")


def test_directories_made_before_a_failure_are_reported_and_stay():
    fs = fresh()

    def fail(f, p):
        raise FsError(p, "disk full")

    fs.inject("make_directory", fail, path=ROOT / "a" / "b")
    seen = []
    with pytest.raises(FsError):
        ensure_directories(fs, ROOT, ROOT / "a" / "b", seen.append)
    assert seen == [ROOT / "a"]
    assert fs.lstat(ROOT / "a") is not None


def test_a_directory_swapped_after_preflight_is_caught():
    fs = fresh()
    fs.add_dir(ROOT / "a" / "b")
    fs.add_dir(P("/elsewhere/b"))
    verify_chain(fs, ROOT, ROOT / "a" / "b")  # preflight passes
    fs.remove(ROOT / "a" / "b")
    fs.remove(ROOT / "a")
    fs.add_symlink(ROOT / "a", P("/elsewhere"))  # swapped before the move
    with pytest.raises(UnsafePath):
        verify_chain(fs, ROOT, ROOT / "a" / "b")


def test_created_directories_are_logged_by_the_fake():
    fs = fresh()
    ensure_directories(fs, ROOT, ROOT / "a" / "b")
    assert fs.mutations == [("mkdir", ROOT / "a"), ("mkdir", ROOT / "a" / "b")]


def test_a_filesystem_without_no_replace_support_moves_nothing():
    fs = fresh()
    fs.add_file(ROOT / "f", b"x")
    fs.supports_no_replace = False
    with pytest.raises(NoReplaceUnsupported):
        fs.move_no_clobber(ROOT / "f", ROOT / "g")
    assert fs.lstat(ROOT / "f") is not None and fs.lstat(ROOT / "g") is None
    assert fs.mutations == []
