import { API_BASE_URL } from "./config.js";

export class ApiError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      cache: "no-store",
      ...options,
    });
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    throw new ApiError("Không thể kết nối Analytics Client Backend.");
  }

  let body = null;
  try {
    body = await response.json();
  } catch {}

  if (!response.ok) {
    throw new ApiError(
      body?.detail || `Yêu cầu thất bại (${response.status}).`,
      response.status,
    );
  }
  return body;
}

export const getHealth = () => request("/api/health");

export const askAnalytics = (query, conversationId, signal) =>
  request("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      query,
      conversation_id: conversationId,
    }),
    signal,
  });

export const deleteConversation = (conversationId) =>
  request(`/api/conversations/${encodeURIComponent(conversationId)}`, {
    method: "DELETE",
  });
