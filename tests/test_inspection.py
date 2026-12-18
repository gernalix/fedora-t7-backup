"""No host T7, credential provider, systemd manager or live notifications."""
import json
import os
from contextlib import contextmanager
from pathlib import Path
import runpy
import stat
import struct
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
APP = runpy.run_path(str(ROOT / "scripts/t7-restic-inspect"))["handle"].__globals__
DASH = runpy.run_path(str(ROOT / "scripts/t7-dashboard"))["draw"].__globals__
SETUP = runpy.run_path(str(ROOT / "scripts/t7-inspection-setup"))["install"].__globals__
Refused = APP["Refused"]


class EndpointTests(unittest.TestCase):
    def test_uid_and_kernel_endpoint_are_the_entire_request(self):
        peer = Mock(spec=["getpeername", "getsockname", "getsockopt"])
        inspect = Mock(return_value={"read_only": True})
        progress = Mock(return_value={})
        with patch.object(APP["pwd"], "getpwnam", return_value=SimpleNamespace(pw_uid=42)), \
                patch.dict(APP, inspect=inspect, progress=progress):
            for uid in (0, 41, 43):
                peer.getsockopt.return_value = struct.pack("3i", 12, uid, 42)
                with self.assertRaisesRegex(Refused, "account"):
                    APP["handle"](peer, "inspect")
            peer.getsockopt.return_value = struct.pack("3i", 12, 42, 42)
            for path, service in (("/run/arbitrary", "inspect"),
                                  ("/run/t7-restic-copies.sock", "progress"),
                                  ("/run/t7-restic-progress.sock", "inspect")):
                peer.getsockname.return_value = path
                with self.assertRaisesRegex(Refused, "operation"):
                    APP["handle"](peer, service)
            inspect.assert_not_called()
            for path, mode in APP["ENDPOINTS"].items():
                peer.getsockname.return_value = path
                service = "progress" if mode == "progress" else "inspect"
                self.assertEqual(APP["handle"](peer, service)["mode"], mode)
            self.assertEqual([x.args[0] for x in inspect.call_args_list], ["copies", "history", "structure"])
            progress.assert_called_once_with()

    def test_private_status_releases_only_validated_counts(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            f = base / "t7-restic-backup-result.abc123.json"
            f.touch()
            data = {
                "last-backup.json": json.dumps({"snapshot_id": "4"*64, "bytes_processed": 70,
                                               "files_processed": 3, "private": "do-not-export"}),
                "maintenance.state": "last_light=11\nlast_prune=12\nlast_full=13\nprivate=do-not-export",
                f.name: 'partial\n{"message_type":"status","bytes_done":7,"total_bytes":14,'
                         '"seconds_remaining":12,"private":"do-not-export"}\n'
                         '{"message_type":"status","bytes_done":true,"total_bytes":1}\n{',
            }
            def read(path, _, **kw):
                return data[path.name].encode(), 1234
            with patch.dict(APP, RUN=base, STATE=base, protected=read):
                row = APP["progress"]()
                self.assertEqual(row["last"], {"snapshot": "44444444", "saved": 1234,
                                               "bytes_processed": 70, "files_processed": 3})
                self.assertEqual(row["maintenance"], {"last_light": 11, "last_full": 13, "last_prune": 12})
                self.assertEqual(row["progress"], {"bytes_done": 7, "total_bytes": 14,
                                                   "seconds_remaining": 12, "updated": 1234})
                self.assertNotIn("do-not-export", json.dumps(row))

    def test_denies_links_permissions_stale_data(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "p"
            p.write_bytes(b"0123456789")
            linked = Path(d) / "linked"
            linked.symlink_to(p)
            with self.assertRaises(OSError):
                APP["protected"](linked, 4)
            st = dict(st_uid=0, st_nlink=1, st_mode=stat.S_IFREG | 0o600, st_size=10, st_mtime=time.time())
            for invalid in ({"st_uid": 1}, {"st_nlink": 2}, {"st_mode": stat.S_IFREG | 0o640},
                            {"st_mode": stat.S_IFIFO | 0o600}, {"st_mtime": time.time() - 20}):
                with patch("os.fstat", return_value=SimpleNamespace(**(st | invalid))), self.assertRaises(Refused):
                    APP["protected"](p, 4, tail=True)
            with patch("os.fstat", return_value=SimpleNamespace(**st)):
                self.assertEqual(APP["protected"](p, 4, tail=True)[0], b"6789")
                with self.assertRaisesRegex(Refused, "size"):
                    APP["protected"](p, 4)

    def test_service_files_are_opt_in_and_isolated(self):
        units = ROOT / "systemd/inspect"
        for name in ("progress", "inspect"):
            unit = (units / f"t7-restic-{name}@.service").read_text()
            sock = (units / f"t7-restic-{name}.socket").read_text()
            for line in ("Accept=yes", "SocketMode=0660", "SocketUser=root", "SocketGroup=daniele"):
                self.assertIn(line, sock)
            for line in ("NoNewPrivileges=yes", "StandardInput=socket", "StandardOutput=null",
                         "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes", "StandardError=null"):
                self.assertIn(line, unit)
            self.assertNotIn("t7-restic-backup.service", unit)
            if name == "progress":
                self.assertIn("CapabilityBoundingSet=\n", unit)
                self.assertNotIn("Credential", unit)
                self.assertIn("PrivateDevices=yes", unit)
            else:
                for line in ("Requires=t7-restic-vault-prepare.service", "After=t7-restic-vault-prepare.service",
                             "LoadCredential=restic-password:", "DeviceAllow=/dev/disk/by-label/T7_BACKUP r",
                             "PrivateMounts=yes"):
                    self.assertIn(line, unit)
                self.assertIn("MaxConnections=1\n", sock)
        self.assertEqual(set(APP["ENDPOINTS"]), {str(v) for v in DASH["SOCKETS"].values()})
        self.assertEqual(set(APP["ENDPOINTS"]), {s.split("=", 1)[1] for p in units.glob("*.socket")
                                                for s in p.read_text().splitlines() if s.startswith("ListenStream=")})


class RepositoryTests(unittest.TestCase):
    def test_require_every_temporary_mount_to_be_private(self):
        run = Mock()
        flags = SimpleNamespace(f_flag=os.ST_RDONLY)
        with patch("os.unshare", create=True), patch.object(os, "CLONE_NEWNS", 0x20000, create=True), \
                patch("os.statvfs", return_value=flags), patch.dict(APP, output=run):
            for value in ("private", "private\nprivate"):
                run.return_value = value
                APP["private_namespace"]()
            for value in ("", "private\nshared", "slave\nprivate", "private,shared", "shared"):
                run.return_value = value
                with self.assertRaisesRegex(Refused, "namespace"):
                    APP["private_namespace"]()
            flags.f_flag = 0
            with self.assertRaisesRegex(Refused, "root_writable"):
                APP["private_namespace"]()

    def test_existing_locks_remain_visible_and_original_is_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            source = base / "locks"
            source.mkdir()
            name = "b" * 64
            (source / name).write_bytes(b"existing")
            private = Mock()
            private.stat.return_value.st_dev = -1
            target = Mock()
            private.__truediv__ = Mock(return_value=target)
            @contextmanager
            def bind(path, kind, tmp):
                self.assertEqual((path, kind, tmp), (source, "--bind", str(private)))
                target.write_bytes.assert_called_once_with(b"existing")
                yield
            ro = SimpleNamespace(f_flag=os.ST_RDONLY)
            rw = SimpleNamespace(f_flag=0)
            with patch.dict(APP, mounted=bind), patch.object(Path, "samefile", return_value=True), \
                    patch("os.statvfs", side_effect=[ro, ro, rw]):
                with APP["temporary_locks"](base, private):
                    self.assertEqual((source / name).read_bytes(), b"existing")
            (source / "foreign").touch()
            with patch("os.statvfs", return_value=ro), self.assertRaisesRegex(Refused, "locked"):
                with APP["temporary_locks"](base, private):
                    self.fail("unexpected lock accepted")

    def test_device_substitution_and_absence_refused(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"T7_DISK_BY_ID": d + "/absent", "T7_PART_BY_ID": d + "/part"}
            with self.assertRaisesRegex(Refused, "absent"):
                APP["identity"](cfg)
            for file in cfg.values():
                Path(file).touch()
            with self.assertRaisesRegex(Refused, "identity"):
                APP["identity"](cfg)

    def test_reject_foreign_filesystem_and_committed_mount(self):
        cfg = {"T7_UUID": "test", "T7_LABEL": "T7_BACKUP", "T7_PART_BY_ID": "fixture"}
        for props in ("TYPE=ext4\nUUID=other\nLABEL=T7_BACKUP",
                      "TYPE=ext4\nUUID=test\nLABEL=other", "TYPE=xfs\nUUID=test\nLABEL=T7_BACKUP"):
            with patch.dict(APP, output=lambda *a: props), self.assertRaisesRegex(Refused, "identity"):
                APP["check_superblock"](cfg)
        for row in ("1 2 8:1 / /elsewhere rw", "1 2 9:1 / /mnt/T7_BACKUP rw"):
            with patch.object(Path, "read_text", return_value=row), self.assertRaisesRegex(Refused, "busy"):
                APP["unmounted"](os.makedev(8, 1))

    def test_active_backup_or_locked_device_never_mounted(self):
        with tempfile.TemporaryDirectory() as d:
            locks = [Path(d) / name for name in ("first", "second")]
            for f in locks:
                f.touch()
            fake = SimpleNamespace(st_uid=0, st_nlink=1, st_mode=stat.S_IFREG | 0o600)
            with patch.dict(APP, LOCKS=locks, output=lambda *a: "activating"), \
                    patch("os.fstat", return_value=fake):
                with self.assertRaisesRegex(Refused, "busy"), APP["locked"]():
                    self.fail("accepted active writer")
                with locks[1].open() as stream, patch.dict(APP, output=lambda *a: "inactive"):
                    APP["fcntl"].flock(stream, APP["fcntl"].LOCK_EX)
                    with self.assertRaisesRegex(Refused, "busy"), APP["locked"]():
                        self.fail("accepted locked repository")
            with patch.dict(APP, LOCKS=(Path(d) / "new",)):
                with self.assertRaisesRegex(Refused, "no_locks"), APP["locked"]():
                    self.fail("created a lock")
                self.assertFalse((Path(d) / "new").exists())

    def test_no_repository_link_escape(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d).resolve()
            for name in ("keys", "index", "snapshots", "data", "locks"):
                (repo / name).mkdir()
            (repo / "config").touch()
            (repo / "data/aa").mkdir()
            APP["require_repo"](repo, repo.stat().st_dev)
            (repo / "data/aa/x").symlink_to(repo / "config")
            with self.assertRaisesRegex(Refused, "repo"):
                APP["require_repo"](repo, repo.stat().st_dev)

    def test_command_allowlist_output_and_locks(self):
        def fake(args, **kw):
            self.assertEqual(args[:5], ["/usr/bin/setpriv", "--no-new-privs", "--bounding-set=-all",
                                        "--inh-caps=-all", "--ambient-caps=-all"])
            self.assertIn(args[-2], {"check", "snapshots"})
            self.assertEqual(args[-1], "--json")
            self.assertNotIn("--no-lock", args)
            self.assertNotIn("--read-data", args)
            self.assertEqual(kw["stderr"], subprocess.DEVNULL)
            reply = ([{"time": "2026-09-10T01:02:03Z", "id": "a"*64, "paths": ["private"]}]
                     if args[-2] == "snapshots" else {"message_type": "summary", "num_errors": 0})
            return SimpleNamespace(returncode=0, stdout=json.dumps(reply).encode())
        def call(mode):
            return APP["restic"](mode, "view", "cache", "cred")
        with patch("subprocess.run", side_effect=fake):
            for bad in ("backup", "prune", "unlock", "restore", "repair", "--option", "../foo"):
                with self.assertRaisesRegex(Refused, "operation"):
                    call(bad)
            self.assertEqual(call("history"), {"count": 1, "dates": ["2026-09-10"], "first": "2026-09-10"})
            self.assertTrue(call("structure")["structure_ok"])
        for rc, cause in ((11, "locked"), (12, "credential")):
            with patch("subprocess.run", return_value=SimpleNamespace(returncode=rc)) as run:
                with self.assertRaisesRegex(Refused, cause):
                    call("structure")
                run.assert_called_once()

    def test_error_always_attempts_unmount(self):
        target = Path("/fixture")
        call = Mock()
        with patch.dict(APP, output=call), patch.object(Path, "is_mount", side_effect=[True, False]):
            with self.assertRaisesRegex(Refused, "wrong"):
                with APP["mounted"](target, "fixture"):
                    raise Refused("wrong")
            self.assertEqual(call.call_args_list[-1].args[0], "/usr/bin/umount")
        with patch.dict(APP, output=call), patch.object(Path, "is_mount", return_value=True):
            with self.assertRaisesRegex(Refused, "unmount"), APP["mounted"](target, "fixture"):
                pass


class DesktopTests(unittest.TestCase):
    def test_structure_failure_and_missing_confirmation_are_not_a_success(self):
        with patch.object(Path, "exists", return_value=True), patch.object(Path, "is_block_device", return_value=True), \
                patch("os.path.ismount", return_value=False), patch.dict(DASH, checking=lambda: False,
                        command=lambda *a: "inactive", query=lambda mode: {"ok": True, "read_only": True}):
            with self.assertRaises(ValueError):
                DASH["report"]("copies")
        for error in ({"ok": False}, {"ok": True, "structure_ok": False}):
            with patch.dict(DASH, report=lambda mode: error), patch("builtins.print"):
                self.assertEqual(DASH["show_report"]("structure"), 1)

    def test_autonomous_percent_and_stale_rejection(self):
        p = {"progress": {"bytes_done": 21, "total_bytes": 60, "seconds_remaining": 19, "updated": 98}}
        with patch.object(Path, "exists", return_value=True), patch("time.time", return_value=101), \
                patch.dict(DASH, query=lambda mode: p, command=Mock(side_effect=AssertionError)):
            self.assertEqual(DASH["restic_status"](90, False), (21, 60, 19))
            self.assertIsNone(DASH["protected_status"](100))
            p["progress"]["updated"] = 84
            self.assertIsNone(DASH["protected_status"](1))

    def test_mount_hidden_during_inspection_suppresses_disconnect(self):
        messages = ["job=a phase=start ok", "backup=success", "unmount=success", "notification=success"]
        state = "ActiveState=inactive\nResult=success\nInvocationID=" + "a"*32
        with patch.dict(DASH, command=lambda *a: state, checking=lambda: True,
                        events=lambda *a: enumerate(messages, 1)), patch.object(Path, "read_text", return_value=""):
            text = "\n".join(DASH["draw"]([], None, False, 70)[0])
            self.assertIn("non scollegare", text)
            self.assertNotIn("puoi scollegare", text)

    def test_missing_drive_and_active_job_no_connection(self):
        with patch.object(Path, "exists", return_value=True), patch.dict(DASH, query=Mock(side_effect=AssertionError)):
            with patch.object(Path, "is_block_device", return_value=False):
                self.assertEqual(DASH["report"]("copies")["error"], "absent")
            with patch.object(Path, "is_block_device", return_value=True), patch.dict(DASH, checking=lambda: True):
                self.assertEqual(DASH["report"]("structure")["error"], "busy")


class InstallationTests(unittest.TestCase):
    def test_extra_group_member_blocks_activation(self):
        owner = SimpleNamespace(pw_name="daniele", pw_uid=42, pw_gid=42)
        group = SimpleNamespace(gr_gid=42, gr_mem=["someone"])
        with patch("grp.getgrnam", return_value=group), patch("pwd.getpwnam", return_value=owner), \
                patch("pwd.getpwall", return_value=[owner]):
            with self.assertRaises(SystemExit):
                SETUP["verify_account"]()
            group.gr_mem = []
            self.assertEqual(SETUP["verify_account"](), 42)

    def test_create_once_rollback_and_revocation(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            units = base / "system"
            units.mkdir()
            helper = base / "worker"
            ctl = Mock(return_value="0")
            with patch.dict(SETUP, SYSTEM=units, HELPER=helper, ctl=ctl, run=Mock(), trusted=Mock(),
                            verify_account=lambda: 42, verify_sockets=Mock(side_effect=ValueError),
                            ENDPOINTS=()):
                data = {helper: b"fixture", units / "unit": b"test"}
                with self.assertRaises(ValueError):
                    SETUP["install"](data)
                self.assertFalse(any(f.exists() for f in data))
                ctl.assert_any_call("disable", "--now", *SETUP["SOCKETS"], check=False)
                with patch.dict(SETUP, verify_sockets=Mock()):
                    SETUP["install"](data)
                    self.assertEqual(stat.S_IMODE(helper.stat().st_mode), 0o755)
                    with self.assertRaises(SystemExit):
                        SETUP["install"](data)
                    ctl.return_value = "1"
                    with self.assertRaises(SystemExit):
                        SETUP["remove"](data)
                    self.assertTrue(helper.exists())
                    ctl.return_value = "0"
                    SETUP["remove"](data)
                    self.assertFalse(any(f.exists() for f in data))


if __name__ == "__main__":
    unittest.main()
