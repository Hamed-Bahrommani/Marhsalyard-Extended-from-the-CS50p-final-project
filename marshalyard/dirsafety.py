"""Directory-safety checks and creation (spec 7.5 D1-D5), over the FileSystem port only.

Everything here works one path component at a time below a containing root. The root is
never created. A symlink, junction or reparse point below the root is never followed.
"""

from collections.abc import Callable
from dataclasses import dataclass

from marshalyard.filesystem import AlreadyExists, FileKind, FileSystem, FsError, StatInfo, UnsafePath
from marshalyard.models import AbsPath


@dataclass(frozen=True, slots=True)
class Walk:
    status: str  # "ok", "missing", "link", "not_directory", "error"
    device: int
    detail: str = ""
    existing: int = 0  # components found below the root before stopping
    at: AbsPath | None = None  # the component that stopped the walk


def walk_chain(fs: FileSystem, root: AbsPath, root_device: int, target: AbsPath) -> Walk:
    """Walk `target` one component at a time below its containing root."""
    current = root
    device = root_device
    found = 0
    for part in target.parts[len(root.parts) :]:
        current = current / part
        try:
            info = fs.lstat(current)
        except FsError as exc:
            return Walk("error", device, exc.reason, found, current)
        if info is None:
            return Walk("missing", device, "", found, current)
        if info.kind is FileKind.SYMLINK or info.reparse_point:
            return Walk("link", device, "", found, current)
        if info.kind is not FileKind.DIRECTORY:
            return Walk("not_directory", device, "", found, current)
        device = info.dev
        found += 1
    return Walk("ok", device, "", found, None)


def _below(root: AbsPath, target: AbsPath) -> tuple[str, ...]:
    if target != root and not target.is_relative_to(root):
        raise UnsafePath(target, "the path is not inside its containing root")
    parts = target.parts[len(root.parts) :]
    if any(part in ("", ".", "..") for part in parts):
        raise UnsafePath(target, "the path contains a relative component")
    return parts


def file_parts(root: AbsPath, path: AbsPath) -> tuple[tuple[str, ...], str]:
    """Split a file path below its root into (directory components, file name)."""
    parts = _below(root, path)
    if not parts:
        raise UnsafePath(path, "the path is the containing root itself, not a file below it")
    return parts[:-1], parts[-1]


def _real_root(fs: FileSystem, root: AbsPath) -> tuple[AbsPath, int]:
    """The root itself may be reached through a link; resolve it once, then never again."""
    try:
        real = fs.realpath(root)
        info = fs.lstat(real)
    except FsError as exc:
        raise UnsafePath(root, f"the containing root cannot be inspected: {exc.reason}") from None
    if info is None:
        raise UnsafePath(root, "the containing root does not exist")
    if info.kind is not FileKind.DIRECTORY:
        raise UnsafePath(root, "the containing root is not a directory")
    return real, info.dev


def _lstat(fs: FileSystem, path: AbsPath) -> StatInfo | None:
    try:
        return fs.lstat(path)
    except FsError as exc:
        raise UnsafePath(path, f"cannot be inspected: {exc.reason}") from None


def _require_real_directory(info: StatInfo | None, path: AbsPath) -> None:
    if info is None:
        raise UnsafePath(path, "the directory vanished while being created")
    if info.kind is FileKind.SYMLINK or info.reparse_point:
        raise UnsafePath(path, "a link lies below the containing root")
    if info.kind is not FileKind.DIRECTORY:
        raise UnsafePath(path, "exists and is not a directory")


_PROBLEMS = {
    "link": "a link lies below the containing root",
    "not_directory": "exists and is not a directory",
    "missing": "a directory in the chain does not exist",
}


def verify_chain(fs: FileSystem, root: AbsPath, target: AbsPath, *, allow_missing: bool = False) -> None:
    """D3/D4: every existing component below the root is a real directory, or raise UnsafePath.

    A destination chain may be incomplete before its directories are created
    (allow_missing=True); a source chain may not.
    """
    parts = _below(root, target)
    real_root, device = _real_root(fs, root)
    walk = walk_chain(fs, real_root, device, real_root.joinpath(*parts))
    if walk.status == "ok" or (walk.status == "missing" and allow_missing):
        return
    where = walk.at if walk.at is not None else target
    if walk.status == "error":
        raise UnsafePath(where, f"cannot verify the path: {walk.detail}")
    raise UnsafePath(where, _PROBLEMS[walk.status])


def ensure_directories(
    fs: FileSystem,
    root: AbsPath,
    target: AbsPath,
    on_created: Callable[[AbsPath], None] | None = None,
) -> tuple[AbsPath, ...]:
    """D1/D2/D6: create the missing directories of `target`, one level at a time, below `root`.

    Returns the directories this call created, as paths under the root's real location.
    `on_created` runs right after each successful mkdir (D6: record after, never before).
    Raises UnsafePath if anything on the way is not a real directory; FsError for other
    failures (permissions, disk full). Directories made before a failure stay made.
    """
    parts = _below(root, target)
    real_root, _ = _real_root(fs, root)
    created: list[AbsPath] = []
    current = real_root
    for part in parts:
        current = current / part
        info = _lstat(fs, current)
        if info is not None:
            _require_real_directory(info, current)
            continue
        try:
            fs.make_directory(current)
        except AlreadyExists:
            _require_real_directory(_lstat(fs, current), current)  # D2: a race, re-check it
            continue
        created.append(current)
        if on_created is not None:
            on_created(current)
    return tuple(created)


def checked_move(fs: FileSystem, src_root: AbsPath, src: AbsPath, dst_root: AbsPath, dst: AbsPath) -> None:
    """D4: verify both parent chains, then move. The path-based fallback (Windows, fakes).

    A third party that swaps a parent directory between the check and the rename is not
    prevented here; that window is documented. Linux closes it by descriptor (D5).
    """
    file_parts(src_root, src)
    file_parts(dst_root, dst)
    verify_chain(fs, src_root, src.parent)
    verify_chain(fs, dst_root, dst.parent)
    fs.move_no_clobber(src, dst)
