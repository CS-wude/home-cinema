import { useEffect, useState } from "react";
import { request } from "./api";
type Disk = {
  path: string;
  readable: boolean;
  writable: boolean;
  free_bytes?: number;
  error?: string;
};
type Retained = {
  id: string;
  revision: number;
  state: string;
  retained_until: number;
};
type Preview = {
  id: string;
  revision: number;
  files: { name: string; bytes: number }[];
  retention_days: number;
};
type Version = {
  id: string;
  name: string;
  container: string;
  tracks: { type: string; language: string; title: string }[];
};
export function StoragePanel() {
  const [status, S] = useState<{ roots: Disk[]; retained: Retained[] } | null>(
      null,
    ),
    [error, E] = useState(""),
    [busy, B] = useState(false),
    [ids, I] = useState(""),
    [preview, P] = useState<Preview | null>(null),
    [versions, V] = useState<Version[]>([]),
    [revision, R] = useState(0),
    [notice, N] = useState("");
  useEffect(() => {
    const c = new AbortController();
    request<{ roots: Disk[]; retained: Retained[] }>("admin/storage", {
      signal: c.signal,
    })
      .then(S)
      .catch((e) => {
        if (!c.signal.aborted) E(e.message);
      });
    return () => c.abort();
  }, [revision]);
  async function action(callback: () => Promise<unknown>) {
    B(true);
    E("");
    N("");
    try {
      await callback();
      R((x) => x + 1);
    } catch (e) {
      E((e as Error).message);
    } finally {
      B(false);
    }
  }
  const first = ids.split(/[\s,]+/).filter(Boolean)[0];
  return (
    <section className="setup">
      <h2>媒体与空间管理</h2>
      {error && <p role="alert">{error}</p>}
      {status?.roots.length === 0 && (
        <p>请先通过 CINEMA_LIBRARY_ROOTS 配置可维护目录。</p>
      )}
      {status?.roots.map((x) => (
        <p key={x.path}>
          {x.path} ·{" "}
          {x.error ||
            `可读 ${x.readable ? "是" : "否"} / 可写 ${x.writable ? "是" : "否"} / 剩余 ${((x.free_bytes || 0) / 1024 ** 3).toFixed(1)} GiB`}
        </p>
      ))}
      <label>
        媒体条目 ID（多个使用逗号分隔）
        <input
          value={ids}
          onChange={(e) => {
            I(e.target.value);
            P(null);
            V([]);
          }}
        />
      </label>
      <div className="actions">
        <button
          disabled={busy || !first}
          onClick={() =>
            void action(async () =>
              V(
                await request<Version[]>(
                  `library/${encodeURIComponent(first)}/versions`,
                ),
              ),
            )
          }
        >
          版本与音轨
        </button>
        <button
          disabled={busy || !first}
          onClick={() =>
            void action(async () =>
              P(
                await request<Preview>("admin/storage/preview", {
                  method: "POST",
                  body: { item_ids: ids.split(/[\s,]+/).filter(Boolean) },
                }),
              ),
            )
          }
        >
          预览隔离清理
        </button>
      </div>
      {versions.map((x) => (
        <article key={x.id}>
          <b>
            {x.name} · {x.container}
          </b>
          {x.tracks.map((t, i) => (
            <p key={i}>
              {t.type} · {t.language} · {t.title}
            </p>
          ))}
        </article>
      ))}
      {preview && (
        <article>
          <h3>确认隔离预览</h3>
          {preview.files.map((f, i) => (
            <p key={i}>
              {f.name} · {(f.bytes / 1024 ** 2).toFixed(1)} MiB
            </p>
          ))}
          <p>
            保留至少 {preview.retention_days}{" "}
            天。有效家庭订阅中的共享文件无法清理。
          </p>
          <button
            disabled={busy}
            onClick={() =>
              void action(async () => {
                await request(`admin/storage/${preview.id}/apply`, {
                  method: "POST",
                  body: { revision: preview.revision },
                });
                P(null);
                N("已隔离，可恢复");
              })
            }
          >
            确认移入隔离区
          </button>
        </article>
      )}
      {status?.retained
        .filter((x) => x.state === "quarantined")
        .map((x) => (
          <p key={x.id}>
            隔离记录 {x.id.slice(0, 8)} · 保留至{" "}
            {new Date(x.retained_until * 1000).toLocaleDateString()}{" "}
            <button
              disabled={busy}
              onClick={() =>
                void action(async () => {
                  await request(`admin/storage/${x.id}/restore`, {
                    method: "POST",
                  });
                  N("已恢复原文件");
                })
              }
            >
              恢复文件
            </button>
          </p>
        ))}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          void action(async () => {
            await request(
              `admin/library/${encodeURIComponent(first)}/subtitles`,
              {
                method: "POST",
                body: {
                  language: String(f.get("language")),
                  format: String(f.get("format")),
                  text: String(f.get("text")),
                },
              },
            );
            N("字幕已上传");
          });
        }}
      >
        <h3>上传外部字幕</h3>
        <label>
          语言代码
          <input
            required
            name="language"
            pattern="[a-z]{2,3}"
            defaultValue="zho"
          />
        </label>
        <label>
          格式
          <select name="format">
            <option>srt</option>
            <option>vtt</option>
          </select>
        </label>
        <label>
          字幕内容
          <textarea required name="text" maxLength={1000000} />
        </label>
        <button disabled={busy || !first}>上传到所选条目</button>
      </form>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          void action(async () => {
            await request(
              `admin/library/${encodeURIComponent(first)}/identity`,
              {
                method: "PUT",
                body: {
                  kind: String(f.get("kind")),
                  external_id: Number(f.get("id")),
                },
              },
            );
            N("作品身份已更正");
          });
        }}
      >
        <h3>更正作品匹配</h3>
        <label>
          类型
          <select name="kind">
            <option value="tv">剧集 TVDB</option>
            <option value="movie">电影 TMDB</option>
          </select>
        </label>
        <label>
          作品编号
          <input required name="id" type="number" min={1} />
        </label>
        <button disabled={busy || !first}>校验并保存匹配</button>
      </form>
      {notice && <p role="status">{notice}</p>}
    </section>
  );
}
