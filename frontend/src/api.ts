let csrfToken = "";
export const sessionExpiredEvent = "cinema-session-expired";

export function setCsrfToken(token: string) {
  csrfToken = token;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function request<T>(
  path: string,
  options: {
    method?: string;
    body?: unknown;
    token?: string;
    signal?: AbortSignal;
  } = {},
): Promise<T> {
  const { method = "GET", body, token, signal } = options;
  const requestCsrf = csrfToken;
  const response = await fetch("/api/v1/" + path, {
    method,
    redirect: "error",
    cache: "no-store",
    headers: {
      ...(token ? { Authorization: "Bearer " + token } : {}),
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(!token && method !== "GET" && requestCsrf
        ? { "X-CSRF-Token": requestCsrf }
        : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
  if (
    response.status === 401 &&
    !token &&
    requestCsrf &&
    requestCsrf === csrfToken &&
    path !== "auth/login"
  ) {
    window.dispatchEvent(new Event(sessionExpiredEvent));
  }
  if (response.ok) {
    const nextCsrf = response.headers.get("X-CSRF-Token");
    if (nextCsrf && requestCsrf === csrfToken && !signal?.aborted)
      setCsrfToken(nextCsrf);
    if (response.status === 204) return undefined as T;
  }
  let result;
  try {
    result = await response.json();
  } catch {
    throw new ApiError(response.status, "服务返回了无法识别的响应");
  }
  if (!response.ok)
    throw new ApiError(
      response.status,
      typeof result.error?.message === "string"
        ? result.error.message
        : "请求参数不正确",
    );
  return result;
}

export function api<T>(
  token: string,
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  return request<T>(path, {
    method: body === undefined ? "GET" : "POST",
    body,
    token,
    signal,
  });
}
