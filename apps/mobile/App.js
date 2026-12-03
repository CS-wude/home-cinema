import React, { useEffect, useState, useMemo, useRef } from "react";
import {
  AppState,
  Button,
  Text,
  TextInput,
  ScrollView,
  View,
  Platform,
  ActivityIndicator,
} from "react-native";
import * as Notifications from "expo-notifications";
import {
  MobileSessionStore,
  ServerConnection,
  controller,
  login,
  query,
} from "./src/session";
import { origin, scope } from "./src/rules";
import { Player } from "./src/Player";
import { vault } from "./src/offline";
const pages = {
  Home: "首页",
  Search: "搜索",
  Favorites: "收藏",
  Requests: "申请",
  Subscriptions: "订阅",
  Library: "片库",
  Calendar: "日历",
  Notifications: "通知",
  Offline: "离线",
  Settings: "设置",
  Members: "成员",
};
const button = (title, onPress) => (
  <Button key={title} {...{ title, onPress }} />
);
const input = (label, value, change, secret = false) => (
  <TextInput
    accessibilityLabel={label}
    placeholder={label}
    value={value}
    onChangeText={change}
    secureTextEntry={secret}
    autoCapitalize="none"
    style={{
      padding: 12,
      borderWidth: 1,
      borderColor: "#777",
      marginVertical: 4,
    }}
  />
);
export default function App() {
  const [session, setSession] = useState(null),
    [server, setServer] = useState(""),
    [status, setStatus] = useState(null),
    [name, setName] = useState(""),
    [pass, setPass] = useState(""),
    [boot, setBoot] = useState(""),
    [error, setError] = useState(""),
    [loading, setLoading] = useState(true);
  useEffect(() => {
    MobileSessionStore.load()
      .then(setSession)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);
  const api = useMemo(
    () => session && controller(session, () => leave(false)),
    [session],
  );
  const files = useMemo(() => api && vault(api), [api]);
  const leaving = useRef(false);
  async function leave(remote = true) {
    if (leaving.current) return;
    leaving.current = true;
    let failures = [];
    try {
      if (remote) {
        for (const [path, method] of [
          ["devices/push/" + session.device, "DELETE"],
          ["auth/logout", "POST"],
        ]) {
          try {
            await api.request(path, method);
          } catch {
            failures.push(path);
          }
        }
      }
    } finally {
      try {
        await files.clear();
      } finally {
        await api.close();
        leaving.current = false;
        setSession(null);
        setStatus(null);
        setPass("");
        setBoot("");
        if (failures.length)
          setError("本机已退出，服务器未确认清理：" + failures.join("、"));
      }
    }
  }
  async function submit() {
    setError("");
    setLoading(true);
    try {
      if (!status) {
        const url = origin(server);
        setStatus(await ServerConnection.connect(url));
        setServer(url);
      } else {
        const next = await login(
          server,
          name,
          pass,
          status.initialized ? null : boot,
        );
        setPass("");
        setBoot("");
        setSession(next);
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }
  if (loading) return <ActivityIndicator style={{ flex: 1 }} />;
  if (session)
    return (
      <Family
        key={session.tokens.id}
        {...{ api, files }}
        leave={() => leave()}
      />
    );
  return (
    <ScrollView contentContainerStyle={{ padding: 24, paddingTop: 70 }}>
      <Text style={{ fontSize: 28 }}>家庭影院</Text>
      {!status ? (
        input("HTTPS 服务器", server, setServer)
      ) : (
        <>
          <Text>{server}</Text>
          {input("用户名", name, setName)}
          {input("密码", pass, setPass, true)}
          {!status.initialized && input("初始化密钥", boot, setBoot, true)}
          {button("更换服务器", () => setStatus(null))}
        </>
      )}
      {button(
        !status ? "连接" : status.initialized ? "登录" : "创建首位管理员",
        submit,
      )}
      <Text>{error}</Text>
    </ScrollView>
  );
}
export function Family({ api, files, leave }) {
  const [route, go] = useState({ page: "Home" }),
    [data, setData] = useState(null),
    [err, error] = useState(""),
    [serial, bump] = useState(0),
    [q, Q] = useState(""),
    [kind, K] = useState("tv"),
    [mode, M] = useState("all_regular"),
    [nums, N] = useState(""),
    [draft, D] = useState({}),
    [busy, B] = useState(false);
  const [principal, setPrincipal] = useState(api.session.principal);
  const { page, item } = route,
    admin = principal.role === "admin",
    refresh = () => bump((n) => n + 1);
  const nav = (page, extra = {}) => {
    setData(null);
    error("");
    D({});
    go({ page, ...extra });
  };
  const req = api.request;
  useEffect(() => {
    let pending = false,
      alive = true;
    const verify = () => {
      if (pending) return;
      pending = true;
      return req("auth/me")
        .then((fresh) => {
          if (!alive) return;
          if (
            fresh?.user_id &&
            JSON.stringify(fresh) !== JSON.stringify(api.session.principal)
          ) {
            api.session.principal = fresh;
            setPrincipal(fresh);
            nav("Home");
          }
          return files.reconcile();
        })
        .catch((e) => {
          if (alive) {
            if ([401, 403].includes(e.status)) nav("Home");
            error(e.message);
          }
        })
        .finally(() => {
          pending = false;
        });
    };
    const timer = setInterval(() => {
      if (AppState.currentState === "active") verify();
    }, 15000);
    verify();
    const sub = AppState.addEventListener("change", (s) => {
      if (s === "active") verify();
    });
    return () => {
      alive = false;
      clearInterval(timer);
      sub.remove();
    };
  }, [api]);
  const act = async (fn) => {
    B(true);
    error("");
    try {
      await fn();
      refresh();
    } catch (e) {
      error(e.message);
    } finally {
      B(false);
    }
  };
  const action = (label, fn) => button(label, () => act(fn));
  const field = (label, key, secret = false) =>
    input(
      label,
      draft[key] ?? "",
      (v) => D((s) => ({ ...s, [key]: v })),
      secret,
    );
  useEffect(() => {
    const sub = AppState.addEventListener("change", (s) => {
      if (s === "active") refresh();
    });
    const timer = setInterval(() => {
      if (AppState.currentState === "active") refresh();
    }, 30000);
    const inbox = () => {
      nav("Notifications");
      Notifications.clearLastNotificationResponse();
    };
    const n = Notifications.addNotificationResponseReceivedListener(inbox);
    if (Notifications.getLastNotificationResponse()) inbox();
    return () => {
      clearInterval(timer);
      sub.remove();
      n.remove();
    };
  }, []);
  useEffect(() => {
    let alive = true;
    async function load() {
      const family = (p) => req("family/" + p);
      switch (page) {
        case "Home":
          return family("home");
        case "Search":
          return route.term
            ? family(
                "search?kind=" +
                  route.kind +
                  "&q=" +
                  encodeURIComponent(route.term),
              )
            : [];
        case "Favorites":
          return family("favorites");
        case "Detail":
          return family("titles/" + item.kind + "/" + item.id);
        case "Library":
          return family(
            "library?page=" +
              (route.num || 1) +
              "&q=" +
              encodeURIComponent(route.term || ""),
          );
        case "Episodes":
          return family("library/" + item.id + "/episodes");
        case "Requests":
          return Promise.all([
            family("requests"),
            admin ? family("approvals") : [],
          ]);
        case "Subscriptions":
          return Promise.all([family("subscriptions"), family("tracking")]);
        case "Calendar": {
          const start = new Date();
          start.setHours(0, 0, 0, 0);
          return family(
            "calendar?start=" +
              encodeURIComponent(start.toISOString()) +
              "&end=" +
              encodeURIComponent(
                new Date(+start + 30 * 86400000).toISOString(),
              ),
          );
        }
        case "Notifications":
          return Promise.all([
            family("notifications"),
            family("notification-preferences"),
          ]);
        case "Settings":
          return req("auth/sessions");
        case "Members":
          return req("members");
        case "Offline":
          return files.list();
        default:
          return null;
      }
    }
    load()
      .then((x) => {
        if (alive) setData(x);
      })
      .catch((e) => {
        if (alive) {
          setData(null);
          if ([401, 403].includes(e.status) && page !== "Home") nav("Home");
          error(e.message);
        }
      });
    return () => {
      alive = false;
    };
  }, [route, serial, api]);
  const row = (x, children, index) => (
    <View
      key={x.id ?? index}
      style={{
        paddingVertical: 9,
        borderBottomWidth: 0.5,
        borderColor: "#aaa",
      }}
    >
      <Text style={{ fontSize: 18 }}>
        {x.title || x.username || x.kind || x.device_id || x.item_id}
      </Text>
      {children}
    </View>
  );
  const media = (x, i, rows) =>
    row(
      x,
      <>
        {button(x.kind === "Series" ? "查看分集" : "播放", () =>
          nav(x.kind === "Series" ? "Episodes" : "Player", {
            item: x,
            upcoming: page === "Episodes" ? rows.slice(i + 1) : [],
          }),
        )}
        {x.kind !== "Series" &&
          action("下载", async () => {
            await files.add(x.id);
            nav("Offline");
          })}
      </>,
      i,
    );
  return (
    <ScrollView
      contentContainerStyle={{
        paddingHorizontal: 16,
        paddingTop: 52,
        paddingBottom: 60,
      }}
      keyboardShouldPersistTaps="handled"
    >
      <ScrollView horizontal>
        {Object.entries(pages)
          .filter(([p]) => p !== "Members" || admin)
          .map(([p, title]) => button(title, () => nav(p)))}
      </ScrollView>
      <Text style={{ fontSize: 28, marginVertical: 16 }}>
        {pages[page] || item?.title}
      </Text>
      {busy && <ActivityIndicator />}
      <Text accessibilityLiveRegion="polite">{err}</Text>
      {page === "Home" &&
        data &&
        ["resume", "latest"].map((k) => (
          <View key={k}>
            <Text>{k === "resume" ? "继续观看" : "最近入库"}</Text>
            <Text>{data[k].error}</Text>
            {data[k].items.map(media)}
          </View>
        ))}
      {["Search", "Library"].includes(page) && (
        <>
          {input("片名", q, Q)}
          {page === "Search" &&
            button(kind === "tv" ? "剧集 · 切换电影" : "电影 · 切换剧集", () =>
              K(kind === "tv" ? "movie" : "tv"),
            )}
          {button("查询", () => nav(page, { term: q, kind }))}
        </>
      )}
      {page === "Search" &&
        data?.map((x, i) =>
          row(
            x,
            button("详情", () => nav("Detail", { item: x })),
            i,
          ),
        )}
      {page === "Favorites" &&
        data?.map((x, i) =>
          row(
            x,
            <>
              {button("详情", () => {
                const key = JSON.parse(x.media_key);
                nav("Detail", {
                  item: { ...x, kind: key.kind, id: key.external_id },
                });
              })}
              {action("移出收藏", () =>
                req(
                  "family/favorites?media_key=" +
                    encodeURIComponent(x.media_key),
                  "DELETE",
                ),
              )}
            </>,
            i,
          ),
        )}
      {page === "Detail" && data && (
        <>
          <Text>{data.overview}</Text>
          {action("收藏作品", () =>
            req("family/favorites", "POST", {
              media_key: {
                kind: data.kind,
                provider: data.kind === "tv" ? "tvdb" : "tmdb",
                external_id: String(data.id),
              },
            }),
          )}
          <Text>
            {(data.seasons || [])
              .map((s) => "第 " + s.number + " 季")
              .join(" · ")}
          </Text>
          {(data.kind === "tv"
            ? ["all_regular", "future", "seasons", "episodes"]
            : ["all_regular"]
          ).map((m) => button((mode === m ? "✓ " : "") + m, () => M(m)))}
          {input("季或集编号", nums, N)}
          {action("提交申请", () =>
            req("family/requests", "POST", {
              media_key: {
                kind: data.kind,
                provider: data.kind === "tv" ? "tvdb" : "tmdb",
                external_id: String(data.id),
              },
              scope: scope(data.kind === "movie" ? "all_regular" : mode, nums),
            }),
          )}
        </>
      )}
      {page === "Requests" && data && (
        <>
          <Text>我的申请</Text>
          {data[0].map((x, i) => row(x, <Text>{x.status || x.state}</Text>, i))}
          {admin && <Text>待审批</Text>}
          {data[1].map((x, i) =>
            row(
              x,
              ["approve", "reject"].map((a) =>
                action(a === "approve" ? "批准" : "拒绝", () =>
                  req("family/requests/" + x.id + "/" + a, "POST", {
                    revision: x.revision,
                  }),
                ),
              ),
              i,
            ),
          )}
        </>
      )}
      {page === "Subscriptions" && data && (
        <>
          {data[0].map((x, i) =>
            row(
              x,
              action("取消订阅", () =>
                req(
                  "family/subscriptions/" + x.id + "?revision=" + x.revision,
                  "DELETE",
                ),
              ),
              i,
            ),
          )}
          <Text>追踪进度</Text>
          {data[1].map((x, i) =>
            row(
              x,
              <Text>
                {x.label ||
                  x.state?.label ||
                  x.status?.label ||
                  (typeof x.state === "string"
                    ? x.state
                    : typeof x.status === "string"
                      ? x.status
                      : "")}
              </Text>,
              i,
            ),
          )}
        </>
      )}
      {["Episodes", "Library"].includes(page) && data?.map(media)}
      {page === "Library" && (
        <>
          {(route.num || 1) > 1 &&
            button("上一页", () => nav(page, { ...route, num: route.num - 1 }))}
          {data?.length === 60 &&
            button("下一页", () =>
              nav(page, { ...route, num: (route.num || 1) + 1 }),
            )}
        </>
      )}
      {page === "Player" && (
        <Player
          key={item.id}
          {...{ api, item, files }}
          offline={route.offline}
          next={
            route.upcoming?.length > 0 &&
            (() =>
              nav(page, {
                item: route.upcoming[0],
                upcoming: route.upcoming.slice(1),
              }))
          }
        />
      )}
      {page === "Calendar" &&
        data?.map((x, i) =>
          row(
            x,
            <Text>
              {x.episode_title} ·{" "}
              {x.timezone_known
                ? new Date(x.air_time_utc).toLocaleString(undefined, {
                    timeZone: api.session.principal.timezone,
                  })
                : x.air_date_local + "（时区未知）"}
            </Text>,
            i,
          ),
        )}
      {page === "Notifications" && data && (
        <>
          {data[0].map((x, i) =>
            row(
              x,
              <Text>
                {x.created_at} {x.read ? "已读" : "未读"}
              </Text>,
              i,
            ),
          )}
          {data[0].length > 0 &&
            action("全部已读", () =>
              req("family/notifications/read", "POST", {
                last_sequence: Math.max(...data[0].map((x) => x.sequence)),
              }),
            )}
          {button(
            (draft.enabled ?? data[1].enabled) ? "通知已开启" : "通知已关闭",
            () => D({ ...draft, enabled: !(draft.enabled ?? data[1].enabled) }),
          )}
          {["quiet_start", "quiet_end", "timezone"].map((k) => (
            <View key={k}>
              {input(
                {
                  quiet_start: "免打扰开始（午夜后分钟）",
                  quiet_end: "免打扰结束（午夜后分钟）",
                  timezone: "时区",
                }[k],
                String(draft[k] ?? data[1][k] ?? ""),
                (v) => D({ ...draft, [k]: v }),
              )}
            </View>
          ))}
          {field("通知邮箱", "email")}
          {field("Webhook HTTPS 地址", "webhook", true)}
          {action("保存通知设置", async () => {
            const payload = {
              enabled: data[1].enabled,
              timezone: data[1].timezone,
              ...draft,
            };
            for (const k of ["quiet_start", "quiet_end"]) {
              const v = draft[k] ?? data[1][k];
              payload[k] = v === "" || v == null ? null : Number(v);
              if (
                payload[k] !== null &&
                (!Number.isInteger(payload[k]) ||
                  payload[k] < 0 ||
                  payload[k] >= 1440)
              )
                throw Error("免打扰时间应为 0 至 1439 分钟");
            }
            await req("family/notification-preferences", "PUT", payload);
            D({});
          })}
        </>
      )}
      {page === "Offline" &&
        data?.map((x, i) =>
          row(
            x,
            <>
              <Text>
                {x.state} · 授权截止 {String(x.expires_at || "待准备")}
              </Text>
              {action("继续下载", () => files.download(x.id))}
              {action("删除", () => files.remove(x.id))}
              {x.state === "downloaded" &&
                button("离线播放", () =>
                  nav("Player", {
                    item: { id: x.item_id, title: x.item_id },
                    offline: x.id,
                  }),
                )}
            </>,
            i,
          ),
        )}
      {page === "Settings" && (
        <>
          <Text>
            启用推送将请求系统通知权限，并把本设备的推送令牌交给家庭影院服务器。
          </Text>
          {action("启用推送", async () => {
            const caps = await req("push/capabilities");
            if (!caps.native_enabled) throw Error("管理员尚未启用原生推送");
            const projectId = process.env.EXPO_PUBLIC_EAS_PROJECT_ID;
            if (!projectId) throw Error("应用尚未配置 Expo 项目编号");
            if (Platform.OS === "android")
              await Notifications.setNotificationChannelAsync("cinema", {
                name: "影院",
                importance: Notifications.AndroidImportance.DEFAULT,
              });
            if (!(await Notifications.requestPermissionsAsync()).granted)
              throw Error("未授予权限");
            const token = await Notifications.getExpoPushTokenAsync({
              projectId,
            });
            await req("devices/push", "POST", {
              token: token.data,
              device_id: api.session.device,
              platform: Platform.OS,
            });
          })}
          {action("关闭推送", () =>
            req("devices/push/" + api.session.device, "DELETE"),
          )}
          {data?.map((x, i) =>
            row(
              x,
              x.current ? (
                <Text>当前设备</Text>
              ) : (
                action("撤销设备", () => req("auth/sessions/" + x.id, "DELETE"))
              ),
              i,
            ),
          )}
          {action("退出账号", leave)}
        </>
      )}
      {page === "Members" && admin && (
        <>
          {field("新成员名", "username")}
          {field("初始密码", "password", true)}
          {field("角色 admin/member/child", "role")}
          {action("创建成员", () => req("members", "POST", draft))}
          {data?.map((x, i) =>
            row(
              x,
              <>
                <Text>{x.role}</Text>
                {action(x.active ? "停用" : "启用", () =>
                  req("members/" + x.id, "PATCH", {
                    active: !x.active,
                    policy_revision: x.policy_revision,
                  }),
                )}
              </>,
              i,
            ),
          )}
        </>
      )}
      {button("刷新", refresh)}
    </ScrollView>
  );
}
