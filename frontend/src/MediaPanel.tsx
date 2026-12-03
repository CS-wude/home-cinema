import { useEffect, useState } from "react";
import { api } from "./api";
import { usePlayer, type Playable } from "./features/player/Player";
export type Media = Playable & {
  year: number;
  progress: number;
  played: boolean;
};
type Home = {
  resume: { items: Media[]; error: string | null };
  latest: { items: Media[]; error: string | null };
};
export function MediaCards({ items }: { items: Media[] }) {
  const { play } = usePlayer();
  return (
    <div className="library">
      {items.map((item) => (
        <article key={item.id}>
          <div className="library-art">
            <img
              src={`/api/v1/library/${encodeURIComponent(item.id)}/image`}
              alt=""
              loading="lazy"
              onError={(e) => {
                e.currentTarget.style.display = "none";
              }}
            />
            <span>{item.kind === "Series" ? "▦" : "▶"}</span>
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
          <button className="play" onClick={() => play(item)}>
            {item.kind === "Series"
              ? "选择集数"
              : item.progress > 0 && !item.played
                ? "继续播放"
                : "播放"}
          </button>
        </article>
      ))}
    </div>
  );
}
export function MediaPanel({ token }: { token: string }) {
  const { revision: playbackRevision } = usePlayer();
  const [items, setItems] = useState<Media[]>([]),
    [home, setHome] = useState<Home | null>(null),
    [q, setQ] = useState(""),
    [error, setError] = useState(""),
    [loading, setLoading] = useState(true),
    [revision, setRevision] = useState(0),
    [page, setPage] = useState(1);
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
      .then((result) => {
        if (!c.signal.aborted) setHome(result);
      })
      .catch(() => {});
    return () => c.abort();
  }, [token, revision, playbackRevision]);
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
              }}
            >
              上一页
            </button>
            <span className="muted">第 {page} 页</span>
            <button
              disabled={items.length < 60 || loading}
              onClick={() => {
                setPage((x) => x + 1);
              }}
            >
              下一页
            </button>
          </div>
        </>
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
