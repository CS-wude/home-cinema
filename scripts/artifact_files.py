"""Read only regular files below a trusted absolute project root."""

import hashlib
import os
import stat
from pathlib import Path


def read_file(root, relative):
    relative = Path(relative)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError(f"Invalid artifact path {relative}")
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
    for path in sorted(tree.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink {path}")
        if not path.is_dir():
            files[str(path.relative_to(tree))] = read_file(root, path.relative_to(root))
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
            result[str(product.relative_to(root))] = read_file(
                root, product.relative_to(root)
            )
        else:
            files = snapshot(root, product.relative_to(root))
            if "Info.plist" not in files:
                raise ValueError("Incomplete app bundle")
            for name, data in files.items():
                result[str((product / name).relative_to(root))] = data
    return result
