---
name: 問題回報（Bug Report）
about: 回報 CatOS 安裝、操作、介面或策略執行上的異常
title: "[Bug] "
labels: bug
---

> **回報前請先確認**
> - 安全弱點或憑證相關問題**請勿公開開 Issue**，請依 [`SECURITY.md`](../../SECURITY.md) 回報。
> - **切勿貼上 API 金鑰、secret、passphrase、私鑰或個人帳號資訊**。
> - 可先查看 [`docs/known-issues.md`](../../docs/known-issues.md) 確認是否已在已知問題清單中。

## 發生什麼問題

（用一兩句話說明原本預期發生什麼、實際發生了什麼）

## 環境資訊

- CatOS 版本（系統設定頁或 `git rev-parse --short HEAD`）：
- Windows 版本：
- 啟動方式（`.\start.bat` 或其他埠）：

## 重現步驟

1.
2.
3.

## 自檢輸出（選填，但很有幫助）

請執行 `.venv\Scripts\python.exe -B tools\selfhost_doctor.py`，貼上輸出（確認不含個人敏感路徑或金鑰）：

```text
（貼在這裡）
```

## 相關錯誤訊息或截圖

（貼上終端機或介面顯示的錯誤文字，記得遮蔽敏感資訊）
