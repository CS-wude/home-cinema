import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type Hls from "hls.js";
import { ApiError, request } from "../../api";
import "./player.css";

const ticksPerSecond = 10_000_000;
const progressInterval = 10_000;

export type Playable = {
  id: string;
  title: string;
  kind: string;
  series_id?: string | null;
  series_title?: string | null;
  season?: number | null;
  number?: number | null;
};

type Track = {
  type: "audio" | "subtitle";
  index: number;
  title: string | null;
  language: string | null;
  codec: string | null;
};

type Session = {
  media_source_id: string;
  id: string;
  mode: "direct" | "hls";
  manifest_path: string;
  position_ticks: number;
  tracks: Track[];
};

type Operation = {
  item: Playable;
  episodes?: readonly Playable[];
  version?: string;
  audio?: number;
  subtitle?: number;
  start?: number;
  key: number;
  search: AbortController;
  session?: Session;
  media?: HTMLVideoElement;
  detach?: () => void;
  restored: boolean;
  sequence: number;
  lastWriteAt: number;
  finished: boolean;
};

type View = { operation: Operation; session?: Session; error?: string };
type Context = {
  play: (item: Playable, episodes?: readonly Playable[]) => void;
  close: () => Promise<void>;
  withPlaybackStopped: (logout: () => Promise<void>) => Promise<void>;
  revision: number;
};

const PlayerContext = createContext<Context | null>(null);
let browserDeviceId: string | undefined;
function deviceId() {
  if (browserDeviceId) return browserDeviceId;
  const createId = () =>
    Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
      byte.toString(16).padStart(2, "0"),
    ).join("");
  try {
    browserDeviceId =
      localStorage.getItem("cinema-playback-device") || createId();
    localStorage.setItem("cinema-playback-device", browserDeviceId);
  } catch {
    browserDeviceId ??= createId();
  }
  return browserDeviceId;
}

function ticks(seconds: number) {
  return Number.isFinite(seconds)
    ? Math.min(
        Number.MAX_SAFE_INTEGER,
        Math.max(0, Math.round(seconds * ticksPerSecond)),
      )
    : 0;
}

async function revoke(session: Session) {
  try {
    await request("playback/sessions/" + encodeURIComponent(session.id), {
      method: "DELETE",
      signal: AbortSignal.timeout(5000),
    });
  } catch {
    // An expired login or lost connection can prevent acknowledgement.
  }
}

async function saveProgress(
  operation: Operation,
  force = false,
  finished = operation.finished,
) {
  const { session, media, item } = operation;
  if (!session || !media || !operation.restored) return false;
  const duration = ticks(media.duration);
  if (!duration && !Number.isFinite(media.currentTime)) return false;
  const now = Date.now();
  if (!force && now - operation.lastWriteAt < progressInterval) return false;
  operation.lastWriteAt = now;
  operation.finished = finished;
  const position = ticks(media.currentTime);
  try {
    await request("progress", {
      method: "POST",
      body: {
        item_id: item.id,
        session_id: session.id,
        device_id: deviceId(),
        sequence: ++operation.sequence,
        position_ticks:
          finished && duration
            ? duration
            : duration
              ? Math.min(position, duration)
              : position,
        duration_ticks: duration,
        finished,
      },
      signal: AbortSignal.timeout(5000),
    });
    return true;
  } catch {
    return false;
  }
}

async function savedPosition(item: Playable, signal: AbortSignal) {
  try {
    const history = await request<
      { item_id: string; position_ticks: number; finished: boolean | number }[]
    >("me/progress", {
      signal: AbortSignal.any([signal, AbortSignal.timeout(4000)]),
    });
    const entry = history.find((record) => record.item_id === item.id);
    if (!entry || entry.finished === true || entry.finished === 1) return 0;
    if (
      !Number.isSafeInteger(entry.position_ticks) ||
      entry.position_ticks < 0
    ) {
      throw new Error("Invalid saved playback position");
    }
    return entry.position_ticks;
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) throw error;
    throw new Error("无法读取观看进度，请重试播放。", { cause: error });
  }
}

