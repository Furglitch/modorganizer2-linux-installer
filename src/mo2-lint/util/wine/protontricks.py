#!/usr/bin/env python3

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from loguru import logger
from util import state_file as state
from util.steam.proton import steam_app_name
from util.wine.winetricks import disable_winebus

from shared import protontricks_arm64


class ProtontricksOutput(list):
    """Captured protontricks output with the most recent error line."""

    def __init__(self, *args):
        super().__init__(*args)
        self.error_message: str | None = None


def is_warning_line(line: str) -> bool:
    return re.search(r"^warning: .*$", line) is not None


def is_noise_line(line: str) -> bool:
    noise_patterns = (
        r"^-+$",
        r"^WINEPREFIX INFO:$",
        r"^Registry info:$",
        r"^Drive C: .*$",
        r"^[dl-][rwx-]{9}.*$",
        r"^protontricks - wine \d+: .*$",
        r"^protontricks \((?:INFO|WARNING)\): .*$",
    )
    return any(re.search(pattern, line) for pattern in noise_patterns)


def error_from_line(line: str) -> str | None:
    if is_warning_line(line):
        return None

    error_patterns = (
        r"protontricks \(ERROR\):\s*(.*)",
        r"^(Steam app with the given app ID could not be found\..*)$",
        r"^(.+: error: .*)$",
        r"^([A-Za-z_][\w.]*[Ee]rror: .*)$",
        r"^([A-Za-z_][\w.]*[Ee]xception: .*)$",
        r"^([Ee]rror: .*)$",
        r"(?i)^(traceback .*)$",
        r"(?i)^(.*\b(?:failed|failure|fatal|invalid|not found|could not|unable to|isn't installed|is not installed|aborted|aborting)\b.*)$",
    )
    for pattern in error_patterns:
        if match := re.search(pattern, line):
            return match.group(1).strip()
    return None


def has_ignored_warning_exit(output_lines: list[str]) -> bool:
    saw_warning = False
    for line in output_lines:
        if is_warning_line(line):
            saw_warning = True
            continue
        if is_noise_line(line):
            continue
        if error_from_line(line):
            return False
    return saw_warning


def error_from_output(output_lines: ProtontricksOutput) -> str | None:
    if output_lines.error_message:
        return output_lines.error_message

    for line in reversed(output_lines):
        if (
            not is_warning_line(line)
            and not is_noise_line(line)
            and (error_message := error_from_line(line))
        ):
            return error_message
    return None


def get_winetricks_path() -> Path | None:
    if path := os.environ.get("WINETRICKS"):
        return Path(path).expanduser()

    downloaded = Path("~/.cache/mo2-lint/downloads/winetricks").expanduser()
    if downloaded.exists():
        downloaded.chmod(downloaded.stat().st_mode | stat.S_IEXEC)
        return downloaded
    if path := shutil.which("winetricks"):
        return Path(path)
    return None


def get_proton_version() -> str | None:
    if not state.current_instance:
        logger.warning("Cannot get proton_version: current_instance not set")
        return None

    if state.current_instance.launcher != "steam":
        logger.trace("Launcher is not Steam: proton_version not required")
        return None

    if state.current_instance.proton_wrapper is None:
        logger.error("Cannot get proton_version: proton_wrapper is not set")
        return None

    wrapper = state.current_instance.proton_wrapper
    proton_version = wrapper.proton_version
    if not proton_version:
        logger.error("Cannot get proton_version: proton_version is not set")
        return proton_version

    app_name = (
        steam_app_name(Path(wrapper.proton_path)) if wrapper.proton_path else None
    )
    if app_name:
        if app_name != proton_version:
            logger.trace(
                f'Using Steam app name "{app_name}" for protontricks instead of "{proton_version}"'
            )
        return app_name

    if Path(proton_version).expanduser().is_absolute():
        fallback = (
            Path(wrapper.proton_path).name
            if wrapper.proton_path
            else Path(proton_version).expanduser().name
        )
        logger.trace(
            f'Using Proton directory name "{fallback}" for protontricks instead of path "{proton_version}"'
        )
        return fallback

    return proton_version


