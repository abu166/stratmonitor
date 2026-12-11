import os
from pathlib import Path

from django.conf import settings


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
    root = settings.STORAGE_PRIVATE_ROOT.resolve()
    path = Path(relative)
    if (path.is_absolute() or ".." in path.parts or path.parent != directory
            or (root / directory).resolve() != root / directory):
        raise ValueError("Invalid private artifact path.")
    return root / path


def remove_artifact(relative, directory):
    if relative:
        # Unlink the artifact itself without following any file symlink.
        artifact_path(relative, directory).unlink(missing_ok=True)
