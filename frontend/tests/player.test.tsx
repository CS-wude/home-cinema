// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MediaCards } from "../src/MediaPanel";
import { PlayerProvider, usePlayer } from "../src/features/player/Player";

const request = vi.hoisted(() => vi.fn());
vi.mock("../src/api", () => ({ request, ApiError: class extends Error {} }));
const hls = vi.hoisted(() => ({
  supported: vi.fn(),
  source: vi.fn(),
  attach: vi.fn(),
  destroy: vi.fn(),
  on: vi.fn(),
}));
vi.mock("hls.js", () => ({
  default: class {
    static isSupported = hls.supported;
    static Events = { ERROR: "error" };
    loadSource = hls.source;
    attachMedia = hls.attach;
    destroy = hls.destroy;
    on = hls.on;
  },
}));
let root: Root;
let host: HTMLElement;
const item = {
  id: "episode1",
  title: "第一集",
  kind: "Episode",
  season: 1,
  number: 1,
};
const next = {
  id: "episode2",
  title: "第二集",
  kind: "Episode",
  season: 1,
  number: 2,
};
const ticks = 10_000_000;
let mode = "direct";
let serial = 0;
function response(id: string, itemId = item.id, position = 0) {
  return {
    id,
    item_id: itemId,
    manifest_path: `/api/v1/playback/${id}/manifest`,
    mode,
    position_ticks: position,
    tracks: [{ index: 2, type: "audio", title: "国语" }],
  };
}
function Trigger(): ReactNode {
  const { play, withPlaybackStopped } = usePlayer();
  return (
    <>
      <button onClick={() => play(item, [item, next])}>开始</button>
      <MediaCards
        items={[
          {
            id: "series1",
            title: "测试剧",
            kind: "Series",
            year: 2026,
            progress: 0,
            played: false,
          },
        ]}
      />
      <button
        onClick={() =>
          void withPlaybackStopped(() => request("auth/logout")).catch(() => {})
        }
      >
        退出
      </button>
    </>
  );
}
async function click(label: string) {
  await act(async () =>
    [...host.querySelectorAll("button")]
      .find((button) => button.textContent === label)!
      .click(),
  );
}
const video = () => host.querySelector("video")!;
async function mediaEvent(event: string) {
  await act(async () => video().dispatchEvent(new Event(event)));
}
const calls = (path: string) =>
  request.mock.calls
    .filter(([url]) => url === path)
    .map(([, options]) => options);

beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  vi.clearAllMocks();
  hls.supported.mockReturnValue(false);
  mode = "direct";
  serial = 0;
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "duration", "get").mockReturnValue(100);
  vi.spyOn(HTMLMediaElement.prototype, "canPlayType").mockReturnValue("");
  request.mockImplementation(async (path: string, options) => {
    if (path === "family/library/series1/episodes") return [item, next];
    if (path === "me/progress")
      return [
        { item_id: item.id, position_ticks: 12 * ticks, finished: false },
      ];
    if (path === "playback/sessions")
      return response(
        `session${++serial}`,
        options.body.item_id,
        options.body.start_ticks,
      );
  });
  await act(async () =>
    root.render(
      <PlayerProvider>
        <Trigger />
      </PlayerProvider>,
    ),
  );
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.restoreAllMocks();
});

it("restores ticks once, throttles sequence updates, and saves before revoking on close", async () => {
  await click("开始");
  expect(video().getAttribute("src")).toBe(
    "/api/v1/playback/session1/manifest",
  );
  expect(video().currentTime).toBe(0);
  await mediaEvent("loadedmetadata");
  expect(video().currentTime).toBe(12);
  video().currentTime = 15;
  await mediaEvent("loadedmetadata");
  expect(video().currentTime).toBe(15);
  await mediaEvent("timeupdate");
  await mediaEvent("timeupdate");
  expect(calls("progress")).toHaveLength(1);
  video().currentTime = 20;
  await click("关闭播放器");
  expect(
    calls("progress").map(({ body }) => [
      body.sequence,
      body.position_ticks,
      body.duration_ticks,
      body.finished,
    ]),
  ).toEqual([
    [1, 15 * ticks, 100 * ticks, false],
    [2, 20 * ticks, 100 * ticks, false],
  ]);
  expect(calls("playback/sessions/session1")).toEqual([
    { method: "DELETE", signal: expect.any(AbortSignal) },
  ]);
  expect(video()).toBeNull();
});

it("discards and revokes a negotiation returned after close", async () => {
  let resolve!: (value: ReturnType<typeof response>) => void;
  request
    .mockImplementationOnce(async () => [])
    .mockImplementationOnce(async () => [])
    .mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
  await click("开始");
  await click("关闭播放器");
  await act(async () => resolve(response("late")));
  expect(video()).toBeNull();
  expect(calls("playback/sessions/late")).toHaveLength(1);
  expect(calls("progress")).toHaveLength(0);
});

it("renegotiates audio at the current position and opens the next episode", async () => {
  await click("开始");
  await mediaEvent("loadedmetadata");
  video().currentTime = 23;
  const audio = host.querySelector<HTMLSelectElement>(
    'select[aria-label="音轨"]',
  )!;
  await act(async () => {
    audio.value = "2";
    audio.dispatchEvent(new Event("change", { bubbles: true }));
  });
  expect(calls("playback/sessions")[1].body).toMatchObject({
    item_id: item.id,
    audio_index: 2,
    start_ticks: 23 * ticks,
  });
  expect(calls("playback/sessions/session1")).toHaveLength(1);
  await mediaEvent("loadedmetadata");
  await mediaEvent("ended");
  expect(calls("progress").at(-1).body.finished).toBe(true);
  await click("下一集");
  expect(calls("playback/sessions")[2].body).toMatchObject({
    item_id: next.id,
    start_ticks: 0,
  });
  expect(calls("playback/sessions/session2")).toHaveLength(1);
});

