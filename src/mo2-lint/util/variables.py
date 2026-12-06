#!/usr/bin/env python3

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import yaml
from loguru import logger
from tomlkit import document, dumps, parse, table
from util.internal_file import internal_file


@dataclass
class Input:
    """
    Stores command-line parameters

    Parameters
    -----------
    game : str
        Identifier for the game to set up MO2 for.
    directory: Path
        Path to the MO2 installation directory.
    game_info_path: Path, optional
        Path to custom game_info YAML file.
    log_level: str, optional
        Terminal log level.
    script_extender: bool, optional
        Whether to install a script extender.
    theme: str, optional
        Included MO2 theme slug to apply during installation.
    plugins: Tuple[str, ...], optional
        Plugin identifiers to install.

    Raises
    -------
    ValueError
        If required parameters [game, directory] are not provided
    """

    game: str = None
    directory: Path = None
    game_info_path: Path | None = None
    log_level: str | None = "INFO"
    script_extender: bool | None = None
    theme: str | None = None
    plugins: tuple[str, ...] | None = field(default_factory=tuple)
    mo2_archive: Path | None = None
    mo2_checksum: str | None = None

    def __post_init__(self):
        if not self.game:
            logger.critical(
                "variables.Input: 'game' parameter is required but was not provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)
        if not self.directory:
            logger.critical(
                "variables.Input: 'directory' is required. Set install_directory in settings.toml or pass a directory to the install command."
            )
            logger.critical(
                "This is expected when neither source provides a directory. Please set one of them and try again."
            )
            raise SystemExit(1)


input_params: Input = None
unattended: bool = False


@dataclass
class GameSettings:
    script_extender_version: str | None = None


@dataclass
class InstallerSettings:
    root_folder: Path | None = None
    launcher: str | None = None
    theme: str | None = None
    plugins: tuple[str, ...] = field(default_factory=tuple)
    skip_tutorial: bool = False
    folder_name: str | None = None
    check_updates: bool = True
    refresh_configs: bool = True
    log_level: str | None = None
    games: dict[str, GameSettings] = field(default_factory=dict)


settings: InstallerSettings | None = None
settings_path = Path("~/.config/mo2-lint/settings.toml").expanduser()
settings_path = Path("~/.config/mo2-lint/settings.toml").expanduser()


def set_parameters(args: Input | dict):
    """
    Stores the command-line arguments for the application.

    Parameters
    -----------
    args : Input | dict
        Command-line arguments. See Input class for keys.
    """
    global input_params
    logger.debug(f"Setting input parameters: {args}")
    if isinstance(args, dict):
        input_params = Input(**args)
    elif isinstance(args, Input):
        input_params = args


def load_settings(path: Path | None = None):
    """
    Loads settings from ~/.config/mo2-lint/settings.toml.

    Parameters
    -----------
    path : Path, optional
        Path to the settings TOML file. If not provided, defaults to ~/.config/mo2-lint/settings.toml.
    """

    global settings, settings_path
    if not path:
        path = settings_path
    else:
        path = path.expanduser()

    settings_path = path

    if not path.exists():
        logger.warning(f"Settings TOML file not found at {path}. Using empty settings.")
        settings = InstallerSettings()
        return

    logger.debug(f"Loading settings from {path}")
    with open(path, "rb") as file:
        toml_data = tomllib.load(file)
    logger.trace(f"Parsed settings TOML: {toml_data}")

    installer = toml_data.get("installer", {}) or {}
    instance = toml_data.get("instance", {}) or {}
    folders = instance.get("folders", {}) or {}
    root_folder = folders.get("root_folder") or installer.get("install_directory")
    launcher = instance.get("launcher") or installer.get("launcher") or None
    theme = instance.get("theme") or installer.get("themes") or None
    plugins = tuple(instance.get("plugins") or installer.get("plugins") or ())
    folder_name = folders.get("folder_name") or None
    games = {
        key: GameSettings(script_extender_version=value.get("script_extender_version"))
        for key, value in (toml_data.get("games", {}) or {}).items()
        if isinstance(value, dict)
    }
    settings = InstallerSettings(
        root_folder=Path(root_folder).expanduser() if root_folder else None,
        launcher=launcher,
        theme=theme,
        plugins=plugins,
        skip_tutorial=bool(instance.get("skip_tutorial", False)),
        folder_name=folder_name,
        check_updates=installer.get("check_updates", True),
        refresh_configs=installer.get("refresh_configs", True),
        log_level=installer.get("log_level") or None,
        games=games,
    )
    logger.trace(f"Loaded settings: {settings}")


def save_settings(path: Path | None = None):
    """Persist installer settings while preserving unrelated TOML content."""
    path = path.expanduser() if path else settings_path
    if path.exists():
        config = parse(path.read_text(encoding="utf-8"))
    else:
        config = document()

    installer = config.setdefault("installer", table())
    installer["log_level"] = settings.log_level or "info"
    installer["check_updates"] = settings.check_updates
    installer["refresh_configs"] = settings.refresh_configs

    instance = config.setdefault("instance", table())
    instance["launcher"] = settings.launcher or ""
    instance["theme"] = settings.theme or ""
    instance["plugins"] = list(settings.plugins)
    instance["skip_tutorial"] = settings.skip_tutorial

    folders = instance.setdefault("folders", table())
    folders["root_folder"] = str(settings.root_folder) if settings.root_folder else ""
    folders["folder_name"] = settings.folder_name or ""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(config), encoding="utf-8")


