#!/usr/bin/env python3
"""Find Python packages that would install the same command."""

import argparse
import configparser
import csv
import io
import json
import os
import re
import sys
import sysconfig
import zipfile
import zlib
from dataclasses import dataclass
from email.parser import BytesHeaderParser
from importlib.metadata import distributions
from pathlib import Path


WHEEL_SCRIPTS = "wheel_scripts"
INSTALLED_SCRIPTS = "installed_scripts"


@dataclass
class Package:
    name: str
    version: str
    scripts: list[tuple[str, str, str]]

    @property
    def key(self):
        return re.sub(r"[-_.]+", "-", self.name).lower()


def package_from(metadata, entry_points):
    name = str(metadata.get("Name", ""))
    version = str(metadata.get("Version", ""))
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", name):
        raise ValueError("missing or invalid distribution Name")
    if not version or not version.isprintable():
        raise ValueError(f"missing or invalid Version for {name}")

    ini = configparser.ConfigParser(delimiters=("=",), interpolation=None, default_section="")
    ini.optionxform = str  # Entry point names are case-sensitive in the file.
    ini.read_string(entry_points or "")
    scripts = []
    for group in ("console_scripts", "gui_scripts"):
        if group in ini:
            for command, target in ini[group].items():
                if not command.isprintable() or not target or not target.isprintable():
                    raise ValueError(f"invalid command declaration in [{group}] for {name}")
                scripts.append((command, group, target))
    return Package(name, version, scripts)


def read_member(archive, member):
    limit = 2 * 1024 * 1024
    if archive.getinfo(member).file_size > limit:
        raise ValueError(f"{member} exceeds the 2 MiB metadata limit")
    return archive.read(member)


def wheel_scripts(names, info_dir, entry_names):
    prefix = info_dir.removesuffix(".dist-info") + ".data/scripts/"
    seen = set()
    for member in names:
        if not member.startswith(prefix) or member.endswith("/"):
            continue
        filename = member[len(prefix):]
        if not filename.isprintable() or "\\" in filename or any(p in ("", ".", "..") for p in filename.split("/")):
            raise ValueError(f"invalid wheel script path: {member!r}")
        if filename in seen:
            raise ValueError(f"duplicate wheel script: {member!r}")
        seen.add(filename)
        # pip discards bundled copies of a wheel's own entry-point wrappers.
        basename = filename.rsplit("/", 1)[-1]
        wrapper_for = re.sub(r"(?:\.exe|-script\.py|\.pya)$", "", basename, flags=re.IGNORECASE)
        if wrapper_for not in entry_names:
            yield filename, WHEEL_SCRIPTS, member


def read_wheel(path):
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            metadata = [n for n in names if re.fullmatch(r"[^/]+\.dist-info/METADATA", n)]
            if len(metadata) != 1:
                raise ValueError("expected one top-level .dist-info/METADATA")
            info_dir = metadata[0].rsplit("/", 1)[0]
            member = info_dir + "/entry_points.txt"
            if names.count(member) > 1:
                raise ValueError(f"duplicate {member}")
            headers = BytesHeaderParser().parsebytes(read_member(archive, metadata[0]))
            entries = read_member(archive, member).decode("utf-8") if member in names else ""
            package = package_from(headers, entries)
            entry_names = {name for name, _, _ in package.scripts}
            package.scripts.extend(wheel_scripts(names, info_dir, entry_names))
            return package
    except (OSError, EOFError, ValueError, configparser.Error, zipfile.BadZipFile, RuntimeError, zlib.error) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def wheel_files(paths):
    files = set()
    for path in paths:
        if path.is_dir():
            wheels = [p for p in path.iterdir() if p.is_file() and p.suffix.lower() == ".whl"]
            if not wheels:
                raise ValueError(f"{path}: no .whl files in this directory")
        elif path.is_file() and path.suffix.lower() == ".whl":
            wheels = [path]
        else:
            raise ValueError(f"{path}: expected a local .whl file or wheel directory")
        files.update(p.resolve() for p in wheels)
    return sorted(files)


def launcher_file(name):
    if os.name != "nt":
        return name
    stem, ext = os.path.splitext(name)
    return (stem if ext.startswith(".py") else name) + ".exe"