def run(command: list[str]) -> list[str]:
    """
    Runs a protontricks command and captures its output.

    Parameters
    ----------
    command : List[str]
        The command arguments to pass to protontricks.

    Returns
    -------
    List[str]
        The output lines from the protontricks command.
    """

    args = ["--verbose", "--no-bwrap"] + command
    logger.trace(f"Constructed protontricks command: {' '.join(args)}")

    output_lines = ProtontricksOutput()
    if args != ["--verbose"]:
        # PATCH: run protontricks as an isolated subprocess instead of calling
        # protontricks.cli.main.main() in-process. Calling it repeatedly
        # in-process (once per DLL override, etc.) corrupts shared state
        # (fd handling / threading) after the first call and crashes with a
        # silent exit code 1 on the second invocation. A fresh subprocess per
        # call sidesteps that entirely.
        env = os.environ.copy()
        protontricks_arm64.sanitize_environment(env)
        winetricks_path = get_winetricks_path()
        if winetricks_path:
            env["WINETRICKS"] = str(winetricks_path)
            logger.trace(
                f"Using winetricks executable for protontricks: {winetricks_path}"
            )
        proton_version = get_proton_version()
        if proton_version:
            env["PROTON_VERSION"] = proton_version
            logger.trace(f"Using proton version for protontricks: {proton_version}")

        if getattr(sys, "frozen", False):
            # sys.executable is the frozen mo2-lint binary, not a Python
            # interpreter; re-run it in protontricks bridge mode instead.
            env["MO2_LINT_PROTONTRICKS_BRIDGE"] = "1"
            base_command = [sys.executable]
        else:
            base_command = [
                sys.executable,
                "-c",
                (
                    "import sys; from shared import protontricks_arm64; protontricks_arm64.apply(); "
                    "from protontricks.cli.main import main as pt; pt(sys.argv[1:])"
                ),
            ]

        env["PYTHONUNBUFFERED"] = "1"
        disable_winebus(env)
        with subprocess.Popen(
            base_command + args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
            env=env,
        ) as proc:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.rstrip("\n")
                if not line:
                    continue
                output_lines.append(line)
                if error_message := error_from_line(line):
                    output_lines.error_message = error_message
                logger.trace(f"protontricks: {line}")
                try:
                    log_translation(line)
                except Exception:
                    logger.exception(
                        f"Error translating protontricks log line: {line}."
                    )

        logger.debug(f"Finished running protontricks with args: {args}")
        exit_code = proc.returncode if proc.returncode != 0 else None

        if exit_code is not None:
            error_message = error_from_output(output_lines)
            if error_message is None and has_ignored_warning_exit(output_lines):
                logger.warning(
                    f"protontricks exited with code {exit_code} for args: {args}, ignoring warning-only output"
                )
                return output_lines

            error_message = error_message or "Unknown protontricks error"
            logger.error(
                f"protontricks exited with code {exit_code} for args: {args}, error: {error_message}"
            )
            valid_values_line = next(
                (
                    line.strip()
                    for line in output_lines
                    if line.strip().startswith("Valid values include:")
                ),
                None,
            )
            if valid_values_line:
                passed_proton = env.get("PROTON_VERSION")
                if passed_proton:
                    logger.error(
                        f'PROTON_VERSION="{passed_proton}" was not recognized by protontricks. '
                        f"{valid_values_line}. Use --proton-version to select a valid Proton installation."
                    )
                else:
                    logger.error(
                        f"{valid_values_line}. Use --proton-version to select a valid Proton installation."
                    )
            raise SystemExit(exit_code)

        logger.success(f"protontricks command completed successfully: {args}")
    else:
        logger.debug("No protontricks command to run (only --verbose).")
    return output_lines


def apply(id: int, tricks: list[str]):
    """
    Applies tricks to the specified prefix.

    Parameters
    ----------
    id : int
        The Proton prefix ID.
    tricks : List[str]
        The list of tricks to apply
    """

    logger.debug(f"Applying tricks to prefix ID {id}: {tricks}")
    run([f"{id}", "-q", "--force"] + tricks)


def import_registry(id: int, registry_file: Path):
    """
    Imports a registry file into the specified Proton prefix.

    Parameters
    ----------
    id : int
        The Proton prefix ID.
    registry_file : Path
        The registry file to import.
    """

    registry_file = Path(registry_file).expanduser().resolve()
    logger.debug(f"Importing registry file into prefix ID {id}: {registry_file}")
    run(["-c", f'wine regedit /C "{registry_file}"', f"{id}"])


def check_prefix(id: int) -> bool:
    """
    Checks if a Proton prefix exists for the given ID.

    Parameters
    ----------
    id : int
        The Proton prefix ID.

    Returns
    -------
    bool
        True if the prefix exists, False otherwise.
    """
    listing = run(["-l"]) or []
    exists = any(str(id) in line for line in listing)
    if exists:
        logger.trace(f"Found Proton prefix with ID {id} in listing.")
    else:
        logger.trace(f"Proton prefix with ID {id} does not exist.")
    return exists


def get_prefix(id: int) -> Path:
    """
    Retrieves the Proton prefix path for the given ID if it exists.

    Parameters
    ----------
    id : int
        The Proton prefix ID.

    Returns
    -------
    Path
        The path to the Proton prefix if it exists, otherwise None.
    """
    if not check_prefix(id):
        return None

    out_lines = run(["-c", "echo $WINEPREFIX", str(id)]) or []
    prefix = None
    for line in out_lines:
        if str(id) in line and "compatdata" in line:
            prefix = Path(line.strip())
            break

    if prefix and prefix.exists():
        logger.trace(f"Proton prefix path for ID {id}: {prefix}")
        return prefix
    else:
        logger.warning(f"Proton prefix path for ID {id} not found.")
    return prefix


def log_translation(input: str | None = None):
    """
    Translates protontricks log lines into more user-friendly messages and logs them.

    Parameters
    ----------
    input : str
        The log line to translate.
    """
    if not input:
        return

    reg1 = re.search(
        r"Attempting to run command\s+(.*)", input
    )  # "Running: '[command]'"
    reg2 = re.search(
        r"Executing w_do_call\s+(.*)", input
    )  # "Applying trick: '[trick]'"
    reg3 = re.search(
        r"Using native override for following DLLs:\s+(.*)", input
    )  # "Setting native DLLs: '[DLLs]'"
    reg4 = re.search(
        r"Terminating launcher process\s+(.*)", input
    )  # "End of protontricks process (PID: [pid])"

    if reg1:
        cmd = reg1.group(1).strip()
        if cmd.startswith("[") and cmd.endswith("]"):
            cmd = cmd[1:-1].strip()
            cmd = cmd.replace("'", "").replace(",", "")
        translated = f"Running: '{cmd}'"
        logger.debug(translated)
        return
    if reg2:
        trick = reg2.group(1).strip()
        translated = f"Applying trick: '{trick}'"
        logger.debug(translated)
        return
    if reg3:
        dlls = reg3.group(1).strip()
        translated = f"Setting native DLLs: '{dlls}'"
        logger.debug(translated)
        return
    if reg4:
        pid_info = reg4.group(1).strip()
        translated = f"End of protontricks process (PID: {pid_info})"
        logger.debug(translated)
        return
