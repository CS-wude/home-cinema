import { useEffect, useState } from "react";

type State = {
  state: string;
  label: string;
  message: string;
  progress: number | null;
};
type Tracked = State & {
  kind: string;
  external_id: number;
  title: string;
  updated: string;
  file_count: number | null;
  episode_count: number | null;
  queue_count: number;
};
type Episode = State & {
  id: number;
  season: number;
  number: number;
  title: string;
  air_date: string | null;
};
type Detail = {
  title: string;
  episodes: Episode[];
  queue_warning: string | null;
};

export function TrackingPanel({ token }: { token: string }) {
  const [items, setItems] = useState<Tracked[]>([]),
    [error, setError] = useState(""),
    [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<number | null>(null),
    [detail, setDetail] = useState<Detail | null>(null),
    [detailError, setDetailError] = useState("");
  const [revision, setRevision] = useState(0),
    [checked, setChecked] = useState("");
  useEffect(() => {
    let active = true;
    let controller: AbortController | null = null;
    let pending = false;
    async function refresh() {
      if (pending) return;
      pending = true;
      controller = new AbortController();
      try {
        const response = await fetch("/api/v1/tracking", {
          headers: { Authorization: "Bearer " + token },
          signal: controller.signal,
        });
        const data = await response.json();
        if (!response.ok) throw Error(data.error?.message || "状态读取失败");
        if (active) {
          setItems(data);
          setError("");
          setChecked(new Date().toLocaleTimeString());
        }
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : "状态读取失败");
      } finally {
        pending = false;
        if (active) setLoading(false);
      }
    }
    void refresh();
    const interval = setInterval(() => void refresh(), 15000);
    return () => {
      active = false;
      controller?.abort();
      clearInterval(interval);
    };
  }, [token, revision]);
  useEffect(() => {
    setDetail(null);
    setDetailError("");
    if (selected === null) return;
    let active = true;
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(
          `/api/v1/tracking/tv/${selected}/episodes`,
          {
            headers: { Authorization: "Bearer " + token },
            signal: controller.signal,
          },
        );
        const data = await response.json();
        if (!response.ok) throw Error(data.error?.message || "集数读取失败");
        if (active) setDetail(data);
      } catch (e) {
        if (active)
          setDetailError(e instanceof Error ? e.message : "集数读取失败");
      }
    }
    void load();
    return () => {
      active = false;
      controller.abort();
    };
  }, [selected, token, revision, checked]);
  return (
    <>
      <div className="section-title">
        <h2>我的追剧与收藏</h2>
        <button onClick={() => setRevision((x) => x + 1)}>刷新状态</button>
      </div>
      <p className="muted">
        每 15 秒核对引擎。已入库表示引擎已有文件，播放状态请到私人片库确认。
        {checked && ` 最近更新 ${checked}`}
      </p>
      {error && (
        <div className="error" role="alert">
          {error}，下方如有旧数据，请以刷新后的结果为准。
        </div>
      )}
      {loading ? (
        <div className="empty">正在核对追剧状态…</div>
      ) : !items.length && !error ? (
        <div className="empty">还没有追剧记录，搜索作品开始收藏。</div>
      ) : (
        items.map((item) => (
          <article className="tracking-card" key={item.kind + item.external_id}>
            <div className="row">
              <div>
                <h3>{item.title}</h3>
                <small>
                  {item.kind === "tv" ? "剧集" : "电影"}
                  {item.file_count !== null &&
                    ` · 已入库 ${item.file_count}${item.episode_count !== null ? ` / ${item.episode_count}` : ""} ${item.kind === "tv" ? "集" : "部"}`}
                  {item.queue_count > 0 && ` · ${item.queue_count} 个队列任务`}
                </small>
              </div>
              <span className={"state-pill " + item.state}>{item.label}</span>
            </div>
            {item.message && <p>{item.message}</p>}
            {item.progress !== null && (
              <progress max={1} value={item.progress} />
            )}{" "}
            {item.kind === "tv" && (
              <button
                onClick={() =>
                  setSelected(
                    selected === item.external_id ? null : item.external_id,
                  )
                }
              >
                {selected === item.external_id ? "收起集数" : "查看每集状态"}
              </button>
            )}
            {selected === item.external_id && item.kind === "tv" && (
              <div className="episodes">
                {detailError ? (
                  <div role="alert" className="error">
                    {detailError}
                  </div>
                ) : !detail ? (
                  <p>正在读取集数…</p>
                ) : (
                  <>
                    {detail.queue_warning && (
                      <p className="error">{detail.queue_warning}</p>
                    )}
                    {!detail.episodes.length && <p>引擎尚未提供集数。</p>}
                    {detail.episodes.map((episode) => (
                      <div className="episode" key={episode.id}>
                        <div>
                          <b>
                            S{String(episode.season).padStart(2, "0")}E
                            {String(episode.number).padStart(2, "0")} ·{" "}
                            {episode.title}
                          </b>
                          <small>{episode.message}</small>
                        </div>
                        <span className={"state-pill " + episode.state}>
                          {episode.label}
                          {episode.progress !== null &&
                            ` ${(episode.progress * 100).toFixed(0)}%`}
                        </span>
                      </div>
                    ))}
                  </>
                )}
              </div>
            )}
          </article>
        ))
      )}
    </>
  );
}
