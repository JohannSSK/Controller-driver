"""Settings profiles as JSON under ~/.config/shanwan-control/profiles/."""
import json
import os
import re
from pathlib import Path

NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9 _-]{0,39}")
# no spaces or newlines, so a profile cannot smuggle in another command
KEY = re.compile(r"[a-z0-9_]+(\.[a-z0-9_+]+)?")
VALUE = re.compile(r"[a-z0-9_:+/,]+")
PER_PAD = (".cx", ".cy")          # drift correction is not part of a profile


def directory():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "shanwan-control" / "profiles"


def _path(name):
    if not NAME.fullmatch(name):
        raise ValueError("Use up to 40 letters, digits, spaces, - or _.")
    return directory() / f"{name}.json"


def names():
    return sorted(p.stem for p in directory().glob("*.json") if NAME.fullmatch(p.stem))


def save(name, settings):
    path = _path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    settings = {k: v for k, v in settings.items() if not k.endswith(PER_PAD)}
    tmp.write_text(json.dumps({"version": 1, "settings": settings}, indent=2) + "\n")
    tmp.replace(path)


def load(name):
    """Return {key: value}. Anything that could break the protocol is refused."""
    data = json.loads(_path(name).read_text())
    settings = data.get("settings") if isinstance(data, dict) else None
    if not isinstance(settings, dict) or not settings:
        raise ValueError("Not a ShanWan Control profile.")
    out = {}
    for key, value in settings.items():
        if not (KEY.fullmatch(str(key)) and VALUE.fullmatch(str(value))):
            raise ValueError(f"Invalid entry in profile: {key!r}")
        out[key] = str(value)
    return out


def delete(name):
    _path(name).unlink(missing_ok=True)
