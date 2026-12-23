"""Synthetic recovery kit tests. Never call the host disk, services or provider."""
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import runpy
import secrets
import shutil
import sqlite3
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
APP = runpy.run_path(str(ROOT / "scripts/t7-recover"))["main"].__globals__
R = APP["recovery"]
Stop = R.Stop


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)


def fixture(root):
    uid, gid = max(os.getuid(), 1000), os.getgid()
    put(root / "etc/passwd", f"demo:x:{uid}:{gid}::/home/demo:/bin/bash\n")
    put(root / "etc/machine-id", "a" * 32)
    put(root / "etc/systemd/system/custom.service", "[Service]\nExecStart=/bin/false\n")
    put(root / "etc/fstab", "old-disk / ext4 defaults 0 0\n")
    put(root / "boot/old-kernel", "old")
    put(root / "home/demo/.config/dconf/user", "desktop")
    put(root / "home/demo/notes", "PRIVATE-CONTENT\n")
    os.chmod(root / "home/demo/notes", 0o640)
    (root / "home/demo/alias").hardlink_to(root / "home/demo/notes")
    (root / "home/demo/link").symlink_to("/absent/never/dereference")
    put(root / "usr/local/bin/tool", "inert")
    put(root / "var/lib/example/app.db", "example")
    manifest = root / R.MANIFEST
    put(manifest / "os-release.txt", 'NAME="Fedora Linux"\nVERSION_ID=45\nID=fedora\n')
    put(manifest / "rpm-all.txt", "test-app-2.0-1.fc45.x86_64\nlib-extra-3-4.noarch\n"
        "kernel-core-7.3.10-300.fc45.x86_64\n")
    put(manifest / "rpm-userinstalled.txt", "test-app-0:2.0-1.fc45.x86_64\n")
    put(manifest / "flatpak-system.txt", "org.example.App\tstable\tx86_64\t2.2\tflathub\n")
    put(manifest / "flatpak-user.txt", "")
    put(manifest / "systemd-enabled.txt", "UNIT FILE STATE PRESET\ncustom.service enabled disabled\n"
        "other.service disabled enabled\n1 unit files listed.\n")
    (manifest / "databases").mkdir()
    with contextlib.closing(sqlite3.connect(root / R.DATABASE)) as db:
        db.executescript("CREATE TABLE periodic_metrics(i INT); INSERT INTO periodic_metrics VALUES(2),(3);")


def installed(target, source):
    put(target / "etc/passwd", (source / "etc/passwd").read_text())
    put(target / "etc/fstab", "new-disk / btrfs defaults 0 0\n")
    put(target / "etc/machine-id", "b" * 32)
    put(target / "usr/lib/os-release", "ID=fedora\nVERSION_ID=45\n")
    put(target / "home/demo/notes", "new")
    put(target / "usr/local/bin/fresh", "keep")
    (target / "var/lib").mkdir(parents=True)
    (target / "etc/systemd/system").mkdir(parents=True)


