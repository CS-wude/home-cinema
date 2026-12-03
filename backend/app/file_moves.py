"""Atomic no-replace rename anchored to verified directory handles."""

import ctypes
import os
import sys
from contextlib import ExitStack
from pathlib import Path


def open_directory(path):
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            next_fd = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
            )
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def move_exclusive(source, target, expected):
    source, target = Path(source), Path(target)
    if os.name == "nt":
        return windows_move(source, target, expected)
    with ExitStack() as stack:
        src = open_directory(source.parent)
        stack.callback(os.close, src)
        dst = open_directory(target.parent)
        stack.callback(os.close, dst)
        st = os.stat(source.name, dir_fd=src, follow_symlinks=False)
        if [st.st_size, st.st_mtime_ns, st.st_ino] != expected:
            raise ValueError("File changed before move")
        libc = ctypes.CDLL(None, use_errno=True)
        name, flag = (
            ("renameatx_np", 4) if sys.platform == "darwin" else ("renameat2", 1)
        )
        function = getattr(libc, name, None)
        if function is None:
            raise OSError("Atomic exclusive rename is not supported")
        function.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        function.restype = ctypes.c_int
        if (
            function(src, os.fsencode(source.name), dst, os.fsencode(target.name), flag)
            != 0
        ):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(target))


def windows_move(source, target, expected):
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        w.LPCWSTR,
        w.DWORD,
        w.DWORD,
        w.LPVOID,
        w.DWORD,
        w.DWORD,
        w.HANDLE,
    ]
    create.restype = w.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [w.HANDLE]
    info = kernel.GetFileInformationByHandleEx
    info.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    info.restype = w.BOOL
    rename = kernel.SetFileInformationByHandle
    rename.argtypes = info.argtypes
    rename.restype = w.BOOL

    class Attributes(ctypes.Structure):
        _fields_ = [("attributes", w.DWORD), ("tag", w.DWORD)]

    with ExitStack() as stack:

        def handle(path, access):
            h = create(str(path), access, 3, None, 3, 0x02200000, None)
            if h == w.HANDLE(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            stack.callback(close, h)
            attributes = Attributes()
            if not info(h, 9, ctypes.byref(attributes), ctypes.sizeof(attributes)):
                raise ctypes.WinError(ctypes.get_last_error())
            if attributes.attributes & 0x400:
                raise ValueError("Reparse point cannot be moved")
            return h

        # Holding every ancestor without FILE_SHARE_DELETE fixes both parent chains.
        handles = {}
        for path in (source.parent, target.parent):
            for ancestor in reversed((path, *path.parents)):
                if ancestor not in handles:
                    handles[ancestor] = handle(ancestor, 0x80)
        file = handle(source, 0x10080)
        st = source.stat()
        if [st.st_size, st.st_mtime_ns, st.st_ino] != expected:
            raise ValueError("File changed before move")

        class Rename(ctypes.Structure):
            _fields_ = [
                ("flags", w.DWORD),
                ("root", w.HANDLE),
                ("length", w.DWORD),
                ("name", w.WCHAR * (len(target.name.encode("utf-16-le")) // 2 + 1)),
            ]

        value = Rename(
            0, handles[target.parent], len(target.name.encode("utf-16-le")), target.name
        )
        if not rename(file, 3, ctypes.byref(value), ctypes.sizeof(value)):
            raise ctypes.WinError(ctypes.get_last_error())
