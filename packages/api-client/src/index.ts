import type { paths, components } from "./schema";
export type { paths, components } from "./schema";
export type ErrorEnvelope = components["schemas"]["ErrorEnvelope"];
export class CinemaApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly envelope: ErrorEnvelope,
  ) {
    super(envelope.error.message);
  }
}
export class CinemaClient {
  constructor(
    private readonly baseUrl = "",
    private readonly getToken: () => string | null = () => null,
    private readonly transport: typeof fetch = fetch,
  ) {}
  async request<T>(
    path: Extract<keyof paths, `/api/v1/${string}`>,
    options: {
      method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
      pathParams?: Record<string, string | number>;
      query?: Record<string, string | number>;
      body?: unknown;
      signal?: AbortSignal;
    } = {},
  ): Promise<T> {
    const expanded = path.replace(/\{([^}]+)\}/g, (_, key) => {
      const value = options.pathParams?.[key];
      if (value === undefined) throw Error("Missing path parameter: " + key);
      return encodeURIComponent(String(value));
    });
    const query = options.query
      ? new URLSearchParams(
          Object.entries(options.query).map(([k, v]) => [k, String(v)]),
        ).toString()
      : "";
    const token = this.getToken();
    const response = await this.transport(
      this.baseUrl.replace(/\/$/, "") + expanded + (query ? "?" + query : ""),
      {
        method: options.method || "GET",
        credentials: "same-origin",
        redirect: "error",
        signal: options.signal,
        headers: {
          ...(token ? { Authorization: "Bearer " + token } : {}),
          ...(options.body !== undefined
            ? { "Content-Type": "application/json" }
            : {}),
        },
        body:
          options.body === undefined ? undefined : JSON.stringify(options.body),
      },
    );
    if (response.status === 204) return undefined as T;
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      const envelope: ErrorEnvelope =
        body?.error?.code && typeof body.error.message === "string"
          ? body
          : {
              error: {
                code: "invalid_response",
                message: "服务返回了无法识别的响应",
                retryable: response.status >= 500,
              },
            };
      throw new CinemaApiError(response.status, envelope);
    }
    return body as T;
  }
}
