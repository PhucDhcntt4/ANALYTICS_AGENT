import { askAnalytics, getHealth } from "./api.js";
import {
  formatCellValue,
  formatColumnLabel,
  formatResponseTime,
} from "./formatters.js";
import { disposeAllCharts, renderDataChart } from "./chart-renderer.js";
import { renderMarkdown } from "./markdown-renderer.js";

const STORE_KEY = "analytics-client-conversations-v1";
const THEME_KEY = "analytics-client-theme";
const $ = (id) => document.getElementById(id);

const state = {
  chats: [],
  currentId: "",
  busy: false,
  controller: null,
  toastTimer: null,
  requestStartedAt: 0,
  responseTimer: null,
  scrollTarget: null,
};

function createId() {
  return crypto.randomUUID();
}

function createChat() {
  return {
    id: createId(),
    title: "Cuộc trò chuyện mới",
    createdAt: new Date().toISOString(),
    updatedAt: new Date().toISOString(),
    messages: [],
  };
}

function loadState() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY) || "null");
    if (saved && Array.isArray(saved.chats)) {
      state.chats = saved.chats;
      state.currentId = saved.currentId || saved.chats[0]?.id || "";
    }
  } catch {}

  if (!state.chats.length) {
    const chat = createChat();
    state.chats = [chat];
    state.currentId = chat.id;
  }
}

function saveState() {
  const chats = state.chats.slice(0, 25).map((chat) => ({
    ...chat,
    messages: chat.messages.slice(-60),
  }));
  localStorage.setItem(
    STORE_KEY,
    JSON.stringify({ chats, currentId: state.currentId }),
  );
}

function currentChat() {
  return state.chats.find((chat) => chat.id === state.currentId);
}

function formatTime(value) {
  try {
    return new Intl.DateTimeFormat("vi-VN", {
      hour: "2-digit",
      minute: "2-digit",
      day: "2-digit",
      month: "2-digit",
    }).format(new Date(value));
  } catch {
    return "";
  }
}

function showToast(message) {
  clearTimeout(state.toastTimer);
  $("toast").textContent = message;
  $("toast").classList.remove("hidden");
  state.toastTimer = setTimeout(() => $("toast").classList.add("hidden"), 2600);
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function openHistory() {
  $("historyDrawer").classList.add("open");
  $("drawerBackdrop").classList.add("open");
  $("historyDrawer").setAttribute("aria-hidden", "false");
}

function closeHistory() {
  $("historyDrawer").classList.remove("open");
  $("drawerBackdrop").classList.remove("open");
  $("historyDrawer").setAttribute("aria-hidden", "true");
}

function newConversation() {
  if (state.busy) state.controller?.abort();
  const existingEmpty = state.chats.find((chat) => !chat.messages.length);
  const chat = existingEmpty || createChat();
  if (!existingEmpty) state.chats.unshift(chat);
  state.currentId = chat.id;
  saveState();
  closeHistory();
  render();
  $("messageInput").focus();
}

function selectConversation(id) {
  if (state.busy) return;
  state.currentId = id;
  state.scrollTarget = "bottom";
  saveState();
  closeHistory();
  render();
}

function renderHistory() {
  const container = $("historyList");
  container.replaceChildren();

  const visible = state.chats.filter((chat) => chat.messages.length);
  if (!visible.length) {
    const empty = document.createElement("p");
    empty.className = "welcome-detail";
    empty.textContent = "Chưa có cuộc trò chuyện nào.";
    container.append(empty);
    return;
  }

  for (const chat of visible) {
    const button = document.createElement("button");
    button.className = `history-item${chat.id === state.currentId ? " active" : ""}`;
    button.type = "button";
    button.addEventListener("click", () => selectConversation(chat.id));

    const title = document.createElement("strong");
    title.textContent = chat.title;
    const time = document.createElement("small");
    time.textContent = formatTime(chat.updatedAt);
    button.append(title, time);
    container.append(button);
  }
}

function renderDataTable(data) {
  if (!data || !Array.isArray(data.rows) || !data.rows.length) return null;

  const columns = Array.isArray(data.columns)
    ? data.columns
    : Object.keys(data.rows[0] || {});
  const card = document.createElement("section");
  card.className = "data-card";

  const header = document.createElement("div");
  header.className = "data-card-header";
  const title = document.createElement("span");
  title.className = "data-card-title";
  title.append(icon("table"), document.createTextNode("Dữ liệu truy vấn"));
  const count = document.createElement("span");
  count.className = "row-count";
  count.textContent = `${data.row_count ?? data.rows.length} dòng${data.truncated ? " · đã giới hạn" : ""}`;
  header.append(title, count);

  const scroll = document.createElement("div");
  scroll.className = "table-scroll";
  const table = document.createElement("table");
  table.className = "result-table";
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const column of columns) {
    const th = document.createElement("th");
    th.textContent = formatColumnLabel(column);
    th.title = column;
    headRow.append(th);
  }
  thead.append(headRow);

  const tbody = document.createElement("tbody");
  for (const row of data.rows) {
    const tr = document.createElement("tr");
    for (const column of columns) {
      const td = document.createElement("td");
      const value = row[column];
      td.textContent = formatCellValue(value, column);
      if (value !== null && value !== undefined) {
        td.title = String(value);
      }
      tr.append(td);
    }
    tbody.append(tr);
  }
  table.append(thead, tbody);
  scroll.append(table);
  card.append(header, scroll);
  return card;
}

