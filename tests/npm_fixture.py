"""The one install of a pinned npm fixture (tests/fixtures/<name>: package.json and package-lock.json).

    folder = npm_fixture.install("typescript", check)

copies the fixture to a temporary folder and runs `npm ci --ignore-scripts --no-audit --no-fund` there, under a
home of its own, so only the locked versions are fetched and no install script runs. It answers the folder (its node_modules is the install), or
None after saying why: under CI (CI is set) a failed install is a failed check, locally a skip line.
"""
import os
import shutil
import subprocess
import tempfile

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def copy_and_install(name, dest=None):
    """(folder, None) after a good `npm ci`, (None, the error) otherwise."""
    folder = dest or os.path.join(tempfile.mkdtemp(), name)
    home = tempfile.mkdtemp()  # npm reads no ~/.npmrc and writes no cache of the person's
    shutil.copytree(os.path.join(FIXTURES, name), folder, dirs_exist_ok=True)
    try:
        ci = subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=folder, capture_output=True,
                            text=True, timeout=300, env={**os.environ, "HOME": home})
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)
    return (folder, None) if ci.returncode == 0 else (None, ci.stderr.strip()[-500:] or "npm ci exit %d" % ci.returncode)


def install(name, check, dest=None):
    folder, error = copy_and_install(name, dest)
    if folder:
        return folder
    if os.environ.get("CI"):
        check("npm ci of tests/fixtures/" + name, False, error)
    else:
        print("skip %s cases: npm ci of tests/fixtures/%s failed (%s)" % (name, name, error[-200:]))
    return None
