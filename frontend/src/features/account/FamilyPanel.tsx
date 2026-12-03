import { useEffect, useRef, useState, type FormEvent } from "react";
import { MediaCards, type Media } from "../../MediaPanel";
import { usePlayer } from "../player/Player";
import { TaskCenter } from "./TaskCenter";
import {
  Favorites,
  PersonalTracking,
  PersonalCalendar,
  NotificationCenter,
} from "./PersonalFeatures";
import { ResourceSearch } from "../../ResourceSearch";
import { request } from "../../api";

type Kind = "tv" | "movie";
type Title = {
  id: number;
  kind: Kind;
  title: string;
  year: number | null;
  overview: string;
  certification?: string | null;
};
type Detail = Title & {
  seasons: { number: number; monitored: boolean }[];
  genres: string[];
};
type Episode = { season: number; episode: number; order: "aired" };
type Scope =
  | { mode: "all_regular" | "future" }
  | { mode: "seasons"; seasons: number[] }
  | { mode: "episodes"; episodes: Episode[] };

type FamilyRecord = {
  id: string;
  title: string;
  media_key: { kind: Kind; external_id: string };
  scope: Scope;
  revision: number;
};
type FamilyRequest = FamilyRecord & { status: string; requester_id: string };
type FamilyEvent = {
  id: string;
  kind: string;
  created_at: number;
  aggregate_id: string;
};
type Home = {
  resume: { items: Media[]; error: string | null };
  latest: { items: Media[]; error: string | null };
};

const modes = [
  ["all_regular", "所有正片"],
  ["future", "仅未来播出"],
  ["seasons", "按季选择"],
  ["episodes", "按集选择"],
];
const requestStates: Record<string, string> = {
  pending: "待审批",
  approved: "已批准",
  rejected: "已拒绝",
};
const eventLabels: Record<string, string> = {
  "request.pending": "请求已提交审批",
  "request.approved": "请求已批准",
  "request.rejected": "请求已拒绝",
  "subscription.cancelled": "订阅已取消",
};

function scopeLabel(scope: Scope) {
  if (scope.mode === "episodes")
    return scope.episodes.map((x) => `S${x.season}E${x.episode}`).join("、");
  if (scope.mode === "seasons")
    return scope.seasons.map((season) => `第 ${season} 季`).join("、");
  return scope.mode === "future" ? "仅未来播出" : "所有正片";
}

