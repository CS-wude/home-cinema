import { useEffect, useState, useRef } from "react";
import { request } from "../../api";
type Task = {
  id: string;
  kind: string;
  state: string;
  attempts: number;
  version: string;
  can_retry: boolean;
  needs_reconcile: boolean;
  error_code: string | null;
};
const states: Record<string, string> = {
  pending: "等待执行",
  running: "正在执行",
  reconciling: "正在核对结果",
  retry_wait: "等待自动重试",
  succeeded: "已完成",
  failed: "需要处理",
  cancelled: "已取消",
};
const kinds: Record<string, string> = {
  sync_subscription: "追剧同步",
  offline_prepare: "离线准备",
  source_transfer: "来源下载",
};
export function TaskCenter() {
  const sequence = useRef(0);
  const [items, I] = useState<Task[]>([]),
    [error, E] = useState(""),
    [busy, B] = useState(false),
    [revision, R] = useState(0);
  useEffect(() => {
    const c = new AbortController();
    const load = () => {
      const own = ++sequence.current;
      return request<Task[]>("tasks", { signal: c.signal })
        .then((data) => {
          if (!c.signal.aborted && own === sequence.current) I(data);
        })
        .catch((e) => {
          if (!c.signal.aborted && own === sequence.current) E(e.message);
        });
    };
    void load();
    const timer = setInterval(() => void load(), 15000);
    return () => {
      c.abort();
      clearInterval(timer);
    };
  }, [revision]);
  return (
    <section>
      <h2>我的后台任务</h2>
      <p>结果待确认时会先核对服务端状态，再决定是否重试。</p>
      {error && <p role="alert">{error}</p>}
      {!items.length && <p>暂无任务。</p>}
      {items.map((x) => (
        <article key={x.id}>
          <h3>{kinds[x.kind] || "影院任务"}</h3>
          <p>
            {states[x.state] || "状态待核对"} · 已尝试 {x.attempts} 次
          </p>
          {x.needs_reconcile && <p>继续执行前需要核对上次结果。</p>}
          {x.state === "failed" && <p>请检查服务连接、目录权限和质量规则。</p>}
          {x.can_retry && (
            <button
              disabled={busy}
              onClick={() => {
                ++sequence.current;
                B(true);
                E("");
                void request(`tasks/${x.id}/retry`, {
                  method: "POST",
                  body: { version: x.version },
                })
                  .then(() => R((v) => v + 1))
                  .catch((e) => E(e.message))
                  .finally(() => B(false));
              }}
            >
              核对后重试
            </button>
          )}
        </article>
      ))}
    </section>
  );
}
