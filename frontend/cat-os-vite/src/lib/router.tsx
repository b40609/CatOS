import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useTransition,
  type ReactNode,
} from 'react';
// Only warm pages that are part of the paper build.
function prefetchRoute(to: string) {
  if (to === "/pro-chart") void import("@/pages/pro-chart");
  if (to === "/backtest") void import("@/pages/backtest");
}

interface RouterContextType {
  path: string;
  isPending: boolean;
  navigate: (to: string) => void;
}

const RouterContext = createContext<RouterContextType>({
  path: '/',
  isPending: false,
  navigate: () => {},
});

function normalizeRoutePath(raw: string): string {
  if (!raw) return '/';
  const clean = raw.split('?')[0].split('#')[0].trim();
  if (!clean || clean === '/') return '/';
  const withLeading = clean.startsWith('/') ? clean : `/${clean}`;
  return withLeading.length > 1 && withLeading.endsWith('/')
    ? withLeading.slice(0, -1)
    : withLeading;
}

function readWindowPath(): string {
  if (typeof window === 'undefined') return '/';
  const hash = window.location.hash.replace(/^#/, '');
  if (hash && hash !== '/') {
    return normalizeRoutePath(hash);
  }
  const pathname = window.location.pathname;
  if (pathname && pathname !== '/') {
    return normalizeRoutePath(pathname);
  }
  return '/';
}

export function RouterProvider({ children }: { children: ReactNode }) {
  const [path, setPath] = useState<string>(readWindowPath);
  const [isPending, startTransition] = useTransition();
  const pathRef = useRef(path);
  pathRef.current = path;

  useEffect(() => {
    const handleUrlChange = () => {
      const next = readWindowPath();
      if (next === pathRef.current) return;
      pathRef.current = next;
      startTransition(() => {
        setPath(next);
      });
    };

    window.addEventListener('hashchange', handleUrlChange);
    window.addEventListener('popstate', handleUrlChange);
    return () => {
      window.removeEventListener('hashchange', handleUrlChange);
      window.removeEventListener('popstate', handleUrlChange);
    };
  }, [startTransition]);

  const navigate = useCallback((to: string) => {
    const norm = normalizeRoutePath(to);
    if (norm === pathRef.current) return;
    // 預熱目標路由（若尚未預載），並用 startTransition 維持畫面連續不閃黑屏
    prefetchRoute(norm);
    pathRef.current = norm;
    const nextHash = `#${norm}`;
    if (window.location.hash !== nextHash) {
      window.location.hash = norm;
    }
    startTransition(() => {
      setPath(norm);
    });
  }, [startTransition]);

  const ctxValue = useMemo<RouterContextType>(
    () => ({ path, isPending, navigate }),
    [path, isPending, navigate],
  );

  return (
    <RouterContext.Provider value={ctxValue}>
      {children}
    </RouterContext.Provider>
  );
}

export function useRouter() {
  return useContext(RouterContext);
}

export function useRouterState<T>(options?: { select?: (state: { location: { pathname: string } }) => T }): T {
  const { path } = useContext(RouterContext);
  if (options?.select) {
    return options.select({ location: { pathname: path } });
  }
  return path as unknown as T;
}

/**
 * 判斷是否為純滑鼠左鍵按下（不含任何修飾鍵、非觸控手勢），
 * 用於側欄與安全分頁 onPointerDown 指尖級瞬切，且 100% 不干擾手機觸控捲動。
 */
export function isPrimaryMousePress(e: {
  pointerType?: string;
  button: number;
  metaKey: boolean;
  ctrlKey: boolean;
  shiftKey: boolean;
  altKey: boolean;
  defaultPrevented?: boolean;
}): boolean {
  return (
    !e.defaultPrevented &&
    e.pointerType === 'mouse' &&
    e.button === 0 &&
    !e.metaKey &&
    !e.ctrlKey &&
    !e.shiftKey &&
    !e.altKey
  );
}

export function Link({
  to,
  children,
  className,
  activeProps,
  inactiveProps,
  activeOptions,
  instantOnPress,
  ...props
}: {
  to: string;
  children: ReactNode;
  className?: string;
  activeProps?: { className?: string };
  inactiveProps?: { className?: string };
  activeOptions?: { exact?: boolean };
  instantOnPress?: boolean;
  [key: string]: any;
}) {
  const { path, navigate } = useContext(RouterContext);
  const isExact = activeOptions?.exact ?? (to === '/');
  const isActive = isExact ? path === to : (path === to || (to !== '/' && path.startsWith(to)));

  const combinedClass = [
    className,
    isActive ? activeProps?.className : inactiveProps?.className,
  ].filter(Boolean).join(' ');

  const {
    onClick: userOnClick,
    onPointerEnter: userOnPointerEnter,
    onPointerDown: userOnPointerDown,
    onFocus: userOnFocus,
    ...rest
  } = props;
  return (
    <a
      href={`#${to}`}
      {...rest}
      onPointerEnter={(e) => {
        prefetchRoute(to);
        if (typeof userOnPointerEnter === 'function') userOnPointerEnter(e);
      }}
      onFocus={(e) => {
        prefetchRoute(to);
        if (typeof userOnFocus === 'function') userOnFocus(e);
      }}
      onPointerDown={(e) => {
        prefetchRoute(to);
        if (typeof userOnPointerDown === 'function') userOnPointerDown(e);
        if (instantOnPress && isPrimaryMousePress(e)) {
          navigate(to);
        }
      }}
      onClick={(e) => {
        // 呼叫端的 onClick（例如 stopPropagation）先跑，再導覽；不能讓它整個蓋掉導覽
        if (typeof userOnClick === 'function') userOnClick(e);
        if (e.defaultPrevented) return;
        e.preventDefault();
        navigate(to);
      }}
      className={combinedClass}
    >
      {children}
    </a>
  );
}

export function createFileRoute(_path: string) {
  return (config: { component?: any; [key: string]: any }) => config;
}
