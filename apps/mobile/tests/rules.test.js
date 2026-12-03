const { test } = require("node:test");
const assert = require("node:assert/strict");
const { origin, localPath, scope } = require("../src/rules");
test("manual connection rejects credentials and insecure transport", () => {
  assert.equal(
    origin("https://cinema.local:8443/"),
    "https://cinema.local:8443",
  );
  for (const url of [
    "http://cinema.local",
    "https://me:password@cinema.local",
    "https://cinema.local/?token=abc",
  ])
    assert.throws(() => origin(url));
});
test("media paths cannot export the platform credential", () => {
  assert.throws(() =>
    localPath("https://cinema.local", "//elsewhere.local/resource"),
  );
  assert.equal(
    localPath("https://cinema.local", "/api/v1/media"),
    "https://cinema.local/api/v1/media",
  );
});
test("selected episodes preserve aired identity", () => {
  assert.deepEqual(scope("episodes", "1x2"), {
    mode: "episodes",
    episodes: [{ season: 1, episode: 2, order: "aired" }],
  });
  assert.throws(() => scope("seasons", "all"));
});
