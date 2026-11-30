export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: any,
    public requestId: string | null = null,
  ) {
    super(typeof detail === "string" ? detail : detail?.message || "请求失败");
    if (status >= 500 && requestId && /^[0-9a-f]{32}$/.test(requestId)) {
      this.message += `（请求编号 ${requestId}）`;
    }
  }
}
export async function api<T = any>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const csrf =
    document.cookie
      .split("; ")
      .find((c) => c.startsWith("lf_csrf="))
      ?.split("=")[1] || "";
  const headers = new Headers(options.headers);
  if (!(options.body instanceof FormData))
    headers.set("Content-Type", "application/json");
  if (csrf) headers.set("X-CSRF-Token", decodeURIComponent(csrf));
  const response = await fetch("/api/v1" + path, {
    ...options,
    headers,
    credentials: "same-origin",
  });
  if (!response.ok) {
    const data = await response
      .json()
      .catch(() => ({ detail: "服务暂时不可用" }));
    if (response.status === 401 && path !== "/auth/login")
      window.dispatchEvent(new Event("session-expired"));
    throw new ApiError(
      response.status,
      data.detail,
      response.headers.get("X-Request-ID"),
    );
  }
  return response.json();
}
export const send = (method: string, data?: unknown) => ({
  method,
  body: data === undefined ? undefined : JSON.stringify(data),
});
