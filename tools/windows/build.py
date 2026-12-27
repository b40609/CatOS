"""Build an audited Windows x64 ZIP from a fresh staging directory."""

from hashlib import sha256
from io import BytesIO
import os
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
NAME = "CatOS-Windows-x64"

MODULES = {
    "catos": """__init__ workspace_api workspace_snapshot trial demo_trial demo_sync okx_demo okx_shared
        live_intel pro_analytics risk ipc strategy_registry strategy_approvals strategy_folder
        data_io reporting optimization research research_api research_service research_catalog research_worker
        research_costs research_daily research_datasets research_donchian research_intraday research_loss_limits
        research_optimization research_overfit research_regimes research_strategy research_trades
        research_validation research_validation_job""",
    "catos_lite": "__init__ process_lock broker config ledger reconciler risk strategies tail_guard",
}
ASSETS = [
    "examples/closed_bar_demo.py", "examples/research-web-synthetic.csv",
    "catos/research_artifacts/sma-trend-sma-parameters-v1.json",
    *(f"catos/research_only_artifacts/{s}.json" for s in (
        "dcm-daily-dcm-daily-preregistered-v1", "dcm-fade-dcm-fade-preregistered-v1",
        "dcm-pullback-dcm-pullback-preregistered-v1", "donchian-breakout-donchian-parameters-v1",
        "donchian-ensemble-donchian-ensemble-preregistered-v1", "tsmom-multi-tsmom-multi-preregistered-v1")),
]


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


def frontend(tmp, out):
    # No local .env, public extras, old dist, or user npm configuration in the staging tree.
    ui = tmp / "ui"
    names = subprocess.check_output(["git", "ls-files", "-z", "src", "public/favicon.ico", "public/robots.txt",
                                    "package.json", "package-lock.json", "tsconfig.json", "index.html",
                                    "vite.config.ts", "vite.local-integration.ts"], cwd=ROOT / UI)
    for name in names.decode().rstrip("\0").split("\0"):
        path = ROOT / UI / name
        if path.resolve() != path or path.suffix not in {".ts", ".tsx", ".css", ".json", ".html", ".ico", ".txt"}:
            raise ValueError(f"Review UI input: {name}")
        (ui / name).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(path, ui / name)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("VITE_")}
    npm = shutil.which("npm.cmd")
    subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=ui, env=env, check=True)
    subprocess.run([npm, "run", "build"], cwd=ui, env=env, check=True)
    for path in (ui / "dist").rglob("*"):
        if path.is_file():
            name = path.relative_to(ui / "dist").as_posix()
            if not re.fullmatch(r"index\.html|favicon\.ico|robots\.txt|assets/[\w.-]+\.(js|css)", name):
                raise ValueError(f"Review UI output: {name}")
            out.write(path, f"app/{UI}/dist/{name}")


def bundle(tmp, target):
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as out:
        out.writestr("CatOS.bat", (HERE / "CatOS.bat").read_text("ascii").replace("\n", "\r\n"))
        out.writestr("開始使用.txt", (HERE / "開始使用.txt").read_text("utf-8").encode("utf-8-sig"))
        out.write(ROOT / "LICENSE", "LICENSE.txt")
        out.write(HERE / "launch.py", "app/launch.py")
        for folder, modules in MODULES.items():
            for module in modules.split():
                name = f"{folder}/{module}.py"
                out.write(ROOT / name, "app/" + name)
        for name in ASSETS:
            out.write(ROOT / name, "app/" + name)
        runtime(tmp, out)
        frontend(tmp, out)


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
    if sys.platform != "win32" or sys.version_info[:2] != (3, 14) or sys.maxsize < 2**32:
        sys.exit("Use Windows x64 Python 3.14")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dist) as directory:
        tmp = Path(directory)
        target = tmp / (NAME + ".zip")
        bundle(tmp, target)
        files = audit(target)
        digest = sha256(target.read_bytes()).hexdigest()
        (dist / (NAME + ".files.txt")).write_text(files, encoding="utf-8")
        (dist / (NAME + ".sha256")).write_text(f"{digest}  {target.name}\n", encoding="ascii")
        target.replace(dist / target.name)
        print(dist / target.name, (dist / target.name).stat().st_size, digest)


if __name__ == "__main__":
    main()
