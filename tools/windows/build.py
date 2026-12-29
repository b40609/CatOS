"""Build the Windows x64 viewer in a new directory."""

import ast
from hashlib import sha256
from io import BytesIO

from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
UI = "frontend/cat-os-vite"
EMBED = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip"
DIGEST = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"


def runtime(tmp, out):
    with urlopen(EMBED, timeout=90) as response:
        raw = response.read()
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError("Unexpected Python archive")
    with ZipFile(BytesIO(raw)) as embed:
        for name in embed.namelist():
            if name not in ("python314._pth", "python.cat"):
                out.writestr("runtime/" + name, embed.read(name))
    out.writestr("runtime/python314._pth", "python314.zip\n.\npackages\n../app\n")

    wheels = tmp / "wheels"
    subprocess.run([sys.executable, "-m", "pip", "--isolated", "download", "--disable-pip-version-check",
                    "--index-url", "https://pypi.org/simple", "--only-binary=:all:", "--require-hashes",
                    "-c", ROOT / "requirements-lock.txt", "-r", HERE / "wheels.txt", "-d", wheels], check=True)
    # Use only purelib/platlib wheel contents. Never package pip's absolute-path console launchers.
    for path in sorted(wheels.glob("*.whl")):
        with ZipFile(path) as wheel:
            for name in wheel.namelist():
                if ".data/" in name or name.endswith(".pth"):
                    raise ValueError(f"Wheel requires installation hooks: {name}")
                if not name.endswith("/"):
                    out.writestr("runtime/packages/" + name, wheel.read(name))


BAD_PATH = re.compile(r"(?i)(?:^|/)(?:\.env[^/]*|\.git|outputs|trial-v1|credentials?|secrets?|node_modules|"
                      r"[^/]*\.(?:sqlite3?|db|key|pem|pfx|p12|log)(?:-.*)?)(?:/|$)")
PRIVATE = re.compile(rb"(?i)-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY|\b(?:gh[pousr]_|github_pat_|sk-proj-)[\w-]{20,}|"
                     rb"""(?:api[_-]?key|secret[_-]?key|passphrase)["']?\s*[:=]\s*["'][\w+/=-]{12,}""")
PERSONAL = re.compile(rb"(?i)\bkai\b|[a-z]:[\\/]+(?:users|dev)[\\/]+|\.t3[\\/]+worktrees")


def audit(target):
    seen = set()
    rows = []

    def check(z, prefix=""):
        for item in z.infolist():
            name = prefix + item.filename
            if (name.lower() in seen or BAD_PATH.search(name) or ".." in name.split("/")
                    or name.startswith("/") or "\\" in name or ":" in name or re.search(r"(?i)\bkai\b", name)):
                raise ValueError(f"Unexpected file: {name}")
            seen.add(name.lower())
            data = z.read(item)
            rows.append(f"{sha256(data).hexdigest()}  {len(data):>10}  {name}")
            if name.endswith(".zip"):
                with ZipFile(BytesIO(data)) as nested:
                    check(nested, name + "!/")
                continue
            # Python and wheels are hash-pinned upstream. They contain Unicode names,
            # Python doc examples and runneradmin build paths. Check CatOS inputs separately.
            # Decode UTF-16 text without concatenating unrelated NUL-delimited DLL symbols.
            for blob in (data, data.decode("utf-16-le", "ignore").encode("utf-8")):
                if PRIVATE.search(blob) or (not name.startswith("runtime/") and PERSONAL.search(blob)):
                    raise ValueError(f"Review content before distribution: {name}")

    with ZipFile(target) as archive:
        check(archive)
        print(f"Scanned {len(archive.filelist)} files ({len(rows)} including stdlib), "
              f"{sum(i.file_size for i in archive.filelist)} bytes uncompressed")
    return "\n".join(sorted(rows)) + "\n"


def main():
    ui = ROOT / UI
    subprocess.run([shutil.which("node"), "node_modules/vite/bin/vite.js", "build",
                    "--config", "trial.build.ts"], cwd=ui, check=True)
    target = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        archive = tmp / "trial.zip"
        with ZipFile(archive, "x", compression=ZIP_DEFLATED) as out:
            if len(sys.argv) > 2:
                previous = Path(sys.argv[2])
                if sha256(previous.read_bytes()).hexdigest() != "be91d866cc716ffd7e90fd4a68886b047d7d550518a5a0e706a9e5893907591f":
                    raise ValueError("Unexpected runtime archive")
                with ZipFile(previous) as old:
                    for name in old.namelist():
                        if name.startswith("runtime/"):
                            out.writestr(name, old.read(name))
            else:
                runtime(tmp, out)
            out.write(HERE / "CatOS.bat", "CatOS.bat")
            out.write(HERE / "launch.py", "app/launch.py")
            out.write(HERE / "trial_market.py", "app/tools/windows/trial_market.py")
            out.write(ROOT / "tools/fetch_okx_multi_research.py", "app/tools/fetch_okx_multi_research.py")
            source = (ROOT / "tests/test_catos_lite_cut2.py").read_text("utf-8")
            fake = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "FakeOkxDemoSender")
            out.writestr("app/offline_fixture.py",
                         "import json\nfrom decimal import Decimal\nD = Decimal\nZERO = D(0)\n" + ast.unparse(fake))
            out.write(ROOT / "LICENSE", "LICENSE.txt")
            modules = subprocess.check_output(["git", "ls-files", "catos_lite/*.py", "catos/__init__.py",
                                               "catos/okx_shared.py", "catos/kill_switch.py",
                                               "catos/research_catalog.py", "catos/research.py", "catos/research_costs.py",
                                               "catos/data_io.py", "catos/research_datasets.py", "catos/research_loss_limits.py",
                                               "catos/research_overfit.py", "catos/research_trades.py", "catos/strategy_folder.py",
                                               "catos/reporting.py"], cwd=ROOT)
            for name in modules.decode().splitlines():
                if Path(name).stem not in {"cli", "__main__", "portfolio_daemon"}:
                    data = (ROOT / name).read_bytes()
                    if name == "catos_lite/shadow_follow.py":
                        data = data.replace(b"KAI", b"maintainer")
                    out.writestr("app/" + name, data)
            dist = ui / "dist-trial"
            html = (dist / "trial.html").read_text("utf-8")
            out.writestr("app/ui/index.html", html)
            for name in re.findall(r'"/(assets/[\w.-]+\.(?:js|css))"', html):
                out.write(dist / name, "app/ui/" + name)
        audit(archive)
        # Catch lazy imports (notably the Kill-Switch) inside the isolated runtime itself.
        with ZipFile(archive) as package:
            package.extractall(tmp / "probe")
        subprocess.run([tmp / "probe/runtime/python.exe", "-I", "-B", "-X", "utf8", "-c",
                        "from catos.kill_switch import status; from tools.windows.trial_market import prepare; "
                        "from offline_fixture import FakeOkxDemoSender"], cwd=tmp, check=True)
        with target.open("xb") as dest, archive.open("rb") as src:
            shutil.copyfileobj(src, dest)
        print(target, sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
