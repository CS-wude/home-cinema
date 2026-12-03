const test = require("node:test"),
  assert = require("node:assert/strict"),
  load = require("./native-loader.cjs");
const React = require("react"),
  { create, act } = require("react-test-renderer");
global.IS_REACT_ACT_ENVIRONMENT = true;
const fakeNative = {
  AppState: { addEventListener: () => ({ remove() {} }) },
  Platform: { OS: "ios" },
  ...Object.fromEntries(
    [
      "View",
      "Text",
      "TextInput",
      "ScrollView",
      "Button",
      "ActivityIndicator",
    ].map((n) => [n, n]),
  ),
};
function family() {
  let notified;
  const { Family } = load("../App.js", {
    "react-native": fakeNative,
    "expo-notifications": {
      getLastNotificationResponse: () => null,
      clearLastNotificationResponse() {},
      addNotificationResponseReceivedListener(fn) {
        notified = fn;
        return { remove() {} };
      },
    },
    "./src/session": {},
    "./src/Player": {},
    "./src/offline": {},
  });
  return { Family, notify: (payload) => notified(payload) };
}
test("child opens own requests without querying approvals; notification payload cannot open hidden media", async () => {
  const { Family, notify } = family(),
    seen = [];
  const api = {
    session: { principal: { role: "child" } },
    request: async (p) => {
      seen.push(p);
      if (p === "family/home")
        return { resume: { items: [] }, latest: { items: [] } };
      if (p.endsWith("preferences")) return {};
      return [];
    },
  };
  let tree;
  await act(async () => {
    tree = create(
      React.createElement(Family, {
        api,
        files: { reconcile: async () => {} },
        leave() {},
      }),
    );
  });
  await act(() => tree.root.findByProps({ title: "申请" }).props.onPress());
  assert.ok(seen.includes("family/requests"));
  assert.ok(!seen.includes("family/approvals"));
  assert.equal(tree.root.findAllByProps({ title: "成员" }).length, 0);
  await act(() => notify({ item_id: "hidden", path: "playback/sessions" }));
  assert.ok(seen.includes("family/notifications"));
  assert.ok(!seen.some((p) => p.includes("playback")));
  await act(() => tree.unmount());
});
test("native player resumes only once, reports ticks, changes track and closes session", async () => {
  const calls = [],
    listeners = {},
    secrets = new Map(),
    player = {
      currentTime: 0,
      duration: 120,
      play() {},
      pause() {},
      addListener(k, fn) {
        listeners[k] = fn;
        return {
          remove() {
            delete listeners[k];
          },
        };
      },
      async replaceAsync(source) {
        this.source = source;
        if (!source) this.currentTime = 0;
        listeners.sourceLoad({ videoSource: player.source });
      },
    };
  const { Player } = load("../src/Player.js", {
    "react-native": fakeNative,
    "expo-video": { useVideoPlayer: () => player, VideoView: "VideoView" },
    "expo-secure-store": {
      getItemAsync: async (k) => secrets.get(k),
      setItemAsync: async (k, v) => secrets.set(k, v),
    },
  });
  const api = {
    session: {
      server: "https://cinema.local",
      tokens: { access_token: "access" },
      device: "d",
    },
    request: async (p, m, b) => {
      calls.push({ p, m, b });
      if (p === "progress" && b.position_ticks >= 45e7)
        throw Object.assign(new Error("denied"), { status: 403 });
      if (p.endsWith("/versions"))
        return [
          { id: "one", name: "原版" },
          { id: "two", name: "加长版" },
        ];
      if (p === "me/progress" && calls.filter((c) => c.p === p).length === 1)
        throw Error("history timeout");
      if (p === "me/progress")
        return [{ item_id: "episode", position_ticks: 25e7, finished: false }];
      if (p === "playback/sessions")
        return {
          id: "sid",
          position_ticks: b.start_ticks ?? 0,
          manifest_path: "/api/v1/playback/sid/manifest",
          mode: "hls",
          tracks: [{ type: "audio", index: 3, title: "中文" }],
        };
    },
  };
  let tree,
    next = false;
  await act(async () => {
    tree = create(
      React.createElement(Player, {
        api,
        item: { id: "episode" },
        next: () => (next = true),
      }),
    );
  });
  assert.ok(
    !calls.some((c) => c.p === "playback/sessions" || c.p === "progress"),
  );
  await act(() => tree.root.findByProps({ title: "选择版本" }).props.onPress());
  await act(async () => {
    tree.root.findByProps({ title: "加长版" }).props.onPress();
    await new Promise(setImmediate);
  });
  assert.equal(calls.filter((c) => c.p === "me/progress").length, 2);
  assert.equal(
    calls.find((c) => c.p === "playback/sessions").b.start_ticks,
    25e7,
  );
  assert.equal(player.currentTime, 25);
  await act(async () => {
    listeners.timeUpdate();
    await new Promise(setImmediate);
  });
  assert.equal(calls.find((c) => c.p === "progress").b.position_ticks, 25e7);
  assert.equal(player.source.headers.Authorization, "Bearer access");
  player.currentTime = 30;
  listeners.sourceLoad({ videoSource: player.source });
  assert.equal(player.currentTime, 30);
  await act(async () => {
    listeners.timeUpdate();
    await new Promise(setImmediate);
  });
  assert.equal(
    calls.filter((c) => c.p === "progress").at(-1).b.position_ticks,
    30e7,
  );
  let rotations = 0;
  api.rotate = async () => {
    rotations++;
    api.session.tokens.access_token = "rotated";
  };
  await act(async () => {
    listeners.statusChange({ error: { message: "401" } });
    await new Promise(setImmediate);
  });
  assert.equal(player.source.headers.Authorization, "Bearer rotated");
  assert.equal(player.currentTime, 30);
  await act(() => listeners.statusChange({ error: { message: "401" } }));
  assert.equal(rotations, 1);
  await act(async () => {
    tree.root.findByProps({ title: "中文" }).props.onPress();
    await new Promise(setImmediate);
  });
  assert.ok(
    calls.some((c) => c.b?.audio_index === 3 && c.b.start_ticks === 30e7),
  );
  async function detachAt(position) {
    player.currentTime = position;
    await act(async () => {
      listeners.timeUpdate();
      await new Promise(setImmediate);
    });
    assert.equal(player.currentTime, 0);
  }
  await detachAt(49);
  await act(async () => {
    tree.root.findByProps({ title: "重新载入" }).props.onPress();
    await new Promise(setImmediate);
  });
  assert.equal(
    calls.filter((c) => c.p === "playback/sessions").at(-1).b.start_ticks,
    49e7,
  );
  await detachAt(45);
  await act(() => tree.root.findByProps({ title: "选择版本" }).props.onPress());
  await act(async () => {
    tree.root.findByProps({ title: "原版" }).props.onPress();
    await new Promise(setImmediate);
  });
  const version = calls.filter((c) => c.p === "playback/sessions").at(-1).b;
  assert.equal(version.start_ticks, 45e7);
  assert.equal(version.media_source_id, "one");
  assert.equal(version.audio_index, undefined);
  await act(() => tree.root.findByProps({ title: "下一集" }).props.onPress());
  assert.ok(next);
  await act(() => tree.unmount());
  assert.ok(calls.some((c) => c.m === "DELETE"));
});

