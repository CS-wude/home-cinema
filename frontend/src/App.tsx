import { UpdateNotice } from "./UpdateNotice";
import { useSpatialNavigation } from "./useSpatialNavigation";
import React, { useCallback, useEffect, useRef, useState } from "react";
import "./style.css";
import "./features/account/account.css";
import {
  api as cinemaApi,
  ApiError,
  request,
  setCsrfToken,
  sessionExpiredEvent,
} from "./api";
import { Account, SignIn, type Principal } from "./features/account/Account";
import { Members } from "./features/admin/Members";
import { SourceSettings } from "./SourceSettings";
import { RulesPanel } from "./RulesPanel";
import { StoragePanel } from "./StoragePanel";
import { FamilyPanel } from "./features/account/FamilyPanel";
import { TrackingPanel } from "./TrackingPanel";
import { ReadinessPanel } from "./ReadinessPanel";
import { TitleDialog } from "./TitleDialog";
import { PlayerProvider, usePlayer } from "./features/player/Player";
import { MediaPanel, MediaCards, type Media } from "./MediaPanel";

type Title = {
  id: number;
  kind: string;
  title: string;
  year: number;
  overview: string;
  existing: boolean;
};
type Service = { id: string; name: string; status: string; message: string };
type Download = {
  hash: string;
  name: string;
  progress: number;
  state: string;
  dlspeed: number;
};
type Resource = {
  title: string;
  indexer: string;
  size: number;
  seeders: number | null;
};
const tabs = ["发现与搜索", "我的追剧", "下载中心", "私人片库", "服务设置"];
export default function App() {
  useSpatialNavigation();
  return (
    <PlayerProvider>
      <UpdateNotice />
      <AuthenticatedApp />
    </PlayerProvider>
  );
}

function AuthenticatedApp() {
  const { close: stopPlayback, withPlaybackStopped } = usePlayer();
  const [initialized, setInitialized] = useState<boolean | null>(null);
  const [actor, setActor] = useState<Principal | null>(null);
  const [page, setPage] = useState<"cinema" | "family" | "account" | "members">(
    new URLSearchParams(window.location.search).get("view") === "notifications"
      ? "family"
      : "cinema",
  );
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    sessionStorage.removeItem("cinema-token");
    async function load() {
      try {
        const status = await request<{ initialized: boolean }>("auth/status", {
          signal: controller.signal,
        });
        if (status.initialized) {
          try {
            setActor(
              await request<Principal>("auth/me", {
                signal: controller.signal,
              }),
            );
          } catch (failure) {
            if (!(failure instanceof ApiError) || failure.status !== 401)
              throw failure;
          }
        }
        setInitialized(status.initialized);
      } catch (failure) {
        if (!controller.signal.aborted) setError((failure as Error).message);
      }
    }
    void load();
    return () => controller.abort();
  }, [retry]);

  const signOut = useCallback(() => {
    void stopPlayback();
    setCsrfToken("");
    setActor(null);
    setPage("cinema");
    setError("");
  }, [stopPlayback]);
  useEffect(() => {
    window.addEventListener(sessionExpiredEvent, signOut);
    return () => window.removeEventListener(sessionExpiredEvent, signOut);
  }, [signOut]);
  async function logout() {
    try {
      await withPlaybackStopped(async () => {
        await request("auth/logout", { method: "POST" });
        signOut();
      });
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) signOut();
      else setError((failure as Error).message);
    }
  }
  if (!actor) {
    return (
      <main className="account-page">
        {initialized === null ? (
          error ? (
            <>
              <p role="alert" className="error">
                {error}
              </p>
              <button
                onClick={() => {
                  setError("");
                  setRetry((value) => value + 1);
                }}
              >
                重试
              </button>
            </>
          ) : (
            <p role="status">正在连接家庭影院…</p>
          )
        ) : (
          <SignIn
            initialized={initialized}
            onInitialized={() => setInitialized(true)}
            onSignIn={setActor}
          />
        )}
      </main>
    );
  }
  return (
    <>
      <header
        className={`actions account-nav${page === "cinema" && actor.role === "admin" ? " with-cinema-sidebar" : ""}`}
      >
        <button
          onClick={() => setPage(actor.role === "admin" ? "family" : "cinema")}
        >
          家庭影院
        </button>
        {actor.role === "admin" && (
          <button onClick={() => setPage("cinema")}>影院管理</button>
        )}
        <button onClick={() => setPage("account")}>我的账号</button>
        {actor.role === "admin" && (
          <button onClick={() => setPage("members")}>家庭成员</button>
        )}
        <button onClick={() => void logout()}>退出登录</button>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
      </header>
      {page === "cinema" && actor.role === "admin" && <AdminCinema />}
      {(page !== "cinema" || actor.role !== "admin") && (
        <main className="account-page">
          {page === "members" && actor.role === "admin" ? (
            <Members actor={actor} onSignOut={signOut} />
          ) : page === "account" ? (
            <Account actor={actor} onSignOut={signOut} />
          ) : (
            <FamilyPanel
              admin={actor.role === "admin"}
              rawSources={actor.role !== "child"}
            />
          )}
        </main>
      )}
    </>
  );
}

