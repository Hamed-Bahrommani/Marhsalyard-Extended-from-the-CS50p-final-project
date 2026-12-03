"""The real FileSystem (POSIX and Windows), built on os and stat only.

Stat values come from fresh no-follow os.lstat calls; DirEntry data is never used
(on Windows it reports zero identity). Files are opened without following links.
"""

import ctypes
import errno
import functools
import os
import stat
import sys
from collections.abc import Callable
from pathlib import PurePosixPath, PureWindowsPath

from marshalyard.dirsafety import checked_move, file_parts
from marshalyard.filesystem import (
    AlreadyExists,
    DestinationExists,
    FileKind,
    FsError,
    NoReplaceUnsupported,
    SourceMissing,
    StatInfo,
    UnsafePath,
)
from marshalyard.models import AbsPath, Flavor

_O_BINARY = getattr(os, "O_BINARY", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_HIDDEN_MASK = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0) | getattr(stat, "FILE_ATTRIBUTE_SYSTEM", 0)
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)


def _stat_info(st: os.stat_result) -> StatInfo:
    mode = st.st_mode
    if stat.S_ISLNK(mode):
        kind = FileKind.SYMLINK
    elif stat.S_ISREG(mode):
        kind = FileKind.FILE
    elif stat.S_ISDIR(mode):
        kind = FileKind.DIRECTORY
    else:
        kind = FileKind.OTHER
    attributes = getattr(st, "st_file_attributes", 0)
    return StatInfo(
        kind=kind,
        dev=st.st_dev,
        ino=st.st_ino,
        nlink=st.st_nlink,
        size=st.st_size if kind is FileKind.FILE else 0,
        mtime_ns=st.st_mtime_ns,
        hidden_or_system=bool(attributes & _HIDDEN_MASK),
        reparse_point=bool(attributes & _REPARSE),
    )


def _reason(exc: BaseException) -> str:
    return getattr(exc, "strerror", None) or type(exc).__name__


# ------------------------------------------------------------ no-replace rename

_AT_FDCWD = -100
_RENAME_NOREPLACE = 1


@functools.lru_cache(maxsize=1)
def _renameat2():
    """The C library's renameat2, or None. There is deliberately no fallback."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        function = ctypes.CDLL(None, use_errno=True).renameat2
    except (OSError, AttributeError):
        return None
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    return function


def _renameat2_call(src_dirfd: int, src: str, dst_dirfd: int, dst: str) -> None:
    """renameat2(RENAME_NOREPLACE). FileExistsError: dst exists. NotImplementedError: unsupported."""
    function = _renameat2()
    if function is None:
        raise NotImplementedError("no atomic no-replace rename is available on this platform")
    ctypes.set_errno(0)
    if function(src_dirfd, os.fsencode(src), dst_dirfd, os.fsencode(dst), _RENAME_NOREPLACE) == 0:
        return
    code = ctypes.get_errno()
    if code in (errno.EINVAL, errno.ENOSYS):
        raise NotImplementedError("this filesystem does not support RENAME_NOREPLACE")
    raise OSError(code, os.strerror(code))  # EEXIST becomes FileExistsError automatically


def _native_rename(src: str, dst: str) -> None:
    """Atomic rename that never replaces an existing destination, or raise.

    FileExistsError: the destination exists. NotImplementedError: the platform or
    filesystem cannot guarantee no-replace. OSError: anything else.
    """
    if os.name == "nt":
        os.rename(src, dst)  # MoveFileEx without REPLACE_EXISTING: fails if dst exists
        return
    _renameat2_call(_AT_FDCWD, src, _AT_FDCWD, dst)


def _translate(
    exc: BaseException,
    src: AbsPath,
    dst: AbsPath,
    source_present: Callable[[], bool],
    destination_present: Callable[[], bool],
) -> FsError:
    """Map a failed no-replace rename to the port's typed errors."""
    if isinstance(exc, NotImplementedError):
        return NoReplaceUnsupported(dst, str(exc))
    if isinstance(exc, FileExistsError):
        return DestinationExists(dst, "destination already exists")
    if isinstance(exc, FileNotFoundError):
        if not source_present():
            return SourceMissing(src, "the source disappeared")
        return FsError(dst, "destination directory does not exist")
    if isinstance(exc, OSError):
        if exc.errno == errno.EXDEV:
            return FsError(dst, "source and destination are on different devices")
        if destination_present():
            return DestinationExists(dst, "destination already exists")
        return FsError(dst, _reason(exc))
    raise exc


