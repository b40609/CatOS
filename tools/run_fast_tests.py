"""CatOS 後端測試快慢分層執行入口（零 .skip、零假綠燈）。

分層原則：
- 快測試組（Fast Suite，預設）：供本機日常開發與每次 push / PR CI 執行（目標 3 分鐘內完成）。
  完整保留單策略與組合核心邏輯、風控（risk / kill_switch / protection / risk_period）、
  帳務（journal / account_report / reconciliation_gate）、研究回測與保證金模型、錢路徑性質測試、
  歷史修正回歸測試（含 866652e6 / 82b5e6db）與本機自裝檢查（selfhost_doctor / shortcut / soak_guard）。
- 慢測試組（Slow / Nightly Suite）：長時多日歷史重播、多輪 Worker 子行程重啟比對、雙真實行程
  （daemon + uvicorn web）整合、多參數網格研究掃描與 Node UI 子行程 fixture。此組不套用任何 .skip，
  全數歸入每日夜間排程與交付前全套驗證（`unittest discover` 或 `python -B tools/run_fast_tests.py --all`）。

用法：
    .venv/Scripts/python.exe -B tools/run_fast_tests.py               # 執行快測試組（預設多行程加速）
    .venv/Scripts/python.exe -B tools/run_fast_tests.py --workers 1   # 單一行程循序執行快測試組
    .venv/Scripts/python.exe -B tools/run_fast_tests.py --list        # 列出快／慢測試分層明細
    .venv/Scripts/python.exe -B tools/run_fast_tests.py --slow-only   # 僅執行慢測試組
    .venv/Scripts/python.exe -B tools/run_fast_tests.py --all         # 執行全倉測試（快＋慢）
"""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TESTS_DIR = REPO / "tests"
DEFAULT_WORKERS = min(4, max(1, os.cpu_count() or 2))

# 經本機實測剖析歸入夜間全套 CI 與交付前完整 discover 之慢測試／外部子行程整合清單
SLOW_TEST_FILES: dict[str, str] = {
    "test_catos_lite_instances.py": "多策略多日歷史調倉、重試退避與 HTTP 全流程整合重播（~360s）",
    "test_catos_lite_ab_r1_fixes.py": "Phase A/B R1 跨子行程鎖競爭與多輪全量整合驗證（~180s）",
    "test_demo_bot.py": "單幣模擬盤 Bot 多輪完整 Supervisor/Worker 子行程執行與接續（~150s）",
    "test_strategy_folder.py": "資料夾策略多輪真實 Worker 子行程重啟一致性檢查與 HTTP 整合（~149s）",
    "test_catos_lite_ab_r2_fixes.py": "Phase A/B R2 多輪全量調倉、孤兒單與對帳整合重播（~126s）",
    "test_catos_lite_phase_b.py": "獨立 portfolio_daemon 子行程＋uvicorn Web 子行程跨 HTTP 整合（~118s）",
    "test_catos_lite_phase_a.py": "組合模擬盤 Phase A 全量調倉與緊急全平多輪整合（~107s）",
    "test_catos_lite_cut2.py": "組合模擬盤 Cut 2 全量 API 與多腿 Maker-Chase 重播（~102s）",
    "test_redteam_fable_prelive.py": "紅隊 180 天多頁 K 線回補與分段追價斷網長重播（~65s；快速邊界回歸留於快測試）",
    "test_demo_bot_ops.py": "單幣模擬盤 Bot 長時運維與多子行程監看啟動整合（~47s）",
    "test_step2_deployment.py": "核准部署設定全速／逐根 Worker 子行程歷史重播一致性比對（~39s）",
    "test_dcm_study.py": "多組日線／短週期參數網格研究回測批次掃描（~12.5s）",
    "test_local_sim_r4.py": "local-sim R4 控制面多輪歷史重播與對帳整合（~10.2s）",
    "test_local_sim_r4_verify.py": "local-sim R4 重播證據鏈與獨立核驗腳本整合（~10.0s）",
    "test_simulation_ui_w6_fixture.py": "啟動外部 Node 子行程執行舊版模擬介面 W6 fixture（~8.6s）",
    "test_simulation_ui_w8_fixture.py": "啟動外部 Node 子行程執行舊版模擬介面 W8 fixture（~7.1s）",
}

