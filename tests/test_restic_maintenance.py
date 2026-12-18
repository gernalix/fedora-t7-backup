"""Use real Restic on a disposable directory, without the live entry point."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ResticMaintenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "home/daniele"
        self.repo = self.base / "repository"
        key = self.base / "fixture.key"
        key.write_text(secrets.token_hex(32))
        self.env = {
            "PATH": "/usr/bin:/bin", "HOME": str(self.base), "RESTIC_HOST": "fedora",
            "RESTIC_PASSWORD_FILE": str(key), "RESTIC_REPOSITORY": str(self.repo),
            "RESTIC_CACHE_DIR": str(self.base / "cache"), "TEST_HOME": str(self.home),
        }
        # Relocate the absolute patterns, including the existing exclusion file.
        # The fixture itself is under /tmp, normally excluded from a host backup.
        patterns = (ROOT / "config/excludes.txt").read_text().splitlines()
        (self.base / "excludes").write_text("\n".join(
            str(self.base) + p if p.startswith("/") else p for p in patterns
        ) + "\n")
        source = (ROOT / "scripts/t7-restic-backup").read_text()
        lib, _ = source.split("\nrequire_root\nACTION=", 1)
        self.lib = (lib.replace("/home/daniele/", "$TEST_HOME/")
                    .replace("readonly MOUNT_POINT=/mnt/T7_BACKUP", 'readonly MOUNT_POINT="$HOME"')
                    .replace("readonly EXCLUDES=/etc/t7-restic-backup/excludes.txt",
                             'readonly EXCLUDES="$HOME/excludes"'))
        self.assertNotIn("/home/daniele/", self.lib)
        self.assertNotIn("readonly MOUNT_POINT=/mnt/", self.lib)
        self.restic("init", "--quiet")

    def run_command(self, command, *, script=None):
        result = subprocess.run(command, input=script, cwd=self.base, env=self.env,
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def restic(self, *args):
        return self.run_command(["restic", *args])

    def test_selective_backup_prune_and_verified_restore(self):
        # A real unreferenced pack must disappear even though retention is done.
        garbage = self.base / "obsolete"
        garbage.write_bytes(os.urandom(1024 * 1024))
        self.restic("backup", "--quiet", str(garbage))
        obsolete = self.restic("list", "snapshots").strip()
        kept = {
            "projects/PersonalHub/app/src/main/Source.kt",
            "projects/PersonalHub/app/build/outputs/apk/app.apk",
            "projects/PersonalHub/app/build/intermediates/intermediary_bundle/app.aab",
            "projects/PersonalHub/app/build/intermediates/java_res/sample.pem",
            "projects/PersonalHub/app/build/intermediates/native_symbol_tables/debug.so",
            "projects/PersonalHub/app/build/intermediates/mapping/mapping.txt",
            "projects/PersonalHub/app/build/intermediates/assets/data.db",
            "projects/PersonalHub/app/build/intermediates/dex-other/data",
            "projects/PersonalHub/app/src/test/build/intermediates/dex/example",
            "projects/PersonalHub/signing/private.jks",
            "projects/other/app/build/intermediates/dex/data",
            ".gradle/gradle.properties",
            ".local/state/codex-github-autosync/single-writer/preserved-worktrees/"
            "gernalix_PersonalHub/task/original/feature/sample/build/outputs/bundle/app.aab",
        }
        omitted = {
            ".gradle/caches/download",
            "projects/PersonalHub/app/build/intermediates/dex/debug/classes.dex",
            "projects/PersonalHub/core/common/build/intermediates/built_in_kotlinc/A.class",
            "projects/twig-personal/fs-smb/build/intermediates/runtime_library_classes_dir/B.class",
            ".local/share/codex-github-autosync/worktrees/gernalix_PersonalHub/"
            "task 1/benchmark/build/intermediates/stripped_native_libs/libnew.so",
            ".local/state/codex-github-autosync/single-writer/preserved-worktrees/"
            "gernalix_PersonalHub/task/original/feature/sample/build/intermediates/merged_native_libs/a.so",
        }
        for item in kept | omitted:
            path = self.home / item
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(item)
        self.restic("backup", "--quiet", str(self.home))
        previous, = set(self.restic("list", "snapshots").splitlines()) - {obsolete}
        self.run_command(["bash"], script=self.lib + """
BACKUP_JSON_TMP="$HOME/backup.json"
backup_files "$TEST_HOME"
""")
        latest = json.loads((self.base / "backup.json").read_text().splitlines()[-1])["snapshot_id"]
        self.restic("forget", "--quiet", obsolete)
        before = sum(f.stat().st_size for f in (self.repo / "data").glob("*/*"))
        output = self.run_command(["bash"], script=self.lib + "\nrun_prune\n")
        self.assertIn("index_check=verified", output)
        self.assertIn("space_delta_bytes=", output)
        after = sum(f.stat().st_size for f in (self.repo / "data").glob("*/*"))
        self.assertLess(after, before - 512 * 1024)
        self.assertEqual(set(self.restic("list", "snapshots").splitlines()), {previous, latest})
        for snapshot, expected in ((previous, kept | omitted), (latest, kept)):
            target = self.base / snapshot
            self.restic("restore", "--verify", snapshot, "--target", str(target))
            root = target / self.home.relative_to("/")
            self.assertEqual({str(f.relative_to(root)) for f in root.rglob("*") if f.is_file()}, expected)
            for name in expected:
                self.assertEqual((root / name).read_text(), name)


if __name__ == "__main__":
    unittest.main()