function renderQueryDetails(result) {
  if (!result?.sql && !result?.explanation) return null;

  const details = document.createElement("details");
  details.className = "query-details";
  const summary = document.createElement("summary");
  summary.append(icon("code"), document.createTextNode("Xem SQL và cách tính"));
  details.append(summary);

  const content = document.createElement("div");
  content.className = "query-content";
  if (result.explanation) {
    const explanation = document.createElement("p");
    explanation.className = "assistant-answer";
    explanation.textContent = result.explanation;
    content.append(explanation);
  }
  if (result.sql) {
    const sqlLabel = document.createElement("p");
    sqlLabel.className = "query-subtitle";
    sqlLabel.textContent = "SQL đã thực thi";
    const sql = document.createElement("pre");
    sql.textContent = result.sql;
    content.append(sqlLabel, sql);
  }
  if (result.parameters && Object.keys(result.parameters).length) {
    const paramsLabel = document.createElement("p");
    paramsLabel.className = "query-subtitle";
    paramsLabel.textContent = "Parameters";
    const params = document.createElement("pre");
    params.textContent = JSON.stringify(result.parameters, null, 2);
    content.append(paramsLabel, params);
  }
  details.append(content);
  return details;
}

function renderUserMessage(message) {
  const wrapper = document.createElement("article");
  wrapper.className = "message user";
  const bubble = document.createElement("div");
  bubble.className = "user-bubble";
  bubble.textContent = message.content;
  wrapper.append(bubble);
  return wrapper;
}

function renderAssistantMessage(message) {
  const wrapper = document.createElement("article");
  wrapper.className = "message assistant";
  const layout = document.createElement("div");
  layout.className = "assistant-message";
  const avatar = document.createElement("div");
  avatar.className = "assistant-avatar";
  avatar.append(icon("spark"));

  const body = document.createElement("div");
  body.className = "assistant-body";
  const answer = document.createElement("div");
  answer.className = "assistant-answer";
  renderMarkdown(answer, message.content);
  body.append(answer);

  if (
    Array.isArray(message.result?.limitations) &&
    message.result.limitations.length
  ) {
    const limitation = document.createElement("p");
    limitation.className = "welcome-detail";
    limitation.textContent = `Giới hạn: ${message.result.limitations.join("; ")}`;
    body.append(limitation);
  }

  const chart = renderDataChart(message.result);
  if (chart) body.append(chart);

  const table = renderDataTable(message.result?.data);
  if (table) body.append(table);
  const details = renderQueryDetails(message.result);
  if (details) body.append(details);

  const meta = document.createElement("div");
  meta.className = "message-meta";
  const badge = document.createElement("span");
  const status = message.result?.status || "answered";
  badge.className = `status-badge ${status === "ok" ? "" : status}`;
  badge.textContent = status;

  const responseTime = document.createElement("span");
  responseTime.className = "response-time";
  responseTime.title =
    "Thời gian từ khi gửi câu hỏi đến khi nhận được phản hồi";
  responseTime.append(
    icon("clock"),
    document.createTextNode(formatResponseTime(message.responseTimeMs)),
  );
  responseTime.classList.toggle(
    "hidden",
    !Number.isFinite(Number(message.responseTimeMs)),
  );

  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "copy-button";
  copy.append(icon("copy"), document.createTextNode("Sao chép"));
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      showToast("Đã sao chép câu trả lời");
    } catch {
      showToast("Không thể sao chép");
    }
  });
  meta.append(badge, responseTime, copy);
  body.append(meta);
  layout.append(avatar, body);
  wrapper.append(layout);
  return wrapper;
}

