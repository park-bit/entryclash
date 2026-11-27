# Checking a command when `RECORD` is missing

`RECORD` is the installer's list of files for a Python distribution. Without it, EntryClash can still read declared entry points, but it can miss a script the package copied directly. For that script, exit `0` means **no known conflict**, not **no other owner**.

To check a suspected distribution, use the Python interpreter from the affected environment. Replace `sample-alpha` with the distribution name, which can differ from the command name:

```sh
python -c "from importlib.metadata import distribution; d = distribution('sample-alpha'); print(d.version, 'RECORD present' if d.read_text('RECORD') else 'RECORD missing or empty'); print('Installer:', (d.read_text('INSTALLER') or 'unknown').strip())"
```

### If you have the original wheel

Put the **exact wheel used for the installed package** and the **candidate wheel for the other package** in `wheelhouse/`, one wheel per distribution. A saved CI artifact works. If you download a replacement, compare its SHA-256 with the original build or lockfile using [`python -m pip hash`](https://pip.pypa.io/en/stable/cli/pip_hash/). The same version can have different builds.

```sh
python entryclash.py --against-env --command report.cmd wheelhouse
```

EntryClash uses the wheel in place of the installed package's incomplete metadata for this scan. For example, if `sample-alpha` and `sample-beta` both ship `report.cmd`, the command lists both and exits `1`. It doesn't install either wheel or change the environment. This establishes what the wheels **ship**, not which copy is on disk now.

### If you don't have the wheel

Find the path to the actual file (`where.exe` on Windows, `command -v` in a POSIX shell). If it's managed by one of these package managers, query its file database with that path:

| Installer | Example ownership lookup |
| --- | --- |
| [Debian / Ubuntu](https://manpages.debian.org/stable/dpkg/dpkg-query.1.en.html) | `dpkg-query -S /usr/bin/report` |
| [RPM](https://man7.org/linux/man-pages/man8/rpm.8.html) | `rpm -qf /usr/bin/report` |
| [Conda](https://docs.conda.io/projects/conda/en/stable/commands/package.html) | In the affected environment: `conda package --which "/absolute/path/to/report"` |

If neither an exact wheel nor an installer record is available, the filename alone can't tell you which package put it there. For a known starting point, recreate the environment separately from pinned artifacts and keep the wheels. Don't copy a wheel's `RECORD` into the live environment: installers move scripts and generate launchers, so the installed paths can differ. See the [PyPA guidance on missing records](https://packaging.python.org/en/latest/specifications/recording-installed-packages/#the-record-file).
