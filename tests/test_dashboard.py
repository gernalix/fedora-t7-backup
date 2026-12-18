"""Offline dashboard tests. No host status queries or backup repository access."""
import json
from pathlib import Path
import runpy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

DASH = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/t7-dashboard"))
GLOBALS = DASH["draw"].__globals__


class DashboardTests(unittest.TestCase):
    def test_partial_json_and_private_paths(self):
        record = {"message_type": "status", "bytes_done": 20, "total_bytes": 80,
                  "current_files": ["/private"]}
        data = 'broken\n' + json.dumps(record) + '\n{"message_type":'
        status = DASH["latest_status"](data)
        self.assertEqual(status, (20, 80, None))
        pct, info = DASH["progress"]("Copia Restic", 99, [100], status)
        self.assertEqual(pct, 25)
        self.assertNotIn("/private", info)
        for total in (0, 10, None):
            self.assertIsNone(DASH["latest_status"](json.dumps(dict(record, total_bytes=total))))

    def test_time_to_finish(self):
        forecast = DASH["forecast"]
        with patch("time.strftime", return_value="10:00:15") as fmt:
            line = forecast(1000, 60, [300], (25, 100, 15))
            self.assertIn("00:00:15", line)
            self.assertIn("10:00:15", line)
            self.assertIn("(Restic)", line)
            fmt.assert_called_once_with("%H:%M:%S", DASH["time"].localtime(1015))
        for missing in (None, 0, -1, "bad"):
            self.assertIn("00:03:00", forecast(1000, 60, [300], (25, 100, missing)))
        self.assertIn("00:04:00", forecast(1000, 60, [300], None))
        self.assertNotIn("Fine copia", forecast(1000, 300, [300], None))
        self.assertNotIn("Fine copia", forecast(1000, 60, [], (0, 10, None)))
        self.assertNotIn("Fine copia", forecast(1000, 60, [], (10, 10, 0)))

    def test_no_false_completion(self):
        progress = DASH["progress"]
        self.assertEqual(progress("Copia Restic", 60, [150, 100, 120], None)[0], 50)
        self.assertIsNone(progress("Copia Restic", 151, [150, 100, 120], None)[0])
        self.assertIsNone(progress("Copia Restic", 50, [], None)[0])
        self.assertLess(progress("Copia Restic", 1, [], (10, 10))[0], 100)
        self.assertIsNone(progress("Errore del servizio", 100, [10], None)[0])

    def state(self, messages, state="activating", mounts=""):
        info = f"ActiveState={state}\nResult=success\nInvocationID={'a' * 32}\n"
        with patch.dict(GLOBALS, command=lambda *a: info,
                        events=lambda *a: enumerate(messages, 1)), \
                patch.object(Path, "read_text", return_value=mounts):
            return DASH["snapshot"]()[2]

    def test_completion_survives_verbose_retention_in_this_invocation(self):
        invocation = "b" * 32
        info = "ActiveState=inactive\nResult=success\nInvocationID=" + invocation
        messages = ["job=a phase=start ok", "backup=success", "read all filtered data",
                    "no errors were found"] + ["retention output"] * 500 + [
                        "unmount=success", "notification=success"]
        def command(program, *args):
            if program == "/usr/bin/systemctl":
                return info
            self.assertEqual(program, "/usr/bin/journalctl")
            self.assertIn("_SYSTEMD_INVOCATION_ID=" + invocation, args)
            self.assertNotIn("-n", args)
            return "\n".join(json.dumps({"__REALTIME_TIMESTAMP": i * 1000000, "MESSAGE": msg})
                             for i, msg in enumerate(messages, 1))
        with patch.dict(GLOBALS, command=command), patch.object(Path, "read_text", return_value=""):
            lines, _ = DASH["draw"]([], None, False, 70)
            self.assertIn("Completato", lines[2])
            self.assertIn("100%", lines[3])
            self.assertIn("Durata 00:08:25", lines[6])
            self.assertIn("puoi scollegare", lines[-2])
            info = "ActiveState=inactive\nResult=success\nInvocationID="
            self.assertNotEqual(DASH["snapshot"]()[2], "Completato")

    def test_new_start_clears_previous_result(self):
        messages = ["job=a phase=start ok", "backup=success", "unmount=success",
                    "notification=success"]
        self.assertEqual(self.state(messages, "inactive"), "Completato")
        self.assertNotEqual(self.state(messages, "inactive", "1 2 3 / /mnt/T7_BACKUP rw"),
                            "Completato")
        self.assertNotEqual(self.state(messages[:-1], "inactive"), "Completato")
        messages.extend(["job=b phase=start ok", "repository=verified", "INFO backup_start ok"])
        self.assertEqual(self.state(messages), "Copia Restic")
        self.assertEqual(self.state(messages, "failed"), "Errore del servizio")
        self.assertEqual(self.state(messages + ["result=failed"]), "Errore del servizio")
        self.assertIn("manutenzione", self.state(messages + ["backup=success"]))

    def test_full_check_is_separate_from_copy_and_subset(self):
        messages = ["job=a phase=start ok", "repository=verified", "INFO backup_start ok",
                    "backup=success", "read 5.0% of filtered packfiles"]
        self.assertNotEqual(self.state(messages), DASH["FULL"])
        messages[-1] = "read all filtered data"
        self.assertEqual(self.state(messages), DASH["FULL"])
        self.assertNotEqual(self.state(messages + ["no errors were found"]), DASH["FULL"])
        self.assertEqual(self.state(messages, "failed"), "Errore del servizio")
        self.assertEqual(self.state(messages + ["job=b phase=start ok"]), "Controllo disco")

    def test_full_check_rate_and_mount_guards(self):
        check = DASH["full_check"]
        fs = SimpleNamespace(f_blocks=1500, f_bfree=500, f_frsize=1)
        device = SimpleNamespace(st_dev=7, st_rdev=7)
        with patch("os.statvfs", return_value=fs), patch("os.stat", return_value=device):
            cur = (40, 250, 0)
            pct, note, eta = check(500, 60, cur, (30, 200, 0))
            self.assertEqual(pct, 25)
            self.assertIn("Stima", note)
            self.assertIn("00:02:30", eta)
            self.assertIn("Fine verifica", eta)
            self.assertNotIn("Fine verifica", check(500, 60, cur, cur)[2])
            self.assertNotIn("Fine verifica", check(500, 60, cur, (10, 250, 0))[2])
            self.assertIsNone(check(500, 60, (40, 1000, 0), None)[0])
            device.st_rdev = 8
            self.assertIsNone(check(500, 60, cur, None)[0])
        self.assertIsNone(check(500, 60, None, None)[0])

    def test_display_units_and_estimated_marker(self):
        with patch.dict(GLOBALS, snapshot=lambda: (1, 2, "Copia Restic", True),
                        restic_status=lambda *a: None, counters=lambda: (5, 0, 2_000_000_000)), \
                patch("time.time", return_value=62):
            lines, _ = DASH["draw"]([120], (3, 0, 1_980_000_000), False, 68)
        text = "\n".join(lines)
        self.assertIn("≈ 50%", text)
        self.assertIn("Residuo ≈ 00:01:00", text)
        self.assertIn("2.00 GB", text)
        self.assertIn("10.0 MB/s", text)

    def test_root_only_status_no_sudo_by_default(self):
        with patch.object(Path, "glob", return_value=[Path("/run/fixture")]), \
                patch.object(Path, "lstat") as st, patch("os.access", return_value=False), \
                patch.dict(GLOBALS, command=lambda *a: self.fail("unexpected subprocess")):
            st.return_value.st_uid = 0
            st.return_value.st_mode = 0o100600
            st.return_value.st_nlink = 1
            st.return_value.st_mtime = 10**12
            self.assertIsNone(DASH["restic_status"](1, False))
            with patch.dict(GLOBALS, command=self.read_protected_fixture):
                self.assertEqual(DASH["restic_status"](1, True), (7, 42, 30))
            st.return_value.st_mtime = 1
            self.assertIsNone(DASH["restic_status"](5, True))
            st.return_value.st_mtime = 10**12
            st.return_value.st_mode = 0o120777
            self.assertIsNone(DASH["restic_status"](1, True))

    def read_protected_fixture(self, *args):
        self.assertEqual(args, ("/usr/bin/sudo", "-n", "--", "/usr/bin/tail", "-c",
                                "65536", "/run/fixture"))
        return json.dumps({"message_type": "status", "bytes_done": 7, "total_bytes": 42, "seconds_remaining": 30})


if __name__ == "__main__":
    unittest.main()
