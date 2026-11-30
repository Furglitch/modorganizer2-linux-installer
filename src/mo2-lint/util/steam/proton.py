from collections.abc import Iterable
from pathlib import Path

import vdf
from loguru import logger

# Check these files exist when searching for a Proton version
# NOTE: Consider adding other files required by protonttricks such as files/bin/wine
proton_files = {"proton", "toolmanifest.vdf"}


def looks_like_proton(proton_path: Path) -> bool:
    try:
        return all(proton_path.joinpath(name).exists() for name in proton_files)
    except Exception:
        logger.exception(
            f'Could not check if "{proton_path}" contains a Proton installation'
        )
        return False


def find_proton(libraries: Iterable[Path], proton_version: str) -> Path | None:
    try:
        candidate = Path(proton_version).expanduser()
        if candidate.is_absolute():
            if looks_like_proton(candidate):
                return candidate.resolve()
            logger.warning(f'"{candidate}" does not look like a Proton installation')
            return None
    except Exception:
        logger.exception(f'Could not check Proton path "{proton_version}"')

    for library_path in libraries:
        # Typical Proton installed under <steam_root>/steamapps/common/<Proton Name>
        proton_path = library_path / "steamapps" / "common" / proton_version
        if looks_like_proton(proton_path):
            return proton_path

        compat_path = library_path / "compatibilitytools.d" / proton_version
        if looks_like_proton(compat_path):
            return compat_path

    system_compat_paths = [
        Path("~/.steam/root/compatibilitytools.d").expanduser(),
        Path("~/.local/share/Steam/compatibilitytools.d").expanduser(),
        Path("/usr/share/steam/compatibilitytools.d"),
        Path("/usr/local/share/steam/compatibilitytools.d"),
    ]
    for base in system_compat_paths:
        proton_path = base / proton_version
        if looks_like_proton(proton_path):
            return proton_path

    return None


def steam_app_name(proton_path: Path) -> str | None:
    """
    Determines Steam's app name for the targeted Proton version.

    Protontricks matches the app name rather than the directory name

    Returns
    -------
    Optional[str]
        Steam app name, None if app or manifest not found.
    """

    common = proton_path.parent
    steamapps = common.parent
    if common.name != "common" or steamapps.name != "steamapps":
        return None

    for manifest_path in sorted(steamapps.glob("appmanifest_*.acf")):
        try:
            with open(manifest_path, encoding="utf-8", errors="replace") as fp:
                app_state = vdf.load(fp).get("AppState", {})
        except Exception:
            logger.trace(f"Could not parse {manifest_path}")
            continue

        if app_state.get("installdir") == proton_path.name:
            return app_state.get("name") or None

    return None


def read_require_tool_appid(proton_path: Path) -> str | None:
    try:
        with open(proton_path / "toolmanifest.vdf") as fp:
            manifest = vdf.load(fp)
    except Exception:
        logger.exception(
            "Could not parse toolmanifest.vdf to get the required_tool_version"
        )
        return None

    return manifest.get("manifest", {}).get("require_tool_appid", None)