@dataclass
class DownloadData:
    """
        Stores download information for a ScriptExtender.

        Parameters
        -----------
        checksum : str, optional
            SHA-256 checksum of the file. Can be provided here or within direct/nexus data, but not both.

        direct : str | dict[str, str], optional
            Direct download URL or dictionary with 'url' and optional 'checksum' keys.\n
            Must be provided if nexus data is not provided.\n
            `direct: "http://example.com/file.7z"`\n
            OR
            ```yaml
    direct:
      url: "http://example.com/file.7z"
      checksum: "optional-checksum"
            ```

        nexus : dict, optional
            Dictionary with 'mod' and 'file' keys, and optional 'checksum' key.\n
            Must be provided if direct data is not provided.\n
            ```yaml
    nexus:
      mod: 1234
      file: 567890
      checksum: "optional-checksum"
            ```

        Raises
        -------
        ValueError
            If:
                - Neither direct nor nexus data is provided
                - Only one of mod/file IDs is provided for nexus data
    """

    checksum: str | None = None
    direct: str | dict[str, str] | None = None
    nexus: dict[str, int | str] | None = None

    @classmethod
    def from_dict(cls, data: "dict[str, any] | DownloadData") -> "DownloadData":
        if isinstance(data, cls):
            return data
        return cls(
            checksum=data.get("checksum") or None,
            direct=data.get("direct") or None,
            nexus=data.get("nexus") or None,
        )

    def __post_init__(self):
        if not (self.direct or self.nexus):
            logger.critical(
                "DownloadData: Either 'direct' or 'nexus' data must be provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)

        if self.nexus and not ("mod" in self.nexus and "file" in self.nexus):
            logger.critical(
                "DownloadData: Both 'mod' and 'file' IDs must be provided for nexus data."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)

        nexus_checksum = self.nexus and "checksum" in self.nexus
        direct_checksum = (
            self.direct and isinstance(self.direct, dict) and "checksum" in self.direct
        )
        if self.checksum and (direct_checksum or nexus_checksum):
            logger.critical(
                "DownloadData: Checksum provided both at top level and within direct/nexus data."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)


@dataclass
class FileWhitelist:
    """
    Stores file paths that should be included when installing a resource.

    Parameters
    -----------
    subdirectory: str, optional
        Subdirectory within the resource archive that the file paths are relative to.
    paths: Tuple[str, ...], optional
        File paths to include, relative to the specified subdirectory.
    Must contain one or both.
    """

    subdirectory: str | None = None
    paths: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_dict(cls, data: "dict[str, any] | FileWhitelist") -> "FileWhitelist":
        if isinstance(data, cls):
            return data
        return cls(
            subdirectory=data.get("subdirectory") or None,
            paths=tuple(data.get("paths") or ()),
        )

    def __post_init__(self):
        if not (self.paths or self.subdirectory):
            logger.critical(
                "FileWhitelist: Either 'paths' or 'subdirectory' must be provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)


@dataclass
class ScriptExtender:
    """
    Stores information about a specific script extender version.

    Parameters
    -----------
    version : str
        Version of the script extender.
    runtime : str | dict[str, str | List[str]], optional
        Target game runtime version required for this script extender. Can be a string ('unknown' or 'any') or a dictionary mapping launcher identifiers to runtime versions.
    download : DownloadData
        Download information for the script extender.
    file_whitelist : FileWhitelist, optional
        File paths that should be included when installing the script extender. If not provided, all files will be installed.

    Raises
    -------
    ValueError
        If required parameters [version, download] are not provided
    """

    version: str = None
    runtime: str | dict[str, str | list[str]] = None
    download: DownloadData = None
    file_whitelist: FileWhitelist | None = None

    @classmethod
    def from_dict(cls, data: "dict[str, any] | ScriptExtender") -> "ScriptExtender":
        if isinstance(data, cls):
            return data
        return cls(
            version=data.get("version"),
            runtime=data.get("runtime"),
            download=DownloadData.from_dict(data.get("download")),
            file_whitelist=FileWhitelist.from_dict(data.get("file_whitelist"))
            if "file_whitelist" in data
            else None,
        )

    def __post_init__(self):
        if not self.version:
            logger.critical(
                "ScriptExtender: 'version' parameter is required but was not provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)
        if not self.download:
            logger.critical(
                "ScriptExtender: 'download' parameter is required but was not provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)
        if isinstance(self.runtime, dict):
            for launcher, version in self.runtime.items():
                if not isinstance(version, list):
                    logger.critical(
                        f"ScriptExtender: Runtime version for launcher '{launcher}' must be a list if runtime is provided as a dictionary."
                    )
                    logger.critical(
                        "This should not happen. Please report this to the developer."
                    )
                    raise SystemExit(1)


@dataclass
class LauncherIDs:
    """
    Stores launcher-specific IDs for a game.

    Parameters
    -----------
    steam : int, optional
        Steam app ID for the game.
    gog : int, optional
        GOG ID for the game.
    epic : str, optional
        Epic Games Store ID for the game.

    Raises
    -------
    ValueError
        If none of the parameters [steam, gog, epic] are provided
    """

    steam: int | None = None
    gog: int | None = None
    epic: str | None = None

    @classmethod
    def from_dict(cls, data: "dict | LauncherIDs") -> "LauncherIDs":
        if isinstance(data, cls):
            return data
        return cls(
            steam=data.get("steam") or None,
            gog=data.get("gog") or None,
            epic=data.get("epic") or None,
        )

    @classmethod
    def to_dict(cls, data: "LauncherIDs") -> dict[str, any]:
        return {
            "steam": data.steam,
            "gog": data.gog,
            "epic": data.epic,
        }

    def __post_init__(self):
        if not (self.steam or self.gog or self.epic):
            logger.critical(
                "LauncherIDs: At least one of 'steam', 'gog', or 'epic' parameters must be provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)


@dataclass
class ProtonWrapper:
    """
    Additional parameters required to setup the Steam Proton wrapper before MO2 can be installed, and to launch protontricks.

    Parameters
    -----------
    tool_id : int
        The Steam compatibility tool ID for the Proton wrapper.
    tool_path : Path
        Where the compatibility tool is installed.
    proton_version : str
        Which Proton version the compatibility tool uses.
    proton_path : Path
        Where Proton is installed for the Proton version at the time the compatibility tool was installed.
        Steam can move Proton after the compatibility tool was installed.
    pinned : bool
        True if the Proton version should be considered to be pinned (for example if the user specified the specific Proton version to use when installing). Pinned Proton versions should not be automatically updated to the current default Proton version when updating MO2.
    """

    tool_id: str
    tool_path: Path
    proton_version: str
    proton_path: Path
    pinned: bool

    @classmethod
    def from_dict(cls, data: "ProtonWrapper | dict | None") -> "ProtonWrapper | None":
        if data is None:
            return None
        if isinstance(data, cls):
            return data

        tool_path = data.get("tool_path")
        if tool_path is not None:
            tool_path = Path(tool_path)

        proton_path = data.get("proton_path")
        if proton_path is not None:
            proton_path = Path(proton_path)

        return cls(
            tool_id=data.get("tool_id"),
            tool_path=tool_path,
            proton_version=data.get("proton_version"),
            proton_path=proton_path,
            pinned=bool(data.get("pinned", False)),
        )

    @classmethod
    def to_dict(cls, data: "ProtonWrapper | None") -> dict[str, any] | None:
        if data is None:
            return None

        return {
            "tool_id": data.tool_id,
            "tool_path": data.tool_path,
            "proton_version": data.proton_version,
            "proton_path": data.proton_path,
            "pinned": data.pinned,
        }

    def __post_init__(self):
        bug = False
        required = [
            "tool_id",
            "tool_path",
            "proton_version",
            "proton_path",
            "pinned",
        ]

        for name in required:
            if getattr(self, name, None) is None:
                logger.critical(
                    f"ProtonWrapper: '{name}' parameter is required but not provided."
                )

        if bug:
            # Only show this once at the end, instead once per missing field
            logger.critical(
                "This should not happen. Please report this to the developer."
            )


@dataclass
class GameInfo:
    """
    Stores data from the game_info.yml file.

    Parameters
    -----------
    parent: str, optional
        Key identifier for the parent GameInfo entry, if any.
    display_name : str
        Display name of the game, for use in logs and messages.
    nexus_slug : str
        Nexus Mods ID for the game.
    launcher_ids : LauncherIDs
        Contains launcher-specific IDs for the game.
    subdirectory : str | dict[str, str], optional
        Root directory for the game, relative to Steam library folder.
    executable : str | dict[str, str], optional
        Game executable filename.
    tricks : Tuple[str, ...], optional
        List of tricks to apply for the game.
    launch_options : dict[str, AppInfo], optional
        Dictionary of launch options for the game, keyed by option name.
    script_extenders : ScriptExtenders, optional
        Contains information about script extenders for the game.
    workarounds: List[bool | dict], optional
        List of workarounds to apply for the game.

    Raises
    -------
    ValueError
        If required parameters [display_name, nexus_slug, launcher_ids] are not provided
    """

    parent: str | None = None
    display_name: str | None = None
    nexus_slug: str | None = None
    launcher_ids: LauncherIDs | None = None
    subdirectory: str | dict[str, str] | None = None
    executable: str | dict[str, str] | None = None
    tricks: tuple[str, ...] | None = field(default_factory=tuple)
    launch_options: dict[str, ProtonWrapper] | None = field(default_factory=dict)
    script_extenders: list[ScriptExtender] | None = field(default_factory=list)
    workarounds: dict | None = field(default_factory=dict)
    plugins: tuple[str, ...] | None = field(default_factory=tuple)
    proton_executable: str | dict[str, str] | None = None

    @classmethod
    def from_dict(cls, data: "dict[str, any] | GameInfo") -> "GameInfo":
        if isinstance(data, cls):
            return data
        return cls(
            parent=data.get("parent") or None,
            display_name=data.get("display_name") or None,
            nexus_slug=data.get("nexus_slug") or None,
            launcher_ids=LauncherIDs.from_dict(data.get("launcher_ids"))
            if data.get("launcher_ids")
            else None,
            subdirectory=data.get("subdirectory") or None,
            executable=data.get("executable") or None,
            tricks=tuple(data.get("tricks") or ()),
            launch_options=data.get("launch_options", {}),
            script_extenders=[
                ScriptExtender.from_dict(se) for se in data.get("script_extenders", [])
            ]
            if "script_extenders" in data and data.get("script_extenders") is not None
            else None,
            workarounds=data.get("workarounds") or {},
            plugins=tuple(data.get("plugins") or ()),
            proton_executable=data.get("proton_executable") or None,
        )

    def __post_init__(self):
        if not self.parent:
            if not self.display_name:
                logger.critical(
                    "GameInfo: 'display_name' parameter must be provided if 'parent' is not set."
                )
                logger.critical(
                    "This should not happen. Please report this to the developer."
                )
                raise SystemExit(1)
            if not self.nexus_slug:
                logger.critical(
                    "GameInfo: 'nexus_slug' parameter must be provided if 'parent' is not set."
                )
                logger.critical(
                    "This should not happen. Please report this to the developer."
                )
                raise SystemExit(1)
            if not self.launcher_ids:
                logger.critical(
                    "GameInfo: 'launcher_ids' parameter must be provided if 'parent' is not set."
                )
                logger.critical(
                    "This should not happen. Please report this to the developer."
                )
                raise SystemExit(1)
        if self.parent and self.parent not in games_info:
            logger.critical(
                f"GameInfo: Parent '{self.parent}' not found in games_info for game '{self.display_name}'."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)


games_info: dict[str, GameInfo] = {}
game_info: GameInfo = None


def load_games_info(path: Path | None = None):
    """
    Loads information from a game_info.yml file into the global games_info variable.

    Parameters
    -----------
    path : Path, optional
        Path to game_info YAML file. If not provided, defaults to the ~/.config/mo2-lint/game_info.yml file.
    """
    global games_info
    if not path:
        path = Path("~/.config/mo2-lint/game_info.yml").expanduser()
        if not path.exists():
            logger.warning(
                f"Game info YAML file not found at {path}. Unable to load game information."
            )
            logger.warning("Using built-in game_info.yml as fallback.")
            path = internal_file("cfg", "game_info.yml")
    logger.debug(f"Loading game info from {path}")
    with open(path, "r", encoding="utf-8") as file:
        yml = yaml.load(file.read(), Loader=yaml.SafeLoader)
    logger.trace(f"Parsed game info YAML: {yml}")
    for key, value in yml.get("games", {}).items():
        games_info[key] = GameInfo.from_dict(value)
    logger.trace(f"Loaded games_info: {games_info}")


def load_game_info(game_key: str):
    """
    Loads information for a specific game into the global game_info variable.

    Parameters
    -----------
    game_key : str
        Key identifier for the game in the games_info dictionary.
    """
    global game_info
    game_info = games_info[game_key]
    logger.trace(f"Loaded game_info for key '{game_key}': {game_info}")
    if game_info.parent and game_info.parent in games_info:
        # Backup child values
        child_info = game_info

        # Load parent info
        game_info = games_info[game_info.parent]

        # Override with child values
        for field_name in child_info.__dataclass_fields__:
            if field_name == "parent":
                continue

            child_value = getattr(child_info, field_name)
            if child_value in (None, (), {}):
                continue

            parent_value = getattr(game_info, field_name)
            if isinstance(parent_value, dict) and isinstance(child_value, dict):
                merged = dict(parent_value)
                merged.update(child_value)
                setattr(game_info, field_name, merged)
                child_value = merged
            else:
                setattr(game_info, field_name, child_value)
            logger.debug(
                f"Set game_info.{field_name} to {child_value} (inherited from parent '{game_info.parent}')"
            )
    logger.trace(f"Final game_info for key '{game_key}': {game_info}")


@dataclass
class Resource:
    """
    Stores information about a downloadable resource.

    Parameters
    -----------
    download_url : str
        Direct download URL for the resource.
    fallback_url : str, optional
        Alternate mirror for the same checksum-pinned resource.
    checksum : str, optional
        SHA-256 checksum of the resource file.
    path_internal : Path, optional
        Internal path to the specific file within the downloaded archive that should be used for checksum verification
    checksum_internal : str, optional
        SHA-256 checksum of an internal file within the resource archive.
    version : str, optional
        Version string for the resource.
    file_whitelist : FileWhitelist, optional
        File paths that should be included when installing the resource. If not provided, all files will be installed.

    Raises
    -------
    ValueError
        If required parameters [download_url, checksum] are not provided
    """

    download_url: str = None
    checksum: str | None = None
    path_internal: Path | None = None
    checksum_internal: str | None = None
    version: str | None = None
    file_whitelist: FileWhitelist | None = None
    fallback_url: str | None = None

    @classmethod
    def from_dict(cls, data: "dict[str, any] | Resource") -> "Resource":
        if isinstance(data, cls):
            return data
        return cls(
            download_url=data.get("download_url"),
            fallback_url=data.get("fallback_url"),
            version=data.get("version") if "version" in data else None,
            checksum=data.get("checksum") if "checksum" in data else None,
            path_internal=data.get("path_internal")
            if "path_internal" in data
            else None,
            checksum_internal=data.get("checksum_internal")
            if "checksum_internal" in data
            else None,
            file_whitelist=FileWhitelist.from_dict(data.get("file_whitelist"))
            if "file_whitelist" in data
            else None,
        )

    def __post_init__(self):
        if not self.download_url:
            logger.critical(
                "Resource: 'download_url' parameter is required but was not provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)


@dataclass
class ResourceInfo:
    """
    Stores download information for various resources.

    Parameters
    -----------
    mod_organizer : Resource
        Resource instance for Mod Organizer.
    mod_organizer_arm64 : Resource, optional
        Mod Organizer build with ARM64-compatible USVFS, used on ARM64 hosts.
    winetricks : Resource
        Resource instance for Winetricks.
    java : Resource, optional
        Resource instance for Java.
    vcredist_x86 : Resource, optional
        Resource instance for the x86 VC++ Redistributable.
    vcredist_x64 : Resource, optional
        Resource instance for the x64 VC++ Redistributable.
    sevenzip : Resource, optional
        Resource instance for 7-Zip, used when 7z is not installed on the host.
    libmspack : Resource, optional
        Private library dependency for the downloaded cabextract.
    cabextract : Resource, optional
        Resource instance for cabextract, used when it is not installed on the host.

    Raises
    -------
    ValueError
        If required parameters [mod_organizer, winetricks] are not provided
    """

    mod_organizer: Resource = None
    winetricks: Resource = None
    java: Resource | None = None
    vcredist_x86: Resource | None = None
    vcredist_x64: Resource | None = None
    sevenzip: Resource | None = None
    cabextract: Resource | None = None
    libmspack: Resource | None = None
    sevenzip_arm64: Resource | None = None
    cabextract_arm64: Resource | None = None
    libmspack_arm64: Resource | None = None
    mod_organizer_arm64: Resource | None = None

    @classmethod
    def from_dict(cls, data: "dict[str, any] | ResourceInfo") -> "ResourceInfo":
        if isinstance(data, cls):
            return data
        return cls(
            mod_organizer=Resource.from_dict(data.get("mod_organizer")),
            winetricks=Resource.from_dict(data.get("winetricks")),
            java=Resource.from_dict(data.get("java")) if "java" in data else None,
            vcredist_x86=Resource.from_dict(data.get("vcredist_x86"))
            if "vcredist_x86" in data
            else None,
            vcredist_x64=Resource.from_dict(data.get("vcredist_x64"))
            if "vcredist_x64" in data
            else None,
            sevenzip=Resource.from_dict(data.get("sevenzip"))
            if "sevenzip" in data
            else None,
            libmspack=Resource.from_dict(data.get("libmspack"))
            if "libmspack" in data
            else None,
            sevenzip_arm64=Resource.from_dict(data.get("sevenzip_arm64"))
            if "sevenzip_arm64" in data
            else None,
            cabextract_arm64=Resource.from_dict(data.get("cabextract_arm64"))
            if "cabextract_arm64" in data
            else None,
            libmspack_arm64=Resource.from_dict(data.get("libmspack_arm64"))
            if "libmspack_arm64" in data
            else None,
            mod_organizer_arm64=Resource.from_dict(data.get("mod_organizer_arm64"))
            if "mod_organizer_arm64" in data
            else None,
            cabextract=Resource.from_dict(data.get("cabextract"))
            if "cabextract" in data
            else None,
        )

    def __post_init__(self):
        if not self.mod_organizer:
            logger.critical(
                "ResourceInfo: 'mod_organizer' parameter is required but was not provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)
        if not self.winetricks:
            logger.critical(
                "ResourceInfo: 'winetricks' parameter is required but was not provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)


resource_info: ResourceInfo = None


@dataclass
class Theme:
    """
    Stores information about a Mod Organizer 2 theme.

    Parameters
    -----------
    parent : str, optional
        Parent theme key used for inheritance.
    stylesheet : str, optional
        The stylesheet filename associated with the theme.
    nexus : dict, optional
        Nexus download metadata for themes that are not bundled with MO2.
    root : str, optional
        Root directory inside the downloaded archive.
    """

    parent: str | None = None
    stylesheet: str | None = None
    nexus: dict[str, int | str] | None = None
    root: str | None = None

    @classmethod
    def from_dict(cls, data: "dict[str, any] | Theme") -> "Theme":
        if isinstance(data, cls):
            return data
        return cls(
            parent=data.get("parent") or None,
            stylesheet=data.get("stylesheet") or None,
            nexus=data.get("nexus") or None,
            root=data.get("root") or None,
        )


theme_info: dict[str, Theme] = {}


def resolve_theme(slug: str, _seen: set[str] | None = None) -> Theme | None:
    """
    Resolve a theme entry, following parent references until all inherited
    values are filled in.
    """

    global theme_info
    if slug not in theme_info:
        return None

    seen = _seen or set()
    if slug in seen:
        logger.critical(f"Theme inheritance cycle detected for '{slug}'.")
        raise SystemExit(1)
    seen.add(slug)

    source = theme_info[slug]
    current = Theme(
        parent=source.parent,
        stylesheet=source.stylesheet,
        nexus=dict(source.nexus) if source.nexus else None,
        root=source.root,
    )
    if current.parent:
        parent = resolve_theme(current.parent, seen)
        if parent:
            if current.stylesheet is None:
                current.stylesheet = parent.stylesheet
            if current.nexus is None:
                current.nexus = dict(parent.nexus) if parent.nexus else None
            if current.root is None:
                current.root = parent.root
    return current


def load_resource_info(path: Path | None = None):
    """
    Loads information from a resource_info.yml file into global resource_info variable.

    Parameters
    -----------
    path : Path, optional
        Path to resource_info YAML file. If not provided, defaults to the ~/.config/mo2-lint/resource_info.yml file
    """

    global resource_info
    if not path:
        path = Path("~/.config/mo2-lint/resource_info.yml").expanduser()
    logger.debug(f"Loading resource info from {path}")
    with open(path, "r", encoding="utf-8") as file:
        yml = yaml.load(file.read(), yaml.SafeLoader)
    logger.trace(f"Parsed resource info YAML: {yml}")
    resources = {}
    for key, value in yml.get("resources", {}).items():
        resources[key] = Resource.from_dict(value)

    # A refreshed config can predate resources this version needs, so fill gaps from the bundled copy
    bundled = internal_file("cfg", "resource_info.yml")
    if path.resolve() != bundled.resolve():
        with open(bundled, "r", encoding="utf-8") as file:
            defaults = yaml.load(file.read(), yaml.SafeLoader)
        for key, value in defaults.get("resources", {}).items():
            if key not in resources:
                logger.debug(
                    f"Resource '{key}' missing from {path}; using bundled default"
                )
                resources[key] = Resource.from_dict(value)

    resource_info = ResourceInfo(
        mod_organizer=resources.get("mod_organizer"),
        winetricks=resources.get("winetricks"),
        java=resources.get("java"),
        vcredist_x86=resources.get("vcredist_x86"),
        vcredist_x64=resources.get("vcredist_x64"),
        sevenzip=resources.get("sevenzip"),
        cabextract=resources.get("cabextract"),
        libmspack=resources.get("libmspack"),
        sevenzip_arm64=resources.get("sevenzip_arm64"),
        cabextract_arm64=resources.get("cabextract_arm64"),
        libmspack_arm64=resources.get("libmspack_arm64"),
        mod_organizer_arm64=resources.get("mod_organizer_arm64"),
    )
    logger.trace(f"Loaded resource_info: {resource_info}")


def load_theme_info(path: Path | None = None):
    """
    Loads information from a theme_info.yml file into the global theme_info variable.

    Parameters
    -----------
    path : Path, optional
        Path to theme_info YAML file. If not provided, defaults to the ~/.config/mo2-lint/theme_info.yml file.
    """

    global theme_info
    if not path:
        path = Path("~/.config/mo2-lint/theme_info.yml").expanduser()
        if not path.exists():
            logger.warning(
                f"Theme info YAML file not found at {path}. Unable to load theme information."
            )
            logger.warning("Using built-in theme_info.yml as fallback.")
            path = internal_file("cfg", "theme_info.yml")
    logger.debug(f"Loading theme info from {path}")
    with open(path, "r", encoding="utf-8") as file:
        yml = yaml.load(file.read(), Loader=yaml.SafeLoader)
    logger.trace(f"Parsed theme info YAML: {yml}")
    theme_info = {}
    for key, value in yml.get("themes", {}).items():
        theme_info[key] = Theme.from_dict(value)
    logger.trace(f"Loaded theme_info: {theme_info}")


@dataclass
class Plugin:
    """
    Stores information about a plugin

    Parameters
    -----------
    manifest : str, optional
        Direct URL to plugin manifest file.\n
        Manifest is formatted using the Kezyma plugin manifest schema.\n
        More info: https://github.com/Kezyma/ModOrganizer-Plugins/blob/main/docs/pluginfinder.md#adding-your-plugin
    direct : str, optional
        Direct download URL for the plugin archive.
    nexus : dict, optional
        Nexus Mods download info: 'mod_id' and 'file_id' are required; 'slug' is the
        Nexus game slug and defaults to the current game's nexus_slug if omitted.
    checksum : str, optional
        SHA-256 checksum of the plugin archive. Used with direct and Nexus downloads.
    file_whitelist : FileWhitelist, optional
        File paths that should be included when installing the plugin. Used with direct and Nexus downloads.
    subdirectory : str, optional
        Subdirectory within the instance's plugins/ folder to install into. Defaults to plugins/ root.

    Raises
    -------
    SystemExit
        If not exactly one of manifest, direct, or nexus is provided,
        or if nexus data is missing 'mod_id' or 'file_id'.
    """

    manifest: str | None = None
    direct: str | None = None
    nexus: dict[str, int | str] | None = None
    checksum: str | None = None
    file_whitelist: FileWhitelist | None = None
    subdirectory: str | None = None

    def __post_init__(self):
        sources = [s for s in (self.manifest, self.direct, self.nexus) if s]
        if len(sources) != 1:
            logger.critical(
                "Plugin: Exactly one of 'manifest', 'direct', or 'nexus' must be provided."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)
        if self.nexus and not (self.nexus.get("mod_id") and self.nexus.get("file_id")):
            logger.critical(
                "Plugin: Both 'mod_id' and 'file_id' must be provided for nexus data."
            )
            logger.critical(
                "This should not happen. Please report this to the developer."
            )
            raise SystemExit(1)


plugin_info: dict[str, Plugin] = {}


def load_plugin_info(path: Path | None = None):
    """
    Loads information from a plugin_info.yml file into the global plugin_info variable.

    Parameters
    -----------
    path : Path, optional
        Path to plugin_info YAML file. If not provided, defaults to the ~/.config/mo2-lint/plugin_info.yml file.
    """

    global plugin_info
    if not path:
        path = Path("~/.config/mo2-lint/plugin_info.yml").expanduser()

    paths = [p for p in [internal_file("cfg", "plugin_info.yml"), path] if p.exists()]
    for p in paths:
        logger.debug(f"Loading plugin info from {p}")
        with open(p, "r", encoding="utf-8") as file:
            yml = yaml.load(file.read(), yaml.SafeLoader)
        logger.trace(f"Parsed plugin info YAML: {yml}")
        for key, value in yml.get("plugins", {}).items():
            if isinstance(value, str):
                plugin_info[key] = Plugin(manifest=value)
            else:
                plugin_info[key] = Plugin(
                    manifest=value.get("manifest"),
                    direct=value.get("direct"),
                    nexus=value.get("nexus"),
                    checksum=value.get("checksum"),
                    file_whitelist=FileWhitelist.from_dict(value["file_whitelist"])
                    if "file_whitelist" in value
                    else None,
                    subdirectory=value.get("subdirectory"),
                )
            logger.trace(f"Loaded plugin_info for key '{key}': {plugin_info[key]}")


# --- #

version: Final = "7.1.3"
"""
Current version of mo2-lint.
"""

launcher: str = None
"""
Targeted launcher [steam, epic, gog].
"""

prefix: Path = None
"""
Path to game's Wine/Proton prefix directory.
"""

heroic_config: tuple[str, str | int, Path, Path, Path] = ()

game_install_path: Path = None
"""
Path to the game's installation directory.
"""
