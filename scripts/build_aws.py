"""Build Python 3.11 Lambda bundles from Windows or Linux."""
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "terraform/build"
BRONZE = ROOT / "src/01_bronze"


def bundle(name, files):
    with zipfile.ZipFile(BUILD / (name + ".zip"), "w", zipfile.ZIP_DEFLATED) as archive:
        for path, target in sorted(files):
            if path.is_file() and "__pycache__" not in path.parts:
                archive.write(path, target)
    with zipfile.ZipFile(BUILD / (name + ".zip")) as archive:
        if archive.testzip() or not archive.namelist():
            raise ValueError(name)
    print(name, "OK")


def main():
    BUILD.mkdir(exist_ok=True)
    common = BRONZE / "common"
    for name in ("cie10", "renipress", "sien_his", "digemid", "mobile_api"):
        files = [(BRONZE / "lambdas" / name / "handler.py", "handler.py")]
        if name != "mobile_api":
            files.extend((p, p.relative_to(common)) for p in common.rglob("*"))
        bundle(name, files)
    for name, folder in [("layer", "layer"), ("mobile_api_layer", "lambdas/mobile_api")]:
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "python"
            subprocess.run([
                sys.executable, "-m", "pip", "install", "--quiet", "--no-compile",
                "--platform", "manylinux2014_x86_64", "--implementation", "cp",
                "--python-version", "3.11", "--only-binary=:all:", "--target", str(target),
                "-r", str(BRONZE / folder / "requirements.txt"),
            ], check=True)
            bundle(name, [(p, p.relative_to(temp)) for p in target.rglob("*")])


if __name__ == "__main__":
    main()
