import { useEffect, useState } from "react";
import { api } from "./api";
export type Media = {
  id: string;
  title: string;
  year: number;
  kind: string;
  url: string | null;
  progress: number;
  played: boolean;
  series_title?: string;
  season?: number;
  number?: number;
};
type Home = {
  resume: { items: Media[]; error: string | null };
  latest: { items: Media[]; error: string | null };
};
export function MediaCards({ items }: { items: Media[] }) {
  return (
    <div className="library">
      {items.map((item) => (
        <article key={item.id}>
          <div className="library-art">
            {item.kind === "Series" ? "▦" : "▶"}
          </div>
          <h3>
            {item.series_title ? item.series_title + " · " : ""}
            {item.title}
          </h3>
          <p>
            {item.year || ""}{" "}
            {item.season != null ? `S${item.season}E${item.number}` : ""}
          </p>
          {item.progress > 0 && <progress value={item.progress} max={1} />}
          <span className="muted">
            {item.played
              ? "已看完"
              : item.progress > 0
                ? `已观看 ${(item.progress * 100).toFixed(0)}%`
                : ""}
          </span>
          {item.url ? (
            <a
              className="play"
              href={item.url}
              target="_blank"
              rel="noreferrer"
            >
              在播放器打开 ↗
            </a>
          ) : (
            <small>尚未配置播放地址</small>
          )}
        </article>
      ))}
    </div>
  );
}
export function MediaPanel({ token }: { token: string }) {
  const [items, setItems] = useState<Media[]>([]),
    [home, setHome] = useState<Home | null>(null),
    [q, setQ] = useState(""),
    [error, setError] = useState(""),
    [loading, setLoading] = useState(true),
    [revision, setRevision] = useState(0),
    [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string | null>(null),
    [episodes, setEpisodes] = useState<Media[] | null>(null),
    [episodeError, setEpisodeError] = useState("");
  useEffect(() => {
    const c = new AbortController();
    setLoading(true);
    api<Media[]>(
      token,
      "library?" + new URLSearchParams({ q, page: String(page) }),
      undefined,
      c.signal,
    )
      .then((v) => {
        setItems(v);
        setError("");
      })
      .catch((e) => {
        if (!c.signal.aborted) setError(e.message);
      })
      .finally(() => {
        if (!c.signal.aborted) setLoading(false);
      });
    return () => c.abort();
  }, [token, q, revision, page]);
  useEffect(() => {
    const c = new AbortController();
    api<Home>(token, "home", undefined, c.signal)
      .then(setHome)
      .catch(() => {});
    return () => c.abort();
  }, [token, revision]);
  useEffect(() => {
    setEpisodes(null);
    setEpisodeError("");
    if (!selected) return;
    const c = new AbortController();
    api<Media[]>(token, `library/${selected}/episodes`, undefined, c.signal)
      .then(setEpisodes)
      .catch((e) => {
        if (!c.signal.aborted) setEpisodeError(e.message);
      });
    return () => c.abort();
  }, [token, selected]);
  return (
    <>
      {home?.resume.items.length ? (
        <>
          <h2>继续观看</h2>
          <MediaCards items={home.resume.items} />
        </>
      ) : null}
      {home?.resume.error && (
        <p className="muted">继续观看：{home.resume.error}</p>
      )}
      <div className="section-title">
        <h2>私人片库</h2>
        <button onClick={() => setRevision((x) => x + 1)}>刷新媒体库</button>
      </div>
      <label>
        搜索本地片库
        <input
          value={q}
          maxLength={150}
          onChange={(e) => {
            setQ(e.target.value);
            setPage(1);
            setSelected(null);
          }}
          placeholder="输入片名或剧名"
        />
      </label>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {loading ? (
        <p>正在读取媒体库…</p>
      ) : !items.length && !error ? (
        <div className="empty">没有匹配的媒体。</div>
      ) : (
        <>
          <MediaCards items={items} />
          <div className="actions">
            <button
              disabled={page === 1 || loading}
              onClick={() => {
                setPage((x) => x - 1);
                setSelected(null);
              }}
            >
              上一页
            </button>
            <span className="muted">第 {page} 页</span>
            <button
              disabled={items.length < 60 || loading}
              onClick={() => {
                setPage((x) => x + 1);
                setSelected(null);
              }}
            >
              下一页
            </button>
          </div>
          <div className="series-actions">
            {items
              .filter((x) => x.kind === "Series")
              .map((x) => (
                <button
                  key={x.id}
                  onClick={() => setSelected(x.id === selected ? null : x.id)}
                >
                  {x.id === selected ? "收起" : "选择集数"} · {x.title}
                </button>
              ))}
          </div>
        </>
      )}
      {selected && (
        <section className="setup">
          <h2>选择一集播放</h2>
          {episodeError ? (
            <div role="alert" className="error">
              {episodeError}
            </div>
          ) : episodes ? (
            <MediaCards items={episodes} />
          ) : (
            <p>正在读取集数…</p>
          )}
        </section>
      )}
      {!q && home?.latest.items.length ? (
        <>
          <h2>最近入库</h2>
          <MediaCards items={home.latest.items} />
        </>
      ) : null}
    </>
  );
}
