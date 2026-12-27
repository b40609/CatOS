"""Exercise the shipped batch file on isolated loopback ports, with no developer PATH."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
from zipfile import ZipFile

from build import NAME, ROOT

HOST = "127.0.0.1"


def free_port():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


def get(port, path, body=None, build=None):
    conn = HTTPConnection(HOST, port, timeout=30)
    try:
        headers = {"Origin": f"http://{HOST}:{port}", "Content-Type": "application/json"}
        if build:
            headers["X-CatOS-Build"] = build
        conn.request("GET" if body is None else "POST", path, json.dumps(body) if body else None, headers)
        response = conn.getresponse()
        data = response.read()
        assert response.status == 200, (path, response.status, data[:150])
        return json.loads(data) if path.startswith("/api/") else data
    finally:
        conn.close()


def command(folder, port):
    return [os.environ["COMSPEC"], "/d", "/c", str(folder / "CatOS.bat"), "--no-browser", "--port", str(port)]


@contextmanager
def start(folder, env, port, *, capture_browser=False):
    cmd = command(folder, port)
    if capture_browser:
        cmd = [folder / "runtime/python.exe", "-I", "-B", "-X", "utf8", "-c",
               "import os, launch; os.startfile = lambda url: print('OPEN', url, flush=True); "
               "raise SystemExit(launch.main())", "--port", str(port)]
    then = time.perf_counter()
    with (folder.parent / "console.log").open("wb") as log:
        proc = subprocess.Popen(cmd, cwd=folder.parent, env=env, stdin=subprocess.PIPE,
                                stdout=log, stderr=subprocess.STDOUT)
        try:
            while time.perf_counter() - then < 60:
                data = (folder.parent / "console.log").read_text("utf-8", errors="replace")
                marker = "OPEN " if capture_browser else "CatOS 已啟動  "
                if f"{marker}http://{HOST}:{port}/" in data:
                    assert b'id="root"' in get(port, "/")
                    state = get(port, "/api/paper")
                    print(f"Ready in {time.perf_counter()-then:.2f}s, day {state['step_count']}", flush=True)
                    yield state
                    break
                if proc.poll() is not None or "Traceback" in data or "無法啟動" in data:
                    raise RuntimeError(data)
                time.sleep(0.05)
            else:
                raise TimeoutError(data)
        finally:
            proc.communicate(input=b"\r\n", timeout=30)
        assert proc.returncode == 0


def rejected(folder, env, port, message):
    result = subprocess.run(command(folder, port), cwd=folder.parent, env=env, input=b"\r\n",
                            capture_output=True, timeout=30)
    assert result.returncode and message.encode() in result.stdout and b"http://" not in result.stdout, result


def smoke(tmp, previous, browser):
    current = ROOT / "dist" / (NAME + ".zip")
    old, new = tmp / "第一 版", tmp / "更新 版"
    for source, folder in [(previous or current, old), (current, new)]:
        with ZipFile(source) as archive:
            archive.extractall(folder)
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "COMSPEC")}
    env.update(PATH="", LOCALAPPDATA=str(tmp), USERPROFILE=str(tmp), TEMP=str(tmp), TMP=str(tmp))
    home = tmp / "CatOS" / "Beta"
    with socket.socket() as occupied:
        occupied.bind((HOST, 0))
        occupied.listen()
        rejected(old, env, occupied.getsockname()[1], "連接埠")
        occupied.settimeout(0.1)
        try:
            occupied.accept()
        except TimeoutError:
            pass
        else:
            raise AssertionError("Contacted another listener")
        assert not home.exists()

    port = free_port()
    with start(old, env, port) as first:
        assert first["step_count"] == 0 and sum(s["enabled"] for s in first["strategies"]) == 3
        rejected(new, env, free_port(), "已在執行")
        if browser:
            subprocess.run(["node", Path(__file__).with_name("browser.mjs"), f"http://{HOST}:{port}"],
                           check=True, timeout=90)
        else:
            get(port, "/api/paper/carry", {"enabled": True, "game": first["game"]})
            for i in range(3):
                get(port, "/api/paper/step", {"step_count": i, "game": first["game"]})
        saved = get(port, "/api/paper")
        assert saved["step_count"] == 3 and saved["fills"] and all(s["enabled"] for s in saved["strategies"])
        print("Four strategies:", saved["account"]["total_equity_usdt"], "USDT", len(saved["fills"]), "fills")
    sid = "example-sma-cross"
    (home / "strategies" / sid).mkdir()
    for name in ("strategy.py", "strategy.json"):
        shutil.copyfile(ROOT / "strategies" / sid / name, home / "strategies" / sid / name)
    for folder in (old, new):
        with start(folder, env, port, capture_browser=folder == old) as state:
            for key in ("game", "account", "step_count", "strategies", "positions", "fills", "fundings"):
                assert state[key] == saved[key], key
            build = get(port, "/api/research/version")["build_id"]
            assert get(port, "/api/research/strategy-checks", {"strategy_id": sid}, build)["ok"]
            assert not (folder / "trial-v1").exists()
    assert not (home / "trial-v1" / "sync-v1").exists()
    assert len(list((home / "trial-v1").glob("*/lite_paper.sqlite3"))) == 1
    subprocess.run([new / "runtime/python.exe", "-I", "-B", "-c",
                    "import catos.demo_sync, catos.research_validation_job"], env=env, check=True)
    print("PASS occupied port, lock, paper, Enter, restart, replacement, external strategy worker")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=ROOT / "dist") as tmp:
        smoke(Path(tmp).resolve(), args.previous, args.browser)