it("uses native HLS where supported and destroys the fallback otherwise", async () => {
  mode = "hls";
  vi.mocked(HTMLMediaElement.prototype.canPlayType).mockReturnValueOnce(
    "maybe",
  );
  await click("开始");
  expect(video().getAttribute("src")).toBe(
    "/api/v1/playback/session1/manifest",
  );
  expect(hls.attach).not.toHaveBeenCalled();
  await click("关闭播放器");
  hls.supported.mockReturnValue(true);
  await click("开始");
  expect(hls.source).toHaveBeenCalledWith("/api/v1/playback/session2/manifest");
  expect(hls.attach).toHaveBeenCalledWith(video());
  await click("关闭播放器");
  expect(hls.destroy).toHaveBeenCalledTimes(1);
});

it("drains late negotiation revocation before sending logout", async () => {
  let resolve!: (value: ReturnType<typeof response>) => void;
  request
    .mockImplementationOnce(async () => [])
    .mockImplementationOnce(async () => [])
    .mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
  await click("开始");
  await click("退出");
  expect(request.mock.calls.some(([path]) => path === "auth/logout")).toBe(
    false,
  );
  await click("开始");
  expect(calls("playback/sessions")).toHaveLength(1);
  await act(async () => resolve(response("late")));
  expect(request.mock.calls.slice(-2).map(([path]) => path)).toEqual([
    "playback/sessions/late",
    "auth/logout",
  ]);
  expect(video()).toBeNull();
});

it("revokes unsupported HLS, displays the error, and retries playback", async () => {
  mode = "hls";
  await click("开始");
  await vi.waitFor(() =>
    expect(host.querySelector('[role="alert"]')?.textContent).toContain(
      "不支持",
    ),
  );
  expect(video()).toBeNull();
  expect(calls("playback/sessions/session1")).toHaveLength(1);
  mode = "direct";
  await click("重试播放");
  expect(video().getAttribute("src")).toBe(
    "/api/v1/playback/session2/manifest",
  );
});

it("releases the element and revokes when the provider unmounts", async () => {
  await click("开始");
  await mediaEvent("loadedmetadata");
  const detached = video();
  detached.currentTime = 32;
  await act(async () => root.render(null));
  expect(detached.getAttribute("src")).toBeNull();
  expect(detached.pause).toHaveBeenCalled();
  expect(calls("progress").at(-1).body.position_ticks).toBe(32 * ticks);
  expect(calls("playback/sessions/session1")).toHaveLength(1);
});

it("lets series cards choose an episode before creating a playback session", async () => {
  await click("选择集数");
  expect(calls("family/library/series1/episodes")).toHaveLength(1);
  expect(calls("playback/sessions")).toHaveLength(0);
  await click("S1E1 · 第一集");
  expect(calls("playback/sessions")[0].body.item_id).toBe(item.id);
  expect(video().getAttribute("src")).toBe(
    "/api/v1/playback/session1/manifest",
  );
});

it("keeps saved progress when reading history fails until a retry succeeds", async () => {
  request
    .mockResolvedValueOnce([
      { id: "one", name: "原版" },
      { id: "two", name: "加长版" },
    ])
    .mockRejectedValueOnce(new Error("连接中断"));
  await click("开始");
  expect(host.querySelector('[role="alert"]')?.textContent).toContain(
    "观看进度",
  );
  expect(calls("playback/sessions")).toHaveLength(0);
  expect(calls("progress")).toHaveLength(0);
  const picker = host.querySelector("select")!;
  await act(() => {
    picker.value = "two";
    picker.dispatchEvent(new Event("change", { bubbles: true }));
  });
  expect(calls("playback/sessions")[0].body.media_source_id).toBe("two");
  expect(calls("playback/sessions")[0].body.start_ticks).toBe(12 * ticks);
  await mediaEvent("loadedmetadata");
  expect(video().currentTime).toBe(12);
});

it("blocks new playback during logout and allows it again after a failed logout", async () => {
  const normalRequest = request.getMockImplementation()!;
  let finishLogout!: () => void;
  request.mockImplementation((path: string, options) => {
    if (path === "auth/logout") {
      return new Promise((_resolve, reject) => {
        finishLogout = () => reject(new Error("退出请求失败"));
      });
    }
    return normalRequest(path, options);
  });
  await click("退出");
  expect(calls("auth/logout")).toHaveLength(1);
  await click("开始");
  expect(calls("playback/sessions")).toHaveLength(0);
  expect(video()).toBeNull();
  await act(async () => finishLogout());
  await click("开始");
  expect(calls("playback/sessions")).toHaveLength(1);
});

it("ignores a late version list after advancing to another episode", async () => {
  const normal = request.getMockImplementation()!;
  let finish!: (rows: unknown[]) => void;
  let signal!: AbortSignal;
  request.mockImplementation((path, options) => {
    if (path === "library/episode1/versions") {
      signal = options.signal;
      return new Promise((resolve) => {
        finish = resolve;
      });
    }
    return normal(path, options);
  });
  await click("开始");
  await click("下一集");
  expect(signal.aborted).toBe(true);
  await act(() => finish([{ id: "old", name: "旧版本" }, { id: "other" }]));
  expect(host.textContent).not.toContain("旧版本");
});
