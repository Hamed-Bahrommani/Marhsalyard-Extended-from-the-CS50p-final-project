from pathlib import PurePosixPath as P

import pytest

from marshalyard.filesystem import UnsafePath
from marshalyard.memoryfs import MemoryFileSystem

ROOT = P("/base")


def test_the_path_based_fallback_has_the_documented_swap_window():
    """A parent swapped between the D4 check and the rename redirects a path-based move.

    This is the documented residual on Windows and in the fake; Linux closes it by descriptor.
    """
    fs = MemoryFileSystem()
    fs.add_file(ROOT / "in" / "a", b"x")
    fs.add_dir(ROOT / "out")
    fs.add_dir(P("/elsewhere"))

    def swap(f, path):
        f.remove(ROOT / "out")
        f.add_symlink(ROOT / "out", P("/elsewhere"))

    fs.inject("move_no_clobber", swap, path=ROOT / "in" / "a")
    fs.move_no_clobber_below(ROOT, ROOT / "in" / "a", ROOT, ROOT / "out" / "a")
    assert fs.lstat(P("/elsewhere/a")) is not None


def test_a_link_that_is_already_there_at_check_time_is_refused():
    fs = MemoryFileSystem()
    fs.add_file(ROOT / "in" / "a", b"x")
    fs.add_dir(P("/elsewhere"))
    fs.add_symlink(ROOT / "out", P("/elsewhere"))
    with pytest.raises(UnsafePath):
        fs.move_no_clobber_below(ROOT, ROOT / "in" / "a", ROOT, ROOT / "out" / "a")
    assert fs.mutations == []
    assert fs.lstat(P("/elsewhere/a")) is None