import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import venv
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[1] / "entryclash.py"


class CommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        cls.addClassCleanup(temp.cleanup)
        venv.EnvBuilder(with_pip=False).create(temp.name)
        cls.bin = Path(temp.name) / ("Scripts" if os.name == "nt" else "bin")
        cls.python = cls.bin / ("python.exe" if os.name == "nt" else "python")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.site = self.root / "site"
        self.site.mkdir()

    def package(self, name, entries=None, version="1.0", installed=False, payload=None):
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
            files["WHEEL"] = "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
            members = {directory + key: value for key, value in files.items()}
            members.update(payload or {})
            record = io.StringIO(newline="")
            writer = csv.writer(record, lineterminator="\n")
            with ZipFile(wheel, "w") as archive:
                for key, text in members.items():
                    data = text.encode("utf-8")
                    archive.writestr(key, data)
                    if not key.endswith("/"):
                        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
                        writer.writerow([key, "sha256=" + digest.decode("ascii"), len(data)])
                writer.writerow([directory + "RECORD", "", ""])
                archive.writestr(directory + "RECORD", record.getvalue())
            return wheel

    def cli(self, *args, status=0):
        # Keep the machine's installed packages out of these comparisons.
        run = subprocess.run(
            [self.python, "-B", str(SCRIPT), "--json", *map(str, args)],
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

    def test_two_wheels_shipping_the_same_cmd_file(self):
        command = "entryclash-demo-report.cmd"
        members = {name: f"{name}-1.0.data/scripts/{command}" for name in ("sample_alpha", "sample_beta")}
        for name, member in members.items():
            self.package(name, payload={member: f"@rem {name}\r\n"})
        result = self.cli(self.root, status=1)
        self.assertEqual(result["conflicts"], 1)
        self.assertEqual([(o["package"], o["group"], o["target"]) for o in result["commands"][command]],
                         [(name, "wheel_scripts", member) for name, member in members.items()])

    def test_only_the_matching_scripts_directory_claims_a_filename(self):
        self.package("alpha", payload={"alpha-1.0.data/scripts/report.cmd": "@rem alpha"})
        self.package("beta", payload={
            "beta/report.cmd": "package data",
            "beta-1.0.data/data/report.cmd": "another install scheme",
            "unrelated-2.0.data/scripts/report.cmd": "not beta's script directory",
            "beta/vendor.data/scripts/report.cmd": "inside a package",
            "beta-1.0.data/scripts/helpers/report.cmd": "a different destination",
            "beta-1.0.data/scripts/report.cmd/": "",
        })
        owners = self.cli(self.root, "--command", "report.cmd")["commands"]["report.cmd"]
        self.assertEqual([o["package"] for o in owners], ["alpha"])

    def test_wheel_file_against_generated_launcher(self):
        self.package("installed", "[console_scripts]\nreport = tool:main", installed=True)
        launcher = "report.exe" if os.name == "nt" else "report"
        other = "report" if os.name == "nt" else "report.exe"
        wheel = self.package("other", payload={f"other-1.0.data/scripts/{other}": "unrelated"})
        self.assertEqual(self.cli(wheel, "--against-env")["conflicts"], 0)
        wheel = self.package("raw", payload={f"raw-1.0.data/scripts/{launcher}": "file"})
        result = self.cli(wheel, "--against-env", "--command", "report", status=1)
        self.assertEqual(result["conflicts"], 1)
        owners, = result["commands"].values()
        self.assertEqual([o["package"] for o in owners], ["installed", "raw"])

    def test_installed_script_record_against_wheel(self):
        self.package("previous", "[console_scripts]\nkeep = previous:main", installed=True)
        record = self.site / "previous-1.0.dist-info" / "RECORD"
        generated = "keep.exe" if os.name == "nt" else "keep"
        with record.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            for path in (self.bin / "report,one.cmd", self.bin / generated,
                         self.bin.with_name(self.bin.name + "-old") / "elsewhere.cmd"):
                writer.writerow([os.path.relpath(path, self.site).replace(os.sep, "/"), "", ""])
        self.assertEqual(self.cli()["conflicts"], 0)  # The recorded launcher is the same claim as its entry point.
        self.assertEqual(self.cli("--command", "elsewhere.cmd")["commands"], {})
        wheel = self.package("candidate", payload={"candidate-1.0.data/scripts/report,one.cmd": "file"})
        result = self.cli("--against-env", wheel, status=1)
        owners = result["commands"]["report,one.cmd"]
        self.assertEqual([(o["package"], o["group"]) for o in owners],
                         [("candidate", "wheel_scripts"), ("previous", "installed_scripts")])

    def test_bundled_entry_point_wrappers_are_not_extra_owners(self):
        wheel = self.package("wrapped", "[gui_scripts]\nview = wrapped:main", payload={
            "wrapped-1.0.data/scripts/view.exe": "bundled launcher",
            "wrapped-1.0.data/scripts/view-script.py": "bundled wrapper",
        })
        result = self.cli(wheel, "--command", "view")
        self.assertEqual([o["group"] for o in result["commands"]["view"]], ["gui_scripts"])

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
