import pytest

from marshalyard.dirsafety import UnsafePath, ensure_directories, verify_chain
from marshalyard.filesystem import FileKind


def kind(env, path):
    info = env.fs.lstat(path)
    return None if info is None else info.kind


def make_root(env):
    root = env.p("root")
    env.add_dir(root)
    return root


# ------------------------------------------------------------ DIR3: creation below the root


def test_missing_levels_are_created_in_order_and_reported(env):
    root = make_root(env)
    seen = []
    created = ensure_directories(env.fs, root, root / "a" / "b" / "c", seen.append)
    expected = (root / "a", root / "a" / "b", root / "a" / "b" / "c")
    assert created == expected and tuple(seen) == expected
    assert all(kind(env, path) is FileKind.DIRECTORY for path in expected)


def test_existing_levels_are_reused_and_not_reported(env):
    root = make_root(env)
    env.add_dir(root / "a")
    assert ensure_directories(env.fs, root, root / "a" / "b") == (root / "a" / "b",)


def test_nothing_to_create_returns_nothing(env):
    root = make_root(env)
    env.add_dir(root / "a")
    assert ensure_directories(env.fs, root, root / "a") == ()
    assert ensure_directories(env.fs, root, root) == ()


def test_a_missing_root_is_never_created(env):
    root = env.p("root")
    with pytest.raises(UnsafePath):
        ensure_directories(env.fs, root, root / "a")
    assert env.fs.lstat(root) is None


def test_a_root_that_is_a_file_is_refused(env):
    env.add_file(env.p("root"), b"x")
    with pytest.raises(UnsafePath):
        ensure_directories(env.fs, env.p("root"), env.p("root") / "a")


def test_a_path_outside_the_root_creates_nothing(env):
    root = make_root(env)
    with pytest.raises(UnsafePath):
        ensure_directories(env.fs, root, env.p("other", "x"))
    with pytest.raises(UnsafePath):
        verify_chain(env.fs, root, env.p("other", "x"))
    assert env.fs.lstat(env.p("other")) is None


def test_relative_components_are_refused(env):
    root = make_root(env)
    with pytest.raises(UnsafePath):
        ensure_directories(env.fs, root, root / "a" / ".." / "b")
    assert env.fs.lstat(root / "a") is None


def test_a_file_in_the_chain_is_refused_and_nothing_is_created_behind_it(env):
    root = make_root(env)
    env.add_file(root / "f", b"x")
    with pytest.raises(UnsafePath):
        ensure_directories(env.fs, root, root / "f" / "sub")
    assert kind(env, root / "f") is FileKind.FILE


# ------------------------------------------------------------ DIR1: links in a chain


def test_a_link_in_a_destination_chain_creates_nothing_behind_it(env):
    root = make_root(env)
    elsewhere = env.p("elsewhere")
    env.add_dir(elsewhere)
    env.add_symlink(root / "link", elsewhere)
    with pytest.raises(UnsafePath):
        ensure_directories(env.fs, root, root / "link" / "sub")
    assert env.fs.lstat(elsewhere / "sub") is None


def test_the_root_itself_may_be_reached_through_a_link(env):
    real = env.p("real")
    env.add_dir(real)
    alias = env.p("alias")
    env.add_symlink(alias, real)
    created = ensure_directories(env.fs, alias, alias / "x")
    assert created == (real / "x",)
    assert kind(env, real / "x") is FileKind.DIRECTORY


def test_verify_accepts_a_plain_chain(env):
    root = make_root(env)
    env.add_dir(root / "a" / "b")
    verify_chain(env.fs, root, root / "a" / "b")
    verify_chain(env.fs, root, root)


def test_verify_rejects_a_link_in_a_source_chain(env):
    root = make_root(env)
    elsewhere = env.p("elsewhere")
    env.add_dir(elsewhere / "sub")
    env.add_symlink(root / "link", elsewhere)
    with pytest.raises(UnsafePath):
        verify_chain(env.fs, root, root / "link" / "sub")


def test_verify_treats_a_missing_component_by_chain_kind(env):
    root = make_root(env)
    with pytest.raises(UnsafePath):
        verify_chain(env.fs, root, root / "a" / "b")  # a source chain must exist
    verify_chain(env.fs, root, root / "a" / "b", allow_missing=True)  # a destination chain may not


def test_verify_rejects_a_file_in_the_chain_even_when_missing_is_allowed(env):
    root = make_root(env)
    env.add_file(root / "f", b"x")
    with pytest.raises(UnsafePath):
        verify_chain(env.fs, root, root / "f" / "sub", allow_missing=True)
