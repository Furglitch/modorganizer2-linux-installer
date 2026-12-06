"""Regression tests for Proton compatibility tool and Steam app name resolution."""

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from loguru import logger
from util import state_file
from util import variables as var
from util.steam import proton as steam_proton
from util.wine import protontricks

from shared.proton import compat_tool_name, steam_app_name

HANDLER_DIR = Path(__file__).resolve().parents[1] / "src/nxm-handler"


def _make_proton_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "proton").write_text("#!/bin/sh\n", encoding="utf-8")
    (path / "toolmanifest.vdf").write_text(
        '"manifest"\n{\n  "version" "2"\n}\n',
        encoding="utf-8",
    )
    return path


def _write_compat_vdf(
    path: Path,
    internal_name: str,
    install_path: str = ".",
    *,
    from_oslist: str = "windows",
    to_oslist: str = "linux",
    display_name: str | None = None,
) -> Path:
    display = display_name or internal_name
    path.write_text(
        f'''"compatibilitytools"
{{
  "compat_tools"
  {{
    "{internal_name}"
    {{
      "install_path" "{install_path}"
      "display_name" "{display}"
      "from_oslist"  "{from_oslist}"
      "to_oslist"    "{to_oslist}"
    }}
  }}
}}
''',
        encoding="utf-8",
    )
    return path


def _write_appmanifest(
    steamapps_dir: Path, appid: int, name: str, installdir: str
) -> Path:
    manifest = steamapps_dir / f"appmanifest_{appid}.acf"
    manifest.write_text(
        f'''"AppState"
{{
  "appid" "{appid}"
  "name" "{name}"
  "installdir" "{installdir}"
}}
''',
        encoding="utf-8",
    )
    return manifest


def _load_nxm_handler():
    with patch.object(sys, "path", [str(HANDLER_DIR), *sys.path]):
        spec = importlib.util.spec_from_file_location(
            "nxm_handler_proton_test", HANDLER_DIR / "__init__.py"
        )
        handler = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(handler)
    return handler


