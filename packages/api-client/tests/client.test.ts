import { test } from "node:test";
import assert from "node:assert/strict";
import { CinemaClient, CinemaApiError } from "../src/index.ts";

test("encodes path/query values and never puts bearer in URL", async () => {
  let captured = "";
  const transport: typeof fetch = async (input, init) => {
    captured = String(input);
    assert.equal(
      (init?.headers as Record<string, string>).Authorization,
      "Bearer secret",
    );
    return Response.json({ id: 1 });
  };
  const client = new CinemaClient("http://test", () => "secret", transport);
  await client.request("/api/v1/titles/{kind}/{external_id}", {
    pathParams: { kind: "tv", external_id: "1/2" },
    query: { q: "中文 &" },
  });
  assert.ok(captured.includes("/titles/tv/1%2F2"));
  assert.ok(!captured.includes("secret"));
});
test("exposes stable retryable errors", async () => {
  const client = new CinemaClient(
    "",
    () => null,
    async () =>
      Response.json(
        {
          error: { code: "upstream_timeout", message: "超时", retryable: true },
        },
        { status: 504 },
      ),
  );
  await assert.rejects(
    () => client.request("/api/v1/health"),
    (error: unknown) =>
      error instanceof CinemaApiError && error.envelope.error.retryable,
  );
});
test("missing parameters fail before network IO", async () => {
  let calls = 0;
  const client = new CinemaClient(
    "",
    () => null,
    async () => {
      calls++;
      return Response.json({});
    },
  );
  await assert.rejects(
    () => client.request("/api/v1/titles/{kind}/{external_id}"),
    /Missing path parameter/,
  );
  assert.equal(calls, 0);
});

test("redirect cannot forward a login body to another origin", async () => {
  const { createServer } = await import("node:http");
  let forwarded = 0;
  const target = createServer((request, response) => {
    forwarded++;
    response.end("{}");
  });
  await new Promise<void>((resolve) => target.listen(0, "127.0.0.1", resolve));
  const destination = target.address();
  assert.ok(destination && typeof destination !== "string");
  const origin = createServer((request, response) => {
    response.writeHead(307, {
      Location: `http://127.0.0.1:${destination.port}/capture`,
      Connection: "close",
    });
    response.end();
  });
  await new Promise<void>((resolve) => origin.listen(0, "127.0.0.1", resolve));
  const address = origin.address();
  assert.ok(address && typeof address !== "string");
  try {
    const client = new CinemaClient(`http://127.0.0.1:${address.port}`);
    await assert.rejects(() =>
      client.request("/api/v1/auth/login", {
        method: "POST",
        body: { username: "fixture", password: "fixture-only" },
      }),
    );
    assert.equal(forwarded, 0);
  } finally {
    origin.closeAllConnections();
    target.closeAllConnections();
    await Promise.all([
      new Promise<void>((resolve) => origin.close(() => resolve())),
      new Promise<void>((resolve) => target.close(() => resolve())),
    ]);
  }
});
