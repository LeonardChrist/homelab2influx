"""Settings from environment variables, optionally seeded from a .env file."""
import os


def load_dotenv(path):
    """Load KEY=VALUE lines from a .env file. Existing env vars win."""
    if not path or not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


class Settings:
    """Thin wrapper over os.environ with typed getters."""

    def __init__(self, dotenv=None):
        load_dotenv(dotenv)

    def get(self, key, default=""):
        v = os.environ.get(key, default)
        return "" if v is None else v

    def getint(self, key, default=0):
        try:
            return int(os.environ.get(key, str(default)))
        except (TypeError, ValueError):
            return default

    def getfloat(self, key, default=0.0):
        try:
            return float(os.environ.get(key, str(default)))
        except (TypeError, ValueError):
            return default

    def getbool(self, key, default=False):
        v = str(os.environ.get(key, str(default))).strip().lower()
        return v in ("1", "yes", "true", "on")
