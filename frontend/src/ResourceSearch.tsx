import { useEffect, useRef, useState } from "react";
import { request } from "./api";
type Candidate = {
  candidate_id: string;
  title: string;
  source_id: string;
  size: number;
  seeders: number;
  protocol: string;
};
type Result = {
  items: Candidate[];
  partial: boolean;
  next_cursor: string | null;
  source_errors: { source_id: string; message: string }[];
};
type Transfer = {
  can_retry?: boolean;
  id: string;
  state: string;
  created_at: number;
  progress?: number;
  byte_length?: number;
  sha256?: string;
  error_code?: string;
};
type Choice = { id: string; name: string; enabled: boolean };
const states: Record<string, string> = {
  queued: "等待下载",
  uncertain: "下载提交结果待核对",
  submitted: "下载器已受理",
  staged: "文件已暂存，等待导入",
  failed: "下载失败",
  cancelled: "已取消",
  import_uncertain: "导入结果待核对",
  import_submitted: "引擎已受理，等待完成确认",
  imported: "引擎已完成导入",
  engine_imported: "引擎已完成导入",
};
function ImportForm({
  submit,
  busy,
}: {
  submit: (body: unknown) => void;
  busy: boolean;
}) {
  const [kind, K] = useState("movie"),
    [id, D] = useState(""),
    [season, S] = useState(""),
    [episode, E] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit({
          media_key: {
            kind,
            provider: kind === "tv" ? "tvdb" : "tmdb",
            external_id: id.trim(),
          },
          ...(kind === "tv"
            ? {
                episode_key: {
                  order: "aired",
                  season: Number(season),
                  episode: Number(episode),
                },
              }
            : {}),
        });
      }}
    >
      <p>导入前请确认引擎可访问同一暂存路径。</p>
      <label>
        作品类型
        <select
          value={kind}
          onChange={(e) => {
            K(e.target.value);
            D("");
          }}
        >
          <option value="movie">电影</option>
          <option value="tv">剧集</option>
        </select>
      </label>
      <label>
        {kind === "tv" ? "TVDB ID" : "TMDB ID"}
        <input required value={id} onChange={(e) => D(e.target.value)} />
      </label>
      {kind === "tv" && (
        <>
          <label>
            季
            <input
              required
              type="number"
              min="0"
              value={season}
              onChange={(e) => S(e.target.value)}
            />
          </label>
          <label>
            集
            <input
              required
              type="number"
              min="1"
              value={episode}
              onChange={(e) => E(e.target.value)}
            />
          </label>
        </>
      )}
      <button
        disabled={
          busy ||
          !id.trim() ||
          (kind === "tv" &&
            (!season ||
              !episode ||
              +season < 0 ||
              +episode < 1 ||
              !Number.isInteger(+season) ||
              !Number.isInteger(+episode)))
        }
      >
        提交导入
      </button>
    </form>
  );
}
export function ResourceSearch({ admin = false }: { admin?: boolean }) {
  const [sources, setSources] = useState<Choice[]>([]),
    [rules, setRules] = useState<Choice[]>([]),
    [ids, setIds] = useState<string[]>([]),
    [policy, setPolicy] = useState(""),
    [min, setMin] = useState(""),
    [max, setMax] = useState(""),
    [searching, setSearching] = useState(false);
  useEffect(() => {
    const c = new AbortController();
    for (const [path, set] of [
      ["sources", setSources],
      ["rules", setRules],
    ] as const) {
      request<Choice[]>(path, { signal: c.signal })
        .then((rows) => {
          if (!c.signal.aborted) set(rows.filter((x) => x.enabled));
        })
        .catch((e) => {
          if (!c.signal.aborted) E(e.message);
        });
    }
    return () => c.abort();
  }, []);
  const [q, Q] = useState(""),
    [items, I] = useState<Result | null>(null),
    [page, P] = useState(1),
    [sort, S] = useState("relevance"),
    [language, L] = useState(""),
    [resolution, R] = useState(""),
    [error, E] = useState(""),
    [busy, B] = useState(false),
    [transfers, T] = useState<Transfer[]>([]);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const transferSequence = useRef(0);
  async function loadTransfers(signal?: AbortSignal) {
    const sequence = ++transferSequence.current;
    try {
      const rows = await request<Transfer[]>("transfers", { signal });
      if (sequence === transferSequence.current && !signal?.aborted) T(rows);
    } catch (e) {
      if (sequence === transferSequence.current && !signal?.aborted)
        E((e as Error).message);
    }
  }
  useEffect(() => {
    const c = new AbortController();
    void loadTransfers(c.signal);
    const timer = setInterval(() => void loadTransfers(c.signal), 15000);
    return () => {
      c.abort();
      transferSequence.current++;
      clearInterval(timer);
    };
  }, []);
  async function search(next = 1) {
    pending.current?.abort();
    const c = new AbortController();
    pending.current = c;
    setSearching(true);
    E("");
    I(null);
    try {
      const params = new URLSearchParams({
        q,
        page: String(next),
        sort,
        ...(min ? { min_size: String(Math.round(+min * 1024 ** 3)) } : {}),
        ...(max ? { max_size: String(Math.round(+max * 1024 ** 3)) } : {}),
        ...(policy ? { policy_id: policy } : {}),
        ...(language ? { language } : {}),
        ...(resolution ? { resolution } : {}),
      });
      ids.forEach((id) => params.append("source_ids", id));
      const result = await request<Result>("sources/search?" + params, {
        signal: c.signal,
      });
      if (!c.signal.aborted) {
        I(result);
        P(next);
      }
    } catch (e) {
      if (!c.signal.aborted) E((e as Error).message);
    } finally {
      if (!c.signal.aborted) setSearching(false);
    }
  }
  async function action(
    path: string,
    method: "POST" | "DELETE",
    body?: unknown,
  ) {
    B(true);
    E("");
    try {
      await request(path, { method, body });
      await loadTransfers();
    } catch (e) {
      E((e as Error).message);
    } finally {
      B(false);
    }
  }
  return (
    <section>
      <h2>配置来源搜索</h2>
      <form
        onChange={() => {
          pending.current?.abort();
          setSearching(false);
          I(null);
          P(1);
        }}
        onSubmit={(e) => {
          e.preventDefault();
          void search();
        }}
      >
        <label>
          关键词
          <input
            required
            maxLength={150}
            value={q}
            onChange={(e) => Q(e.target.value)}
          />
        </label>
        <fieldset>
          <legend>搜索来源（默认全部）</legend>
          {sources.map((x) => (
            <label key={x.id}>
              <input
                type="checkbox"
                checked={ids.includes(x.id)}
                onChange={(e) =>
                  setIds(
                    e.target.checked
                      ? [...ids, x.id]
                      : ids.filter((i) => i !== x.id),
                  )
                }
              />
              {x.name}
            </label>
          ))}
        </fieldset>
        <label>
          质量规则
          <select value={policy} onChange={(e) => setPolicy(e.target.value)}>
            <option value="">不限</option>
            {rules.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          最小 GiB
          <input
            type="number"
            min="0"
            step="any"
            value={min}
            onChange={(e) => setMin(e.target.value)}
          />
        </label>
        <label>
          最大 GiB
          <input
            type="number"
            min={min || 0}
            step="any"
            value={max}
            onChange={(e) => setMax(e.target.value)}
          />
        </label>
        <label>
          语言
          <input value={language} onChange={(e) => L(e.target.value)} />
        </label>
        <label>
          画质
          <select value={resolution} onChange={(e) => R(e.target.value)}>
            <option value="">不限</option>
            {["720p", "1080p", "2160p"].map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </label>
        <label>
          排序
          <select value={sort} onChange={(e) => S(e.target.value)}>
            {[
              ["relevance", "相关度"],
              ["size", "大小"],
              ["seeders", "做种数"],
              ["date", "发布时间"],
            ].map(([v, t]) => (
              <option key={v} value={v}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <button disabled={busy || searching}>搜索</button>
        {searching && (
          <button
            type="button"
            onClick={() => {
              pending.current?.abort();
              setSearching(false);
            }}
          >
            取消搜索
          </button>
        )}
      </form>
      {error && <p role="alert">{error}</p>}
      {items?.partial && <p role="status">部分来源未返回完整结果。</p>}
      {items?.source_errors.map((x, i) => (
        <p key={i}>{x.message}</p>
      ))}
      {items?.items.map((x) => (
        <article key={x.candidate_id}>
          <h3>{x.title}</h3>
          <p>
            {x.protocol} · {(x.size / 1024 ** 3).toFixed(2)} GiB · 做种{" "}
            {x.seeders ?? "未知"}
          </p>
          <small>来源 {x.source_id}</small>
          <button
            disabled={busy}
            onClick={() =>
              void action("transfers", "POST", { candidate_id: x.candidate_id })
            }
          >
            提交下载
          </button>
        </article>
      ))}
      {items && (
        <div className="actions">
          <button
            disabled={busy || page === 1}
            onClick={() => void search(page - 1)}
          >
            上一页
          </button>
          <span>第 {page} 页</span>
          <button
            disabled={busy || !items.next_cursor}
            onClick={() => void search(Number(items.next_cursor))}
          >
            下一页
          </button>
        </div>
      )}
      <h3>我的下载任务</h3>
      {transfers.map((x) => (
        <article key={x.id}>
          <p>
            {states[x.state] ?? "任务状态待核对"} ·{" "}
            {new Date(x.created_at * 1000).toLocaleString()}
          </p>
          {x.progress != null && <progress max={1} value={x.progress} />}
          <p>
            {x.byte_length != null && x.byte_length + " 字节"} {x.sha256}
          </p>
          {admin && x.state === "staged" && (
            <ImportForm
              busy={busy}
              submit={(body) =>
                void action(`transfers/${x.id}/import`, "POST", body)
              }
            />
          )}
          <p>{x.error_code}</p>
          {x.can_retry === true && (
            <button
              disabled={busy}
              onClick={() => void action(`transfers/${x.id}/retry`, "POST")}
            >
              核对并重试
            </button>
          )}
          {x.state === "queued" && (
            <button
              disabled={busy}
              onClick={() => void action(`transfers/${x.id}/cancel`, "POST")}
            >
              取消平台任务
            </button>
          )}
        </article>
      ))}
    </section>
  );
}
