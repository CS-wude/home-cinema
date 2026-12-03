import * as Secure from "expo-secure-store";
import { randomUUID } from "expo-crypto";
import { CinemaClient } from "../../../packages/api-client/src";
import { origin } from "./rules";
const key = "cinema.device.session";
export const MobileSessionStore = {
  load: async () => JSON.parse((await Secure.getItemAsync(key)) || "null"),
};
export async function deviceId() {
  let id = await Secure.getItemAsync("cinema.device");
  if (!id || !/^[A-Za-z0-9_-]{1,200}$/.test(id)) {
    id = randomUUID();
    await Secure.setItemAsync("cinema.device", id);
  }
  return id;
}
export async function query(server, path, method = "GET", body, token) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 20000);
  try {
    return await new CinemaClient(server, () => token).request(
      "/api/v1/" + path,
      { method, body, signal: controller.signal },
    );
  } finally {
    clearTimeout(timer);
  }
}
export const ServerConnection = {
  async connect(input) {
    const server = origin(input);
    let version;
    try {
      version = await query(server, "version");
    } catch (error) {
      if (error.status === 404)
        throw Error("服务器版本不兼容，需要支持 API v1。");
      throw error;
    }
    if (version?.api_version !== "v1")
      throw Error("服务器版本不兼容，需要支持 API v1。");
    const status = await query(server, "auth/status");
    if (typeof status.initialized !== "boolean")
      throw Error("服务器登录协议不兼容。");
    return status;
  },
};
export async function login(server, name, password, bootstrap) {
  if (bootstrap)
    await query(
      server,
      "auth/bootstrap",
      "POST",
      { username: name, password },
      bootstrap,
    );
  const device = await deviceId();
  const tokens = await query(server, "auth/login", "POST", {
    username: name,
    password,
    device_id: device,
    mode: "device",
  });
  const principal = await query(
    server,
    "auth/me",
    "GET",
    undefined,
    tokens.access_token,
  );
  const session = { server, device, tokens, principal };
  await Secure.setItemAsync(key, JSON.stringify(session));
  return session;
}
export function controller(session, onExpired) {
  let closed = false,
    refresh;
  async function rotate(token) {
    if (closed) throw Error("已退出");
    if (session.tokens.access_token !== token) return;
    refresh ??= query(session.server, "auth/refresh", "POST", {
      refresh_token: session.tokens.refresh_token,
    })
      .then(async (tokens) => {
        if (closed) throw Error("已退出");
        session.tokens = tokens;
        await Secure.setItemAsync(key, JSON.stringify(session));
      })
      .catch(async (error) => {
        if (error.status === 401 && !closed) {
          closed = true;
          void onExpired();
        }
        throw error;
      })
      .finally(() => {
        refresh = undefined;
      });

    await refresh;
  }
  async function request(path, method, body) {
    if (closed) throw Error("请重新登录");
    const token = session.tokens.access_token;
    try {
      return await query(session.server, path, method, body, token);
    } catch (err) {
      if (err.status !== 401 || closed) throw err;
      if (token === session.tokens.access_token) {
        await rotate(token);
      }
      if (closed) throw Error("已退出");
      return query(
        session.server,
        path,
        method,
        body,
        session.tokens.access_token,
      );
    }
  }
  return {
    session,
    rotate,
    request,
    close: async () => {
      closed = true;
      await refresh?.catch(() => {});
      await Secure.deleteItemAsync(key);
    },
  };
}
