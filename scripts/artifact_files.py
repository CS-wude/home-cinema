"""Read only regular files below a trusted absolute project root."""

import hashlib
import os
import stat
from pathlib import Path
from contextlib import ExitStack, contextmanager


@contextmanager
def _windows_open(path, directory):
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    # Deny write/delete sharing to pin each verified component against
    # replacement and reparse-tag mutation through the final byte read.
    access = 0x80 if directory else 0x80000000  # FILE_READ_ATTRIBUTES / GENERIC_READ
    flags = 0x00200000 | 0x02000000  # OPEN_REPARSE_POINT | BACKUP_SEMANTICS
    handle = create(str(path), access, 1, None, 3, flags, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise
    try:
        # FileAttributeTagInfo (class 9) contains attributes and reparse tag.
        info = (wintypes.DWORD * 2)()
        if not kernel.GetFileInformationByHandleEx(
            wintypes.HANDLE(handle), 9, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if kernel.GetFileType(wintypes.HANDLE(handle)) != 1:  # FILE_TYPE_DISK
            raise ValueError(f"Expected disk file {path}")
        yield info[0], fd
    finally:
        os.close(fd)


def _windows_read(root, relative, acquire, read):
    with ExitStack() as stack:
        path = root
        for index, part in enumerate(("", *relative.parts)):
            path = path / part
            directory = index < len(relative.parts)
            attrs, fd = stack.enter_context(acquire(path, directory))
            if (
                attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or bool(attrs & stat.FILE_ATTRIBUTE_DIRECTORY) != directory
            ):
                raise ValueError(f"Unsafe artifact component {path}")
        return read(fd)


def _read_descriptor(fd):
    with os.fdopen(fd, "rb", closefd=False) as stream:
        return stream.read()


def read_file(root, relative):
    relative = Path(relative)
    if relative.anchor or ".." in relative.parts or not relative.parts:
        raise ValueError(f"Invalid artifact path {relative}")
    if os.name == "nt":
        return _windows_read(root, relative, _windows_open, _read_descriptor)
    flags = os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(root, flags | os.O_DIRECTORY)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        with os.fdopen(
            os.open(relative.name, flags | os.O_NONBLOCK, dir_fd=fd), "rb"
        ) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError(f"Expected regular file {relative}")
            return stream.read()
    except OSError as exc:
        raise ValueError(f"Unsafe or missing file {relative}") from exc
    finally:
        os.close(fd)


def snapshot(root, relative):
    tree = root / relative
    if tree.resolve() != tree or not tree.is_dir():
        raise ValueError(f"Invalid artifact directory {tree}")
    files = {}
    pending = [tree]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            entry = path.lstat()
            if stat.S_ISLNK(entry.st_mode) or (
                getattr(entry, "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                raise ValueError(f"Unexpected link or reparse point {path}")
            if stat.S_ISDIR(entry.st_mode):
                pending.append(path)
            else:
                files[path.relative_to(tree).as_posix()] = read_file(
                    root, path.relative_to(root)
                )
    return files


def hashes(files):
    return {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}


NATIVE_PRODUCTS = {
    "android": (
        "debug",
        Path("apps/mobile/android/app/build/outputs/apk/debug"),
        "*.apk",
    ),
    "ios": (
        "simulator",
        Path("apps/mobile/ios/build/Build/Products/Debug-iphonesimulator"),
        "*.app",
    ),
}


def native_products(root, platform):
    _, relative, pattern = NATIVE_PRODUCTS[platform]
    tree = root / relative
    if tree.resolve() != tree:
        raise ValueError("Unsafe native build directory")
    result = {}
    for product in sorted(tree.glob(pattern)):
        if platform == "android":
            result[product.relative_to(root).as_posix()] = read_file(
                root, product.relative_to(root)
            )
        else:
            files = snapshot(root, product.relative_to(root))
            if "Info.plist" not in files:
                raise ValueError("Incomplete app bundle")
            for name, data in files.items():
                result[(product / name).relative_to(root).as_posix()] = data
    return result
