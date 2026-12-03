import { useEffect, useRef, useState } from "react";
export function UpdateNotice() {
  const [online, O] = useState(navigator.onLine),
    [waiting, W] = useState<ServiceWorker | null>(null),
    [busy, B] = useState(false);
  const refresh = useRef(false);
  useEffect(() => {
    const offline = () => O(false),
      online = () => O(true);
    window.addEventListener("offline", offline);
    window.addEventListener("online", online);
    let disposed = false;
    let registration: ServiceWorkerRegistration | undefined;
    const installed = () => {
      if (
        !disposed &&
        registration?.waiting &&
        navigator.serviceWorker.controller
      )
        W(registration.waiting);
    };
    const changed = () => {
      if (refresh.current) window.location.reload();
    };
    const found = () =>
      registration?.installing?.addEventListener("statechange", installed);
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.addEventListener("controllerchange", changed);
      void navigator.serviceWorker.ready
        .then((value) => {
          if (disposed) return;
          registration = value;
          installed();
          registration?.addEventListener("updatefound", found);
        })
        .catch(() => {});
    }
    return () => {
      disposed = true;
      window.removeEventListener("online", online);
      window.removeEventListener("offline", offline);
      registration?.removeEventListener("updatefound", found);
      if ("serviceWorker" in navigator)
        navigator.serviceWorker.removeEventListener(
          "controllerchange",
          changed,
        );
    };
  }, []);
  if (online && !waiting) return null;
  return (
    <aside className="connection-notice" role="status">
      {!online && <p>网络连接已断开。联网功能暂时不可用。</p>}
      {waiting && (
        <p>
          新版本已准备好，可以在观看结束后刷新。{" "}
          <button
            disabled={busy}
            onClick={() => {
              B(true);
              refresh.current = true;
              waiting.postMessage({ type: "ACTIVATE_UPDATE" });
            }}
          >
            刷新到新版本
          </button>
        </p>
      )}
    </aside>
  );
}
