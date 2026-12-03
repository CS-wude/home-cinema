import { Directory, File, FileMode, Paths } from "expo-file-system";
import { fetch } from "expo/fetch";
import { sha256 } from "@noble/hashes/sha256";
import { bytesToHex, utf8ToBytes } from "@noble/hashes/utils";
import { localPath } from "./rules";

const hash = (value) => bytesToHex(sha256(utf8ToBytes(value)));
const quota = 4 * 1024 ** 3;
const block = 1024 ** 2;
export function vault(api) {
  const { server, principal, device } = api.session;
  const root = new Directory(
    Paths.cache,
    "cinema",
    hash(JSON.stringify([server, principal.user_id, device])),
  );
  let closed = false,
    active = null;
  const entry = (id) => new File(root, hash(id) + ".json");
  const media = (id) => new File(root, hash(id) + ".media");
  function check() {
    if (closed) throw Error("已退出账号");
  }
  function save(grant) {
    check();
    root.create({ idempotent: true, intermediates: true });
    const temp = new File(root, hash(grant.id) + ".tmp");
    try {
      temp.writeSync(JSON.stringify(grant));
      temp.moveSync(entry(grant.id), { overwrite: true });
    } catch (e) {
      if (temp.exists) temp.delete();
      throw e;
    }
  }
  function unlink(id) {
    for (const f of [entry(id), media(id)]) if (f.exists) f.delete();
  }
  function valid(x) {
    const expires =
      typeof x.expires_at === "number"
        ? x.expires_at * 1000
        : Date.parse(x.expires_at);
    return Number.isFinite(expires) && expires > Date.now();
  }
  function list() {
    check();
    if (!root.exists) return [];
    return root
      .list()
      .filter((f) => f.name.endsWith(".json"))
      .map((f) => JSON.parse(f.textSync()))
      .filter((x) => {
        if (x.expires_at && !valid(x)) {
          unlink(x.id);
          return false;
        }
        return true;
      });
  }
  function playable(id) {
    const x = list().find((x) => x.id === id);
    if (x?.state !== "downloaded" || !valid(x) || !media(id).exists)
      throw Error("离线授权已失效");
    return media(id).uri;
  }
  async function download(id) {
    check();
    if (active) throw Error("已有下载任务");
    const job = { id, abort: new AbortController() };
    active = job;
    let handle;
    try {
      const g = await api.request("offline/grants/" + encodeURIComponent(id));
      check();
      if (job.abort.signal.aborted) throw Error("下载已取消");
      if (g.device_id !== device || g.id !== id) throw Error("设备授权不匹配");
      if (g.state !== "ready") {
        save(g);
        throw Error("授权状态 " + g.state);
      }
      if (!valid(g)) throw Error("授权已过期");
      const length = g.byte_length;
      if (
        !Number.isSafeInteger(length) ||
        length <= 0 ||
        list()
          .filter((x) => x.id !== id)
          .reduce((n, x) => n + (media(x.id).size || 0), 0) +
          length >
          quota
      )
        throw Error("超过 4 GiB 离线配额");
      const url = localPath(server, g.download_path);
      const file = media(id);
      save({ ...g, state: "partial" });
      if (!file.exists) file.create();
      handle = file.open(FileMode.ReadWrite);
      let offset = file.size;
      handle.offset = offset;
      while (offset < length) {
        const end = Math.min(offset + block, length) - 1;
        const r = await fetch(url, {
          signal: job.abort.signal,
          redirect: "error",
          headers: {
            Authorization: "Bearer " + api.session.tokens.access_token,
            Range: "bytes=" + offset + "-" + end,
          },
        });
        if (
          r.status !== 206 ||
          r.headers.get("content-range") !==
            "bytes " + offset + "-" + end + "/" + length
        )
          throw Error("无效的分段响应");
        const reader = r.body.getReader();
        try {
          for (;;) {
            const { done, value } = await reader.read();
            if (done) break;
            check();
            if (
              job.abort.signal.aborted ||
              !valid(g) ||
              offset + value.length > end + 1
            )
              throw Error("下载已中止");
            await handle.writeBytes(value);
            offset += value.length;
          }
        } finally {
          await reader.cancel().catch(() => {});
        }
        if (offset !== end + 1) throw Error("下载中断，可继续");
      }
      handle.offset = 0;
      const digest = sha256.create();
      for (let n = 0; n < length; ) {
        check();
        if (job.abort.signal.aborted) throw Error("下载已中止");
        const bytes = await handle.readBytes(Math.min(block, length - n));
        if (!bytes.length) throw Error("文件提前结束");
        digest.update(bytes);
        n += bytes.length;
      }
      if (
        file.size !== length ||
        bytesToHex(digest.digest()) !== g.content_hash.toLowerCase()
      ) {
        handle.close();
        handle = null;
        unlink(id);
        throw Error("文件校验失败");
      }
      save({ ...g, state: "downloaded" });
    } finally {
      handle?.close();
      active = null;
    }
  }
  async function reconcile() {
    const remote = await api.request("offline/grants");
    check();
    const own = new Map(
      remote.filter((x) => x.device_id === device).map((x) => [x.id, x]),
    );
    for (const record of list()) {
      let current = own.get(record.id);
      if (current && record.state === "downloaded") {
        try {
          current = await api.request(
            "offline/grants/" + encodeURIComponent(record.id),
          );
        } catch (e) {
          if ([403, 404].includes(e.status)) current = null;
          else throw e;
        }
        check();
      }
      if (
        !current ||
        !["ready", "preparing"].includes(current.state) ||
        !valid(current)
      ) {
        if (active?.id === record.id) active.abort.abort();
        unlink(record.id);
      } else if (
        record.state === "downloaded" &&
        current.content_hash === record.content_hash
      ) {
        save({ ...current, state: "downloaded" });
      } else if (record.state === "downloaded") {
        unlink(record.id);
        save(current);
      }
    }
  }
  return {
    list,
    download,
    playable,
    reconcile,
    add: async (item) => {
      const g = await api.request("offline/grants", "POST", {
        item_id: item,
        device_id: device,
      });
      save(g);
      if (g.state === "ready") await download(g.id);
    },
    remove: async (id) => {
      if (active?.id === id) active.abort.abort();
      unlink(id);
      await api.request("offline/grants/" + encodeURIComponent(id), "DELETE");
    },
    clear: async () => {
      closed = true;
      active?.abort.abort();
      if (root.exists) root.delete();
    },
  };
}
