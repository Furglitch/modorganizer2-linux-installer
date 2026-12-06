from pathlib import Path

import vdf
from loguru import logger


def _resolve_path(path: Path) -> Path:
    try:
        return path.expanduser().resolve()
    except OSError:
        return path.expanduser()


def parse_compat_tool_vdf(
    vdf_path: Path, compat_tool_dir: Path
) -> tuple[str, Path] | None:
    """
    Parse a Steam custom compatibility tool VDF manifest.

    Mirrors ``protontricks.steam.get_custom_compat_tool_installations_in_dir``:
    traverses ``compatibilitytools`` -> ``compat_tools`` case-insensitively
    while preserving the original case of the first internal tool key, requires
    ``from_oslist == "windows"`` and ``to_oslist == "linux"``, and resolves
    ``install_path``.
    """
    if not vdf_path.is_file():
        return None

    try:
        with open(vdf_path, encoding="utf-8", errors="replace") as fp:
            vdf_data = vdf.load(fp)
    except Exception:
        logger.trace(f"Could not parse {vdf_path}")
        return None

    if not isinstance(vdf_data, dict) or not vdf_data:
        return None

    top = {k.lower(): v for k, v in vdf_data.items()}
    compat_root = top.get("compatibilitytools")
    if not isinstance(compat_root, dict):
        return None

    sections = {k.lower(): v for k, v in compat_root.items()}
    compat_tools = sections.get("compat_tools")
    if not isinstance(compat_tools, dict) or not compat_tools:
        return None

    internal_name = next(iter(compat_tools))
    tool_info = compat_tools[internal_name]
    if not internal_name or not isinstance(tool_info, dict):
        return None

    tool_info_lower = {k.lower(): v for k, v in tool_info.items()}
    install_path_name = tool_info_lower.get("install_path")
    from_oslist = tool_info_lower.get("from_oslist")
    to_oslist = tool_info_lower.get("to_oslist")

    if from_oslist != "windows" or to_oslist != "linux":
        return None

    if not isinstance(install_path_name, str) or not install_path_name:
        return None

    if install_path_name == ".":
        install_path = vdf_path.parent
    elif Path(install_path_name).is_absolute():
        install_path = Path(install_path_name)
    else:
        install_path = compat_tool_dir / install_path_name

    return internal_name, install_path


def compat_tool_name(proton_path: Path) -> str | None:
    """
    Determine Steam's internal compatibility tool name for a custom Proton path.

    Checks ``<proton_path>/compatibilitytool.vdf`` first and falls back to
    sibling ``*.vdf`` manifests in ``proton_path.parent``.
    """
    proton_path = Path(proton_path).expanduser()
    target = _resolve_path(proton_path)
    compat_dir = proton_path.parent

    candidates: list[tuple[Path, Path]] = []
    inner_vdf = proton_path / "compatibilitytool.vdf"
    if inner_vdf.is_file():
        candidates.append((inner_vdf, compat_dir))

    if compat_dir.is_dir():
        for vdf_path in sorted(compat_dir.glob("*.vdf")):
            candidates.append((vdf_path, compat_dir))

    if target.parent != compat_dir and target.parent.is_dir():
        for vdf_path in sorted(target.parent.glob("*.vdf")):
            candidates.append((vdf_path, target.parent))

    seen: set[Path] = set()
    for vdf_path, vdf_compat_dir in candidates:
        resolved_vdf = _resolve_path(vdf_path)
        if resolved_vdf in seen:
            continue
        seen.add(resolved_vdf)

        parsed = parse_compat_tool_vdf(vdf_path, vdf_compat_dir)
        if not parsed:
            continue
        internal_name, install_path = parsed
        if _resolve_path(install_path) == target:
            return internal_name

    return None


def _steamapps_app_name(proton_path: Path) -> str | None:
    steamapps = proton_path.parent.parent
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


def steam_app_name(proton_path: Path) -> str | None:
    """
    Determine Steam's app or compatibility tool name for the targeted Proton path.

    Protontricks matches the Steam app name (for ``steamapps/common`` installs)
    or the ``compatibilitytool.vdf`` internal key (for custom compatibility
    tools) rather than the directory name.
    """
    proton_path = Path(proton_path).expanduser()
    common = proton_path.parent
    steamapps = common.parent
    if common.name == "common" and steamapps.name == "steamapps":
        return _steamapps_app_name(proton_path)

    resolved = _resolve_path(proton_path)
    if resolved != proton_path:
        res_common = resolved.parent
        res_steamapps = res_common.parent
        if res_common.name == "common" and res_steamapps.name == "steamapps":
            return _steamapps_app_name(resolved)

    return compat_tool_name(proton_path)
