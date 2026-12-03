import { useState } from "react";
import { request } from "./api";

export default function PushSettings() {
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function change(enable: boolean) {
    setBusy(true);
    try {
      if (
        !window.isSecureContext ||
        !("serviceWorker" in navigator) ||
        !("PushManager" in window) ||
        !("Notification" in window)
      )
        throw new Error("此浏览器或连接不支持推送。");
      const registration = await navigator.serviceWorker.getRegistration();
      if (!registration?.active)
        throw new Error("推送服务尚未就绪，请刷新后重试。");
      const sessions =
        await request<{ current: boolean; device_id: string }[]>(
          "auth/sessions",
        );
      const id = sessions.find((s) => s.current)?.device_id;
      if (!id) throw new Error("找不到当前登录设备。");
      const manager = registration.pushManager;
      let subscription = await manager.getSubscription();
      if (enable) {
        const caps = await request<{
          web_enabled: boolean;
          vapid_public_key: string;
        }>("push/capabilities");
        if (!caps.web_enabled) throw new Error("管理员尚未启用浏览器推送。");
        if ((await Notification.requestPermission()) !== "granted")
          throw new Error("浏览器未授予通知权限。");
        subscription ??= await manager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: caps.vapid_public_key,
        });
        await request("push/web", {
          method: "POST",
          body: { device_id: id, subscription: subscription.toJSON() },
        });
      } else {
        await request("push/web/" + encodeURIComponent(id), {
          method: "DELETE",
        });
        await subscription?.unsubscribe();
      }
      setMessage(enable ? "已启用此设备的推送。" : "已关闭此设备的推送。");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "操作失败，请重试。");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section aria-label="设备推送">
      <button disabled={busy} onClick={() => change(true)}>
        启用浏览器推送
      </button>
      <button disabled={busy} onClick={() => change(false)}>
        关闭浏览器推送
      </button>
      <p role="status">{message}</p>
    </section>
  );
}