function Inquiry() {
  const [policies, setPolicies] = useState<
    { id: string; kind: string; name: string; enabled: boolean }[]
  >([]);
  const [policy, setPolicy] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    request<typeof policies>("rules", { signal: controller.signal })
      .then(setPolicies)
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, []);
  const [results, setResults] = useState<Title[] | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [mode, setMode] = useState<Scope["mode"]>("all_regular");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function load(callback: (signal: AbortSignal) => Promise<void>) {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setError("");
    setNotice("");
    setBusy(true);
    try {
      await callback(controller.signal);
    } catch (failure) {
      if (!controller.signal.aborted) setError((failure as Error).message);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const params = new URLSearchParams({
      q: String(data.get("query")).trim(),
      kind: String(data.get("kind")),
    });
    setResults(null);
    setDetail(null);
    void load(async (signal) => {
      const titles = await request<Title[]>("family/search?" + params, {
        signal,
      });
      if (!signal.aborted) setResults(titles);
    });
  }

  function choose(title: Title) {
    setPolicy("");
    setDetail(null);
    setMode("all_regular");
    void load(async (signal) => {
      const selected = await request<Detail>(
        `family/titles/${title.kind}/${title.id}`,
        { signal },
      );
      if (!signal.aborted) setDetail(selected);
    });
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!detail) return;
    const data = new FormData(event.currentTarget);
    void load(async (signal) => {
      let scope: Scope;
      if (mode === "seasons") {
        const seasons = data.getAll("season").map(Number);
        if (!seasons.length) throw Error("请至少选择一季");
        scope = { mode, seasons };
      } else if (mode === "episodes") {
        const season = Number(data.get("episodeSeason"));
        const values = String(data.get("episodeNumbers"))
          .split(/[,，\s]+/)
          .filter(Boolean);
        if (
          !values.length ||
          values.some(
            (item) =>
              !/^[1-9]\d*$/.test(item) || !Number.isSafeInteger(Number(item)),
          )
        ) {
          throw Error("请输入有效集数，例如 1、2、3 可填写为 1, 2, 3");
        }
        scope = {
          mode,
          episodes: [...new Set(values.map(Number))].map((episode) => ({
            season,
            episode,
            order: "aired",
          })),
        };
      } else {
        scope = { mode };
      }
      const row = await request<FamilyRequest>("family/requests", {
        method: "POST",
        signal,
        body: {
          media_key: {
            kind: detail.kind,
            provider: detail.kind === "tv" ? "tvdb" : "tmdb",
            external_id: String(detail.id),
          },
          policy_id: policy || null,
          scope,
        },
      });
      if (!signal.aborted) setNotice(requestStates[row.status] ?? row.status);
    });
  }

  return (
    <>
      <h2>搜索作品</h2>
      <form className="search" onSubmit={search}>
        <select name="kind" aria-label="作品类型">
          <option value="tv">剧集</option>
          <option value="movie">电影</option>
        </select>
        <input
          name="query"
          aria-label="作品名称"
          placeholder="输入片名或剧名"
          required
          maxLength={150}
        />
        <button className="primary" disabled={busy}>
          搜索
        </button>
      </form>
      {busy && <p role="status">正在处理…</p>}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="notice">
          {notice}
        </p>
      )}
      {results?.length === 0 && <p>没有可显示的作品。</p>}
      {results?.map((title) => (
        <div className="row" key={title.kind + title.id}>
          <span>
            {title.title}
            <small>
              {[title.year || null, title.certification]
                .filter(Boolean)
                .join(" · ")}
            </small>
          </span>
          <button disabled={busy} onClick={() => choose(title)}>
            查看详情
          </button>
        </div>
      ))}
      {detail && (
        <section className="setup">
          <h2>{detail.title}</h2>
          <button
            onClick={() =>
              void request("family/favorites", {
                method: "POST",
                body: {
                  media_key: {
                    kind: detail.kind,
                    provider: detail.kind === "tv" ? "tvdb" : "tmdb",
                    external_id: String(detail.id),
                  },
                },
              })
                .then(() => setNotice("已加入收藏"))
                .catch((e) => setError(e.message))
            }
          >
            收藏作品
          </button>
          <p>{detail.overview}</p>
          {detail.genres?.length > 0 && <p>{detail.genres.join("、")}</p>}
          <form onSubmit={submit}>
            <label>
              质量规则
              <select
                value={policy}
                onChange={(e) => setPolicy(e.target.value)}
              >
                <option value="">引擎默认配置</option>
                {policies
                  .filter((p) => p.enabled && p.kind === detail.kind)
                  .map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
              </select>
            </label>
            {detail.kind === "tv" && (
              <>
                <label>
                  订阅范围
                  <select
                    value={mode}
                    onChange={(e) => setMode(e.target.value as Scope["mode"])}
                  >
                    {modes.map(([key, label]) => (
                      <option
                        value={key}
                        key={key}
                        disabled={
                          (key === "seasons" || key === "episodes") &&
                          !detail.seasons.some((item) => item.number > 0)
                        }
                      >
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                {mode === "seasons" && (
                  <fieldset>
                    <legend>季数</legend>
                    {detail.seasons
                      .filter((season) => season.number > 0)
                      .map((season) => (
                        <label key={season.number}>
                          <input
                            type="checkbox"
                            name="season"
                            value={season.number}
                          />
                          第 {season.number} 季
                        </label>
                      ))}
                  </fieldset>
                )}
                {mode === "episodes" && (
                  <>
                    <label>
                      季
                      <select name="episodeSeason" required>
                        {detail.seasons
                          .filter((season) => season.number > 0)
                          .map((season) => (
                            <option key={season.number} value={season.number}>
                              第 {season.number} 季
                            </option>
                          ))}
                      </select>
                    </label>
                    <label>
                      集数（以逗号分隔）
                      <input
                        name="episodeNumbers"
                        required
                        maxLength={300}
                        placeholder="1, 2, 3"
                      />
                    </label>
                  </>
                )}
              </>
            )}
            <button className="primary" disabled={busy}>
              提交请求
            </button>
          </form>
        </section>
      )}
    </>
  );
}

function FamilyCollection({ approvals }: { approvals: boolean }) {
  const [rows, setRows] = useState<FamilyRequest[] | null>(null);
  const [subscriptions, setSubscriptions] = useState<FamilyRecord[] | null>(
    null,
  );
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const list = await request<FamilyRequest[]>(
          approvals ? "family/approvals" : "family/requests",
          { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        setRows(list);
      } catch (failure) {
        if (!controller.signal.aborted) setError((failure as Error).message);
      }
      if (approvals || controller.signal.aborted) return;
      try {
        const list = await request<FamilyRecord[]>("family/subscriptions", {
          signal: controller.signal,
        });
        if (!controller.signal.aborted) setSubscriptions(list);
      } catch (failure) {
        if (!controller.signal.aborted) setError((failure as Error).message);
      }
    }
    void load();
    return () => controller.abort();
  }, [approvals, revision]);

  async function change(
    row: FamilyRecord,
    action: "approve" | "reject" | "cancel",
  ) {
    setBusy(row.id);
    setError("");
    try {
      if (action === "cancel") {
        await request(
          `family/subscriptions/${row.id}?revision=${row.revision}`,
          { method: "DELETE" },
        );
      } else {
        await request(`family/requests/${row.id}/${action}`, {
          method: "POST",
          body: { revision: row.revision },
        });
      }
      setRevision((value) => value + 1);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy("");
    }
  }

  return (
    <>
      <h2>{approvals ? "待审批" : "我的请求"}</h2>
      <button
        onClick={() => {
          setError("");
          setRows(null);
          setRevision((value) => value + 1);
        }}
      >
        刷新
      </button>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {!rows && !error && <p role="status">正在读取请求…</p>}
      {rows?.length === 0 && <p>暂无请求。</p>}
      {rows?.map((row) => (
        <div className="row" key={row.id}>
          <span>
            {row.title}
            <small>
              {scopeLabel(row.scope)} ·{" "}
              {requestStates[row.status] ?? row.status}
            </small>
          </span>
          {approvals && (
            <div className="actions">
              <button
                disabled={!!busy}
                onClick={() => void change(row, "approve")}
              >
                批准
              </button>
              <button
                disabled={!!busy}
                onClick={() => void change(row, "reject")}
              >
                拒绝
              </button>
            </div>
          )}
        </div>
      ))}
      {!approvals && (
        <>
          <h2>我的订阅</h2>
          {subscriptions?.length === 0 && <p>暂无订阅。</p>}
          {subscriptions?.map((row) => (
            <div className="row" key={row.id}>
              <span>
                {row.title}
                <small>{scopeLabel(row.scope)}</small>
              </span>
              <button
                disabled={!!busy}
                onClick={() => void change(row, "cancel")}
              >
                取消订阅
              </button>
            </div>
          ))}
        </>
      )}
    </>
  );
}

