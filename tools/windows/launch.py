"""Windows ZIP entry point. The socket and the data lock stay owned until shutdown."""

import argparse
import os
from pathlib import Path
import socket
import sys
import threading

import uvicorn

from catos import workspace_api
from catos_lite.process_lock import SingleInstanceLock

HOST = "127.0.0.1"


class DesktopServer(uvicorn.Server):
    async def main_loop(self):
        # Uvicorn only enters this loop after lifespan startup and listen() succeed.
        url = f"http://{HOST}:{self.config.port}/"
        print(f"CatOS 已啟動  {url}", flush=True)
        print("請保留這個視窗。要結束服務，請回到這裡按 Enter。", flush=True)
        if self.open_browser:
            try:
                os.startfile(url)
            except OSError:
                print("無法自動開啟瀏覽器，請複製上方網址。")
        threading.Thread(target=self.wait_for_enter, daemon=True).start()
        await super().main_loop()

    def wait_for_enter(self):
        try:
            if os.read(sys.stdin.fileno(), 1):
                self.should_exit = True
        except OSError:
            pass  # No console input. Ctrl+C is still handled by Uvicorn.


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=workspace_api._port, default=workspace_api.DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((HOST, args.port))
        except OSError:
            print(f"無法使用本機連接埠 {args.port}。若已開啟 CatOS，請回到原視窗。"
                  "否則請聯絡提供檔案的人。未開啟網頁，也沒有停止其他程式。")
            return 2
        local = Path(os.environ["LOCALAPPDATA"])
        if not local.is_absolute() or not (workspace_api.UI_DIST / "index.html").is_file():
            raise ValueError("missing local profile or UI")
        home = local.resolve() / "CatOS" / "Beta"
        if home.resolve() != home:
            raise ValueError("redirected data directory")
        print(f"資料夾  {home}", flush=True)
        lock = SingleInstanceLock(home / ".trial-v1.lock")
        if not lock.acquire(purpose=f"CatOS port {args.port}"):
            print("CatOS 已在執行。請回到原視窗，換版前請先按 Enter 結束。")
            return 2
        try:
            os.environ["CATOS_STRATEGY_HOME"] = str(home)
            (home / "strategies").mkdir(exist_ok=True)
            app = workspace_api.create_app(data_root=home)
            config = uvicorn.Config(app, host=HOST, port=args.port, log_level="warning",
                                    access_log=False, proxy_headers=False, workers=1)
            server = DesktopServer(config)
            server.open_browser = not args.no_browser
            server.run(sockets=[listener])
        finally:
            lock.release()
    print("CatOS 已關閉。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f"無法啟動 CatOS（{type(exc).__name__}）。請確認已完整解壓縮、磁碟可寫入。"
              "請保留原資料，不要覆蓋帳本，並聯絡提供檔案的人。")
        sys.exit(1)