function renderThinking() {
  const wrapper = document.createElement("article");
  wrapper.className = "message assistant";
  wrapper.innerHTML = `
    <div class="assistant-message">
      <div class="assistant-avatar"><svg><use href="#i-spark"></use></svg></div>
      <div class="assistant-body thinking">
        <div class="thinking-dots"><span></span><span></span><span></span></div>
        <span>Đang lập SQL và truy vấn dữ liệu...</span>
        <span class="thinking-elapsed" id="thinkingElapsed">0 ms</span>
      </div>
    </div>`;
  return wrapper;
}

function updateThinkingElapsed() {
  const elapsed = $("thinkingElapsed");
  if (!elapsed || !state.requestStartedAt) return;
  elapsed.textContent = formatResponseTime(
    performance.now() - state.requestStartedAt,
  );
}

function startResponseTimer() {
  clearInterval(state.responseTimer);
  updateThinkingElapsed();
  state.responseTimer = setInterval(updateThinkingElapsed, 100);
}

function stopResponseTimer() {
  clearInterval(state.responseTimer);
  state.responseTimer = null;
}

function renderMessages() {
  const chat = currentChat();
  const hasMessages = Boolean(chat?.messages.length);
  $("emptyState").classList.toggle("hidden", hasMessages);
  $("messageList").classList.toggle("hidden", !hasMessages);

  const list = $("messageList");
  disposeAllCharts();
  list.replaceChildren();
  if (!chat) return;

  for (const message of chat.messages) {
    list.append(
      message.role === "user"
        ? renderUserMessage(message)
        : renderAssistantMessage(message),
    );
  }
  if (state.busy && chat.id === state.currentId) list.append(renderThinking());

  const scrollTarget = state.scrollTarget;
  state.scrollTarget = null;
  requestAnimationFrame(() => {
    const scroller = $("conversationScroll");
    if (scrollTarget === "latest-assistant") {
      const answers = list.querySelectorAll(".message.assistant");
      const latest = answers[answers.length - 1];
      if (!latest) return;
      const top =
        latest.getBoundingClientRect().top -
        scroller.getBoundingClientRect().top +
        scroller.scrollTop -
        18;
      scroller.scrollTo({
        top: Math.max(0, top),
        behavior: "smooth",
      });
      return;
    }
    if (scrollTarget === "bottom") {
      scroller.scrollTo({
        top: scroller.scrollHeight,
        behavior: "smooth",
      });
    }
  });
}

function render() {
  renderHistory();
  renderMessages();
}

function resizeComposer() {
  const input = $("messageInput");
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
  syncComposerHeight();
}

function syncComposerHeight() {
  requestAnimationFrame(() => {
    const dock = $("composerDock");
    if (!dock) return;
    const height = Math.ceil(dock.getBoundingClientRect().height);
    document.documentElement.style.setProperty(
      "--composer-height",
      `${height}px`,
    );
    updateScrollBottomButton();
  });
}

function updateScrollBottomButton() {
  const scroller = $("conversationScroll");
  const button = $("scrollBottomButton");
  if (!scroller || !button) return;

  const distanceFromBottom =
    scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
  const hasScrollableContent =
    scroller.scrollHeight > scroller.clientHeight + 2;
  button.classList.toggle(
    "hidden",
    !hasScrollableContent || distanceFromBottom < 120,
  );
}

function scrollConversationToBottom() {
  const scroller = $("conversationScroll");
  scroller.scrollTo({
    top: scroller.scrollHeight,
    behavior: "smooth",
  });
}

function setBusy(value) {
  state.busy = value;
  $("composerForm").classList.toggle("busy", value);
  $("messageInput").disabled = value;
  $("sendButton").title = value ? "Dừng yêu cầu" : "Gửi câu hỏi";
}

