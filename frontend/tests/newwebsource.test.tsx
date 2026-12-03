// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import { ResourceSearch } from "../src/ResourceSearch";
import { SourceSettings } from "../src/SourceSettings";
const request = vi.hoisted(() => vi.fn());
vi.mock("../src/api", () => ({ request }));
let root: Root, host: HTMLElement;
const source = {
  id: "source",
  name: "家庭目录",
  enabled: true,
  revision: 3,
  type: "webdav",
  allowed_roles: ["member"],
};
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  host = document.createElement("main");
  document.body.append(host);
  root = createRoot(host);
  request
    .mockReset()
    .mockImplementation(async (path: string) =>
      path === "sources"
        ? [source]
        : path === "transfers"
          ? [{ id: "t", state: "staged", created_at: 1 }]
          : [],
    );
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
});
function button(label: string) {
  return Array.from(host.querySelectorAll("button")).find(
    (x) => x.textContent === label,
  )!;
}
async function click(label: string) {
  await act(async () => button(label).click());
}
async function input(label: string, value: string) {
  const field = Array.from(host.querySelectorAll("label"))
    .find((x) => x.textContent === label)!
    .querySelector("input")!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    )!.set!.call(field, value);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
it("preserves stored credentials and revision on a name edit", async () => {
  await act(async () => root.render(<SourceSettings />));
  await click("编辑 家庭目录");
  await input("来源名称", "新目录");
  await click("保存修改");
  expect(request).toHaveBeenCalledWith("sources/source", {
    method: "PATCH",
    body: {
      config: {},
      revision: 3,
      name: "新目录",
      allowed_roles: ["member"],
    },
  });
});
it("requires explicit import identity and restricts the form to administrators", async () => {
  await act(async () => root.render(<ResourceSearch />));
  expect(button("提交导入")).toBeUndefined();
  await act(async () => root.render(<ResourceSearch admin />));
  expect(button("提交导入").disabled).toBe(true);
  await input("TMDB ID", "123");
  await click("提交导入");
  expect(request).toHaveBeenCalledWith("transfers/t/import", {
    method: "POST",
    body: {
      media_key: { kind: "movie", provider: "tmdb", external_id: "123" },
    },
  });
});
it("uses the server cursor, reports partial results and discards a cancelled response", async () => {
  await act(async () => root.render(<ResourceSearch />));
  await input("关键词", "测试");
  const result = {
    items: [],
    partial: true,
    source_errors: [{ source_id: "source", message: "暂时不可用" }],
    next_cursor: "3",
  };
  request.mockResolvedValueOnce(result);
  await click("搜索");
  expect(host.textContent).toContain("暂时不可用");
  expect(host.textContent).toContain("部分来源");
  let finish!: (v: unknown) => void;
  request.mockImplementationOnce(
    () =>
      new Promise((r) => {
        finish = r;
      }),
  );
  await click("下一页");
  const [path, { signal }] = request.mock.lastCall!;
  expect(new URLSearchParams(path.split("?")[1]).get("page")).toBe("3");
  await click("取消搜索");
  expect(signal.aborted).toBe(true);
  await act(async () => finish(result));
  expect(host.textContent).not.toContain("暂时不可用");
});

it("invalidates result pagination when filters change", async () => {
  await act(async () => root.render(<ResourceSearch />));
  await input("关键词", "A");
  request.mockResolvedValueOnce({
    items: [],
    partial: false,
    source_errors: [],
    next_cursor: "2",
  });
  await click("搜索");
  expect(button("下一页").disabled).toBe(false);
  await input("关键词", "B");
  expect(button("下一页")).toBeUndefined();
});
it("ignores a stale poll after a cancellation refresh", async () => {
  vi.useFakeTimers();
  try {
    const row = { id: "t", state: "queued", created_at: 1 };
    request.mockImplementation(async (path: string) =>
      path === "transfers" ? [row] : [],
    );
    await act(async () => root.render(<ResourceSearch />));
    let resolve!: (rows: unknown) => void;
    request.mockImplementationOnce(
      () =>
        new Promise((r) => {
          resolve = r;
        }),
    );
    await act(async () => vi.advanceTimersByTime(15000));
    request
      .mockResolvedValueOnce({})
      .mockResolvedValueOnce([{ ...row, state: "cancelled" }]);
    await click("取消平台任务");
    await act(async () => resolve([row]));
    expect(button("取消平台任务")).toBeUndefined();
    expect(host.textContent).toContain("已取消");
  } finally {
    vi.useRealTimers();
  }
});
it("offers retry only when the server marks a transfer eligible", async () => {
  request.mockImplementation(async (path: string) =>
    path === "transfers"
      ? [false, true].map((can_retry, i) => ({
          id: String(i),
          state: "uncertain",
          can_retry,
          created_at: 1,
        }))
      : [],
  );
  await act(async () => root.render(<ResourceSearch />));
  const rows = host.querySelectorAll("article");
  expect(rows[0].querySelector("button")).toBeNull();
  expect(rows[1].textContent).toContain("核对并重试");
});