# ------------------------------------------------------------ descriptor-relative walk (Linux, D5)

_DIR_FLAGS = os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC


def _can_walk_by_descriptor() -> bool:
    return (
        sys.platform.startswith("linux")
        and os.open in os.supports_dir_fd
        and os.stat in os.supports_dir_fd
        and os.stat in os.supports_follow_symlinks
        and _renameat2() is not None
    )


def _open_chain(root_path: str, parts: tuple[str, ...], where: AbsPath) -> int:
    """Open the directory root/parts one component at a time, never following a link.

    The root path itself is already a resolved real path. Every later component is opened
    relative to its parent's descriptor with O_NOFOLLOW, so the descriptor returned refers
    to a real directory chain even if the path is swapped afterwards.
    """
    try:
        fd = os.open(root_path, os.O_RDONLY | _O_DIRECTORY | _O_CLOEXEC)
    except OSError as exc:
        raise UnsafePath(where, f"the containing root cannot be opened: {_reason(exc)}") from None
    try:
        for part in parts:
            try:
                child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise UnsafePath(where, f"{part!r} is a link or not a directory") from None
                if exc.errno == errno.ENOENT:
                    raise UnsafePath(where, f"{part!r} does not exist") from None
                raise UnsafePath(where, f"cannot open {part!r}: {_reason(exc)}") from None
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _present(dirfd: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=dirfd, follow_symlinks=False)
    except OSError:
        return False
    return True


class _RealHandle:
    def __init__(self, path: AbsPath, fd: int) -> None:
        self._path = path
        self._fd = fd
        self._closed = False

    def _live(self) -> None:
        if self._closed:
            raise FsError(self._path, "handle is closed")

    def fstat(self) -> StatInfo:
        self._live()
        try:
            return _stat_info(os.fstat(self._fd))
        except OSError as exc:
            raise FsError(self._path, _reason(exc)) from None

    def read(self, size: int = -1) -> bytes:
        self._live()
        try:
            if size is None or size < 0:
                chunks = []
                while True:
                    chunk = os.read(self._fd, 1024 * 1024)
                    if not chunk:
                        return b"".join(chunks)
                    chunks.append(chunk)
            return os.read(self._fd, size)
        except OSError as exc:
            raise FsError(self._path, _reason(exc)) from None

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            os.close(self._fd)


