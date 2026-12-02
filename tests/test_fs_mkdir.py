import os

import pytest

from marshalyard.filesystem import AlreadyExists, FileKind, FsError


def insensitive(env):
    return env.kind == "real" and os.name == "nt"


def test_creates_one_directory(env):
    env.add_dir(env.p("base"))
    env.fs.make_directory(env.p("base", "new"))
    info = env.fs.lstat(env.p("base", "new"))
    assert info.kind is FileKind.DIRECTORY and info.size == 0
    assert info.dev == env.fs.lstat(env.p("base")).dev
    assert "new" in env.fs.list_dir(env.p("base"))


def test_an_existing_directory_is_reported(env):
    env.add_dir(env.p("d"))
    with pytest.raises(AlreadyExists):
        env.fs.make_directory(env.p("d"))


def test_an_existing_file_is_reported_and_left_alone(env):
    env.add_file(env.p("f"), b"x")
    with pytest.raises(AlreadyExists):
        env.fs.make_directory(env.p("f"))
    assert env.fs.lstat(env.p("f")).kind is FileKind.FILE


def test_an_existing_symlink_is_reported_and_left_alone(env):
    env.add_file(env.p("f"), b"x")
    env.add_symlink(env.p("l"), env.p("f"))
    with pytest.raises(AlreadyExists):
        env.fs.make_directory(env.p("l"))
    assert env.fs.lstat(env.p("l")).kind is FileKind.SYMLINK


def test_a_missing_parent_is_refused_and_not_created(env):
    with pytest.raises(FsError) as caught:
        env.fs.make_directory(env.p("a", "b"))
    assert type(caught.value) is FsError
    assert env.fs.lstat(env.p("a")) is None


def test_a_parent_that_is_a_file_is_refused(env):
    env.add_file(env.p("f"), b"x")
    with pytest.raises(FsError) as caught:
        env.fs.make_directory(env.p("f", "x"))
    assert type(caught.value) is FsError


def test_a_case_variant_of_an_existing_directory(env):
    env.add_dir(env.p("Out"))
    if insensitive(env):
        with pytest.raises(AlreadyExists):
            env.fs.make_directory(env.p("out"))
    else:
        env.fs.make_directory(env.p("out"))
        assert {"Out", "out"} <= set(env.fs.list_dir(env.root))

