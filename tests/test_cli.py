import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[1] / "entryclash.py"


class CommandTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.site = self.root / "site"
        self.site.mkdir()

    def package(self, name, entries=None, version="1.0", installed=False):
        stem = f"{name.replace('-', '_')}-{version}"
        directory = stem + ".dist-info/"
        files = {"METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"}
        if entries is not None:
            files["entry_points.txt"] = entries
        if installed:
            destination = self.site / directory
            destination.mkdir()
            for key, value in files.items():
                (destination / key).write_text(value, encoding="utf-8")
        else:
            wheel = self.root / (stem + "-py3-none-any.whl")
            with ZipFile(wheel, "w") as archive:
                for key, value in files.items():
                    archive.writestr(directory + key, value)
            return wheel

    def cli(self, *args, status=0):
        # Keep the machine's installed packages out of these comparisons.
        run = subprocess.run(
            [sys.executable, "-B", "-S", str(SCRIPT), "--json", *map(str, args)],
            env={**os.environ, "PYTHONPATH": str(self.site)}, cwd=self.root,
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(run.returncode, status, run.stderr + run.stdout)
        if status == 2:
            self.assertNotIn("Traceback", run.stderr)
            return run.stderr
        return json.loads(run.stdout)

    def test_console_and_gui_share_command_names_but_plugins_do_not(self):
        a = self.package("archive-a", "[console_scripts]\npack = a:cli\n[plugins]\nother = a:plug")
        self.package("archive-b", "[gui_scripts]\npack = b:gui\n[console_scripts]\nother = b:main")
        self.package("library-only")
        result = self.cli(self.root, a, status=1)  # A directory and one of its wheels.
        self.assertEqual(result["packages_checked"], 3)
        self.assertEqual(list(result["commands"]), ["pack"])
        owners = [(r["package"], r["group"], r["target"]) for r in result["commands"]["pack"]]
        self.assertEqual(owners, [("archive-a", "console_scripts", "a:cli"), ("archive-b", "gui_scripts", "b:gui")])
        self.assertEqual(self.cli(self.root, "--command", "other")["commands"]["other"][0]["package"], "archive-b")

    def test_case_folding_can_match_a_different_target_platform(self):
        self.package("one", "[console_scripts]\nFmt = one:fmt")
        self.package("two", "[console_scripts]\nfmt = two:fmt")
        self.assertEqual(self.cli(self.root, "--no-ignore-case")["commands"], {})
        owners = self.cli(self.root, "--ignore-case", "--command", "FMT", status=1)["commands"]["fmt"]
        self.assertEqual([owner["command"] for owner in owners], ["Fmt", "fmt"])

    def test_preview_replaces_old_commands_and_keeps_other_installed_owners(self):
        self.package("my_tool", "[console_scripts]\nold = first:old", installed=True)
        self.package("neighbor", "[console_scripts]\nnew = neighbor:new", installed=True)
        wheel = self.package("My-Tool", "[console_scripts]\nnew = second:new", version="2.0")
        self.package("another", "[console_scripts]\nold = another:old")
        old = self.cli("--command", "old")["commands"]["old"]
        self.assertEqual([o["version"] for o in old], ["1.0"])
        self.assertEqual(self.cli(wheel)["commands"], {})
        preview = self.cli("--against-env", self.root, status=1)["commands"]
        self.assertEqual(list(preview), ["new"])
        self.assertEqual([(o["package"], o["version"]) for o in preview["new"]], [("My-Tool", "2.0"), ("neighbor", "1.0")])

    def test_unusable_inputs_are_errors_rather_than_clean_results(self):
        self.assertIn("no .whl", self.cli(self.root, status=2))
        bad = self.root / "broken.whl"
        bad.write_bytes(b"not a wheel")
        self.assertIn("broken.whl", self.cli(bad, status=2))
        bad.unlink()
        self.package("same-name", version="1.0")
        self.package("same_name", version="2.0")
        self.assertIn("choose one", self.cli(self.root, status=2))


if __name__ == "__main__":
    unittest.main()