test("active polling removes admin content on downgrade", async (t) => {
  const jobs = [];
  t.mock.method(global, "setInterval", (fn, ms) => {
    jobs.push({ fn, ms });
    return 1;
  });
  fakeNative.AppState.currentState = "active";
  const { Family } = family();
  let principal = { user_id: "a", role: "admin", policy_revision: 1 },
    checks = 0,
    tree;
  const api = {
    session: { principal },
    request: async (p) =>
      p === "auth/me"
        ? principal
        : p === "members"
          ? [{ id: "b", username: "protected-member" }]
          : { resume: { items: [] }, latest: { items: [] } },
  };
  await act(async () => {
    tree = create(
      React.createElement(Family, {
        api,
        files: {
          reconcile: async () => {
            checks++;
          },
        },
        leave() {},
      }),
    );
  });
  await act(() => tree.root.findByProps({ title: "成员" }).props.onPress());
  assert.ok(JSON.stringify(tree.toJSON()).includes("protected-member"));
  principal = { user_id: "a", role: "child", policy_revision: 2 };
  await act(async () => {
    jobs.find((j) => j.ms === 15000).fn();
    await new Promise(setImmediate);
  });
  assert.ok(checks >= 2);
  assert.equal(tree.root.findAllByProps({ title: "成员" }).length, 0);
  assert.ok(!JSON.stringify(tree.toJSON()).includes("protected-member"));
  await act(() => tree.unmount());
});
test("logout attempts authenticated remote cleanup before clearing account and displays unconfirmed cleanup", async () => {
  const session = {
      tokens: { id: "s" },
      device: "device",
      principal: { user_id: "a", role: "member" },
    },
    calls = [];
  const transport = {
    session,
    request: async (p, m) => {
      if (m) {
        calls.push(p);
        if (p.startsWith("devices/push")) throw Error("offline");
        return;
      }
      if (p === "auth/me") return session.principal;
      if (p === "family/home")
        return { resume: { items: [] }, latest: { items: [] } };
      return [];
    },
    close: async () => calls.push("close"),
  };
  const { default: App } = load("../App.js", {
    "react-native": fakeNative,
    "expo-notifications": {
      getLastNotificationResponse: () => null,
      addNotificationResponseReceivedListener: () => ({ remove() {} }),
    },
    "./src/session": {
      MobileSessionStore: { load: async () => session },
      controller: () => transport,
    },
    "./src/Player": {},
    "./src/offline": {
      vault: () => ({
        reconcile: async () => {},
        clear: async () => calls.push("clear"),
      }),
    },
  });
  let tree;
  await act(async () => {
    tree = create(React.createElement(App));
  });
  await act(() => tree.root.findByProps({ title: "设置" }).props.onPress());
  await act(async () => {
    await tree.root.findByProps({ title: "退出账号" }).props.onPress();
  });
  assert.deepEqual(calls, [
    "devices/push/device",
    "auth/logout",
    "clear",
    "close",
  ]);
  assert.ok(JSON.stringify(tree.toJSON()).includes("服务器未确认清理"));
  await act(() => tree.unmount());
});