async function submitQuestion(question) {
  const normalized = question.trim();
  if (normalized.length < 3 || state.busy) return;

  const chat = currentChat();
  const now = new Date().toISOString();
  chat.messages.push({ role: "user", content: normalized, createdAt: now });
  if (chat.title === "Cuộc trò chuyện mới") {
    chat.title =
      normalized.length > 54 ? `${normalized.slice(0, 54)}…` : normalized;
  }
  chat.updatedAt = now;
  $("messageInput").value = "";
  resizeComposer();
  saveState();

  state.controller = new AbortController();
  state.requestStartedAt = performance.now();
  state.scrollTarget = "bottom";
  setBusy(true);
  render();
  startResponseTimer();

  let receivedAssistant = false;
  try {
    const result = await askAnalytics(
      normalized,
      chat.id,
      state.controller.signal,
    );
    const responseTimeMs = Math.round(
      performance.now() - state.requestStartedAt,
    );
    chat.messages.push({
      role: "assistant",
      content: result.answer || "Agent không trả về câu trả lời.",
      result,
      responseTimeMs,
      createdAt: new Date().toISOString(),
    });
    receivedAssistant = true;
  } catch (error) {
    if (error?.name === "AbortError") {
      showToast("Đã dừng yêu cầu");
    } else {
      chat.messages.push({
        role: "assistant",
        content: `Không thể lấy kết quả. ${error?.message || "Vui lòng thử lại."}`,
        result: { status: "error" },
        responseTimeMs: Math.round(performance.now() - state.requestStartedAt),
        createdAt: new Date().toISOString(),
      });
      receivedAssistant = true;
    }
  } finally {
    stopResponseTimer();
    chat.updatedAt = new Date().toISOString();
    state.controller = null;
    state.requestStartedAt = 0;
    state.scrollTarget = receivedAssistant
      ? "latest-assistant"
      : "bottom";
    setBusy(false);
    saveState();
    render();
    $("messageInput").focus();
  }
}

async function checkConnection() {
  const indicator = $("connectionState");
  try {
    await getHealth();
    indicator.classList.add("online");
    indicator.classList.remove("offline");
    $("connectionLabel").textContent = "Backend sẵn sàng";
  } catch {
    indicator.classList.add("offline");
    indicator.classList.remove("online");
    $("connectionLabel").textContent = "Mất kết nối";
  }
}

function initializeTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  const preferred = window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
  document.documentElement.dataset.theme = saved || preferred;
}

function toggleTheme() {
  const next =
    document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem(THEME_KEY, next);
  render();
}

function bindEvents() {
  $("conversationScroll").addEventListener(
    "scroll",
    updateScrollBottomButton,
    { passive: true },
  );
  $("scrollBottomButton").addEventListener(
    "click",
    scrollConversationToBottom,
  );
  $("historyButton").addEventListener("click", openHistory);
  $("closeHistoryButton").addEventListener("click", closeHistory);
  $("drawerBackdrop").addEventListener("click", closeHistory);
  $("newButton").addEventListener("click", newConversation);
  $("drawerNewButton").addEventListener("click", newConversation);
  $("brandLink").addEventListener("click", (event) => {
    event.preventDefault();
    newConversation();
  });
  $("themeButton").addEventListener("click", toggleTheme);
  $("clearHistoryButton").addEventListener("click", () => {
    if (!confirm("Xóa toàn bộ lịch sử trò chuyện trên trình duyệt này?"))
      return;
    const chat = createChat();
    state.chats = [chat];
    state.currentId = chat.id;
    saveState();
    closeHistory();
    render();
  });

  $("messageInput").addEventListener("input", resizeComposer);
  $("messageInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      $("composerForm").requestSubmit();
    }
  });
  $("composerForm").addEventListener("submit", (event) => {
    event.preventDefault();
    if (state.busy) {
      state.controller?.abort();
      return;
    }
    submitQuestion($("messageInput").value);
  });

  document.querySelectorAll("[data-question]").forEach((button) => {
    button.addEventListener("click", () =>
      submitQuestion(button.dataset.question || ""),
    );
  });
}

initializeTheme();
loadState();
bindEvents();
render();
resizeComposer();
updateScrollBottomButton();
if ("ResizeObserver" in window) {
  const composerObserver = new ResizeObserver(syncComposerHeight);
  composerObserver.observe($("composerDock"));
}
window.addEventListener("resize", syncComposerHeight);
checkConnection();
$("messageInput").focus();
