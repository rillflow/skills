"""ideation・cross-check・throughlineの利用記録スクリプトscripts/usage_log.pyを検査する。"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "ideation" / "scripts" / "usage_log.py"
COPIES = (ROOT / "skills" / "cross-check" / "scripts" / "usage_log.py",
          ROOT / "skills" / "throughline" / "scripts" / "usage_log.py")
CLEARED = ("SKILL_USAGE_LOG", "XDG_STATE_HOME", "CODEX_THREAD_ID", "CLAUDECODE",
           "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID")


class UsageLogTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.state = self.root / "state"
        self.home.mkdir()
        self.state.mkdir()
        self.default_log = self.state / "skill-usage" / "calls.jsonl"

    def tearDown(self):
        self.temp.cleanup()

    def run_script(self, *args, script=SCRIPT, cwd=None, **env):
        environment = {k: v for k, v in os.environ.items() if k not in CLEARED}
        environment.update({"HOME": str(self.home), "XDG_STATE_HOME": str(self.state),
                            "PYTHONDONTWRITEBYTECODE": "1"})
        environment.update(env)
        return subprocess.run([sys.executable, str(script), *args], env=environment, cwd=cwd,
                              capture_output=True, text=True, timeout=30)

    def enable(self):
        self.default_log.parent.mkdir()

    def lines(self, path=None):
        return [json.loads(line) for line in (path or self.default_log).read_text().splitlines()]

    def record(self, **env):
        return self.run_script("record", "--skill", "ideation", "--mode", "quick", "--trigger", "user", **env)

    def test_disabled_by_default_writes_nothing(self):
        for args in (["record", "--skill", "ideation", "--mode", "quick", "--trigger", "user"],
                     ["outcome", "--id", "0123456789ab", "--result", "adopted"], ["summary"]):
            with self.subTest(command=args[0]):
                result = self.run_script(*args)
                self.assertEqual(0, result.returncode)
                self.assertEqual("usage-log: disabled\n", result.stdout)
        self.assertEqual([], list(self.state.iterdir()))
        self.assertEqual([], list(self.home.iterdir()))

    def test_default_dir_under_home_when_xdg_unset(self):
        result = self.record(XDG_STATE_HOME="")
        self.assertEqual("usage-log: disabled\n", result.stdout)
        (self.home / ".local" / "state" / "skill-usage").mkdir(parents=True)
        result = self.record(XDG_STATE_HOME="")
        self.assertEqual(0, result.returncode)
        self.assertTrue((self.home / ".local" / "state" / "skill-usage" / "calls.jsonl").exists())

    def test_enabled_when_directory_exists(self):
        self.enable()
        result = self.record()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(1, len(self.lines()))

    def test_env_override_path(self):
        target = self.root / "custom.jsonl"
        result = self.record(SKILL_USAGE_LOG=str(target))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(1, len(self.lines(target)))
        self.assertFalse(self.default_log.parent.exists())

    def test_off_disables_even_if_directory_exists(self):
        self.enable()
        result = self.record(SKILL_USAGE_LOG="off")
        self.assertEqual("usage-log: disabled\n", result.stdout)
        self.assertFalse(self.default_log.exists())

    def test_disabled_values_are_case_insensitive_and_trimmed(self):
        self.enable()
        for value in ("OFF", " off ", "0", "False", "NO"):
            with self.subTest(value=value):
                result = self.record(SKILL_USAGE_LOG=value)
                self.assertEqual(("usage-log: disabled\n", 0), (result.stdout, result.returncode))
        self.assertFalse(self.default_log.exists())

    def test_relative_override_is_disabled_and_creates_nothing(self):
        self.enable()
        workdir = self.root / "work"
        workdir.mkdir()
        for value in ("calls.jsonl", "sub/calls.jsonl", "./calls.jsonl"):
            with self.subTest(value=value):
                result = self.record(SKILL_USAGE_LOG=value, cwd=str(workdir))
                self.assertEqual(("usage-log: disabled\n", 0), (result.stdout, result.returncode))
        self.assertEqual([], list(workdir.iterdir()))
        self.assertFalse(self.default_log.exists())

    def test_tilde_override_is_expanded(self):
        result = self.record(SKILL_USAGE_LOG="~/calls.jsonl")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(1, len(self.lines(self.home / "calls.jsonl")))

    def test_record_prints_id_and_writes_expected_keys(self):
        self.enable()
        result = self.record()
        identifier = result.stdout.strip()
        self.assertRegex(identifier, r"^[0-9a-f]{12}$")
        (line,) = self.lines()
        self.assertEqual({"event", "id", "ts", "skill", "mode", "trigger", "tool", "session"}, set(line))
        self.assertEqual(("call", identifier, "ideation", "quick", "user", None, None),
                         (line["event"], line["id"], line["skill"], line["mode"], line["trigger"],
                          line["tool"], line["session"]))
        self.assertRegex(line["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_record_optional_fields_and_tool_detection(self):
        self.enable()
        result = self.run_script("record", "--skill", "cross-check", "--mode", "full", "--trigger", "agent",
                                 "--status", "completed", "--calls", "3", "--rounds", "1",
                                 "--exit-codes", "0,5,-15", CODEX_THREAD_ID="thread-1", CLAUDECODE="1")
        self.assertEqual(0, result.returncode, result.stderr)
        (line,) = self.lines()
        self.assertEqual(("codex", "thread-1", "completed", 3, 1, [0, 5, -15]),
                         (line["tool"], line["session"], line["status"], line["calls"], line["rounds"],
                          line["exit_codes"]))
        self.record(CLAUDE_CODE_ENTRYPOINT="cli", CLAUDE_SESSION_ID="s-2")
        self.assertEqual(("claude", "s-2"), (self.lines()[1]["tool"], self.lines()[1]["session"]))
        self.record(CLAUDE_CODE_ENTRYPOINT="cli", CLAUDE_CODE_SESSION_ID="s-3")
        self.assertEqual(("claude", "s-3"), (self.lines()[2]["tool"], self.lines()[2]["session"]))
        self.record(CLAUDE_SESSION_ID="s-4", CLAUDE_CODE_SESSION_ID="s-5")
        self.assertEqual("s-4", self.lines()[3]["session"])

    def test_exit_codes_with_equals_accepts_leading_negative(self):
        self.enable()
        result = self.run_script("record", "--skill", "cross-check", "--mode", "full", "--trigger", "agent",
                                 "--status", "not_run", "--exit-codes=-15,0")
        self.assertEqual(0, result.returncode, result.stderr)
        (line,) = self.lines()
        self.assertEqual(("not_run", [-15, 0]), (line["status"], line["exit_codes"]))

    def test_free_text_and_invalid_values_are_rejected(self):
        self.enable()
        invalid = (
            ["record", "--skill", "ideation", "--mode", "some sentence", "--trigger", "user"],
            ["record", "--skill", "ideation", "--mode", "Quick", "--trigger", "user"],
            ["record", "--skill", "ideation", "--mode", "quick", "--trigger", "user", "--status", "x" * 33],
            ["record", "--skill", "ideation", "--mode", "quick", "--trigger", "user", "--candidates", "-1"],
            ["record", "--skill", "ideation", "--mode", "quick", "--trigger", "user", "--exit-codes", "0,a"],
            ["record", "--skill", "other", "--mode", "quick", "--trigger", "user"],
            ["outcome", "--id", "not an id", "--result", "adopted"],
            ["outcome", "--id", "0123456789ab", "--result", "great"],
        )
        for args in invalid:
            with self.subTest(args=args):
                self.assertEqual(64, self.run_script(*args).returncode)
        self.assertFalse(self.default_log.exists())

    def test_help_exits_zero(self):
        for args in (["--help"], ["record", "--help"]):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertEqual(0, result.returncode)
                self.assertIn("usage", result.stdout)

    def test_outcome_appends_without_rewriting(self):
        self.enable()
        identifier = self.record().stdout.strip()
        before = self.default_log.read_bytes()
        result = self.run_script("outcome", "--id", identifier, "--result", "modified")
        self.assertEqual(("", 0), (result.stdout, result.returncode))
        self.assertTrue(self.default_log.read_bytes().startswith(before))
        last = self.lines()[-1]
        self.assertEqual({"event", "id", "ts", "result"}, set(last))
        self.assertEqual(("outcome", identifier, "modified"), (last["event"], last["id"], last["result"]))

    def test_summary_counts_latest_outcome_and_malformed_lines(self):
        self.enable()
        first = self.record().stdout.strip()
        second = self.run_script("record", "--skill", "ideation", "--mode", "quick", "--trigger", "agent").stdout.strip()
        self.run_script("record", "--skill", "cross-check", "--mode", "full", "--trigger", "user")
        self.run_script("outcome", "--id", first, "--result", "rejected")
        self.run_script("outcome", "--id", first, "--result", "adopted")
        self.run_script("outcome", "--id", "ffffffffffff", "--result", "ignored")
        with self.default_log.open("a") as log:
            log.write("not json\n[1]\n")
        result = self.run_script("summary")
        self.assertEqual(0, result.returncode, result.stderr)
        rows = {tuple(line.split()[:2]): line.split()[2:] for line in result.stdout.splitlines()[1:3]}
        header = result.stdout.splitlines()[0].split()
        self.assertEqual(["skill", "mode", "calls", "user", "agent", "adopted", "modified", "rejected",
                          "ignored", "no_outcome"], header)
        self.assertEqual(["2", "1", "1", "1", "0", "0", "0", "1"], rows[("ideation", "quick")])
        self.assertEqual(["1", "1", "0", "0", "0", "0", "0", "1"], rows[("cross-check", "full")])
        self.assertIn("outcomes without call: 1", result.stdout)
        self.assertIn("malformed lines: 2", result.stdout)
        self.assertTrue(second)

    def test_summary_skips_invalid_call_fields_without_inflating_counts(self):
        self.enable()
        self.record()
        valid = self.lines()[0]
        invalid_fields = (
            {"trigger": "calls"},
            {"trigger": "adopted"},
            {"trigger": "other"},
            {"skill": "unknown"},
            {"mode": "not a token"},
        )
        with self.default_log.open("a") as log:
            for index, fields in enumerate(invalid_fields):
                entry = dict(valid, id=f"{index:012x}", **fields)
                log.write(json.dumps(entry) + "\n")
        result = self.run_script("summary")
        self.assertEqual(0, result.returncode, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(["ideation", "quick", "1", "1", "0", "0", "0", "0", "0", "1"],
                         lines[1].split())
        self.assertEqual("outcomes without call: 0", lines[2])
        self.assertEqual("malformed lines: 5", lines[3])
        self.assertEqual(4, len(lines))

    def test_summary_rejects_malformed_ids_for_calls_and_outcomes(self):
        self.enable()
        self.record()
        valid = self.lines()[0]
        invalid_ids = ("not-an-id", "", "0123456789AB", "0123456789abc", 123, None)
        with self.default_log.open("a") as log:
            for identifier in invalid_ids:
                log.write(json.dumps(dict(valid, id=identifier)) + "\n")
                log.write(json.dumps({"event": "outcome", "id": identifier,
                                      "result": "adopted"}) + "\n")
        for script in (SCRIPT, *COPIES):
            with self.subTest(script=script.parent.parent.name):
                result = self.run_script("summary", script=script)
                self.assertEqual(0, result.returncode, result.stderr)
                lines = result.stdout.splitlines()
                self.assertEqual(["ideation", "quick", "1", "1", "0", "0", "0", "0", "0", "1"],
                                 lines[1].split())
                self.assertEqual("outcomes without call: 0", lines[2])
                self.assertEqual("malformed lines: 12", lines[3])
                self.assertEqual(4, len(lines))

    def test_write_failure_exits_zero_with_note(self):
        target = self.root / "missing-dir" / "calls.jsonl"
        result = self.record(SKILL_USAGE_LOG=str(target))
        self.assertEqual(0, result.returncode)
        self.assertEqual("", result.stdout)
        self.assertEqual("usage-log: error FileNotFoundError\n", result.stderr)
        readonly = self.root / "readonly"
        readonly.mkdir()
        readonly.chmod(0o500)
        try:
            result = self.record(SKILL_USAGE_LOG=str(readonly / "calls.jsonl"))
        finally:
            readonly.chmod(0o700)
        self.assertEqual(0, result.returncode)
        self.assertRegex(result.stderr, r"^usage-log: error \w+Error\n$")

    def test_file_mode_is_0600(self):
        self.enable()
        self.record()
        self.assertEqual(0o600, stat.S_IMODE(self.default_log.stat().st_mode))

    def test_existing_file_mode_is_reset_to_0600(self):
        self.enable()
        self.default_log.touch()
        self.default_log.chmod(0o644)
        result = self.record()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(0o600, stat.S_IMODE(self.default_log.stat().st_mode))

    def test_copies_are_identical(self):
        for copy in COPIES:
            with self.subTest(copy=copy.parent.parent.name):
                self.assertEqual(SCRIPT.read_bytes(), copy.read_bytes())
                result = self.run_script("--help", script=copy)
                self.assertEqual(0, result.returncode)

    def test_throughline_record(self):
        self.enable()
        script = COPIES[1]
        for mode in ("ask", "prepare", "digest", "next", "status", "check", "weekly"):
            with self.subTest(mode=mode):
                result = self.run_script("record", "--skill", "throughline", "--mode", mode, "--trigger", "agent",
                                         script=script)
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertRegex(result.stdout.strip(), r"^[0-9a-f]{12}$")
        lines = self.lines()
        self.assertEqual(7, len(lines))
        self.assertEqual({"throughline"}, {line["skill"] for line in lines})
        self.assertEqual({"event", "id", "ts", "skill", "mode", "trigger", "tool", "session"}, set(lines[0]))


if __name__ == "__main__":
    unittest.main()