def _load_nxm_state_file():
    with patch.object(sys, "path", [str(HANDLER_DIR), *sys.path]):
        spec = importlib.util.spec_from_file_location(
            "nxm_state_file_proton_test", HANDLER_DIR / "state_file.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


class ProtonNameResolutionTests(unittest.TestCase):
    def test_compat_tool_vdf_returns_internal_name_when_folder_renamed(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat_dir = Path(tmp) / "Steam" / "compatibilitytools.d"
            renamed = _make_proton_dir(compat_dir / "Proton 11.0")
            _write_compat_vdf(
                renamed / "compatibilitytool.vdf",
                internal_name="GE-Proton11-11-x86_64",
                install_path=".",
            )

            self.assertEqual(steam_app_name(renamed), "GE-Proton11-11-x86_64")
            self.assertEqual(
                steam_proton.steam_app_name(renamed), "GE-Proton11-11-x86_64"
            )

            instance = SimpleNamespace(
                launcher="steam",
                proton_wrapper=var.ProtonWrapper(
                    tool_id="mo2_489830_proton_redirector",
                    tool_path=compat_dir / "mo2_489830_proton_redirector",
                    proton_version="Proton 11.0",
                    proton_path=renamed,
                    pinned=False,
                ),
            )
            with patch.object(state_file, "current_instance", instance):
                self.assertEqual(
                    protontricks.get_proton_version(), "GE-Proton11-11-x86_64"
                )

    def test_absolute_proton_version_path_resolves_to_vdf_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_steam = root / "real_steam"
            compat_dir = real_steam / "compatibilitytools.d"
            tool_dir = _make_proton_dir(compat_dir / "GE-Proton11-11-x86_64")
            _write_compat_vdf(
                tool_dir / "compatibilitytool.vdf",
                internal_name="GE-Proton11-11-x86_64",
                install_path=".",
            )

            symlink_steam = root / "steam_link"
            symlink_steam.symlink_to(real_steam, target_is_directory=True)
            symlink_tool = (
                symlink_steam / "compatibilitytools.d" / "GE-Proton11-11-x86_64"
            )

            found = steam_proton.find_proton([], str(symlink_tool))
            self.assertEqual(found, tool_dir.resolve())

            instance = SimpleNamespace(
                launcher="steam",
                proton_wrapper=var.ProtonWrapper(
                    tool_id="mo2_489830_proton_redirector",
                    tool_path=compat_dir / "mo2_489830_proton_redirector",
                    proton_version=str(symlink_tool),
                    proton_path=found,
                    pinned=True,
                ),
            )
            with patch.object(state_file, "current_instance", instance):
                self.assertEqual(
                    protontricks.get_proton_version(), "GE-Proton11-11-x86_64"
                )

            # Without a VDF, an absolute proton_version falls back to the directory name
            # rather than passing a raw filesystem path to protontricks.
            no_vdf_dir = _make_proton_dir(root / "custom_builds" / "My-Custom-Proton")
            no_vdf_instance = SimpleNamespace(
                launcher="steam",
                proton_wrapper=var.ProtonWrapper(
                    tool_id="mo2_489830_proton_redirector",
                    tool_path=compat_dir / "mo2_489830_proton_redirector",
                    proton_version=str(no_vdf_dir),
                    proton_path=no_vdf_dir.resolve(),
                    pinned=True,
                ),
            )
            with patch.object(state_file, "current_instance", no_vdf_instance):
                self.assertEqual(protontricks.get_proton_version(), "My-Custom-Proton")

    def test_sibling_vdf_in_compatibilitytools_d_resolves_install_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            compat_dir = Path(tmp) / "compatibilitytools.d"
            rel_dir = _make_proton_dir(compat_dir / "proton-rel-folder")
            abs_dir = _make_proton_dir(compat_dir / "proton-abs-folder")
            non_win_dir = _make_proton_dir(compat_dir / "linux-tool-folder")

            _write_compat_vdf(
                compat_dir / "custom_rel.vdf",
                internal_name="Custom-Rel-Proton",
                install_path="proton-rel-folder",
            )
            _write_compat_vdf(
                compat_dir / "custom_abs.vdf",
                internal_name="Custom-Abs-Proton",
                install_path=str(abs_dir),
            )
            _write_compat_vdf(
                compat_dir / "custom_linux.vdf",
                internal_name="Linux-Only-Tool",
                install_path="linux-tool-folder",
                from_oslist="linux",
                to_oslist="linux",
            )

            self.assertEqual(compat_tool_name(rel_dir), "Custom-Rel-Proton")
            self.assertEqual(compat_tool_name(abs_dir), "Custom-Abs-Proton")
            self.assertIsNone(compat_tool_name(non_win_dir))

    def test_find_proton_skips_compat_dir_without_vdf_and_prefers_steamapps_common(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib1 = root / "lib1"
            lib2 = root / "lib2"

            # lib1 has compatibilitytools.d/Proton 11.0 with NO compatibilitytool.vdf
            orphan_compat = _make_proton_dir(
                lib1 / "compatibilitytools.d" / "Proton 11.0"
            )

            with patch.object(steam_proton, "_system_compat_paths", return_value=[]):
                # Without a VDF, compatibilitytools.d/Proton 11.0 must be skipped
                self.assertIsNone(steam_proton.find_proton([lib1], "Proton 11.0"))

                # Even if lib1 has a valid compatibilitytools.d/Proton 11.0,
                # lib2's official steamapps/common/Proton 11.0 takes precedence.
                _write_compat_vdf(
                    orphan_compat / "compatibilitytool.vdf",
                    internal_name="GE-Proton11-11-x86_64",
                    install_path=".",
                )
                official_proton = _make_proton_dir(
                    lib2 / "steamapps" / "common" / "Proton 11.0"
                )
                self.assertEqual(
                    steam_proton.find_proton([lib1, lib2], "Proton 11.0"),
                    official_proton,
                )

                # Fallback lookup by Steam app name ("Proton Experimental" -> "Proton - Experimental")
                exp_dir = _make_proton_dir(
                    lib2 / "steamapps" / "common" / "Proton - Experimental"
                )
                _write_appmanifest(
                    lib2 / "steamapps",
                    appid=1493710,
                    name="Proton Experimental",
                    installdir="Proton - Experimental",
                )
                self.assertEqual(
                    steam_proton.find_proton([lib1, lib2], "Proton Experimental"),
                    exp_dir,
                )

                # Fallback lookup by compatibilitytool.vdf internal name
                self.assertEqual(
                    steam_proton.find_proton([lib1, lib2], "GE-Proton11-11-x86_64"),
                    orphan_compat,
                )

    def test_nxm_handler_resolves_compat_tool_name_from_proton_path(self):
        handler = _load_nxm_handler()
        state_mod = _load_nxm_state_file()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            compat_dir = root / "Steam" / "compatibilitytools.d"
            renamed = _make_proton_dir(compat_dir / "Proton 11.0")
            _write_compat_vdf(
                renamed / "compatibilitytool.vdf",
                internal_name="GE-Proton11-11-x86_64",
                install_path=".",
            )

            # Verify nxm-handler state_file.game_data exposes proton_path
            state_path = root / "state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "instances": [
                            {
                                "index": 0,
                                "launcher": "steam",
                                "launcher_ids": {"steam": 489830},
                                "proton_wrapper": {
                                    "proton_version": "Proton 11.0",
                                    "proton_path": str(renamed),
                                },
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with patch.object(state_mod, "state_file", state_path):
                state_mod.load_state()
                data = state_mod.game_data(0)
            self.assertEqual(data["proton_path"], str(renamed))

            instance_dir = root / "mo2"
            url = "nxm://skyrimspecialedition/mods/1/files/2"

            # Custom compat tool folder renamed to "Proton 11.0"
            with patch.object(handler.protontricks, "run") as run:
                handler.send_url(
                    instance_dir,
                    url,
                    {
                        "launcher": "steam",
                        "steam_id": 489830,
                        "proton_version": "Proton 11.0",
                        "proton_path": str(renamed),
                    },
                )
            self.assertEqual(
                run.call_args.args[1]["PROTON_VERSION"], "GE-Proton11-11-x86_64"
            )

            # Steam-managed Proton - Experimental resolved via appmanifest
            steamapps = root / "Steam" / "steamapps"
            exp_dir = _make_proton_dir(steamapps / "common" / "Proton - Experimental")
            _write_appmanifest(
                steamapps,
                appid=1493710,
                name="Proton Experimental",
                installdir="Proton - Experimental",
            )
            with patch.object(handler.protontricks, "run") as run:
                handler.send_url(
                    instance_dir,
                    url,
                    {
                        "launcher": "steam",
                        "steam_id": 489830,
                        "proton_version": "Proton - Experimental",
                        "proton_path": str(exp_dir),
                    },
                )
            self.assertEqual(
                run.call_args.args[1]["PROTON_VERSION"], "Proton Experimental"
            )

    def test_protontricks_logs_valid_values_on_proton_version_error(self):
        fake_stdout = io.StringIO(
            "protontricks (ERROR): $PROTON_VERSION was set but matching Proton installation could not be found.\n"
            "Protontricks installation could not be found with given $PROTON_VERSION!\n"
            "\n"
            "Valid values include: GE-Proton11-11-x86_64, Proton 10.0, Proton Experimental\n"
        )

        class FakeProc:
            def __init__(self):
                self.stdout = fake_stdout
                self.returncode = 1

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        messages: list[str] = []
        sink_id = logger.add(
            lambda msg: messages.append(msg.record["message"]), level="ERROR"
        )
        try:
            with (
                patch.object(
                    protontricks, "get_proton_version", return_value="Proton 11.0"
                ),
                patch.object(protontricks, "get_winetricks_path", return_value=None),
                patch.object(protontricks.subprocess, "Popen", return_value=FakeProc()),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    protontricks.run(["-l"])
                self.assertEqual(ctx.exception.code, 1)
        finally:
            logger.remove(sink_id)

        combined = "\n".join(messages)
        self.assertIn("Proton 11.0", combined)
        self.assertIn(
            "Valid values include: GE-Proton11-11-x86_64, Proton 10.0, Proton Experimental",
            combined,
        )
        self.assertIn("--proton-version", combined)


if __name__ == "__main__":
    unittest.main()
