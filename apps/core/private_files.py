import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from shutil import rmtree
from stat import S_ISDIR, S_ISREG

from django.conf import settings


DESCRIPTOR_CLEANUP = (
    hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
    and {os.open, os.stat, os.unlink} <= os.supports_dir_fd
    and os.stat in os.supports_follow_symlinks and rmtree.avoids_symlink_attacks
)


def private_directory(path):
    root = settings.STORAGE_PRIVATE_ROOT
    relative = path.relative_to(root)
    root.parent.mkdir(parents=True, exist_ok=True)
    directory = root
    ensure_directory(directory)
    for part in relative.parts:
        directory /= part
        ensure_directory(directory)


def ensure_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink():
        raise OSError("Private directory must not be a symbolic link.")
    path.chmod(0o700)


def open_private(path, mode="xb"):
    def opener(name, flags):
        fd = os.open(name, flags | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            os.close(fd)
            raise
        return fd

    return open(path, mode, opener=opener)


def artifact_path(relative, directory):
    path = Path(relative)
    if not path.name or path.anchor or ".." in path.parts or path.parent != directory:
        raise ValueError("Invalid private artifact path.")
    return settings.STORAGE_PRIVATE_ROOT / path


@contextmanager
def artifact_parent(relative, directory):
    path = artifact_path(relative, directory)
    root = settings.STORAGE_PRIVATE_ROOT
    # The deployment directory is trusted. Open both storage and private below it.
    anchor = root.parent.parent.resolve(strict=True)
    parts = (*root.relative_to(root.parent.parent).parts, *directory.parts)
    if DESCRIPTOR_CLEANUP:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        with ExitStack() as opened:
            parent = os.open(anchor, flags)
            opened.callback(os.close, parent)
            for part in parts:
                parent = os.open(part, flags, dir_fd=parent)
                opened.callback(os.close, parent)
            yield path.name, parent
    else:
        parent = anchor
        for part in parts:
            parent /= part
            if not S_ISDIR(parent.lstat().st_mode) or parent.is_junction():
                raise OSError("Invalid private artifact directory.")
        yield parent / path.name, None


def remove_artifact(relative, directory, *, older_than=None):
    if not relative:
        return False
    try:
        with artifact_parent(relative, directory) as (name, parent):
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if older_than is not None and (not S_ISREG(info.st_mode) or info.st_mtime >= older_than):
                return False
            os.unlink(name, dir_fd=parent)
    except FileNotFoundError:
        return False
    return True


def remove_workspace(relative, directory):
    try:
        with artifact_parent(relative, directory) as (name, parent):
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if not S_ISDIR(info.st_mode) or (parent is None and name.is_junction()):
                raise OSError("Invalid private workspace directory.")
            rmtree(name, dir_fd=parent)
    except FileNotFoundError:
        pass
