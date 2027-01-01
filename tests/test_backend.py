#!/usr/bin/env python3
"""Unit tests for scripts/steam-sd-reader-backend.py."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_PATH = REPO_ROOT / "scripts" / "steam-sd-reader-backend.py"

spec = importlib.util.spec_from_file_location("steam_sd_backend", BACKEND_PATH)
assert spec and spec.loader
backend = importlib.util.module_from_spec(spec)
sys.modules["steam_sd_backend"] = backend
spec.loader.exec_module(backend)


SAMPLE_ACF_HADES = '''"AppState"
{
\t"appid"\t\t"1145360"
\t"Universe"\t\t"1"
\t"name"\t\t"Hades"
\t"StateFlags"\t\t"4"
\t"installdir"\t\t"Hades"
\t"LastUpdated"\t\t"1700000000"
\t"SizeOnDisk"\t\t"12000000000"
}
'''

SAMPLE_ACF_PROTON = '''"AppState"
{
\t"appid"\t\t"1493710"
\t"name"\t\t"Proton - Experimental"
\t"StateFlags"\t\t"4"
\t"installdir"\t\t"Proton - Experimental"
\t"SizeOnDisk"\t\t"1024000000"
}
'''

SAMPLE_LIBRARYFOLDERS_VDF = '''"libraryfolders"
{
\t"0"
\t{
\t\t"path"\t\t"/home/user/.local/share/Steam"
\t\t"label"\t\t""
\t\t"contentid"\t\t"111111111111"
\t\t"totalsize"\t\t"500000000000"
\t\t"apps"
\t\t{
\t\t\t"620"\t\t"12345"
\t\t}
\t}
}
'''


class VdfTests(unittest.TestCase):
    def test_parse_and_dump_roundtrip(self) -> None:
        raw = '// header comment\n"AppState"\n{\n\t"name"\t\t"Quote \\"Test\\" \\\\ Path"\n\t"nested"\n\t{\n\t\t"k"\t\t"v"\n\t}\n}\n'
        parsed = backend.parse_vdf(raw)
        self.assertEqual(parsed["AppState"]["name"], 'Quote "Test" \\ Path')
        self.assertEqual(parsed["AppState"]["nested"]["k"], "v")

        dumped = backend.dump_vdf(parsed)
        reparsed = backend.parse_vdf(dumped)
        self.assertEqual(reparsed, parsed)

    def test_malformed_vdf_raises(self) -> None:
        with self.assertRaises(backend.VdfParseError):
            backend.parse_vdf('"AppState" { "unterminated" "abc')
        with self.assertRaises(backend.VdfParseError):
            backend.parse_vdf('"AppState" { "k" "v" } }')


class DeviceDiscoveryTests(unittest.TestCase):
    def test_flatten_and_filter_devices(self) -> None:
        lsblk_data = {
            "blockdevices": [
                {
                    "name": "nvme0n1",
                    "path": "/dev/nvme0n1",
                    "tran": "nvme",
                    "rm": False,
                    "hotplug": False,
                    "type": "disk",
                    "size": 1000000000000,
                    "model": "Samsung SSD",
                    "children": [
                        {
                            "name": "nvme0n1p1",
                            "path": "/dev/nvme0n1p1",
                            "uuid": "ROOT-UUID",
                            "fstype": "ext4",
                            "mountpoint": "/",
                            "type": "part",
                            "size": 999000000000,
                        }
                    ],
                },
                {
                    "name": "mmcblk0",
                    "path": "/dev/mmcblk0",
                    "tran": "mmc",
                    "rm": True,
                    "hotplug": True,
                    "type": "disk",
                    "size": 512000000000,
                    "model": "SanDisk Extreme",
                    "children": [
                        {
                            "name": "mmcblk0p1",
                            "path": "/dev/mmcblk0p1",
                            "uuid": "SD-CARD-1",
                            "label": "Deck512",
                            "fstype": "ext4",
                            "mountpoint": "/run/media/user/Deck512",
                            "type": "part",
                            "size": 511000000000,
                        }
                    ],
                },
                {
                    "name": "mmcblk0boot0",
                    "path": "/dev/mmcblk0boot0",
                    "tran": "mmc",
                    "rm": False,
                    "type": "disk",
                    "size": 4194304,
                },
                {
                    "name": "sda",
                    "path": "/dev/sda",
                    "tran": "usb",
                    "rm": True,
                    "hotplug": True,
                    "type": "disk",
                    "size": 256000000000,
                    "model": "USB SD Reader",
                    "children": [
                        {
                            "name": "sda1",
                            "path": "/dev/sda1",
                            "uuid": "USB-SD-2",
                            "label": "Travel256",
                            "fstype": "ext4",
                            "mountpoint": "/run/media/user/Travel256",
                            "type": "part",
                            "size": 255000000000,
                        }
                    ],
                },
                {
                    "name": "loop0",
                    "path": "/dev/loop0",
                    "rm": True,
                    "type": "loop",
                    "fstype": "squashfs",
                    "mountpoint": "/snap/core",
                    "size": 100000,
                },
            ]
        }

        devs = backend.flatten_lsblk_devices(lsblk_data)
        with_usb = [d.name for d in devs if backend.is_candidate_removable_device(d, include_usb=True)]
        only_sd = [d.name for d in devs if backend.is_candidate_removable_device(d, include_usb=False)]

        self.assertEqual(with_usb, ["mmcblk0p1", "sda1"])
        self.assertEqual(only_sd, ["mmcblk0p1"])

    def test_btrfs_multi_mountpoint_system_root_is_excluded(self) -> None:
        lsblk_data = {
            "blockdevices": [
                {
                    "name": "dm-0",
                    "path": "/dev/mapper/root",
                    "uuid": "BTRFS-ROOT",
                    "fstype": "btrfs",
                    "mountpoint": "/var/log",
                    "mountpoints": ["/var/log", "/var/cache/pacman/pkg", "/home", "/"],
                    "rm": False,
                    "hotplug": True,
                    "tran": None,
                    "type": "crypt",
                    "size": 998037782528,
                }
            ]
        }
        devs = backend.flatten_lsblk_devices(lsblk_data)
        self.assertEqual(len(devs), 1)
        self.assertFalse(backend.is_candidate_removable_device(devs[0], include_usb=True))


class ScanningAndCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _make_steam_deck_card(self, name: str) -> Path:
        mount = self.root / name
        common = mount / "steamapps" / "common"
        (common / "Hades").mkdir(parents=True)
        (common / "Proton - Experimental").mkdir(parents=True)
        (common / "Celeste").mkdir(parents=True)  # fallback without ACF
        (mount / "steamapps" / "appmanifest_1145360.acf").write_text(SAMPLE_ACF_HADES, encoding="utf-8")
        (mount / "steamapps" / "appmanifest_1493710.acf").write_text(SAMPLE_ACF_PROTON, encoding="utf-8")
        return mount

    def _make_desktop_steamlibrary_card(self, name: str) -> Path:
        mount = self.root / name
        steamapps = mount / "SteamLibrary" / "steamapps"
        (steamapps / "common" / "Balatro").mkdir(parents=True)
        (steamapps / "appmanifest_2379780.acf").write_text(
            '"AppState"\n{\n\t"appid"\t\t"2379780"\n\t"name"\t\t"Balatro"\n\t"installdir"\t\t"Balatro"\n\t"SizeOnDisk"\t\t"150000000"\n}\n',
            encoding="utf-8",
        )
        return mount

    def test_scan_deck_and_desktop_layouts(self) -> None:
        deck_mount = self._make_steam_deck_card("card_a")
        self.assertEqual(backend.locate_steam_library_root(deck_mount), deck_mount)
        games = backend.scan_steam_library(deck_mount)
        by_name = {g["name"]: g for g in games}

        self.assertIn("Hades", by_name)
        self.assertEqual(by_name["Hades"]["appId"], "1145360")
        self.assertEqual(by_name["Hades"]["sizeBytes"], 12000000000)
        self.assertFalse(by_name["Hades"]["isRuntime"])
        self.assertEqual(by_name["Hades"]["source"], "acf")

        self.assertIn("Proton - Experimental", by_name)
        self.assertTrue(by_name["Proton - Experimental"]["isRuntime"])

        # Fallback from steamapps/common without duplicating Hades
        self.assertIn("Celeste", by_name)
        self.assertEqual(by_name["Celeste"]["source"], "common")
        self.assertEqual(len([g for g in games if g["name"] == "Hades"]), 1)

        desktop_mount = self._make_desktop_steamlibrary_card("card_b")
        self.assertEqual(backend.locate_steam_library_root(desktop_mount), desktop_mount / "SteamLibrary")

        # Case-insensitive Windows-formatted layout (SteamLibrary/SteamApps/Common)
        win_mount = self.root / "card_win"
        win_apps = win_mount / "steamlibrary" / "SteamApps"
        (win_apps / "Common" / "Stardew Valley").mkdir(parents=True)
        self.assertEqual(backend.locate_steam_library_root(win_mount), win_mount / "steamlibrary")
        win_games = backend.scan_steam_library(win_mount / "steamlibrary")
        self.assertEqual([g["name"] for g in win_games], ["Stardew Valley"])

    def test_multi_card_persistence_rename_forget_and_unmounted(self) -> None:
        catalog_path = self.root / "catalog.json"
        vdf_path = self.root / "libraryfolders.vdf"
        vdf_path.write_text(SAMPLE_LIBRARYFOLDERS_VDF, encoding="utf-8")

        card_a_mount = self._make_steam_deck_card("deck_1tb")
        card_b_mount = self._make_desktop_steamlibrary_card("usb_256")

        dev_a = backend.BlockDevice(
            name="mmcblk0p1",
            path="/dev/mmcblk0p1",
            uuid="UUID-AAA",
            label="Deck 1TB",
            fstype="ext4",
            mountpoint=str(card_a_mount),
            removable=True,
            hotplug=True,
            transport="mmc",
            dev_type="part",
            size_bytes=1000000000000,
            model="SanDisk 1TB",
        )
        dev_b = backend.BlockDevice(
            name="sda1",
            path="/dev/sda1",
            uuid="UUID-BBB",
            label="Travel 256",
            fstype="ext4",
            mountpoint=str(card_b_mount),
            removable=True,
            hotplug=True,
            transport="usb",
            dev_type="part",
            size_bytes=256000000000,
            model="USB Reader",
        )

        # 1. Card A inserted
        snap1 = backend.scan_and_build_snapshot(catalog_path, devices=[dev_a], vdf_path=vdf_path)
        self.assertEqual(len(snap1["cards"]), 1)
        self.assertTrue(snap1["cards"][0]["mounted"])
        self.assertEqual(snap1["cards"][0]["name"], "Deck 1TB")

        # 2. Rename Card A
        res = backend.cmd_rename(catalog_path, "UUID-AAA", "Red RPG Card")
        self.assertTrue(res["ok"])

        # 3. Swap to Card B; Card A is now offline but preserved with custom name; plus an unmounted card
        unmounted_a = backend.BlockDevice(
            name="mmcblk0p1",
            path="/dev/mmcblk0p1",
            uuid="UUID-AAA",
            label="Deck 1TB",
            fstype="ext4",
            mountpoint="",
            removable=True,
            hotplug=True,
            transport="mmc",
            dev_type="part",
            size_bytes=1000000000000,
            model="SanDisk 1TB",
        )
        snap2 = backend.scan_and_build_snapshot(catalog_path, devices=[dev_b, unmounted_a], vdf_path=vdf_path)
        self.assertEqual(len(snap2["cards"]), 2)
        self.assertEqual(snap2["cards"][0]["uuid"], "UUID-BBB")
        self.assertTrue(snap2["cards"][0]["mounted"])
        self.assertEqual(snap2["cards"][1]["uuid"], "UUID-AAA")
        self.assertFalse(snap2["cards"][1]["mounted"])
        self.assertEqual(snap2["cards"][1]["name"], "Red RPG Card")
        self.assertEqual(len(snap2["unmountedCandidates"]), 1)
        self.assertTrue(snap2["unmountedCandidates"][0]["knownCard"])
        self.assertEqual(snap2["unmountedCandidates"][0]["label"], "Red RPG Card")

        # 4. Forget offline card
        forget_res = backend.cmd_forget(catalog_path, "UUID-AAA")
        self.assertTrue(forget_res["ok"])
        snap3 = backend.scan_and_build_snapshot(catalog_path, devices=[dev_b], vdf_path=vdf_path)
        self.assertEqual([c["uuid"] for c in snap3["cards"]], ["UUID-BBB"])

    def test_steam_vdf_link_and_unlink(self) -> None:
        vdf_path = self.root / "libraryfolders.vdf"
        vdf_path.write_text(SAMPLE_LIBRARYFOLDERS_VDF, encoding="utf-8")
        card_mount = self._make_steam_deck_card("link_card")

        # Link
        res1 = backend.link_steam_library(
            library_root=card_mount,
            label="Deck 1TB",
            uuid="UUID-LINK",
            apps={"1145360": "12000000000"},
            total_bytes=512000000000,
            vdf_path=vdf_path,
        )
        self.assertTrue(res1["ok"])
        self.assertFalse(res1["alreadyLinked"])
        self.assertTrue(vdf_path.with_suffix(".vdf.omarchy-steam-sd-reader.bak").is_file())
        self.assertTrue((card_mount / "libraryfolder.vdf").is_file())

        linked = backend.read_steam_library_paths(vdf_path)
        self.assertIn(os.path.realpath(card_mount), linked)

        # Idempotent second link
        res2 = backend.link_steam_library(library_root=card_mount, vdf_path=vdf_path)
        self.assertTrue(res2["ok"])
        self.assertTrue(res2["alreadyLinked"])

        # Refuse to unlink primary index 0
        res_primary = backend.unlink_steam_library(Path("/home/user/.local/share/Steam"), vdf_path=vdf_path)
        self.assertFalse(res_primary["removed"])

        # Unlink SD card
        res_unlink = backend.unlink_steam_library(card_mount, vdf_path=vdf_path)
        self.assertTrue(res_unlink["ok"])
        self.assertTrue(res_unlink["removed"])
        self.assertNotIn(os.path.realpath(card_mount), backend.read_steam_library_paths(vdf_path))

    def test_legacy_sdscanner_import(self) -> None:
        legacy_dir = self.root / "xdg_config"
        legacy_dir.mkdir()
        (legacy_dir / "sdscannersave.json").write_text(
            json.dumps([
                {
                    "uuid": "LEGACY-UUID-1",
                    "name": "My Old Deck Card",
                    "games": [{"name": "Hollow Knight"}, {"name": "Elden Ring"}],
                }
            ]),
            encoding="utf-8",
        )
        old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = str(legacy_dir)
        try:
            catalog = backend.load_catalog(self.root / "fresh_catalog.json")
            self.assertIn("LEGACY-UUID-1", catalog["cards"])
            self.assertEqual(catalog["cards"]["LEGACY-UUID-1"]["name"], "My Old Deck Card")
            self.assertEqual(len(catalog["cards"]["LEGACY-UUID-1"]["games"]), 2)
        finally:
            if old_xdg is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = old_xdg

    def test_cli_scan_executes(self) -> None:
        catalog_path = self.root / "cli_catalog.json"
        proc = subprocess.run(
            [sys.executable, str(BACKEND_PATH), "--catalog", str(catalog_path), "scan"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["event"], "snapshot")
        self.assertIsInstance(data["cards"], list)

    def test_vdf_bom_and_case_insensitive_libraryfolders(self) -> None:
        vdf_path = self.root / "libraryfolders.vdf"
        bom_vdf = "\ufeff" + SAMPLE_LIBRARYFOLDERS_VDF.replace('"libraryfolders"', '"LibraryFolders"')
        vdf_path.write_text(bom_vdf, encoding="utf-8")
        card_mount = self._make_steam_deck_card("bom_card")
        res = backend.link_steam_library(library_root=card_mount, vdf_path=vdf_path)
        self.assertTrue(res["ok"])
        self.assertIn(os.path.realpath(card_mount), backend.read_steam_library_paths(vdf_path))
        res_unlink = backend.unlink_steam_library(card_mount, vdf_path=vdf_path)
        self.assertTrue(res_unlink["ok"])
        self.assertTrue(res_unlink["removed"])

    def test_device_path_validation_rejects_traversal(self) -> None:
        self.assertFalse(backend.cmd_mount("/dev/../etc/passwd")["ok"])
        self.assertFalse(backend.cmd_eject("/dev/sda1;rm -rf /")["ok"])
        self.assertFalse(backend.cmd_mount("/tmp/fake")["ok"])
        self.assertTrue(backend._is_valid_device_path("/dev/mmcblk0p1"))
        self.assertTrue(backend._is_valid_device_path("/dev/disk/by-uuid/1234-ABCD"))

    def test_empty_libraryfolders_links_at_index_1_and_unlinks(self) -> None:
        vdf_path = self.root / "libraryfolders.vdf"
        vdf_path.write_text('"libraryfolders"\n{\n}\n', encoding="utf-8")
        card_mount = self._make_steam_deck_card("empty_vdf_card")
        res_link = backend.link_steam_library(library_root=card_mount, vdf_path=vdf_path)
        self.assertTrue(res_link["ok"])
        self.assertEqual(res_link["index"], "1")
        res_unlink = backend.unlink_steam_library(card_mount, vdf_path=vdf_path)
        self.assertTrue(res_unlink["ok"])
        self.assertTrue(res_unlink["removed"])

    def test_watcher_exits_promptly_on_sigterm(self) -> None:
        catalog_path = self.root / "watch_catalog.json"
        proc = subprocess.Popen(
            [sys.executable, str(BACKEND_PATH), "--catalog", str(catalog_path), "watch"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert proc.stdout is not None
            first_line = proc.stdout.readline()
            self.assertIn('"event":"snapshot"', first_line)
            proc.terminate()
            rc = proc.wait(timeout=3)
            self.assertEqual(rc, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)


if __name__ == "__main__":
    unittest.main()
