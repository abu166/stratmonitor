import os


def load_env(path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.strip().removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if not separator or not key.isidentifier():
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def flag(key, default=False):
    return os.getenv(key, str(default)).lower() in {"1", "true", "yes", "on"}


def items(key, default=""):
    return [item.strip() for item in os.getenv(key, default).split(",") if item.strip()]