@contextlib.contextmanager
def temporary_owner():
    # A user-namespace test owns its directory but not / or the host's /tmp.
    with patch.object(R, "protected_directory", lambda p: R.plain(p, directory=True)):
        yield


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.work = self.base / "work"
        self.root = self.work / "files"
        self.target = self.base / "new"
        self.cli = APP["parser"]()

    def prepare(self):
        fixture(self.root)
        R.save(self.work / "snapshot.json", {"id": "a" * 64, "verified": True})
        installed(self.target, self.root)
        with contextlib.redirect_stdout(io.StringIO()):
            return R.review(self.work)

    def test_inventory_and_selection_treat_manifest_as_data(self):
        plan = self.prepare()
        self.assertEqual(plan["rpm_requested"], ["test-app.x86_64"])
        self.assertEqual(plan["rpm_all"], ["lib-extra.noarch", "test-app.x86_64"])
        self.assertEqual(plan["rpm_manual"], ["kernel-core.x86_64"])
        self.assertEqual(plan["flatpak-system"], [("flathub", "app/org.example.App/x86_64/stable")])
        self.assertEqual(plan["systemd"], ["custom.service"])
        self.assertEqual(plan["monitor_rows"], 2)
        self.assertNotIn("PRIVATE-CONTENT", (self.work / "piano.json").read_text())
        self.assertEqual((self.work / "piano.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(R.packages("--danger-1-2.noarch\n/path-2-3.noarch\nfoo;sh-1-2.i686"), (set(), 3))
        self.assertEqual(R.packages("gpg-pubkey-01234567-12457abc.(none)\n"), (set(), 0))
        self.assertEqual(R.flatpaks("org.ex.App\tbeta\tx86_64\t\t-source\n"
                                    "not a valid app\n"), ([], 2))
        self.assertEqual(R.units("--now enabled\n../a.service enabled\n"), [])
        for arg in ("../escape", "/etc", "rpm", "systemd", "fedora-system-monitor"):
            args = self.cli.parse_args(["files", str(self.work), str(self.target), "--data", arg])
            with self.assertRaises(Stop):
                R.selected(self.root, self.target, plan, args)
        with self.assertRaises(Stop):
            R.selected(self.root, self.target, plan, self.cli.parse_args(
                ["files", str(self.work), str(self.target), "--unit", "t7-restic-backup.service"]))

    def test_incomplete_or_unsafe_copies_are_refused(self):
        self.prepare()
        marker = self.work / "snapshot.json"
        R.save(marker, {"id": "a" * 64, "verified": False})
        with self.assertRaises(Stop):
            R.review(self.work)
        db = self.root / R.DATABASE
        wal = Path(str(db) + "-wal")
        wal.touch()
        with self.assertRaises(Stop):
            R.database(self.root)
        wal.unlink()
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.executescript("CREATE TABLE p(id INTEGER PRIMARY KEY); "
                               "CREATE TABLE c(pid INTEGER REFERENCES p(id)); INSERT INTO c VALUES(99);")
        with self.assertRaises(Stop):
            R.database(self.root)
        db.write_text("invalid database")
        with self.assertRaises(sqlite3.DatabaseError):
            R.database(self.root)
        db.unlink()
        self.assertIsNone(R.database(self.root))
        db.symlink_to(self.root / "etc/passwd")
        with self.assertRaises(Stop):
            R.database(self.root)
        (self.root / R.MANIFEST).rename(self.base / "elsewhere")
        (self.root / R.MANIFEST).symlink_to(self.base / "elsewhere")
        with self.assertRaises(Stop):
            R.inventory(self.root)

    def test_snapshot_identity_is_exact_and_unique(self):
        restic = APP["Restic"](self.base, self.base / "key")
        row = dict(id="c" * 64, paths=["/home", "/etc", "/var/lib"], tags=["fedora-system"],
                   time="2026-01-03T00:00:00Z")
        with patch.object(restic, "query", return_value=[
                row, dict(row, id="c" * 8 + "d" * 56), dict(row, paths=["/home"]), dict(row, tags=[])]):
            self.assertEqual(len(restic.snapshots()), 2)
            for prefix in ("latest", "a" * 7, "f" * 8, "c" * 8, "/home", "--help"):
                with self.assertRaises(Stop):
                    restic.select(prefix)
        with patch.object(restic, "query", side_effect=[[row], {"snapshots_count": 1, "total_size": 0,
                                                                "total_file_count": 7}]):
            with self.assertRaises(Stop), contextlib.redirect_stdout(io.StringIO()):
                restic.select("c" * 12)
        for code in (1, 3, 10, 11, 12):
            with self.assertRaises(Stop):
                restic.check(code)
        self.assertTrue({"unlock", "prune", "init", "--no-lock"}.isdisjoint(restic.argv))

    def test_capacity_btrfs_inodes_and_work_lock(self):
        fs = SimpleNamespace(f_frsize=1024**2, f_bavail=150, f_files=0, f_favail=0)
        snap = dict(size=50 * 1024**2, count=3)
        with patch("os.statvfs", return_value=fs):
            Rcheck = APP["capacity"]
            Rcheck(self.base, snap)
            fs.f_files = 40
            with self.assertRaisesRegex(Stop, "inode"):
                Rcheck(self.base, snap)
            fs.f_favail, fs.f_bavail = 40, 100
            with self.assertRaisesRegex(Stop, "spazio"):
                Rcheck(self.base, snap)
        with temporary_owner(), R.locked_work(self.base):
            with self.assertRaises(Stop), R.locked_work(self.base):
                self.fail("double lock")

    def test_machine_mounts_accounts_and_paths(self):
        plan = self.prepare()
        target, root = self.target, self.root
        args = self.cli.parse_args(["files", str(self.work), str(target), "--standard"])
        for bad_id in ("a" * 32, "", "one"):
            put(target / "etc/machine-id", bad_id)
            with self.assertRaises(Stop):
                R.new_system(root, target, plan)
        put(target / "etc/machine-id", "d" * 32)
        put(target / "usr/lib/os-release", "ID=fedora\nVERSION_ID=44\n")
        with self.assertRaises(Stop):
            R.new_system(root, target, plan)
        put(target / "etc/passwd", "demo:x:9999:9999::/home/demo:/bin/sh\n")
        with self.assertRaises(Stop):
            R.selected(root, target, plan, args)
        trees = {Path("home/demo"): Path("home/demo")}
        put(target / "etc/fstab", "disk /home btrfs defaults 0 0\n")
        for mounts in ({target}, {target, target / "home", target / "home/demo/media"}):
            with self.assertRaises(Stop):
                R.preflight(root, target, trees, mounts)
        (target / "home").rename(target / "away")
        (target / "home").symlink_to(target / "away")
        with self.assertRaises(Stop):
            R.preflight(root, target, trees, {target, target / "home"})

    def test_repository_configuration_and_gates(self):
        t7 = APP["inspection"]()
        self.assertEqual(t7.BACKUP, ROOT / "scripts/t7-restic-backup")
        with patch.dict(APP, command=Mock(return_value="Filesystem state: clean\n"
                                        "Filesystem features: needs_recovery")):
            with self.assertRaises(Stop):
                APP["check_ext4"]("synthetic")
        other = Mock()
        other.stat.return_value.st_dev = -1
        with self.assertRaisesRegex(Stop, "sul T7"):
            APP["check_storage"](self.base, self.base)
        with patch.dict(APP, command=Mock(side_effect=["/dev/fixture", "part\ndisk"])):
            with self.assertRaises(Stop):
                APP["check_storage"](self.base, other)
        with patch.dict(APP, command=Mock(side_effect=["/dev/fixture", "crypt\npart\ndisk"])):
            APP["check_storage"](self.base, other)
        fake = Mock()
        fake.Refused = t7.Refused
        with patch.dict(APP, doctor=Mock(), inspection=lambda: fake,
                        resolve_disk=Mock(side_effect=Stop("DIM"))):
            with self.assertRaises(Stop), APP["repository"]():
                self.fail("no repository before identity")
        fake.locked.assert_not_called()
        fake.mounted.assert_not_called()

    def test_pinned_binary_and_credential_protection(self):
        fake = self.base / "restic"
        fake.write_text("untrusted")
        with patch.dict(APP, PORTABLE=fake, command=Mock()):
            with self.assertRaisesRegex(Stop, "impronta"):
                APP["executable"]()
            APP["command"].assert_not_called()
        with temporary_owner(), patch.dict(APP, KEY=fake, command=Mock()):
            fake.chmod(0o644)
            with self.assertRaisesRegex(Stop, "credenziale"):
                APP["check_key"]()
            APP["command"].assert_not_called()
        with patch.dict(APP, PORTABLE=self.base / "absent", command=Mock(
                return_value='{"version":"0.19.1"}')), patch("os.access", return_value=True), \
                patch("os.unshare", create=True):
            with self.assertRaisesRegex(Stop, "0.20.0"):
                APP["doctor"]()

    def test_damaged_monitor_does_not_block_independent_data(self):
        self.prepare()
        put(self.root / R.DATABASE, "broken")
        put(self.root / "home/demo/.config/autostart/fixture.desktop", "inert")
        with contextlib.redirect_stdout(io.StringIO()):
            plan = R.review(self.work)
        self.assertTrue(plan["monitor_error"])
        self.assertEqual(plan["login_review"]["demo"], [".config/autostart/fixture.desktop"])
        for flag in ("--monitor", "--standard"):
            args = self.cli.parse_args(["files", str(self.work), str(self.target), flag])
            with self.assertRaises(Stop):
                R.selected(self.root, self.target, plan, args)
        args = self.cli.parse_args(["files", str(self.work), str(self.target), "--local"])
        self.assertEqual(R.selected(self.root, self.target, plan, args),
                         {Path("usr/local"): Path("usr/local")})

    def test_no_live_or_overlapping_target(self):
        with temporary_owner():
            with self.assertRaises(Stop):
                R.offline_target(self.work, Path("/"), {Path("/")})
            self.target.mkdir()
            with self.assertRaises(Stop):
                R.offline_target(self.work, self.target, set())
            with self.assertRaises(Stop):
                R.offline_target(self.base, self.target, {self.target})

    def test_cloned_machine_needs_explicit_mode_and_distinct_hardware(self):
        plan = self.prepare()
        disk = {"type": "disk", "serial": "SOURCE-01", "wwn": "eui.001122", "tran": "nvme",
                "rm": False, "children": [{"type": "crypt", "mountpoints": ["/home", "/"]}]}
        layout = self.root / R.MANIFEST / "lsblk.json"
        R.save(layout, {"blockdevices": [disk]})
        with self.assertRaises(Stop):
            R.new_system(self.root, self.target, plan, True)
        put(self.target / "etc/machine-id", "a" * 32)
        with self.assertRaises(Stop):
            R.new_system(self.root, self.target, plan)
        for candidate in (disk, dict(disk, serial="NEWER-02"), dict(disk, wwn="eui.334455"),
                          dict(disk, tran="usb"), dict(disk, wwn=None), dict(disk, rm=True)):
            with patch.object(R, "command", side_effect=["/dev/fixture", json.dumps({
                    "blockdevices": [{"type": "crypt", "children": [candidate]}]})]):
                with self.assertRaises(Stop):
                    R.new_system(self.root, self.target, plan, True)
        with patch.object(R, "drive_at", return_value=("other-02", "eui.445566")):
            self.assertEqual(R.new_system(self.root, self.target, plan, True),
                             ("other-02", "eui.445566"))
            R.save(layout, {"blockdevices": [disk, disk]})
            with self.assertRaises(Stop):
                R.new_system(self.root, self.target, plan, True)
        R.save(layout, {"blockdevices": [disk]})
        args = self.cli.parse_args(["files", str(self.work), str(self.target), "--after-image",
                                    "--local", "--apply"])
        with patch.object(R, "mountpoints", return_value={self.target}), \
                patch.object(R, "offline_target"), patch.object(R, "live_directory", return_value=False), \
                patch.object(R, "drive_at", side_effect=[("new", "new"), ("other", "other")]), \
                self.assertRaises(Stop):
            R.files(self.work, plan, args)
        self.assertFalse((self.target / ".autorelabel").exists())

    def test_preview_software_missing_repos_and_readback(self):
        plan = self.prepare()
        args = self.cli.parse_args(["software", str(self.work)])
        plan["flatpak-system"].append(("missing", "app/org.example.Other/x86_64/stable"))
        installed = []
        calls = []

        def fake(*argv, **kwargs):
            calls.append(argv)
            if argv[0] == "rpm":
                return "\n".join(["base.noarch", *installed])
            if argv[0] == "systemctl":
                self.assertEqual(argv[1], "list-unit-files")
                return ""
            if argv[0] == "dnf5":
                self.assertEqual(argv[-2:], ("--", "test-app.x86_64"))
                self.assertNotIn("--allowerasing", argv)
                installed.append(argv[-1])
                return ""
            self.assertEqual(argv[0], "/usr/bin/flatpak")
            if argv[1] == "list":
                return "org.example.App/x86_64/stable\n" if "app" in installed else ""
            if argv[1] == "remotes":
                return "flathub\n"
            self.assertEqual(argv[1], "install")
            self.assertEqual(argv[-2], "flathub")
            installed.append("app")
            return ""

        with patch.object(R, "new_system"), patch.object(R, "command", side_effect=fake), \
                contextlib.redirect_stdout(io.StringIO()):
            R.software(self.work, plan, args)
            self.assertEqual(installed, [])
            args.apply = True
            with self.assertRaisesRegex(Stop, "parziale"):
                R.software(self.work, plan, args)
            self.assertEqual(installed, ["test-app.x86_64", "app"])
            status = json.loads((self.work / "software.json").read_text())
            self.assertEqual(status["rpm"], [])
            self.assertEqual(status["rpm_all_missing"], ["lib-extra.noarch"])
            self.assertEqual(status["unit_review"], ["custom.service"])
            self.assertFalse(status["flatpak-system"][0]["configured"])
            plan["flatpak-system"].pop()
            R.software(self.work, plan, args)
            self.assertEqual(installed, ["test-app.x86_64", "app"])

    def test_correct_user_flatpak_boundary(self):
        with patch.object(R, "command") as run:
            R.flatpak_command("user", "demo", "install", "origin", "ref")
            self.assertEqual(run.call_args.args[:4], ("runuser", "-u", "demo", "--"))
            self.assertIn("HOME=/home/demo", run.call_args.args)
            self.assertEqual(run.call_args.args[-4:], ("install", "--user", "origin", "ref"))

    def test_failed_transfer_never_replaces_destination(self):
        self.prepare()
        src, dst = self.root / "home/demo", self.target / "home/demo"
        with patch.object(R, "transfer", side_effect=[True, False]):
            with self.assertRaises(Stop):
                R.promote(src, dst, "d" * 64)
        self.assertEqual((dst / "notes").read_text(), "new")
        with patch.object(R, "transfer", return_value=True), \
                patch.object(Path, "rename", side_effect=[None, OSError("copy failed")]):
            with self.assertRaises(OSError):
                R.promote(src, dst, "f" * 64)

    @unittest.skipUnless(shutil.which("rsync"), "requires rsync")
    def test_clone_reuses_only_regular_files_and_rechecks_bytes(self):
        source, image = self.base / "snapshot", self.base / "image"
        outside = self.base / "unrelated"
        for root, contents in ((source, "next"), (image, "past")):
            put(root / "sub/notes", contents)
            os.utime(root / "sub/notes", (1710000000, 1710000000))
            put(root / "sub/unchanged", "same")
            os.link(root / "sub/unchanged", root / "link")
        put(outside / "notes", "risk")
        put(image / "excluded", "old-only")
        put(source / "other/notes", "safe")
        (image / "other").symlink_to(outside, target_is_directory=True)
        (source / "alias").symlink_to("sub/notes")
        (image / "alias").symlink_to(outside / "notes")
        os.mkfifo(image / "pipe")
        put(source / "pipe", "data")
        calls = []

        def clone(new, op, old):
            calls.append(os.fstat(old).st_ino)
            os.write(new, os.read(old, 16))

        with patch.object(R.fcntl, "ioctl", side_effect=clone):
            fresh = self.base / "private"
            R.transfer(source, fresh, image=image)
        self.assertEqual(len(calls), 3)
        self.assertNotIn((outside / "notes").stat().st_ino, calls)
        self.assertTrue(R.transfer(source, fresh, verify=True))
        self.assertEqual((fresh / "sub/notes").read_text(), "next")
        self.assertEqual((image / "sub/notes").read_text(), "past")
        self.assertEqual((fresh / "alias").readlink(), Path("sub/notes"))
        self.assertTrue((fresh / "link").samefile(fresh / "sub/unchanged"))
        self.assertFalse((fresh / "link").samefile(image / "link"))
        self.assertFalse((fresh / "excluded").exists())
        self.assertEqual((image / "excluded").read_text(), "old-only")
        self.assertEqual((outside / "notes").read_text(), "risk")
        put(fresh / "unexpected", "preserve")
        self.assertFalse(R.transfer(source, fresh, verify=True))
        self.assertEqual((fresh / "unexpected").read_text(), "preserve")

    @unittest.skipUnless(shutil.which("rsync"), "requires rsync")
    def test_nocow_falls_back_but_io_error_keeps_original(self):
        source, image = self.base / "snapshot", self.base / "image"
        put(source / "notes", "next")
        put(image / "notes", "past")
        run = R.command

        def filesystem(cmd, *args, **kwargs):
            if cmd == "findmnt":
                return "btrfs\n"
            return run(cmd, *args, **kwargs)

        with patch.object(R, "command", side_effect=filesystem), \
                patch.object(R.fcntl, "ioctl", side_effect=OSError(errno.EIO, "read error")):
            with self.assertRaises(OSError):
                R.promote(source, image, "d" * 64, after_image=True)
        self.assertEqual((image / "notes").read_text(), "past")
        with patch.object(R, "command", side_effect=filesystem), \
                patch.object(R.fcntl, "ioctl", side_effect=OSError(errno.EOPNOTSUPP, "nocow")):
            R.promote(source, image, "a" * 64, after_image=True)
        self.assertEqual((image / "notes").read_text(), "next")
        original = self.base / (".t7-" + "a" * 12 + "-image") / "originale"
        self.assertEqual((original / "notes").read_text(), "past")

    def test_repository_locks_and_unmount_on_restic_failure(self):
        env = Mock()
        env.Refused = Stop
        env.config.return_value = {"T7_PART_BY_ID": "by-id"}
        env.LOCKS = [self.base / name for name in ("connect", "backup")]
        events = []

        @contextlib.contextmanager
        def lock():
            events.append("lock")
            try:
                yield
            finally:
                events.append("unlock")

        @contextlib.contextmanager
        def mount(volume, *args):
            self.assertIn("rw,nodev,nosuid,noexec,noatime", args)
            events.append("mount")
            try:
                yield
            finally:
                events.append("umount")

        env.locked = lock
        env.mounted = mount
        volume = self.base / "volume"
        volume.mkdir()
        # Emulate only the two distinct device numbers, never mount anything.
        original = Path.stat

        def fake_stat(path, *args, **kwargs):
            if path == volume:
                return SimpleNamespace(st_dev=-1, st_mode=stat.S_IFDIR, st_ino=10)
            return original(path, *args, **kwargs)

        env.identity.return_value = (-1, "1")
        with patch.dict(APP, doctor=Mock(), inspection=lambda: env, resolve_disk=Mock(), check_key=Mock(),
                        check_ext4=Mock()), patch("os.unshare", create=True), \
                patch.object(os, "CLONE_NEWNS", 0x20000, create=True), \
                patch("tempfile.mkdtemp", return_value=str(volume)), \
                patch.object(Path, "stat", fake_stat), patch.object(Path, "is_mount", return_value=False):
            with self.assertRaisesRegex(Stop, "synthetic"), APP["repository"]() as restic:
                self.assertEqual(restic.path, volume / "restic-fedora")
                events.append("restore")
                raise Stop("synthetic")
        self.assertEqual(events, ["lock", "mount", "restore", "umount", "unlock"])
        env.require_repo.assert_called_once()

    @unittest.skipUnless(shutil.which("restic") and shutil.which("rsync"), "requires Restic and rsync")
    def test_disposable_restic_restore_resume_and_offline_promotion(self):
        src, repo, key = self.base / "source", self.base / "repo", self.base / "fixture.key"
        fixture(src)
        key.write_text(secrets.token_hex(32))
        restic = APP["Restic"](repo, key)
        for args in (["init"], ["backup", "--tag", "fedora-system", "."]):
            subprocess.run([*restic.argv, *args], env=R.ENV, check=True, capture_output=True,
                           cwd=src, timeout=90)
        real = restic.query("snapshots")
        # A non-root test backs up "." inside a temp directory. The stored tree
        # has the production layout. Relocate only the snapshot's input labels.
        real[0]["paths"] = ["/home", "/etc", "/var/lib"]
        original = restic.query
        output = io.StringIO()
        with patch.object(restic, "query", side_effect=lambda *a: real if a[0] == "snapshots"
                          else original(*a)), contextlib.redirect_stdout(output):
            snap = restic.select(real[0]["id"][:12])
        self.assertGreater(snap["count"], 10)
        self.assertGreater(snap["size"], 1000)
        with temporary_owner(), patch.dict(APP, check_storage=Mock()), contextlib.redirect_stdout(output):
            with patch.object(restic, "restore", side_effect=Stop("interrupted")):
                with self.assertRaisesRegex(Stop, "interrupted"):
                    APP["stage"](restic, snap, self.work, False)
            with self.assertRaises(Stop):
                R.review(self.work)
            put(self.root / "home/demo/notes", "partial")
            with self.assertRaises(Stop):
                APP["stage"](restic, dict(snap, id="d" * 64), self.work, True)
            APP["stage"](restic, snap, self.work, True)
            with self.assertRaises(Stop):
                APP["stage"](restic, snap, self.work, True)
            plan = R.review(self.work)
        self.assertEqual(plan["monitor_rows"], 2)
        self.assertEqual((self.root / "home/demo/notes").read_bytes(), (src / "home/demo/notes").read_bytes())
        self.assertFalse(list((repo / "locks").iterdir()))
        self.assertEqual(restic.query("snapshots")[0]["id"], snap["id"])
        installed(self.target, self.root)
        args = self.cli.parse_args(["files", str(self.work), str(self.target), "--standard",
                                    "--data", "example", "--unit", "custom.service"])
        with temporary_owner(), patch.object(R, "mountpoints", return_value={self.target}), \
                patch.object(R, "live_directory", return_value=False), \
                patch.object(R, "offline_target"), contextlib.redirect_stdout(output):
            R.files(self.work, plan, args)
            self.assertEqual((self.target / "home/demo/notes").read_text(), "new")
            self.assertFalse((self.target / ".autorelabel").exists())
            args.apply = True
            R.files(self.work, plan, args)
            R.files(self.work, plan, args)
        home = self.target / "home/demo"
        self.assertEqual((home / "notes").read_bytes(), (src / "home/demo/notes").read_bytes())
        self.assertEqual((home / "notes").stat().st_mode & 0o777, 0o640)
        self.assertTrue((home / "alias").samefile(home / "notes"))
        self.assertEqual(os.readlink(home / "link"), "/absent/never/dereference")
        self.assertEqual((home / ".config/dconf/user").read_text(), "desktop")
        saved = self.target / "home" / (".t7-" + snap["id"][:12] + "-demo/originale/notes")
        self.assertEqual(saved.read_text(), "new")
        self.assertTrue((self.target / ".autorelabel").is_file())
        self.assertIn("fstab", json.loads((self.work / "configurazioni.json").read_text()))
        self.assertEqual((self.target / "etc/machine-id").read_text(), "b" * 32)
        self.assertIn("new-disk", (self.target / "etc/fstab").read_text())
        self.assertFalse((self.target / "boot/old-kernel").exists())
        self.assertTrue((self.target / "etc/systemd/system/custom.service").is_file())
        self.assertEqual((self.target / "var/lib/example/app.db").read_text(), "example")
        self.assertEqual((self.target / R.MONITOR / "monitor.sqlite3").read_bytes(),
                         (src / R.DATABASE).read_bytes())
        self.assertNotIn("PRIVATE-CONTENT", output.getvalue())


if __name__ == "__main__":
    unittest.main()