export function usePlayer() {
  const context = useContext(PlayerContext);
  if (!context) throw new Error("PlayerProvider is required");
  return context;
}

export function PlayerProvider({ children }: { children: ReactNode }) {
  const active = useRef<Operation | null>(null);
  const serial = useRef(0);
  const draining = useRef(Promise.resolve());
  const negotiations = useRef(new Set<Promise<void>>());
  const signingOut = useRef(false);
  const mounted = useRef(false);
  const [view, setView] = useState<View | null>(null);
  const [revision, setRevision] = useState(0);

  const stop = useCallback(() => {
    const old = active.current;
    if (!old) return draining.current;
    active.current = null;
    old.search.abort();
    const finalWrite = saveProgress(old, true);
    old.detach?.();
    draining.current = Promise.all([draining.current, finalWrite]).then(
      async ([, saved]) => {
        if (old.session) await revoke(old.session);
        if (saved && mounted.current) setRevision((value) => value + 1);
      },
    );
    return draining.current;
  }, []);

  useLayoutEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      void stop();
    };
  }, [stop]);

  const close = useCallback(() => {
    const stopped = stop();
    setView(null);
    return stopped;
  }, [stop]);

  async function withPlaybackStopped(logout: () => Promise<void>) {
    if (signingOut.current) return;
    signingOut.current = true;
    try {
      await Promise.all([close(), ...negotiations.current]);
      await logout();
    } finally {
      signingOut.current = false;
    }
  }

  function start(
    item: Playable,
    episodes?: readonly Playable[],
    selection?: Pick<Operation, "audio" | "subtitle" | "start" | "version">,
  ) {
    if (signingOut.current) return;
    const stopped = stop();
    const operation: Operation = {
      ...selection,
      item,
      episodes,
      key: ++serial.current,
      search: new AbortController(),
      restored: false,
      sequence: 0,
      lastWriteAt: -Infinity,
      finished: false,
    };
    active.current = operation;
    setView({ operation });
    if (item.kind === "Series") return;
    const pending = (async () => {
      try {
        await stopped;
        if (active.current !== operation) return;
        const position =
          operation.start ??
          (await savedPosition(item, operation.search.signal));
        if (active.current !== operation) return;
        // Collect a stale POST response so its server session can still be revoked.
        const session = await request<Session>("playback/sessions", {
          method: "POST",
          signal: AbortSignal.timeout(30_000),
          body: {
            item_id: item.id,
            device_id: deviceId(),
            media_source_id: operation.version,
            start_ticks: position,
            audio_index: operation.audio,
            subtitle_index: operation.subtitle,
          },
        });
        if (active.current !== operation) {
          await revoke(session);
          return;
        }
        operation.session = session;
        setView({ operation, session });
      } catch (error) {
        if (active.current === operation) {
          setView({
            operation,
            error:
              error instanceof Error ? error.message : "无法建立播放会话。",
          });
        }
      }
    })();
    negotiations.current.add(pending);
    void pending.finally(() => negotiations.current.delete(pending));
  }

  function retry(
    operation: Operation,
    audio?: number,
    subtitle?: number,
    version = operation.version ?? operation.session?.media_source_id,
  ) {
    const startAt =
      operation.restored && operation.media
        ? ticks(operation.media.currentTime)
        : (operation.session?.position_ticks ?? operation.start);
    start(operation.item, operation.episodes, {
      audio,
      subtitle,
      version,
      start: startAt,
    });
  }

  return (
    <PlayerContext.Provider
      value={{ play: start, close, withPlaybackStopped, revision }}
    >
      {children}
      {view && (
        <PlayerDialog
          view={view}
          close={() => void close()}
          retry={(operation) =>
            retry(operation, operation.audio, operation.subtitle)
          }
          changeVersion={(operation, id) =>
            retry(operation, undefined, undefined, id)
          }
          changeTrack={(operation, type, value) =>
            retry(
              operation,
              type === "audio" ? value : operation.audio,
              type === "subtitle" ? value : operation.subtitle,
            )
          }
          playNext={(item, episodes) => start(item, episodes)}
          report={(operation, finished) => {
            if (active.current !== operation) return;
            void saveProgress(
              operation,
              finished,
              finished || operation.finished,
            );
          }}
          fail={(operation, message) => {
            if (active.current !== operation) return;
            if (operation.restored && operation.media && operation.session) {
              operation.session = {
                ...operation.session,
                position_ticks: ticks(operation.media.currentTime),
              };
            }
            void stop();
            setView({ operation, error: message });
          }}
        />
      )}
    </PlayerContext.Provider>
  );
}

