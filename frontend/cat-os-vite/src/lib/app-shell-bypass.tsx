/**
 * 極輕量 AppShellBypassContext（從 shell.tsx 拆出）。
 * 讓 V2App 不需靜態 import 舊版 1,033 行 shell.tsx 即可告知子頁跳過舊外殼，
 * 徹底將舊版側欄／頂欄／彈窗移出 v2.html 首屏 bundle。
 */
import { createContext, useContext, type ReactNode } from "react";

const AppShellBypassContext = createContext(false);

export function AppShellBypassProvider({ children }: { children: ReactNode }) {
  return (
    <AppShellBypassContext.Provider value={true}>
      {children}
    </AppShellBypassContext.Provider>
  );
}

export function useAppShellBypass(): boolean {
  return useContext(AppShellBypassContext);
}
