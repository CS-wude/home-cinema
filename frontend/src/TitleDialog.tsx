import { useEffect, useRef, useState } from "react";
import { api } from "./api";
type Title = { id: number; kind: string; title: string; overview?: string };
type Detail = Title & {
  existing: boolean;
  year: number;
  genres: string[];
  seasons: { number: number; monitored: boolean }[];
};
type Options = {
  profiles: { id: number; name: string }[];
  roots: { path: string; freeSpace: number | null }[];
};
export function TitleDialog({
  token,
  title,
  onClose,
  onAdded,
}: {
  token: string;
  title: Title;
  onClose: () => void;
  onAdded: (message: string) => void;
}) {
  const [detail, setDetail] = useState<Detail | null>(null),
    [options, setOptions] = useState<Options | null>(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [profile, setProfile] = useState(""),
    [root, setRoot] = useState(""),
    [all, setAll] = useState(true),
    [seasons, setSeasons] = useState<number[]>([]),
    [searchNow, setSearchNow] = useState(true);
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    ref.current?.showModal();
    return () => ref.current?.close();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      api<Detail>(
        token,
        `titles/${title.kind}/${title.id}`,
        undefined,
        controller.signal,
      ),
      api<Options>(
        token,
        "options/" + title.kind,
        undefined,
        controller.signal,
      ),
    ])
      .then(([d, o]) => {
        setDetail(d);
        setOptions(o);
        setProfile(String(o.profiles[0]?.id || ""));
        setRoot(o.roots[0]?.path || "");
        setSeasons(d.seasons.filter((s) => s.number > 0).map((s) => s.number));
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [token, title.kind, title.id]);
  async function submit() {
    setBusy(true);
    setError("");
    try {
      const result = await api<{ message: string }>(token, "requests", {
        kind: title.kind,
        external_id: title.id,
        quality_profile_id: detail?.existing ? undefined : Number(profile),
        root_folder: detail?.existing ? undefined : root,
        search_now: searchNow,
        ...(title.kind === "tv" && !all ? { seasons } : {}),
      });
      onAdded(result.message);
    } catch (e) {
      setError(e instanceof Error ? e.message : "提交失败");
    } finally {
      setBusy(false);
    }
  }
  return (
    <dialog
      ref={ref}
      className="title-dialog"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
      aria-labelledby="title-dialog-heading"
    >
      <p className="eyebrow">YOUR NEXT STORY</p>
      <h2 id="title-dialog-heading">{title.title}</h2>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {!detail || !options ? (
        <p>正在读取作品与收藏选项…</p>
      ) : (
        <>
          <p>
            {detail.year} · {detail.genres.join(" / ")}
          </p>
          <p className="full-overview">{detail.overview || "暂无简介"}</p>
          {detail.existing && (
            <div className="notice">
              引擎已有该作品。本次仅登记到平台，保留原有监控与质量设置。
            </div>
          )}
          <label>
            质量配置
            <select
              value={profile}
              onChange={(e) => setProfile(e.target.value)}
              disabled={detail.existing}
            >
              {options.profiles.map((p) => (
                <option value={p.id} key={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            媒体目录
            <select
              value={root}
              onChange={(e) => setRoot(e.target.value)}
              disabled={detail.existing}
            >
              {options.roots.map((r) => (
                <option key={r.path}>{r.path}</option>
              ))}
            </select>
          </label>
          {title.kind === "tv" && !detail.existing && (
            <fieldset>
              <legend>追剧范围</legend>
              <label className="check">
                <input
                  type="checkbox"
                  checked={all}
                  onChange={(e) => setAll(e.target.checked)}
                />
                全部常规季，并追踪未来新季
              </label>
              {!all && (
                <div className="season-grid">
                  {detail.seasons.map((s) => (
                    <label className="check" key={s.number}>
                      <input
                        type="checkbox"
                        checked={seasons.includes(s.number)}
                        onChange={(e) =>
                          setSeasons((v) =>
                            e.target.checked
                              ? [...v, s.number]
                              : v.filter((n) => n !== s.number),
                          )
                        }
                      />
                      {s.number === 0 ? "特别篇" : `第 ${s.number} 季`}
                    </label>
                  ))}
                </div>
              )}
              {!all && (
                <p className="muted">仅监控选中季，不自动监控未来新季。</p>
              )}
            </fieldset>
          )}
          {!detail.existing && (
            <label className="check">
              <input
                type="checkbox"
                checked={searchNow}
                onChange={(e) => setSearchNow(e.target.checked)}
              />
              加入后立即搜索缺失资源
            </label>
          )}
          <div className="actions">
            <button disabled={busy} onClick={onClose}>
              取消
            </button>
            <button
              className="primary"
              disabled={
                busy ||
                (!detail.existing &&
                  (!profile ||
                    !root ||
                    (!all && title.kind === "tv" && !seasons.length)))
              }
              onClick={() => void submit()}
            >
              {busy ? "提交中…" : detail.existing ? "登记已有作品" : "确认收藏"}
            </button>
          </div>
        </>
      )}
      <button
        className="dialog-close"
        aria-label="关闭作品详情"
        disabled={busy}
        onClick={onClose}
      >
        ×
      </button>
    </dialog>
  );
}