_RAN_RE = re.compile(r"Ran (\d+) tests? in ([0-9.]+)s")
_SKIP_RE = re.compile(r"skipped=(\d+)")
_XFAIL_RE = re.compile(r"expected failures=(\d+)")
_UXPASS_RE = re.compile(r"unexpected successes=(\d+)")


def resolve_test_files(tests_dir: Path = TESTS_DIR) -> tuple[list[Path], list[Path]]:
    """回傳 (fast_files, slow_files)，並強制校驗分層清單無斷頭檔名、無遺漏檔案。"""
    all_files = sorted(tests_dir.glob("test_*.py"))
    by_name = {p.name: p for p in all_files}
    missing = sorted(name for name in SLOW_TEST_FILES if name not in by_name)
    if missing:
        raise RuntimeError(f"SLOW_TEST_FILES 含有不存在於 {tests_dir} 的測試檔：{missing}")
    fast_files = [p for p in all_files if p.name not in SLOW_TEST_FILES]
    slow_files = [by_name[name] for name in sorted(SLOW_TEST_FILES)]
    if len(fast_files) + len(slow_files) != len(all_files):
        raise RuntimeError("測試分層檔案總數與 tests/test_*.py 不一致")
    return fast_files, slow_files


def _ensure_import_paths() -> None:
    for entry in (str(TESTS_DIR), str(REPO)):
        if entry not in sys.path:
            sys.path.insert(0, entry)


def build_suite(files: list[Path], *, tests_dir: Path = TESTS_DIR) -> unittest.TestSuite:
    _ensure_import_paths()
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    for path in files:
        discovered = loader.discover(start_dir=str(tests_dir), pattern=path.name)
        suite.addTest(discovered)
    return suite


def _run_single_file_subprocess(path: Path) -> dict[str, object]:
    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    prefix = os.pathsep.join([str(REPO), str(TESTS_DIR)])
    env["PYTHONPATH"] = f"{prefix}{os.pathsep}{existing_pp}" if existing_pp else prefix
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(TESTS_DIR), "-p", path.name],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        check=False,
    )
    elapsed = time.perf_counter() - t0
    combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
    m = _RAN_RE.search(combined)
    ran = int(m.group(1)) if m else 0
    skipped = int(ms.group(1)) if (ms := _SKIP_RE.search(combined)) else 0
    xfail = int(mx.group(1)) if (mx := _XFAIL_RE.search(combined)) else 0
    uxpass = int(mu.group(1)) if (mu := _UXPASS_RE.search(combined)) else 0
    # Python 3.12+ unittest exits with 5 when a helper script matching test_*.py defines 0 TestCase classes
    ok = (proc.returncode == 0 or (proc.returncode == 5 and ran == 0)) and uxpass == 0
    return {
        "file": path.name,
        "ok": ok,
        "returncode": proc.returncode,
        "tests": ran,
        "skipped": skipped,
        "expected_failures": xfail,
        "elapsed": elapsed,
        "output": combined.strip(),
    }


