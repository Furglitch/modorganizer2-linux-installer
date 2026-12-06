from collections.abc import Iterable
from pathlib import Path

import vdf
from loguru import logger

from shared.proton import compat_tool_name, parse_compat_tool_vdf, steam_app_name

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


def _system_compat_paths() -> list[Path]:
    return [
        Path("~/.steam/root/compatibilitytools.d").expanduser(),
        Path("~/.local/share/Steam/compatibilitytools.d").expanduser(),
        Path("/usr/share/steam/compatibilitytools.d"),
        Path("/usr/local/share/steam/compatibilitytools.d"),
    ]


def _collect_compat_dirs(libraries: list[Path]) -> list[Path]:
    raw_dirs = [
        *(library_path / "compatibilitytools.d" for library_path in libraries),
        *_system_compat_paths(),
    ]
    compat_dirs: list[Path] = []
    seen: set[Path] = set()
    for compat_dir in raw_dirs:
        if not compat_dir.is_dir():
            continue
        try:
            key = compat_dir.resolve()
        except OSError:
            key = compat_dir
        if key not in seen:
            seen.add(key)
            compat_dirs.append(compat_dir)
    return compat_dirs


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

    library_list = list(libraries)

    # Check official Steam Proton installations across all libraries first so a
    # compatibilitytools.d directory in an earlier library cannot shadow them.
    for library_path in library_list:
        # Typical Proton installed under <steam_root>/steamapps/common/<Proton Name>
        proton_path = library_path / "steamapps" / "common" / proton_version
        if looks_like_proton(proton_path):
            return proton_path

    compat_dirs = _collect_compat_dirs(library_list)
    for base in compat_dirs:
        compat_path = base / proton_version
        if looks_like_proton(compat_path):
            if compat_tool_name(compat_path) is not None:
                return compat_path
            logger.warning(
                f'Skipping "{compat_path}": missing or invalid compatibilitytool.vdf'
            )

    # Fallback: match against Steam app names in steamapps/common/* (e.g.
    # "Proton Experimental" -> "Proton - Experimental").
    for library_path in library_list:
        common_dir = library_path / "steamapps" / "common"
        if not common_dir.is_dir():
            continue
        try:
            entries = sorted(common_dir.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir() or not looks_like_proton(entry):
                continue
            if steam_app_name(entry) == proton_version:
                return entry

    # Fallback: match against internal compatibility tool names declared in
    # compatibilitytools.d VDF manifests.
    for base in compat_dirs:
        try:
            vdf_files = sorted(base.glob("*/compatibilitytool.vdf")) + sorted(
                base.glob("*.vdf")
            )
        except OSError:
            continue
        for vdf_path in vdf_files:
            parsed = parse_compat_tool_vdf(vdf_path, base)
            if not parsed:
                continue
            internal_name, install_path = parsed
            if internal_name == proton_version and looks_like_proton(install_path):
                return install_path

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
