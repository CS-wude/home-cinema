const test = require("node:test"),
  assert = require("node:assert/strict"),
  load = require("./native-loader.cjs");
function harness(refresh) {
  const records = new Map();
  class Client {
    constructor(url, token) {
      this.token = token;
    }
    async request(path) {
      if (path.endsWith("/refresh")) return refresh();
      if (this.token() !== "new")
        throw Object.assign(Error("expired"), { status: 401 });
      return "granted";
    }
  }
  const native = {
    getItemAsync: async (k) => records.get(k),
    setItemAsync: async (k, v) => records.set(k, v),
    deleteItemAsync: async (k) => records.delete(k),
  };
  const { controller } = load("../src/session.js", {
    "expo-secure-store": native,
    "expo-crypto": {},
    "../../../packages/api-client/src": { CinemaClient: Client },
  });
  return { records, controller };
}
const session = () => ({
  server: "https://cinema.local",
  tokens: { access_token: "old", refresh_token: "r" },
});
test("parallel requests rotate a single refresh token", async () => {
  let calls = 0;
  const { controller, records } = harness(async () => {
    calls++;
    return { access_token: "new", refresh_token: "r2" };
  });
  const c = controller(session(), () => assert.fail());
  assert.deepEqual(
    await Promise.all([c.request("auth/me"), c.request("family/home")]),
    ["granted", "granted"],
  );
  assert.equal(calls, 1);
  assert.equal(JSON.parse([...records.values()][0]).tokens.refresh_token, "r2");
  await c.close();
  assert.equal(records.size, 0);
  await assert.rejects(c.request("auth/me"));
});
test("revoked device requires login and clears secure storage", async () => {
  const { controller, records } = harness(async () => {
    throw Object.assign(Error("revoked"), { status: 401 });
  });
  let c,
    done,
    expired = new Promise((r) => (done = r));
  c = controller(session(), async () => {
    await c.close();
    done();
  });
  await assert.rejects(c.request("auth/me"));
  await expired;
  assert.equal(records.size, 0);
  await assert.rejects(c.request("auth/me"));
});

test("connection rejects an incompatible server before requesting login state", async () => {
  const seen = [];
  class Client {
    async request(path) {
      seen.push(path);
      return { api_version: "v0" };
    }
  }
  const session = load("../src/session.js", {
    "expo-secure-store": {},
    "expo-crypto": {},
    "../../../packages/api-client/src": { CinemaClient: Client },
    "./rules": { origin: (x) => x },
  });
  await assert.rejects(
    () => session.ServerConnection.connect("https://fixture.test"),
    /版本不兼容/,
  );
  assert.deepEqual(seen, ["/api/v1/version"]);
});
