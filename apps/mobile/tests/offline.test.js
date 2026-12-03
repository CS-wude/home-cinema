const test = require("node:test"),
  assert = require("node:assert/strict"),
  load = require("./native-loader.cjs");
const fs = require("node:fs"),
  path = require("node:path"),
  os = require("node:os"),
  crypto = require("node:crypto");
function harness(t) {
  const faults = {};
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "cinema-vault-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  class Entry {
    constructor(...parts) {
      this.uri = path.join(...parts.map((p) => p.uri || p));
      this.name = path.basename(this.uri);
    }
    get exists() {
      return fs.existsSync(this.uri);
    }
    delete() {
      fs.rmSync(this.uri, { recursive: true });
    }
  }
  class Directory extends Entry {
    create() {
      fs.mkdirSync(this.uri, { recursive: true });
    }
    list() {
      return fs.readdirSync(this.uri).map((n) => new File(this, n));
    }
  }
  class File extends Entry {
    get size() {
      return this.exists ? fs.statSync(this.uri).size : 0;
    }
    writeSync(data) {
      this.write(data);
    }
    moveSync(destination) {
      if (faults.full) throw Error("disk full");
      fs.renameSync(this.uri, destination.uri);
    }
    write(data) {
      fs.writeFileSync(this.uri, data);
    }
    create() {
      this.write("");
    }
    textSync() {
      return fs.readFileSync(this.uri, "utf8");
    }
    open() {
      const fd = fs.openSync(this.uri, "r+");
      return {
        offset: 0,
        async writeBytes(bytes) {
          this.offset += fs.writeSync(fd, bytes, 0, bytes.length, this.offset);
        },
        async readBytes(len) {
          const buf = Buffer.alloc(len);
          const read = fs.readSync(fd, buf, 0, len, this.offset);
          this.offset += read;
          return buf.subarray(0, read);
        },
        close() {
          fs.closeSync(fd);
        },
      };
    }
  }
  const data = Buffer.alloc(1048580, 57),
    ranges = [];
  const grant = {
    id: "g",
    item_id: "item",
    device_id: "device",
    state: "ready",
    expires_at: new Date(Date.now() + 30000).toISOString(),
    byte_length: data.length,
    content_hash: crypto.createHash("sha256").update(data).digest("hex"),
    download_path: "/api/v1/offline/grants/g/content",
  };
  let interrupt = true;
  const { vault } = load("../src/offline.js", {
    "expo-file-system": {
      Directory,
      File,
      Paths: { cache: root },
      FileMode: { ReadWrite: "rw" },
    },
    "expo/fetch": {
      fetch: async (u, opts) => {
        const [, s, e] = /bytes=(\d+)-(\d+)/
          .exec(opts.headers.Range)
          .map(Number);
        ranges.push(s);
        if (s > 0 && interrupt) {
          interrupt = false;
          throw Error("disconnected");
        }
        return new Response(data.subarray(s, e + 1), {
          status: 206,
          headers: {
            "content-range": "bytes " + s + "-" + e + "/" + data.length,
          },
        });
      },
    },
  });
  const client = (user) =>
    vault({
      session: {
        server: "https://cinema.local",
        device: "device",
        principal: { user_id: user },
        tokens: { access_token: "token" },
      },
      request: async (p, m) =>
        m === "POST"
          ? { ...grant, state: "preparing" }
          : p === "offline/grants"
            ? [grant]
            : faults.revoked
              ? Promise.reject(Object.assign(Error("revoked"), { status: 403 }))
              : grant,
    });
  return { client, grant, ranges, faults };
}
test("account switch never exposes previous files, resumes and verifies downloaded bytes", async (t) => {
  const { client, ranges } = harness(t),
    a = client("a"),
    b = client("b");
  await a.add("item");
  await assert.rejects(a.download("g"), /disconnected/);
  await a.download("g");
  assert.deepEqual(ranges, [0, 1048576, 1048576]);
  assert.ok(fs.existsSync(a.playable("g")));
  assert.throws(() => b.playable("g"));
  const old = a.playable("g");
  await a.clear();
  assert.ok(!fs.existsSync(old));
  assert.throws(() => a.playable("g"));
});
test("corrupt bytes and expired grants cannot play", async (t) => {
  const { client, grant } = harness(t),
    a = client("a");
  grant.content_hash = "0".repeat(64);
  await a.add("item");
  await assert.rejects(a.download("g"));
  await assert.rejects(a.download("g"), /校验/);
  assert.throws(() => a.playable("g"));
  grant.expires_at = "2020-01-01";
  await assert.rejects(a.download("g"), /过期/);
});
test("advertised size exceeding quota is rejected before transfer", async (t) => {
  const { client, grant, ranges } = harness(t),
    a = client("a");
  grant.byte_length = 5 * 1024 ** 3;
  await a.add("item");
  await assert.rejects(a.download("g"), /配额/);
  assert.deepEqual(ranges, []);
});

test("metadata commit failures preserve old grant and propagate; reconciliation deletes revoked file", async (t) => {
  const { client, grant, faults } = harness(t),
    v = client("a");
  await v.add("item");
  const old = v.list();
  grant.created_at = Date.now();
  faults.full = true;
  await assert.rejects(v.add("item"), /disk full/);
  assert.deepEqual(v.list(), old);
  faults.full = false;
  await assert.rejects(v.download("g"), /disconnected/);
  await v.download("g");
  const file = v.playable("g");
  faults.revoked = true;
  await v.reconcile();
  assert.ok(!fs.existsSync(file));
  assert.throws(() => v.playable("g"));
});
