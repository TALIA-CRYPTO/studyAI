"""Keep the Vercel build manifest flat, pinned and migration tooling available."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def _pins(path):
    return [line.strip() for line in (ROOT / path).read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def test_vercel_flat_manifest_matches_runtime_locks():
    pins = _pins("requirements.txt")
    assert pins == _pins("requirements.lock.txt") + _pins("requirements-vercel.lock.txt")
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+!-]+", pin) for pin in pins)
    names = [re.sub(r"[-_.]+", "-", pin.split("==", 1)[0]).lower() for pin in pins]
    assert len(names) == len(set(names))


def test_one_time_initializer_included_in_vercel_build():
    patterns = _pins(".vercelignore")
    assert "scripts/" not in patterns
    assert patterns.index("scripts/*") < patterns.index("!scripts/init_vercel_db.py")
    assert (ROOT / "scripts/init_vercel_db.py").is_file()
    for required in ("data/", "upload/", ".env", ".env.*", "tests/", ".git/", "*.db"):
        assert required in patterns
