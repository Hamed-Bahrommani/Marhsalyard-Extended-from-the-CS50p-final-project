import pytest

from marshalyard.filesystem import DestinationExists, FileKind, FsError, SourceMissing, UnsafePath


def read(env, path):
    handle = env.fs.open_read(path)
    try:
        return handle.read()
    finally:
        handle.close()


def setup(env):
    src_root, dst_root = env.p("src"), env.p("dst")
    env.add_file(src_root / "a" / "f.txt", b"hello")
    env.add_dir(dst_root / "x")
    return src_root, dst_root


def test_moves_between_two_roots(env):
    src_root, dst_root = setup(env)
    env.fs.move_no_clobber_below(src_root, src_root / "a" / "f.txt", dst_root, dst_root / "x" / "f.txt")
    assert env.fs.lstat(src_root / "a" / "f.txt") is None
    assert read(env, dst_root / "x" / "f.txt") == b"hello"


def test_moves_directly_in_a_root(env):
    root = env.p("root")
    env.add_file(root / "f", b"x")
    env.fs.move_no_clobber_below(root, root / "f", root, root / "g")
    assert env.fs.lstat(root / "f") is None and read(env, root / "g") == b"x"


def test_an_existing_destination_is_never_replaced(env):
    src_root, dst_root = setup(env)
    env.add_file(dst_root / "x" / "f.txt", b"old")
    with pytest.raises(DestinationExists):
        env.fs.move_no_clobber_below(src_root, src_root / "a" / "f.txt", dst_root, dst_root / "x" / "f.txt")
    assert read(env, src_root / "a" / "f.txt") == b"hello"
    assert read(env, dst_root / "x" / "f.txt") == b"old"


def test_a_missing_source(env):
    src_root, dst_root = setup(env)
    with pytest.raises(SourceMissing):
        env.fs.move_no_clobber_below(src_root, src_root / "a" / "nope", dst_root, dst_root / "x" / "nope")


def test_a_missing_destination_directory_is_unsafe_and_not_created(env):
    src_root, dst_root = setup(env)
    with pytest.raises(UnsafePath):
        env.fs.move_no_clobber_below(src_root, src_root / "a" / "f.txt", dst_root, dst_root / "nope" / "f.txt")
    assert env.fs.lstat(dst_root / "nope") is None
    assert env.fs.lstat(src_root / "a" / "f.txt") is not None


def test_a_missing_source_directory_is_unsafe(env):
    src_root, dst_root = setup(env)
    with pytest.raises(UnsafePath):
        env.fs.move_no_clobber_below(src_root, src_root / "gone" / "f.txt", dst_root, dst_root / "x" / "f.txt")


def test_a_link_in_the_source_chain_is_unsafe(env):
    src_root, dst_root = setup(env)
    env.add_symlink(src_root / "l", src_root / "a")
    with pytest.raises(UnsafePath):
        env.fs.move_no_clobber_below(src_root, src_root / "l" / "f.txt", dst_root, dst_root / "x" / "f.txt")
    assert env.fs.lstat(src_root / "a" / "f.txt") is not None
    assert env.fs.lstat(dst_root / "x" / "f.txt") is None


def test_a_link_in_the_destination_chain_is_unsafe(env):
    src_root, dst_root = setup(env)
    elsewhere = env.p("elsewhere")
    env.add_dir(elsewhere)
    env.add_symlink(dst_root / "l", elsewhere)
    with pytest.raises(UnsafePath):
        env.fs.move_no_clobber_below(src_root, src_root / "a" / "f.txt", dst_root, dst_root / "l" / "f.txt")
    assert env.fs.lstat(elsewhere / "f.txt") is None
    assert env.fs.lstat(src_root / "a" / "f.txt") is not None


def test_a_file_in_the_chain_is_unsafe(env):
    src_root, dst_root = setup(env)
    env.add_file(dst_root / "plain", b"x")
    with pytest.raises(UnsafePath):
        env.fs.move_no_clobber_below(src_root, src_root / "a" / "f.txt", dst_root, dst_root / "plain" / "f.txt")


def test_paths_outside_their_roots_are_unsafe(env):
    src_root, dst_root = setup(env)
    env.add_file(env.p("other", "f.txt"), b"x")
    with pytest.raises(UnsafePath):
        env.fs.move_no_clobber_below(src_root, env.p("other", "f.txt"), dst_root, dst_root / "x" / "f.txt")
    with pytest.raises(UnsafePath):
        env.fs.move_no_clobber_below(src_root, src_root / "a" / "f.txt", dst_root, env.p("other", "g.txt"))
    assert env.fs.lstat(env.p("other", "f.txt")) is not None


def test_relative_components_and_the_root_itself_are_unsafe(env):
    src_root, dst_root = setup(env)
    with pytest.raises(UnsafePath):
        env.fs.move_no_clobber_below(
            src_root, src_root / "a" / ".." / "a" / "f.txt", dst_root, dst_root / "x" / "f.txt"
        )
    with pytest.raises(UnsafePath):
        env.fs.move_no_clobber_below(src_root, src_root, dst_root, dst_root / "x" / "f.txt")


def test_a_directory_source_is_refused(env):
    src_root, dst_root = setup(env)
    with pytest.raises(FsError) as caught:
        env.fs.move_no_clobber_below(src_root, src_root / "a", dst_root, dst_root / "x" / "a")
    assert type(caught.value) is FsError
    assert env.fs.lstat(src_root / "a" / "f.txt") is not None


def test_a_symlink_source_is_refused(env):
    src_root, dst_root = setup(env)
    env.add_symlink(src_root / "a" / "link", src_root / "a" / "f.txt")
    with pytest.raises(FsError):
        env.fs.move_no_clobber_below(src_root, src_root / "a" / "link", dst_root, dst_root / "x" / "link")
    assert env.fs.lstat(src_root / "a" / "link").kind is FileKind.SYMLINK


def test_the_root_may_be_reached_through_a_link(env):
    real = env.p("real")
    env.add_file(real / "f", b"x")
    alias = env.p("alias")
    env.add_symlink(alias, real)
    env.fs.move_no_clobber_below(alias, alias / "f", alias, alias / "g")
    assert read(env, real / "g") == b"x"