function nextEpisode(item: Playable, episodes: readonly Playable[]) {
  if (item.season == null || item.number == null) return;
  const compare = (left: Playable, right: Playable) =>
    (left.season ?? 0) - (right.season ?? 0) ||
    (left.number ?? 0) - (right.number ?? 0);
  return episodes
    .filter(
      (episode) =>
        episode.kind === "Episode" &&
        episode.id !== item.id &&
        episode.season != null &&
        episode.number != null &&
        (!item.series_id ||
          !episode.series_id ||
          episode.series_id === item.series_id) &&
        compare(episode, item) > 0,
    )
    .sort(compare)[0];
}

function PlayerDialog({
  view,
  close,
  retry,
  changeVersion,
  changeTrack,
  playNext,
  report,
  fail,
}: {
  view: View;
  close: () => void;
  retry: (operation: Operation) => void;
  changeVersion: (operation: Operation, id: string) => void;
  changeTrack: (
    operation: Operation,
    type: Track["type"],
    value?: number,
  ) => void;
  playNext: (item: Playable, episodes: readonly Playable[]) => void;
  report: (operation: Operation, finished: boolean) => void;
  fail: (operation: Operation, message: string) => void;
}) {
  const { operation, session, error } = view;
  const [versions, setVersions] = useState<{
    item: string;
    rows: { id: string; name?: string }[];
  }>();
  const { id, kind } = operation.item;
  useEffect(() => {
    if (kind === "Series") return;
    const controller = new AbortController();
    void request<{ id: string; name?: string }[]>(
      "library/" + encodeURIComponent(id) + "/versions",
      { signal: controller.signal },
    )
      .then((rows) => {
        if (!controller.signal.aborted && Array.isArray(rows))
          setVersions({ item: id, rows: rows.slice(0, 100) });
      })
      .catch(() => {});
    return () => controller.abort();
  }, [id, kind]);
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [lookup, setLookup] = useState<{
    key: number;
    episodes?: Playable[];
    failed?: boolean;
  }>();
  const [lookupRetry, setLookupRetry] = useState(0);
  useLayoutEffect(() => {
    const element = dialog.current!;
    const previousFocus = document.activeElement;
    if (element.showModal) element.showModal();
    else element.setAttribute("open", "");
    return () => {
      if (element.close) element.close();
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected)
        previousFocus.focus();
    };
  }, []);
  const choosingEpisode = operation.item.kind === "Series";
  useEffect(() => {
    const seriesId = choosingEpisode
      ? operation.item.id
      : operation.item.kind === "Episode"
        ? operation.item.series_id
        : undefined;
    if (operation.episodes || !seriesId) return;
    const controller = new AbortController();
    request<Playable[]>(
      `family/library/${encodeURIComponent(seriesId)}/episodes`,
      { signal: controller.signal },
    )
      .then((episodes) => {
        if (!controller.signal.aborted)
          setLookup({ key: operation.key, episodes });
      })
      .catch(() => {
        if (!controller.signal.aborted)
          setLookup({ key: operation.key, failed: true });
      });
    return () => controller.abort();
  }, [choosingEpisode, operation, lookupRetry]);
  const episodes =
    operation.episodes ??
    (lookup?.key === operation.key ? lookup.episodes : undefined);
  const episodeLookupFailed = lookup?.key === operation.key && lookup.failed;
  const next =
    episodes && operation.item.kind === "Episode"
      ? nextEpisode(operation.item, episodes)
      : undefined;

  return (
    <dialog
      ref={dialog}
      className="cinema-player"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
    >
      <header className="player-heading">
        <h2 id={titleId}>
          {[operation.item.series_title, operation.item.title]
            .filter(Boolean)
            .join(" · ")}
        </h2>
        <button onClick={close} autoFocus>
          关闭播放器
        </button>
      </header>
      {choosingEpisode ? (
        <div className="player-feedback">
          {episodeLookupFailed ? (
            <p role="alert">无法读取这部剧的集数。</p>
          ) : episodes ? (
            episodes.length ? (
              <ul className="player-episodes">
                {episodes.map((episode) => (
                  <li key={episode.id}>
                    <button onClick={() => playNext(episode, episodes)}>
                      {episode.season != null && episode.number != null
                        ? `S${episode.season}E${episode.number} · `
                        : ""}
                      {episode.title}
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p>暂无可播放的剧集。</p>
            )
          ) : (
            <p role="status">正在读取剧集…</p>
          )}
        </div>
      ) : error ? (
        <div className="player-feedback">
          <p role="alert">{error}</p>
          <button onClick={() => retry(operation)}>重试播放</button>
        </div>
      ) : session ? (
        <MediaVideo
          key={operation.key}
          operation={operation}
          session={session}
          report={report}
          fail={fail}
        />
      ) : (
        <p className="player-feedback" role="status">
          正在建立播放会话…
        </p>
      )}
      <div className="player-actions">
        {versions?.item === id && versions.rows.length > 1 && (
          <label>
            版本
            <select
              value={operation.version ?? session?.media_source_id ?? ""}
              onChange={(e) => changeVersion(operation, e.target.value)}
            >
              <option value="" disabled>
                选择版本
              </option>
              {versions.rows.map((v, i) => (
                <option key={v.id} value={v.id}>
                  {v.name || `版本 ${i + 1}`}
                </option>
              ))}
            </select>
          </label>
        )}
        {session?.tracks.some((track) => track.type === "audio") && (
          <TrackPicker
            type="audio"
            tracks={session.tracks}
            value={operation.audio}
            select={(value) => changeTrack(operation, "audio", value)}
          />
        )}
        {session?.tracks.some((track) => track.type === "subtitle") && (
          <TrackPicker
            type="subtitle"
            tracks={session.tracks}
            value={operation.subtitle}
            select={(value) => changeTrack(operation, "subtitle", value)}
          />
        )}
        {next && episodes && (
          <button onClick={() => playNext(next, episodes)}>下一集</button>
        )}
        {episodeLookupFailed && (
          <button
            onClick={() => {
              setLookup(undefined);
              setLookupRetry((value) => value + 1);
            }}
          >
            重试读取剧集
          </button>
        )}
      </div>
    </dialog>
  );
}

function TrackPicker({
  type,
  tracks,
  value,
  select,
}: {
  type: Track["type"];
  tracks: readonly Track[];
  value?: number;
  select: (value?: number) => void;
}) {
  const label = type === "audio" ? "音轨" : "字幕";
  return (
    <label>
      {label}
      <select
        aria-label={label}
        value={value ?? ""}
        onChange={(event) =>
          select(
            event.target.value === "" ? undefined : Number(event.target.value),
          )
        }
      >
        <option value="">默认</option>
        {type === "subtitle" && <option value={-1}>关闭字幕</option>}
        {tracks
          .filter((track) => track.type === type)
          .map((track) => (
            <option key={track.index} value={track.index}>
              {track.title ||
                [track.language, track.codec].filter(Boolean).join(" · ") ||
                `${label} ${track.index}`}
            </option>
          ))}
      </select>
    </label>
  );
}

function MediaVideo({
  operation,
  session,
  report,
  fail,
}: {
  operation: Operation;
  session: Session;
  report: (operation: Operation, finished: boolean) => void;
  fail: (operation: Operation, message: string) => void;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const failure = useRef(fail);
  const [buffering, setBuffering] = useState(true);
  const [needsPlay, setNeedsPlay] = useState(false);
  failure.current = fail;

  function play(element: HTMLVideoElement) {
    void element.play().then(
      () => {
        if (operation.media === element) setNeedsPlay(false);
      },
      () => {
        if (operation.media === element) setNeedsPlay(true);
      },
    );
  }

  useLayoutEffect(() => {
    const element = video.current!;
    operation.media = element;
    let hls: Hls | undefined;
    let detached = false;
    function detach() {
      if (detached) return;
      detached = true;
      operation.media = undefined;
      operation.detach = undefined;
      hls?.destroy();
      element.pause();
      element.removeAttribute("src");
      element.load();
    }
    operation.detach = detach;

    void (async () => {
      try {
        if (
          session.manifest_path !==
          `/api/v1/playback/${encodeURIComponent(session.id)}/manifest`
        ) {
          throw new Error("播放服务返回的媒体地址无效。");
        }
        if (
          session.mode === "direct" ||
          (session.mode === "hls" &&
            element.canPlayType("application/vnd.apple.mpegurl"))
        ) {
          element.src = session.manifest_path;
          return;
        }
        if (session.mode !== "hls")
          throw new Error("播放服务返回了未知的媒体格式。");
        const { default: HlsPlayer } = await import("hls.js");
        if (detached) return;
        if (!HlsPlayer.isSupported())
          throw new Error("当前浏览器不支持播放此 HLS 视频。");
        hls = new HlsPlayer();
        hls.on(HlsPlayer.Events.ERROR, (_event, data) => {
          if (data.fatal && !detached)
            failure.current(operation, "HLS 视频加载失败，请重试播放。");
        });
        hls.loadSource(session.manifest_path);
        hls.attachMedia(element);
      } catch (error) {
        if (!detached)
          failure.current(
            operation,
            error instanceof Error ? error.message : "播放器加载失败。",
          );
      }
    })();
    return detach;
  }, [operation, session]);

  return (
    <div className="player-media">
      <video
        ref={video}
        controls
        playsInline
        preload="auto"
        aria-label="视频播放器"
        onLoadedMetadata={(event) => {
          const element = event.currentTarget;
          if (operation.media !== element || operation.restored) return;
          const position = session.position_ticks / ticksPerSecond;
          if (Number.isFinite(position) && position > 0) {
            try {
              element.currentTime = Number.isFinite(element.duration)
                ? Math.min(position, element.duration)
                : position;
            } catch {
              failure.current(operation, "无法定位到已保存的播放位置。");
              return;
            }
          }
          operation.restored = true;
          play(element);
        }}
        onError={(event) => {
          if (operation.media === event.currentTarget)
            failure.current(
              operation,
              "视频加载失败，媒体可能暂不可用或格式不受支持。",
            );
        }}
        onWaiting={() => setBuffering(true)}
        onPlaying={() => {
          setBuffering(false);
          setNeedsPlay(false);
        }}
        onCanPlay={() => setBuffering(false)}
        onSeeked={(event) => {
          if (!event.currentTarget.ended) operation.finished = false;
          report(operation, false);
        }}
        onTimeUpdate={() => report(operation, false)}
        onEnded={() => report(operation, true)}
      />
      {buffering && (
        <p className="player-status" role="status">
          正在加载视频…
        </p>
      )}
      {needsPlay && (
        <button
          className="player-start"
          onClick={() => video.current && play(video.current)}
        >
          播放视频
        </button>
      )}
    </div>
  );
}