def recorded_scripts(dist, entry_names, scripts_dir):
    record = dist.read_text("RECORD")
    base = dist.locate_file("")
    if not record or not isinstance(base, (str, os.PathLike)):
        return
    base = os.path.abspath(base)
    prefix = os.path.normcase(scripts_dir) + os.sep
    # RECORD also lists generated launchers. Count those via their entry points only.
    seen = {os.path.normcase(launcher_file(name)) for name in entry_names}
    for row in csv.reader(io.StringIO(record, newline="")):
        if not row or not row[0] or row[0].endswith(("/", os.sep)):
            continue
        path = os.path.normpath(os.path.join(base, row[0]))
        if not os.path.normcase(path).startswith(prefix):
            continue
        if not row[0].isprintable():
            raise ValueError(f"invalid RECORD script path: {row[0]!r}")
        filename = Path(os.path.relpath(path, scripts_dir)).as_posix()
        key = os.path.normcase(filename)
        if key not in seen:
            seen.add(key)
            yield filename, INSTALLED_SCRIPTS, row[0]


def collect(paths, against_env):
    packages = {}
    if against_env or not paths:
        scripts_dir = os.path.abspath(sysconfig.get_path("scripts"))
        for dist in distributions():
            metadata = dist.metadata or {}
            entries = dist.read_text("entry_points.txt")
            if not metadata.get("Name") and not entries:
                continue  # Some environments contain empty leftover metadata directories.
            package = package_from(metadata, entries)
            if package.key not in packages:
                entry_names = {name for name, _, _ in package.scripts}
                package.scripts.extend(recorded_scripts(dist, entry_names, scripts_dir))
                packages[package.key] = package

    candidates = {}
    for path in wheel_files(paths):
        package = read_wheel(path)
        if package.key in candidates:
            raise ValueError(f"two wheels for {package.name}: {candidates[package.key].name} and {path.name}; choose one")
        candidates[package.key] = path
        packages[package.key] = package  # An upgrade replaces all of that project's old claims.
    return packages.values()


def report(packages, command, ignore_case):
    def key(name):
        return name.casefold() if ignore_case else name

    by_file = {}
    for package in sorted(packages, key=lambda p: p.key):
        for declared, group, target in sorted(package.scripts):
            filename = declared if group in (WHEEL_SCRIPTS, INSTALLED_SCRIPTS) else launcher_file(declared)
            by_file.setdefault(key(filename), []).append({
                "package": package.name, "version": package.version, "command": declared,
                "group": group, "target": target,
            })

    commands = {}
    conflicts = 0
    for filename, owners in sorted(by_file.items()):
        spellings = {key(o["command"]) for o in owners}
        if command is not None and key(command) != filename and key(command) not in spellings:
            continue
        if len(owners) > 1:
            conflicts += 1
        elif command is None:
            continue
        # Keep the familiar entry-point name unless it also names a separate file.
        short = filename.removesuffix(".exe")
        label = short if spellings == {short} and short not in by_file else filename
        commands[label] = owners
    return {"packages_checked": len(packages), "conflicts": conflicts, "commands": commands}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheels", nargs="*", type=Path, help="local wheels or wheel directories (default: this interpreter's environment)")
    parser.add_argument("--against-env", action="store_true", help="also compare wheels with this interpreter's installed packages")
    parser.add_argument("--command", metavar="NAME", help="look up a command or installed filename, even if it has just one owner")
    parser.add_argument("--ignore-case", action=argparse.BooleanOptionalAction, default=os.name == "nt", help="compare names without case distinctions (default on Windows)")
    parser.add_argument("--json", action="store_true", help="write the report as JSON")
    args = parser.parse_args(argv)
    try:
        result = report(collect(args.wheels, args.against_env), args.command, args.ignore_case)
    except (OSError, ValueError, configparser.Error, csv.Error) as exc:
        parser.exit(2, f"entryclash: {exc}\n")

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if result["conflicts"]:
            print("SIKE!!")
        for name, owners in result["commands"].items():
            print(name)
            for owner in owners:
                print("  {package}=={version} -> {target}".format(**owner))
        if args.command and not result["commands"]:
            print(f"No matching command found for {args.command!r}.")
        print(f"Packages checked: {result['packages_checked']} | Conflicting commands: {result['conflicts']}")
    return 1 if result["conflicts"] else 0


if __name__ == "__main__":
    sys.exit(main())
