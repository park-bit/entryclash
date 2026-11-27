# EntryClash

Two Python packages can both install a command called `dotenv`. `which dotenv` (or `where.exe dotenv` on Windows) shows the launcher on your path. EntryClash shows **which packages claim that name**, including in wheels you haven't installed yet.

Run it with Python 3.10 or newer. The [single-file CLI](https://github.com/park-bit/entryclash/releases/download/v0.1.0/entryclash.py) uses only the standard library.

## Try a real clash

From a checkout, download two small wheels into an empty `wheelhouse` directory. Neither package needs to be installed.

```sh
python -m pip download --no-cache-dir --no-deps --only-binary=:all: --require-hashes -r examples/dotenv.txt -d wheelhouse
python entryclash.py wheelhouse
```

```text
dotenv
  dotenv-cli==3.4.1 -> dotenv_cli.cli:main
  python-dotenv==1.0.1 -> dotenv.__main__:cli
Packages checked: 2 | Conflicting commands: 1
```

The second command exits with `1`: either package installed into the same scripts directory would have to share the `dotenv` launcher. If you need both CLIs, give each its own virtual environment and invoke each environment's executable explicitly.

## Everyday use

| Question | Command |
| --- | --- |
| Does anything in this environment clash? | `python entryclash.py` |
| Who declares `pytest` here? | `python entryclash.py --command pytest` |
| What would clash after installing these wheels here? | `python entryclash.py --against-env wheelhouse` |
| What will collide in a clean install? | `python entryclash.py --json wheelhouse` |

Use the `python` **from the environment you want to inspect**. A wheel directory is read one level deep. Supply one wheel per distribution for a single target environment; alternative builds aren't installed together. In `--against-env` mode a wheel replaces the installed version's declarations, just as an upgrade would. The report includes any existing clashes that would remain. Wheels alone are compared only with one another. EntryClash does not download dependencies.

In CI, point it at the wheels your build already resolved. Exit codes: **0** = no matching collision, **1** = at least one collision, **2** = unusable input. `--command NAME` limits the check to that command. `--json` includes each declaration's original spelling, entry-point group, and Python target.

EntryClash reads `console_scripts` and `gui_scripts` metadata. It reports declarations, not which executable won a previous install. Shell aliases, loose scripts and ordinary Python modules are outside its scope. Comparison is case-insensitive on Windows; use `--ignore-case` or `--no-ignore-case` to match the target filesystem when checking elsewhere.

## Credits and feedback

Daniel Habenicht [described the CLI overwrite problem in pip](https://github.com/pypa/pip/issues/10863). The reader follows the [PyPA entry points specification](https://packaging.python.org/en/latest/specifications/entry-points/). The demo uses published wheels from [dotenv-cli](https://github.com/venthur/dotenv-cli) and [python-dotenv](https://github.com/theskumar/python-dotenv); neither is bundled here.

If a launcher gives a surprising result, [open an issue](https://github.com/park-bit/entryclash/issues) with the package names and versions, OS, command you ran, and what you expected. To run the tests: `python -m unittest discover -s tests -v`.

Maintained by [park-bit](https://github.com/park-bit). [MIT license](LICENSE).