function FamilyLibrary() {
  const { revision: playbackRevision } = usePlayer();
  const [items, setItems] = useState<Media[] | null>(null);
  const [home, setHome] = useState<Home | null>(null);
  const [error, setError] = useState("");
  const [homeError, setHomeError] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  useEffect(() => {
    const controller = new AbortController();
    setItems(null);
    setError("");
    const params = new URLSearchParams({ q: query, page: String(page) });
    request<Media[]>("family/library?" + params, { signal: controller.signal })
      .then((list) => {
        if (!controller.signal.aborted) setItems(list);
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(failure.message);
      });
    return () => controller.abort();
  }, [query, page]);
  useEffect(() => {
    const controller = new AbortController();
    request<Home>("family/home", { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) {
          setHome(result);
          setHomeError("");
        }
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setHomeError(failure.message);
      });
    return () => controller.abort();
  }, [playbackRevision]);

  return (
    <>
      <h2>私人片库</h2>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const input = new FormData(event.currentTarget);
          setQuery(String(input.get("query")).trim());
          setPage(1);
        }}
      >
        <label>
          搜索片库
          <input name="query" maxLength={150} placeholder="输入片名或剧名" />
        </label>
        <button>搜索片库</button>
      </form>
      {homeError && homeError !== error && (
        <p role="alert" className="error">
          {homeError}
        </p>
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {home?.resume.error && <p role="alert">{home.resume.error}</p>}
      {!!home?.resume.items.length && (
        <section>
          <h3>继续观看</h3>
          <MediaCards items={home.resume.items} />
        </section>
      )}
      {!items && !error && <p role="status">正在读取片库…</p>}
      {items?.length === 0 && <p>片库中暂无可显示的内容。</p>}
      {!!items?.length && <MediaCards items={items} />}
      {(page > 1 || (items?.length ?? 0) >= 60) && (
        <div className="actions">
          <button
            disabled={page <= 1 || !items}
            onClick={() => {
              setPage(page - 1);
            }}
          >
            上一页
          </button>
          <span>第 {page} 页</span>
          <button
            disabled={!items || items.length < 60}
            onClick={() => {
              setPage(page + 1);
            }}
          >
            下一页
          </button>
        </div>
      )}
      {home?.latest.error && <p role="alert">{home.latest.error}</p>}
      {!!home?.latest.items.length && (
        <section>
          <h3>最近入库</h3>
          <MediaCards items={home.latest.items} />
        </section>
      )}
    </>
  );
}

