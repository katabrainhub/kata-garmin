"""kata-garmin: a local store of your Garmin data, and the commands agents use to read it."""

__version__ = "0.11.0"


def build() -> str:
    """Where this copy came from: the commit and date build.sh stamped, or the source tree."""
    try:
        from ._build import BUILT, COMMIT
    except ImportError:
        return "from source"
    return f"{COMMIT}, built {BUILT}"
