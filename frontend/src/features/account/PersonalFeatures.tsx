import { useEffect, useState } from "react";
import { request } from "../../api";
import { usePlayer } from "../player/Player";
import PushSettings from "../../PushSettings";
function usePersonal<T>(path: string, initial: T) {
  const [data, setData] = useState(initial),
    [error, setError] = useState(""),
    [revision, setRevision] = useState(0);
  useEffect(() => {
    const c = new AbortController();
    setError("");
    request<T>(path, { signal: c.signal })
      .then((data) => {
        if (!c.signal.aborted) setData(data);
      })
      .catch((e) => {
        if (!c.signal.aborted) {
          setError(e.message);
          setData(initial);
        }
      });
    return () => c.abort();
  }, [path, revision]);
  useEffect(() => {
    const refresh = () => setRevision((x) => x + 1);
    const timer = setInterval(refresh, 30000);
    const stream = new EventSource("/api/v1/family/events");
    for (const event of [
      "media.state_changed",
      "media.availability_changed",
      "request.approved",
      "request.rejected",
      "offline.ready",
    ])
      stream.addEventListener(event, refresh);
    window.addEventListener("online", refresh);
    return () => {
      clearInterval(timer);
      stream.close();
      window.removeEventListener("online", refresh);
    };
  }, []);
  return { data, error, refresh: () => setRevision((x) => x + 1) };
}
type Favorite = { media_key: string; title: string; created_at: number };
export function Favorites() {
  const { data, error, refresh } = usePersonal<Favorite[]>(
    "family/favorites",
    [],
  );
  const [failure, F] = useState("");
  return (
    <section>
      <h2>我的收藏</h2>
      {(error || failure) && <p role="alert">{error || failure}</p>}
      {!data.length && <p>在作品详情中收藏，方便以后寻找。</p>}
      {data.map((x) => (
        <article className="row" key={x.media_key}>
          <b>{x.title}</b>
          <button
            onClick={() =>
              void request(
                "family/favorites?media_key=" + encodeURIComponent(x.media_key),
                { method: "DELETE" },
              )
                .then(refresh)
                .catch((e) => F(e.message))
            }
          >
            取消收藏
          </button>
        </article>
      ))}
    </section>
  );
}
type Tracking = {
  id: string;
  title: string;
  state: string;
  label: string;
  stale: boolean;
  message?: string;
  observed_at: number | null;
  progress?: number | null;
  downloaded?: boolean | null;
  imported?: boolean | null;
  scanned?: boolean | null;
  playback_capability?: string;
  media_item_id?: string | null;
  media_kind?: string;
};
type Episode = {
  season: number;
  episode: number;
  title: string;
  label: string;
};
export function PersonalTracking() {
  const { play } = usePlayer();
  const { data, error } = usePersonal<Tracking[]>("family/tracking", []);
  const [episodes, E] = useState<Episode[]>([]),
    [failure, F] = useState("");
  return (
    <section>
      <h2>追剧进度</h2>
      {(error || failure) && <p role="alert">{error || failure}</p>}
      {!data.length && <p>批准请求后，后台会持续核对下载与入库状态。</p>}
      {data.map((x) => (
        <article key={x.id}>
          <h3>{x.title}</h3>
          <p>
            {x.label}
            {x.stale ? " · 等待最新核对" : ""}
          </p>
          {x.progress != null && <progress max={1} value={x.progress} />}
          <p>{x.message}</p>
          <p>
            下载：
            {x.downloaded == null
              ? "待核对"
              : x.downloaded
                ? "已完成"
                : "尚未完成"}{" "}
            · 入库：
            {x.imported == null
              ? "待核对"
              : x.imported
                ? "已有文件"
                : "尚未入库"}{" "}
            · 媒体库：
            {x.scanned == null ? "待核对" : x.scanned ? "已识别" : "尚未扫描"}
          </p>
          {x.media_item_id && x.playback_capability === "eligible" && (
            <button
              onClick={() =>
                play({
                  id: x.media_item_id!,
                  title: x.title,
                  kind: x.media_kind || "Movie",
                })
              }
            >
              前往播放
            </button>
          )}
          <button
            onClick={() => {
              E([]);
              F("");
              void request<Episode[]>(`family/subscriptions/${x.id}/episodes`)
                .then(E)
                .catch((e) => F(e.message));
            }}
          >
            查看季集
          </button>
        </article>
      ))}
      {episodes.map((x) => (
        <p key={`${x.season}-${x.episode}`}>
          S{x.season} E{x.episode} {x.title} · {x.label}
        </p>
      ))}
    </section>
  );
}
type CalendarItem = {
  title: string;
  episode_title: string;
  season: number;
  episode: number;
  air_time_utc: string | null;
  air_date_local: string | null;
  timezone_known: boolean;
  has_file: boolean;
};
export function PersonalCalendar() {
  const [start, S] = useState(() => new Date().toISOString().slice(0, 10));
  const from = new Date(start + "T00:00:00");
  const end = new Date(from.getTime() + 7 * 86400000);
  const path = Number.isNaN(from.getTime())
    ? "family/calendar"
    : `family/calendar?start=${encodeURIComponent(from.toISOString())}&end=${encodeURIComponent(end.toISOString())}`;
  const { data, error } = usePersonal<CalendarItem[]>(path, []);
  return (
    <section>
      <h2>新集日历</h2>
      <label>
        起始日期
        <input
          type="date"
          required
          value={start}
          onChange={(e) => S(e.target.value)}
        />
      </label>
      <p>显示个人订阅未来七天的播出计划，时间按本设备时区显示。</p>
      {error && <p role="alert">{error}</p>}
      {!data.length && !error && <p>这段时间没有已知播出安排。</p>}
      {data.map((x, i) => (
        <article key={i}>
          <h3>
            {x.title} · S{x.season} E{x.episode}
          </h3>
          <p>{x.episode_title}</p>
          <time>
            {x.air_time_utc
              ? new Date(x.air_time_utc).toLocaleString()
              : `${x.air_date_local || "待定"}（播出时区未确认）`}
          </time>
          <p>{x.has_file ? "引擎已有文件" : "待播出或等待资源"}</p>
        </article>
      ))}
    </section>
  );
}
type Notice = {
  id: string;
  kind: string;
  read: boolean;
  sequence: number;
  created_at: number;
};
type Prefs = {
  enabled: boolean;
  email_configured: boolean;
  webhook_configured: boolean;
  quiet_start: number | null;
  quiet_end: number | null;
  timezone: string;
};
const eventLabels: Record<string, string> = {
  "request.pending": "请求已提交",
  "request.approved": "请求已批准",
  "request.rejected": "请求被拒绝",
  "subscription.cancelled": "订阅已取消",
  "media.state_changed": "追剧状态有更新",
  "offline.ready": "离线文件准备完成",
};
export function NotificationCenter() {
  const { data, error, refresh } = usePersonal<Notice[]>(
    "family/notifications",
    [],
  );
  const prefs = usePersonal<Prefs | null>(
    "family/notification-preferences",
    null,
  );
  const [email, M] = useState(""),
    [webhook, W] = useState(""),
    [status, S] = useState(""),
    [busy, B] = useState(false);
  async function save(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    B(true);
    S("");
    const f = new FormData(e.currentTarget);
    try {
      await request("family/notification-preferences", {
        method: "PUT",
        body: {
          enabled: f.get("enabled") === "on",
          timezone: String(f.get("timezone")),
          quiet_start: f.get("start") ? Number(f.get("start")) : null,
          quiet_end: f.get("end") ? Number(f.get("end")) : null,
          ...(email ? { email } : {}),
          ...(webhook ? { webhook } : {}),
        },
      });
      M("");
      W("");
      prefs.refresh();
      S("偏好已保存");
    } catch (e) {
      S((e as Error).message);
    } finally {
      B(false);
    }
  }
  return (
    <section>
      <h2>通知与偏好</h2>
      <PushSettings />
      {(error || prefs.error) && <p role="alert">{error || prefs.error}</p>}
      <button
        disabled={!data.length}
        onClick={() =>
          void request("family/notifications/read", {
            method: "POST",
            body: {
              last_sequence: Math.max(0, ...data.map((x) => x.sequence)),
            },
          })
            .then(refresh)
            .catch((e) => S(e.message))
        }
      >
        全部标为已读
      </button>
      {data.map((x) => (
        <p key={x.id}>
          {x.read ? "" : "● "}
          {eventLabels[x.kind] || "影院状态更新"} ·{" "}
          {new Date(x.created_at * 1000).toLocaleString()}
        </p>
      ))}
      {prefs.data && (
        <form key={JSON.stringify(prefs.data)} onSubmit={(e) => void save(e)}>
          <h3>外发通知</h3>
          <label>
            <input
              type="checkbox"
              name="enabled"
              defaultChecked={prefs.data.enabled}
            />
            启用已配置的通知渠道
          </label>
          <label>
            时区
            <input
              name="timezone"
              required
              defaultValue={prefs.data.timezone}
            />
          </label>
          <label>
            邮箱 {prefs.data.email_configured ? "（已配置）" : ""}
            <input
              type="email"
              autoComplete="off"
              value={email}
              onChange={(e) => M(e.target.value)}
              placeholder="留空保留现有地址"
            />
          </label>
          <label>
            Webhook {prefs.data.webhook_configured ? "（已配置）" : ""}
            <input
              type="url"
              autoComplete="off"
              value={webhook}
              onChange={(e) => W(e.target.value)}
              placeholder="管理员允许的 HTTPS 通知地址"
            />
          </label>
          <label>
            免打扰开始（当天分钟数 0–1439）
            <input
              name="start"
              type="number"
              min={0}
              max={1439}
              defaultValue={prefs.data.quiet_start ?? ""}
            />
          </label>
          <label>
            免打扰结束（当天分钟数 0–1439）
            <input
              name="end"
              type="number"
              min={0}
              max={1439}
              defaultValue={prefs.data.quiet_end ?? ""}
            />
          </label>
          <button disabled={busy}>保存偏好</button>
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void request("family/notification-preferences", {
                method: "PUT",
                body: { email: "", webhook: "" },
              })
                .then(() => {
                  prefs.refresh();
                  S("已清除外发渠道");
                })
                .catch((e) => S(e.message))
            }
          >
            清除外发渠道
          </button>
        </form>
      )}
      {status && <p role="status">{status}</p>}
    </section>
  );
}
