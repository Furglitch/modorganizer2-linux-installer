#!/usr/bin/env python3

"""Simplified ModOrganizer.ini configuration management."""

import configparser
from pathlib import Path

from loguru import logger

launchers: dict[str, str] = {
    "steam": "Steam",
    "gog": "GOG",
    "epic": "Epic Games",
}


def normalize_path(path: str | Path) -> str:
    """
    Convert a path to Wine-style Z:\\ Windows path format for INI storage.

    Parameters:
    -----------
    path : str | Path
        Path to convert (POSIX or Windows-style)

    Returns:
    --------
    str
        Windows-style Z:\\ path with escaped backslashes for INI storage
    """
    s = str(path).replace("/", "\\")

    if not (len(s) > 1 and s[1] == ":"):
        s = "Z:\\" + s.lstrip("\\")

    return s.replace("\\", "\\\\")


ROOTBUILDER_DEFAULT_EXCLUSIONS: list[str] = [
    "Saves",
    "Morrowind.ini",
    "Data",
    "Data Files",
]


def add_rootbuilder_exclusion(config: configparser.RawConfigParser, entry: str) -> None:
    """
    Ensure an entry is present in Root Builder's exclusions list.

    Parameters:
    -----------
    config : configparser.RawConfigParser
        Parsed ModOrganizer.ini.
    entry : str
        File or folder name to exclude from Root Builder processing.
    """
    key = "RootBuilder\\exclusions"
    if "Plugins" not in config:
        config.add_section("Plugins")

    raw = config.get("Plugins", key, fallback=None)
    if raw is None:
        entries = list(ROOTBUILDER_DEFAULT_EXCLUSIONS)
    else:
        entries = [e for e in raw.strip().strip('"').split(",") if e]

    if entry.lower() in (e.lower() for e in entries):
        return

    entries.append(entry)
    config.set("Plugins", key, f'"{",".join(entries)}"')
    logger.debug(f"Added {entry} to Root Builder exclusions")


def update_mo2_ini(
    mo2_instance_path: Path,
    game_executable: str | None = None,
    launcher_args: list[str] | None = None,
    theme_stylesheet: str | None = None,
    game_name: str | None = None,
    game_path: str | None = None,
    launcher_type: str | None = None,
    first_start: bool | None = None,
) -> bool:
    """
    Update ModOrganizer.ini with launcher arguments and general game metadata.

    Creates or updates the customExecutables section to include launcher arguments
    that games need (like Epic auth tokens), and the General section with game
    metadata (display name, install path, launcher edition). If the INI doesn't
    exist, creates it.

    Parameters:
    -----------
    mo2_instance_path : Path
        Path to the MO2 instance directory
    game_executable : str, optional
        Full path to the game executable.
    launcher_args : list[str], optional
        List of arguments from the launcher to pass to the game.
    theme_stylesheet : str, optional
        Theme stylesheet filename to store in the Settings section.
    game_name : str, optional
        Display name of the game (e.g. "Enderal: Forgotten Stories - Special Edition").
    game_path : str, optional
        Game install path in Wine/Windows format with escaped backslashes
        (e.g. "S:\\\\steamapps\\\\common\\\\Enderal Special Edition").
    launcher_type : str, optional
        The launcher/storefront type, e.g. "Steam", "GOG", or "Epic Games".
    first_start : bool, optional
        Value for General\\first_start. False stops MO2 from offering its
        first-launch tutorial (also sets Settings\\category_mappings=false to
        suppress the category-mapping prompt). Left untouched when None.

    Returns:
    --------
    bool
        True if successful, False otherwise
    """
    ini_path = mo2_instance_path / "ModOrganizer.ini"
    args_string = " ".join(launcher_args or [])

    logger.debug(f"Updating {ini_path} with args: {args_string}")

    config = configparser.RawConfigParser()
    config.optionxform = str

    if ini_path.exists():
        try:
            config.read(ini_path, encoding="utf-8")
            logger.debug(f"Successfully read existing INI: {ini_path}")
        except Exception:
            logger.exception(f"Failed to read existing INI: {ini_path}")
    else:
        logger.debug(f"INI file does not exist, will create new: {ini_path}")

    # --- [General] section ---
    if "General" not in config:
        config.add_section("General")

    if game_name is not None:
        config.set("General", "gameName", game_name)
    if game_path is not None:
        config.set("General", "gamePath", game_path)
    if launcher_type is not None:
        config.set("General", "game_edition", launcher_type)
    if first_start is not None:
        config.set("General", "first_start", str(first_start).lower())
        if not first_start:
            if "Settings" not in config:
                config.add_section("Settings")
            config.set("Settings", "category_mappings", "false")

    # --- [customExecutables] section ---
    if "customExecutables" not in config:
        config.add_section("customExecutables")
        config.set("customExecutables", "size", "0")

    # --- [Settings] section ---
    if "Settings" not in config:
        config.add_section("Settings")

    if theme_stylesheet:
        config.set("Settings", "style", theme_stylesheet)
        logger.debug(f"Set theme stylesheet to: {theme_stylesheet}")

    # --- [Plugins] section ---
    if (mo2_instance_path / "plugins" / "rootbuilder").is_dir():
        add_rootbuilder_exclusion(config, "mo2-redirector.exe")

    section = config["customExecutables"]
    size = int(section.get("size", 0))

    exe_name = Path(game_executable).name if game_executable else None
    updated = False

    if exe_name and game_executable:
        for i in range(1, size + 1):
            binary = section.get(f"{i}\\binary", "")
            if Path(binary.replace("\\\\", "\\")).name.lower() == exe_name.lower():
                logger.info(f"Updating existing executable #{i}")
                section[f"{i}\\arguments"] = args_string
                section[f"{i}\\binary"] = normalize_path(game_executable)
                updated = True
                break

    if game_executable and not updated:
        new_idx = size + 1
        logger.info(f"Adding new executable entry #{new_idx}")
        section[f"{new_idx}\\arguments"] = args_string
        section[f"{new_idx}\\binary"] = normalize_path(game_executable)
        section[f"{new_idx}\\title"] = Path(game_executable).stem
        section[f"{new_idx}\\toolbar"] = "false"
        section[f"{new_idx}\\ownicon"] = "true"
        section[f"{new_idx}\\hide"] = "false"
        section[f"{new_idx}\\steamAppID"] = ""
        section["size"] = str(new_idx)

    try:
        with open(ini_path, "w", encoding="utf-8") as f:
            config.write(f, space_around_delimiters=False)
        logger.success("Updated ModOrganizer.ini")
        return True
    except Exception:
        logger.exception("Failed to write INI")
        return False
