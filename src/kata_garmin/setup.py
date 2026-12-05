"""`garmin setup`: this machine's settings, and the two downloads kata-garmin
does not ship.

- **Settings** go in the per-user conf (~/.config/kata-garmin/garmin.conf),
  which every copy on the machine reads when it has no conf of its own: a
  plugin's MCP server, Claude Desktop's, a terminal's.
- **Garmin's FIT SDK** decodes workout and all-day detail. Its license allows
  use but not redistribution, so it is downloaded from PyPI at a pinned
  version and hash; installing it accepts Garmin's FIT Protocol License.
- **vl-convert** draws the charts: one binary, from its GitHub release at a
  pinned version, the archive checked against its published digest.

Both land in the data folder (~/.local/share/kata-garmin), where the CLI looks
for them.
"""

import hashlib
import io
import json
import platform
import shutil
import urllib.request
import zipfile
from pathlib import Path

from . import __version__, config

FIT_SDK_VERSION = "21.223.0"
FIT_SDK_SHA256 = "b954fe9fd535aeed13097e0a6e1a719caadd8d897fd4b175e4f84b45869f9c71"
FIT_LICENSE_URL = "https://developer.garmin.com/fit/download/"

RENDERER_VERSION = "1.9.0"
RENDERERS = {  # (system, machine): (release asset, its sha256)
    ("Darwin", "arm64"): ("vl-convert_osx-arm64.zip",
                          "794a4182f3717a4730eb0dc8c08f290880a6a56c010f7335e32ceda7a1a3178e"),
    ("Darwin", "x86_64"): ("vl-convert_osx-64.zip",
                           "16c3e64b41fa80dbab219efe1eeb88700cf1ae421c566dbf799f17ecf9ea1084"),
    ("Linux", "aarch64"): ("vl-convert_linux-aarch64.zip",
                           "99a5f96436efbb46fa469b88c28c9c9d864c02c283f18c38fd2b730eeb0ea320"),
    ("Linux", "x86_64"): ("vl-convert_linux-64.zip",
                          "f557637a159c7510a1486e1e41a86c3919abd71c18abc0826b499c76c712aa53"),
}

CONF_KEYS = ("store", "timezone", "env_file", "charts_dir", "exports_dir", "renderer", "font_dir")


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": f"kata-garmin/{__version__}"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def _verified(data: bytes, sha256: str, what: str) -> bytes:
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"the {what} download does not match its pinned hash; nothing was installed")
    return data


def _safe_members(zf: zipfile.ZipFile) -> list[str]:
    names = zf.namelist()
    for name in names:
        if name.startswith("/") or ".." in Path(name).parts:
            raise ValueError(f"the archive holds an unsafe path: {name}")
    return names


def write_conf(updates: dict) -> Path:
    """Merges settings into the per-user conf; an empty value removes the key."""
    path = config.user_conf()
    current = config.read_kv_file(path)
    for key, value in updates.items():
        if value is None:
            continue
        if value == "":
            current.pop(key, None)
        else:
            current[key] = str(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# kata-garmin settings for this user, read by every copy without a conf of its own.",
             "# No secrets here: the API key goes in the keychain (garmin auth set)."]
    lines += [f"{k}={current[k]}" for k in CONF_KEYS if k in current]
    lines += [f"{k}={v}" for k, v in current.items() if k not in CONF_KEYS]
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text("\n".join(lines) + "\n")
    tmp.replace(path)
    return path


def install_fit_sdk(dest: Path) -> dict:
    marker = dest / ".fit-sdk-version"
    if marker.is_file() and marker.read_text().strip() == FIT_SDK_VERSION:
        return {"fit_sdk": FIT_SDK_VERSION, "path": str(dest), "result": "already installed"}
    meta = json.loads(_get(f"https://pypi.org/pypi/garmin-fit-sdk/{FIT_SDK_VERSION}/json"))
    url = next(u["url"] for u in meta["urls"] if u["packagetype"] == "bdist_wheel")
    wheel = _verified(_get(url), FIT_SDK_SHA256, "FIT SDK")
    staging = dest.with_name(dest.name + ".new")
    shutil.rmtree(staging, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(wheel)) as zf:
        keep = [n for n in _safe_members(zf) if n.split("/")[0] == "garmin_fit_sdk"
                or n.split("/")[0].startswith("garmin_fit_sdk-")]
        zf.extractall(staging, members=keep)
    (staging / ".fit-sdk-version").write_text(FIT_SDK_VERSION + "\n")
    shutil.rmtree(dest, ignore_errors=True)
    staging.replace(dest)
    return {"fit_sdk": FIT_SDK_VERSION, "path": str(dest), "result": "installed"}


def install_renderer(dest_dir: Path) -> dict:
    key = (platform.system(), platform.machine().lower().replace("amd64", "x86_64"))
    if key not in RENDERERS:
        raise ValueError(f"no pinned vl-convert build for {key[0]} {key[1]}; set renderer= to one you install")
    asset, sha256 = RENDERERS[key]
    binary = dest_dir / "vl-convert"
    marker = dest_dir / ".vl-convert-version"
    if binary.is_file() and marker.is_file() and marker.read_text().strip() == RENDERER_VERSION:
        return {"renderer": RENDERER_VERSION, "path": str(binary), "result": "already installed"}
    data = _verified(_get(f"https://github.com/vega/vl-convert/releases/download/v{RENDERER_VERSION}/{asset}"),
                     sha256, "vl-convert")
    licenses = dest_dir / "vl-convert-licenses"
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = _safe_members(zf)
        program = next((n for n in names if Path(n).name == "vl-convert"), None)
        if program is None:
            raise ValueError("the vl-convert archive holds no vl-convert program")
        tmp = dest_dir / ".vl-convert.tmp"
        tmp.write_bytes(zf.read(program))
        tmp.chmod(0o755)
        tmp.replace(binary)
        shutil.rmtree(licenses, ignore_errors=True)
        for name in names:
            if name != program and not name.endswith("/"):
                target = licenses / Path(name).name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(name))
    marker.write_text(RENDERER_VERSION + "\n")
    return {"renderer": RENDERER_VERSION, "path": str(binary), "result": "installed"}


def run(settings: dict, fit_sdk: bool, accept_fit_license: bool, renderer: bool) -> dict:
    out = {}
    if any(v is not None for v in settings.values()):
        out["conf"] = str(write_conf(settings))
    if fit_sdk:
        if not accept_fit_license:
            raise ValueError("Garmin's FIT SDK may be used but not redistributed, so it is downloaded here and its "
                             f"license applies ({FIT_LICENSE_URL}). Run again with --accept-fit-license to accept it.")
        out["fit_sdk"] = install_fit_sdk(config.data_dir() / "fit-sdk")
    if renderer:
        out["renderer"] = install_renderer(config.data_dir())
    if not out:
        out["conf"] = str(config.user_conf())
        out["settings"] = config.read_kv_file(config.user_conf())
    out["data_dir"] = str(config.data_dir())
    return out