class RealFileSystem:
    def __init__(self) -> None:
        self._flavor = Flavor.WINDOWS if os.name == "nt" else Flavor.POSIX
        self._path_type = PureWindowsPath if os.name == "nt" else PurePosixPath

    @property
    def flavor(self) -> Flavor:
        return self._flavor

    @property
    def supports_no_replace(self) -> bool:
        return os.name == "nt" or _renameat2() is not None

    def _check(self, path: AbsPath) -> None:
        if type(path) is not self._path_type or not path.is_absolute():
            raise ValueError(f"{path!r} is not an absolute {self._flavor.value} path")

    def lstat(self, path: AbsPath) -> StatInfo | None:
        self._check(path)
        try:
            return _stat_info(os.lstat(str(path)))
        except (FileNotFoundError, NotADirectoryError):
            return None
        except (OSError, ValueError) as exc:
            raise FsError(path, _reason(exc)) from None

    def list_dir(self, path: AbsPath) -> tuple[str, ...]:
        self._check(path)
        try:
            return tuple(os.listdir(str(path)))
        except FileNotFoundError:
            raise FsError(path, "no such directory") from None
        except NotADirectoryError:
            raise FsError(path, "not a directory") from None
        except (OSError, ValueError) as exc:
            raise FsError(path, _reason(exc)) from None

    def open_read(self, path: AbsPath) -> _RealHandle:
        self._check(path)
        before = self.lstat(path)
        if before is None:
            raise FsError(path, "no such file")
        if before.kind is FileKind.SYMLINK or before.reparse_point:
            raise FsError(path, "refusing to follow a symlink")
        if before.kind is not FileKind.FILE:
            raise FsError(path, "not a regular file")
        flags = os.O_RDONLY | _O_BINARY | _O_NOFOLLOW | _O_NONBLOCK | _O_CLOEXEC
        try:
            fd = os.open(str(path), flags)
        except OSError as exc:
            raise FsError(path, _reason(exc)) from None
        try:
            after = _stat_info(os.fstat(fd))
        except OSError as exc:
            os.close(fd)
            raise FsError(path, _reason(exc)) from None
        if after.kind is not FileKind.FILE or (after.dev, after.ino) != (before.dev, before.ino):
            os.close(fd)
            raise FsError(path, "the file changed while being opened")
        return _RealHandle(path, fd)

    def realpath(self, path: AbsPath) -> AbsPath:
        self._check(path)
        try:
            return self._path_type(os.path.realpath(str(path)))
        except (OSError, ValueError) as exc:
            raise FsError(path, _reason(exc)) from None

    def move_no_clobber(self, src: AbsPath, dst: AbsPath) -> None:
        self._check(src)
        self._check(dst)
        source = self.lstat(src)
        if source is None:
            raise SourceMissing(src, "no such file")
        if source.kind is FileKind.SYMLINK or source.reparse_point:
            raise FsError(src, "refusing to move a symlink")
        if source.kind is not FileKind.FILE:
            raise FsError(src, "not a regular file")
        # Also stops a Windows case-only "rename" of the same file, which os.rename would allow.
        if self.lstat(dst) is not None:
            raise DestinationExists(dst, "destination already exists")
        try:
            _native_rename(str(src), str(dst))  # the atomic step: this is the real guarantee
        except (NotImplementedError, OSError) as exc:
            raise _translate(
                exc,
                src,
                dst,
                lambda: self.lstat(src) is not None,
                lambda: self.lstat(dst) is not None,
            ) from None

    def move_no_clobber_below(self, src_root: AbsPath, src: AbsPath, dst_root: AbsPath, dst: AbsPath) -> None:
        """Move `src` (below `src_root`) to `dst` (below `dst_root`), never replacing anything.

        Both parent chains must be real directories below their roots, or UnsafePath is
        raised and nothing moves. On Linux both chains are walked by descriptor and the
        rename uses those descriptors, so a directory swapped for a link after the walk
        cannot redirect the move (D5). Elsewhere the chains are verified by path just
        before the move (D4); the swap window there is a documented residual.
        """
        for path in (src_root, src, dst_root, dst):
            self._check(path)
        if not _can_walk_by_descriptor():
            checked_move(self, src_root, src, dst_root, dst)
            return
        src_dirs, src_name = file_parts(src_root, src)
        dst_dirs, dst_name = file_parts(dst_root, dst)
        src_base = str(self.realpath(src_root))
        dst_base = str(self.realpath(dst_root))
        src_fd = dst_fd = -1
        try:
            src_fd = _open_chain(src_base, src_dirs, src)
            dst_fd = _open_chain(dst_base, dst_dirs, dst)
            try:
                info = os.stat(src_name, dir_fd=src_fd, follow_symlinks=False)
            except FileNotFoundError:
                raise SourceMissing(src, "no such file") from None
            except OSError as exc:
                raise FsError(src, _reason(exc)) from None
            if stat.S_ISLNK(info.st_mode):
                raise FsError(src, "refusing to move a symlink")
            if not stat.S_ISREG(info.st_mode):
                raise FsError(src, "not a regular file")
            try:
                _renameat2_call(src_fd, src_name, dst_fd, dst_name)
            except (NotImplementedError, OSError) as exc:
                raise _translate(
                    exc,
                    src,
                    dst,
                    lambda: _present(src_fd, src_name),
                    lambda: _present(dst_fd, dst_name),
                ) from None
        finally:
            for fd in (src_fd, dst_fd):
                if fd >= 0:
                    os.close(fd)

    def make_directory(self, path: AbsPath) -> None:
        self._check(path)
        try:
            os.mkdir(str(path))  # one level, default permissions (D8); never makedirs
        except FileExistsError:
            raise AlreadyExists(path, "already exists") from None
        except (FileNotFoundError, NotADirectoryError):
            raise FsError(path, "the parent directory does not exist or is not a directory") from None
        except (OSError, ValueError) as exc:
            raise FsError(path, _reason(exc)) from None
