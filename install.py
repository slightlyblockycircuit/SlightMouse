"""One-command setup for SlightMouse.

Run ``python install.py`` and this will create a local virtual environment,
install everything in requirements.txt, and start the app. It is safe to run
again: nothing is downloaded a second time unless you pass ``--update``.

Python 3.10 or newer must already be installed. On macOS you may also need to
grant Accessibility permission to the Python interpreter before the cursor can
be moved.
"""

import argparse
import os
import subprocess
import sys
import venv

ROOT = os.path.dirname(os.path.abspath(__file__))
VENV_DIR = os.path.join(ROOT, ".venv")
REQUIREMENTS = os.path.join(ROOT, "requirements.txt")
MARKER = os.path.join(VENV_DIR, ".slightmouse_installed")


def venv_python():
    if os.name == "nt":
        return os.path.join(VENV_DIR, "Scripts", "python.exe")
    return os.path.join(VENV_DIR, "bin", "python")


def venv_pythonw():
    if os.name == "nt":
        return os.path.join(VENV_DIR, "Scripts", "pythonw.exe")
    return venv_python()


def up_to_date():
    return os.path.isfile(MARKER) and os.path.exists(venv_python())


def install():
    if sys.version_info < (3, 10):
        print("SlightMouse needs Python 3.10 or newer. You have %d.%d."
              % sys.version_info[:2])
        return False

    if not os.path.isfile(REQUIREMENTS):
        print("requirements.txt is missing from %s" % ROOT)
        return False

    if not os.path.exists(venv_python()):
        print("Creating a virtual environment in %s ..." % VENV_DIR)
        try:
            venv.EnvBuilder(with_pip=True).create(VENV_DIR)
        except Exception as exc:
            print("Could not create the virtual environment: %s" % exc)
            return False

    python = venv_python()
    print("Installing dependencies from PyPI (first run can take a minute) ...")
    try:
        subprocess.check_call([python, "-m", "pip", "install", "--upgrade", "pip"])
        subprocess.check_call([python, "-m", "pip", "install", "-r", REQUIREMENTS])
    except (subprocess.CalledProcessError, OSError) as exc:
        print("Installation failed: %s" % exc)
        print("Check your internet connection and try again with --update.")
        return False

    try:
        with open(MARKER, "w", encoding="utf-8") as fh:
            fh.write("SlightMouse dependencies installed\n")
    except OSError:
        pass
    print("Dependencies are ready.")
    return True


def launch():
    launcher = os.path.join(ROOT, "start_slightmouse_v4.pyw")
    target = launcher if os.path.isfile(launcher) else os.path.join(ROOT, "main.py")
    python = venv_pythonw()
    print("Starting SlightMouse ...")
    try:
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | \
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen([python, target], cwd=ROOT, creationflags=flags)
        else:
            subprocess.Popen([python, target], cwd=ROOT, start_new_session=True)
    except OSError as exc:
        print("Could not start SlightMouse: %s" % exc)
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description="Install and start SlightMouse.")
    parser.add_argument("--update", action="store_true",
                        help="Reinstall/upgrade the dependencies even if present.")
    parser.add_argument("--no-launch", action="store_true",
                        help="Install only; do not start the app.")
    args = parser.parse_args()

    if args.update or not up_to_date():
        if not install():
            return 1
    else:
        print("Dependencies are already installed. Use --update to refresh them.")

    if args.no_launch:
        return 0
    return 0 if launch() else 1


if __name__ == "__main__":
    sys.exit(main())