function AdminCinema() {
  const token = "";
  const [tab, setTab] = useState(0),
    [q, setQ] = useState(""),
    [kind, setKind] = useState("tv");
  const [services, setServices] = useState<Service[]>([]),
    [titles, setTitles] = useState<Title[]>([]),
    [downloads, setDownloads] = useState<Download[]>([]),
    [resources, setResources] = useState<Resource[]>([]);
  const [error, setError] = useState(""),
    [message, setMessage] = useState(""),
    [busy, setBusy] = useState(false),
    [searched, setSearched] = useState(false);
  const [selected, setSelected] = useState<Title | null>(null);
  const [localResults, setLocalResults] = useState<Media[]>([]),
    [searchWarnings, setSearchWarnings] = useState<string[]>([]);
  const generation = useRef(0);
  function api<T>(path: string, body?: unknown): Promise<T> {
    return cinemaApi<T>(token, path, body);
  }
  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "请求失败");
    } finally {
      setBusy(false);
    }
  }
  async function refresh() {
    await run(async () => {
      if (tab === 4) setServices(await api<Service[]>("services"));
      if (tab === 2) setDownloads(await api<Download[]>("downloads"));
    });
  }
  useEffect(() => {
    void refresh();
  }, [tab]);
  useEffect(() => {
    if (tab !== 2) return;
    const timer = setInterval(() => void refresh(), 15000);
    return () => clearInterval(timer);
  }, [tab]);
  async function search(e: React.FormEvent) {
    e.preventDefault();
    const current = ++generation.current;
    await run(async () => {
      const found = await api<{
        titles: { items: Title[]; error: string | null };
        local: { items: Media[]; error: string | null };
      }>("discover?" + new URLSearchParams({ q, kind }));
      if (current === generation.current) {
        setTitles(found.titles.items);
        setLocalResults(found.local.items);
        setSearchWarnings(
          [found.titles.error, found.local.error].filter(
            (x): x is string => !!x,
          ),
        );
        setSearched(true);
        setResources([]);
      }
    });
  }
  async function choose(title: Title) {
    setSelected(title);
  }

  return (
    <div className="layout">
      <aside>
        <a className="brand" href="/">
          ◒{" "}
          <span>
            幕间<small>HOME CINEMA</small>
          </span>
        </a>
        <nav>
          {tabs.map((name, i) => (
            <button
              key={name}
              className={tab === i ? "active" : ""}
              onClick={() => {
                setTab(i);
                setError("");
                setSelected(null);
              }}
            >
              <span>{["◈", "▤", "↓", "▦", "⚙"][i]}</span>
              {name}
            </button>
          ))}
        </nav>
        <div className="aside-note">
          属于一家人的银幕
          <br />
          <span>局域网 · 私人收藏</span>
        </div>
      </aside>
      <main>
        <header>
          <span>你的客厅，随时开场</span>
          <span className="badge">开发预览 · 0.2</span>
        </header>
        <section className="hero">
          <p className="eyebrow">
            {
              [
                "DISCOVER YOUR NEXT STORY",
                "FOLLOW THE STORY",
                "ON ITS WAY",
                "YOUR COLLECTION",
                "BEHIND THE SCREEN",
              ][tab]
            }
          </p>
          <h1>
            {
              [
                "下一部好剧，等你发现。",
                "把期待，留给下一集。",
                "故事，正在抵达。",
                "收藏你的每个好故事。",
                "让每场放映顺利开始。",
              ][tab]
            }
          </h1>
          <p>
            {
              [
                "搜索作品，选择版本，让追剧成为一件轻松的事。",
                "实时核对追剧、下载与文件入库状态。",
                "来自 qBittorrent 的真实任务，每 15 秒刷新。",
                "来自家庭 Jellyfin 用户可访问的媒体库。",
                "连接搜索、追剧、下载与播放服务。",
              ][tab]
            }
          </p>
        </section>
        {error && (
          <div role="alert" className="error">
            {error}
          </div>
        )}
        {message && (
          <div role="status" className="notice">
            {message}
          </div>
        )}
        {tab === 0 && (
          <>
            <form className="search" onSubmit={search}>
              <select
                aria-label="作品类型"
                value={kind}
                onChange={(e) => {
                  generation.current++;
                  setKind(e.target.value);
                  setTitles([]);
                  setResources([]);
                  setLocalResults([]);
                  setSearchWarnings([]);
                  setSearched(false);
                }}
              >
                <option value="tv">剧集</option>
                <option value="movie">电影</option>
              </select>
              <input
                aria-label="搜索作品"
                placeholder="搜索中文名、英文名或作品别名…"
                value={q}
                maxLength={150}
                required
                onChange={(e) => setQ(e.target.value)}
              />
              <button className="primary" disabled={busy}>
                {busy ? "搜索中…" : "搜索作品 ↗"}
              </button>
            </form>
            {searchWarnings.map((w, i) => (
              <p className="muted" key={i}>
                {w}
              </p>
            ))}
            {localResults.length > 0 && (
              <>
                <h2>本地已有，可以播放</h2>
                <MediaCards items={localResults} />
              </>
            )}
            <div className="section-title">
              <h2>作品搜索</h2>
              <span>作品信息与可下载资源分开展示</span>
            </div>
            {!titles.length ? (
              <div className="empty">
                <span>◈</span>
                <h3>{searched ? "没有找到匹配作品" : "今晚，想看点什么？"}</h3>
                <p>
                  {searched
                    ? "试试其他名称，或检查对应引擎。"
                    : "先在服务设置连接 Sonarr 或 Radarr，再搜索想看的作品。"}
                </p>
              </div>
            ) : (
              <div className="cards">
                {titles.map((t) => (
                  <article key={t.kind + t.id}>
                    <div className="art">
                      {t.kind === "tv" ? "SERIES" : "FILM"}
                      <b>{t.title.slice(0, 1)}</b>
                      <span>{t.year || "待定"}</span>
                    </div>
                    <div className="card-body">
                      <h3>{t.title}</h3>
                      <p>{t.overview || "暂无简介"}</p>
                      <button
                        disabled={busy || !t.id}
                        onClick={() => void choose(t)}
                      >
                        {t.existing
                          ? "查看添加选项"
                          : "＋ " +
                            (t.kind === "tv" ? "追这部剧" : "收藏并下载")}
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            )}
            <div className="section-title">
              <h2>资源来源</h2>
              <button
                disabled={busy || !q.trim()}
                onClick={() =>
                  void run(async () => {
                    setResources(
                      await api<Resource[]>(
                        "resources?" + new URLSearchParams({ q }),
                      ),
                    );
                    setMessage(
                      "资源搜索完成。此处仅供查看，自动下载由作品引擎选择和管理。",
                    );
                  })
                }
              >
                搜索已接入来源
              </button>
            </div>
            <p className="muted">
              覆盖范围取决于你在 Prowlarr
              配置的索引。资源标题不等于已验证的作品匹配。
            </p>
            {resources.map((r, i) => (
              <div className="row" key={i}>
                <div>
                  <b>{r.title}</b>
                  <small>{r.indexer}</small>
                </div>
                <span>
                  {r.size
                    ? (r.size / 1024 ** 3).toFixed(2) + " GB"
                    : "大小未知"}{" "}
                  · {r.seeders ?? "未知"} 做种
                </span>
              </div>
            ))}
          </>
        )}
        {tab !== 0 && tab !== 1 && tab !== 3 && (
          <div className="section-title">
            <h2>{tabs[tab]}</h2>
            <button disabled={busy} onClick={() => void refresh()}>
              {busy ? "加载中…" : "刷新"}
            </button>
          </div>
        )}
        {tab === 1 && <TrackingPanel token={token} />}
        {tab === 2 &&
          (downloads.length ? (
            downloads.map((d) => (
              <div className="download" key={d.hash}>
                <div className="row">
                  <b>{d.name}</b>
                  <span>{(d.progress * 100).toFixed(1)}%</span>
                </div>
                <progress value={d.progress} max={1} />
                <small>
                  {d.state} · {(d.dlspeed / 1024 ** 2).toFixed(2)} MB/s
                </small>
                <div className="actions">
                  {["pause", "resume"].map((action) => (
                    <button
                      disabled={busy}
                      key={action}
                      onClick={() =>
                        void run(async () => {
                          const r = await api<{ message: string }>(
                            `downloads/${d.hash}/control`,
                            { action },
                          );
                          setMessage(r.message);
                          setDownloads(await api<Download[]>("downloads"));
                        })
                      }
                    >
                      {action === "pause" ? "暂停" : "继续"}
                    </button>
                  ))}
                </div>
              </div>
            ))
          ) : (
            <div className="empty">
              暂无下载任务。未连接下载器时，请先检查服务设置。
            </div>
          ))}
        {tab === 3 && <MediaPanel token={token} />}
        {tab === 4 && (
          <>
            <ReadinessPanel token={token} />
            <SourceSettings />
            <RulesPanel />
            <StoragePanel />
            <div className="services">
              {services.map((s) => (
                <article key={s.id}>
                  <div className="service-top">
                    <h3>{s.id}</h3>
                    <span className={"dot " + s.status} />
                  </div>
                  <p>{s.name}</p>
                  <small>{s.message}</small>
                </article>
              ))}
            </div>
            <section className="setup">
              <h2>连接你的家庭影院</h2>
              <p>
                在服务器 .env
                中设置服务地址和凭据，重启后点击刷新。密钥不会返回到网页。
              </p>
              <ol>
                <li>Sonarr / Radarr：配置媒体根目录、质量规则及下载器。</li>
                <li>Prowlarr：添加来源，并同步到 Sonarr / Radarr。</li>
                <li>qBittorrent：启用 Web UI，设置账号与下载目录。</li>
                <li>
                  Jellyfin：添加媒体库，配置家庭用户 ID 和浏览器可访问地址。
                </li>
              </ol>
            </section>
          </>
        )}
        {selected && (
          <TitleDialog
            token={token}
            title={selected}
            onClose={() => setSelected(null)}
            onAdded={(value) => {
              setSelected(null);
              setMessage(value);
            }}
          />
        )}
        <footer>
          幕间 HOME CINEMA <span>把时间，留给好故事。</span>
        </footer>
      </main>
    </div>
  );
}