export function FamilyPanel({
  admin,
  rawSources = true,
}: {
  admin: boolean;
  rawSources?: boolean;
}) {
  const [tab, setTab] = useState(
    new URLSearchParams(window.location.search).get("view") === "notifications"
      ? "notifications"
      : "search",
  );
  const tabs = [
    ["search", "搜索作品"],
    ["collection", "我的订阅"],
    ["library", "私人片库"],
    ["notifications", "通知"],
    ["favorites", "收藏"],
    ["tracking", "追剧进度"],
    ["calendar", "日历"],
    ["tasks", "后台任务"],
  ];
  if (rawSources) tabs.push(["sources", "资源搜索"]);
  if (admin) tabs.push(["approvals", "审批请求"]);
  return (
    <>
      <h1>家庭影院</h1>
      <div className="actions" role="group" aria-label="家庭影院功能">
        {tabs.map(([id, label]) => (
          <button key={id} aria-pressed={tab === id} onClick={() => setTab(id)}>
            {label}
          </button>
        ))}
      </div>
      {tab === "search" && <Inquiry />}
      {tab === "collection" && (
        <FamilyCollection key="collection" approvals={false} />
      )}
      {tab === "library" && <FamilyLibrary />}
      {tab === "notifications" && <NotificationCenter />}
      {tab === "favorites" && <Favorites />}
      {tab === "tracking" && <PersonalTracking />}
      {tab === "calendar" && <PersonalCalendar />}
      {tab === "tasks" && <TaskCenter />}
      {tab === "sources" && rawSources && <ResourceSearch admin={admin} />}
      {tab === "approvals" && admin && (
        <FamilyCollection key="approvals" approvals />
      )}
    </>
  );
}