def _run_parallel(selected: list[Path], *, workers: int, verbose: bool) -> int:
    t0 = time.perf_counter()
    results: list[dict[str, object]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {pool.submit(_run_single_file_subprocess, p): p for p in selected}
        for idx, fut in enumerate(concurrent.futures.as_completed(future_map), start=1):
            res = fut.result()
            results.append(res)
            if verbose or not res["ok"]:
                status = "OK" if res["ok"] else f"FAIL(rc={res['returncode']})"
                print(
                    f"  [{idx:2d}/{len(selected)}] {res['file']}: {res['tests']} tests in {res['elapsed']:.2f}s -> {status}",
                    flush=True,
                )
    elapsed = time.perf_counter() - t0
    total_tests = sum(int(r["tests"]) for r in results)
    total_skipped = sum(int(r["skipped"]) for r in results)
    total_xfail = sum(int(r["expected_failures"]) for r in results)
    failed = [r for r in results if not r["ok"]]

    for r in failed:
        print(f"\n========== FAILED: {r['file']} (exit {r['returncode']}) ==========", file=sys.stderr)
        print(str(r["output"]), file=sys.stderr)

    print(
        f"[run_fast_tests] 完成（workers={workers}）：共 {len(selected)} 檔、執行 {total_tests} 支測試，"
        f"總耗時 {elapsed:.2f}s（failed_files={len(failed)}, skipped={total_skipped}, expectedFailures={total_xfail}）",
        flush=True,
    )
    if total_tests == 0:
        print("[run_fast_tests] 錯誤：未執行到任何測試！", file=sys.stderr)
        return 2
    return 0 if not failed else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run CatOS fast unit/integration test tier (no skipped tests).")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--list", action="store_true", help="列出快測試與夜間慢測試分層清單並結束")
    group.add_argument("--slow-only", action="store_true", help="僅執行歸入夜間全套的慢測試組")
    group.add_argument("--all", action="store_true", help="執行全倉所有測試檔（快＋慢）")
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help=f"並行測試子行程數（預設 {DEFAULT_WORKERS}；傳 1 為單行程循序執行）",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="顯示各測試檔或逐支測試明細")
    args = parser.parse_args(argv)

    fast_files, slow_files = resolve_test_files()

    if args.list:
        print(f"CatOS 後端測試分層總覽：共 {len(fast_files) + len(slow_files)} 檔")
        print(f"  - 快測試組（日常 / PR CI）：{len(fast_files)} 檔")
        print(f"  - 慢測試組（夜間排程 / 全套驗收）：{len(slow_files)} 檔")
        print("\n慢測試組排除清單（歸入夜間全套）：")
        for name, reason in SLOW_TEST_FILES.items():
            print(f"  - {name}: {reason}")
        return 0

    if args.slow_only:
        selected = slow_files
        tier_label = f"慢測試組（{len(selected)} 檔）"
    elif args.all:
        selected = sorted(fast_files + slow_files)
        tier_label = f"全倉測試（{len(selected)} 檔）"
    else:
        selected = fast_files
        tier_label = f"快測試組（{len(selected)} 檔，已排除 {len(slow_files)} 檔長時重播／多行程慢測試至夜間全套）"

    workers = max(1, int(args.workers))
    print(f"[run_fast_tests] 開始執行：{tier_label}（workers={workers}）", flush=True)
    if not args.slow_only and not args.all:
        print(
            "[run_fast_tests] 夜間全套慢測試檔：" + ", ".join(sorted(SLOW_TEST_FILES)),
            flush=True,
        )

    if workers > 1:
        return _run_parallel(selected, workers=workers, verbose=bool(args.verbose))

    t0 = time.perf_counter()
    suite = build_suite(selected)
    runner = unittest.TextTestRunner(verbosity=2 if args.verbose else 1)
    result = runner.run(suite)
    elapsed = time.perf_counter() - t0
    print(
        f"[run_fast_tests] 完成（workers=1）：共 {len(selected)} 檔、執行 {result.testsRun} 支測試，總耗時 {elapsed:.2f}s"
        f"（failures={len(result.failures)}, errors={len(result.errors)}, "
        f"skipped={len(result.skipped)}, expectedFailures={len(result.expectedFailures)}）",
        flush=True,
    )
    if result.testsRun == 0:
        print("[run_fast_tests] 錯誤：未執行到任何測試！", file=sys.stderr)
        return 2
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
