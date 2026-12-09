import { askAnalytics, deleteConversation, getHealth } from "./api.js";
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

async function removeConversation(id) {
  const chat = state.chats.find((item) => item.id === id);
  if (!chat) return;

  if (state.busy && id === state.currentId) {
    showToast("Hãy chờ câu trả lời hiện tại hoàn tất trước khi xóa.");
    return;
  }

  if (!confirm(`Xóa cuộc trò chuyện “${chat.title}”?`)) return;

  try {
    await deleteConversation(id);
  } catch (error) {
    showToast(error?.message || "Không thể xóa cuộc trò chuyện.");
    return;
  }

  const removedCurrent = state.currentId === id;
  state.chats = state.chats.filter((item) => item.id !== id);

  if (!state.chats.length) {
    state.chats = [createChat()];
  }

  if (removedCurrent) {
    state.currentId = state.chats[0].id;
    state.scrollTarget = "bottom";
  }

  saveState();
  render();
  showToast("Đã xóa cuộc trò chuyện.");
}

async function clearAllConversations() {
  if (state.busy) {
    showToast("Hãy chờ câu trả lời hiện tại hoàn tất trước khi xóa.");
    return;
  }

  if (!confirm("Xóa toàn bộ lịch sử và ngữ cảnh hội thoại?")) return;

  try {
    await Promise.all(
      state.chats.map((chat) => deleteConversation(chat.id)),
    );
  } catch (error) {
    showToast(error?.message || "Không thể xóa toàn bộ lịch sử.");
    return;
  }

  const chat = createChat();
  state.chats = [chat];
  state.currentId = chat.id;
  saveState();
  closeHistory();
  render();
  showToast("Đã xóa toàn bộ lịch sử.");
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
    const row = document.createElement("div");
    row.className = `history-item-row${chat.id === state.currentId ? " active" : ""}`;

    const button = document.createElement("button");
    button.className = "history-item";
    button.type = "button";
    button.addEventListener("click", () => selectConversation(chat.id));

    const title = document.createElement("strong");
    title.textContent = chat.title;
    const time = document.createElement("small");
    time.textContent = formatTime(chat.updatedAt);
    button.append(title, time);

    const removeButton = document.createElement("button");
    removeButton.className = "history-delete-button";
    removeButton.type = "button";
    removeButton.title = "Xóa cuộc trò chuyện";
    removeButton.setAttribute(
      "aria-label",
      `Xóa cuộc trò chuyện ${chat.title}`,
    );
    removeButton.append(icon("trash"));
    removeButton.addEventListener("click", (event) => {
      event.stopPropagation();
      removeConversation(chat.id);
    });

    row.append(button, removeButton);
    container.append(row);
  }
}

function renderDataTable(data, onPageChange = null) {
  if (!data || !Array.isArray(data.rows) || !data.rows.length) return null;

  const pageSizes = [10, 20, 50, 100];
  const sourceRows = data.rows;
  const metadataByName = new Map((data.column_metadata || []).map(item => [item.name, item]));
  const schemaByName = new Map((data.column_schema || []).map(item => [item.name, item]));
  let pageSize = 20;
  let currentPage = 1;
  const activeFilters = new Map();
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
  count.textContent = data.truncated
    ? `${sourceRows.length}+ dòng · đã chạm giới hạn an toàn`
    : `${sourceRows.length} dòng`;
  const headerActions = document.createElement("div");
  headerActions.className = "data-card-actions";
  const clearFiltersButton = document.createElement("button");
  clearFiltersButton.type = "button";
  clearFiltersButton.className = "clear-table-filters hidden";
  clearFiltersButton.textContent = "Xóa bộ lọc";
  headerActions.append(clearFiltersButton, count);
  header.append(title, headerActions);

  const scroll = document.createElement("div");
  scroll.className = "table-scroll";
  const table = document.createElement("table");
  table.className = "result-table";
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const column of columns) {
    const th = document.createElement("th");
    th.textContent = formatColumnLabel(column, metadataByName.get(column) || null);
    th.title = column;
    headRow.append(th);
  }
  const filterRow = document.createElement("tr");
  filterRow.className = "table-filter-row";
  const filterControls = new Map();

  const normalizeFilterValue = (value) =>
    String(value ?? "")
      .trim()
      .toLocaleLowerCase("vi");

  const IDENTIFIER_COLUMN =
    /(^id$|_id$|^ma_|(^|_)(code|sku|barcode|phone|sdt|dien_thoai)($|_))/i;
  const MEASURE_OR_TIME_COLUMN =
    /(revenue|amount|sales|doanh_thu|thanh_tien|price|gia|qty|quantity|count|total|aov|percent|percentage|pct|rate|ratio|ty_le|date|time|day|week|month|year|period|ngay|thang|nam)/i;
  const NUMERIC_TEXT = /^-?\d+(?:[.,]\d+)?$/;
  const DATE_TEXT = /^\d{4}-\d{2}-\d{2}(?:[T\s].*)?$/;

  const isFilterableColumn = (column) => {
    // A filter has no value when the whole result contains only one row.
    if (sourceRows.length <= 1) return false;

    const values = sourceRows
      .map((row) => row[column])
      .filter((value) => value !== null && value !== undefined && value !== "");
    const distinctCount = new Set(values.map((value) => String(value))).size;
    // A selector with zero/one option is useless. Keep dropdowns bounded so
    // that free-form dimensions cannot accidentally create hundreds of
    // options from the current result page.
    if (distinctCount < 2 || distinctCount > 50) return false;

    const metadata = metadataByName.get(column);
    if (metadata) {
      if (metadata.filterable === false) return false;
      if (metadata.filterable === true) return true;
      // Backward compatibility for conversations saved before the backend
      // started emitting the explicit filterable flag.
      return metadata.semantic_type === "dimension";
    }

    const schema = schemaByName.get(column);
    const dataType = String(schema?.data_type || "").toUpperCase();
    if (schema && !["STRING", "BOOL", "BOOLEAN"].includes(dataType)) {
      return false;
    }
    if (IDENTIFIER_COLUMN.test(column) || MEASURE_OR_TIME_COLUMN.test(column)) {
      return false;
    }

    // Generic read-only SQL may not carry semantic metadata. In that case,
    // use a conservative fallback and expose only small string/boolean sets.
    if (!values.length) return false;
    if (
      values.every((value) =>
        ["boolean", "string"].includes(typeof value),
      ) === false
    ) {
      return false;
    }
    if (
      values.every((value) =>
        NUMERIC_TEXT.test(String(value).trim()) ||
        DATE_TEXT.test(String(value).trim()),
      )
    ) {
      return false;
    }
    return true;
  };

  const filterableColumns = new Set(
    columns.filter((column) => isFilterableColumn(column)),
  );

  for (const column of columns) {
    const th = document.createElement("th");
    if (!filterableColumns.has(column)) {
      filterRow.append(th);
      continue;
    }
    const distinctValues = [
      ...new Map(
        sourceRows.map((row) => [String(row[column] ?? ""), row[column]]),
      ).values(),
    ];
    // Catalog-approved categorical fields use an exact-value selector. A
    // free-text input is deliberately avoided because IDs, money and dates
    // must never silently become table filters.
    const control = document.createElement("select");
    const allOption = document.createElement("option");
    allOption.value = "";
    allOption.textContent = "Tất cả";
    control.append(allOption);
    distinctValues
      .sort((left, right) =>
        String(left ?? "").localeCompare(String(right ?? ""), "vi", {
          numeric: true,
        }),
      )
      .forEach((value) => {
        const option = document.createElement("option");
        option.value = String(value ?? "");
        option.textContent =
          value === null || value === undefined || value === ""
            ? "(Trống)"
            : formatCellValue(value, column, metadataByName.get(column) || null);
        control.append(option);
      });

    control.className = "table-filter-control";
    control.setAttribute(
      "aria-label",
      `Lọc theo ${formatColumnLabel(column, metadataByName.get(column) || null)}`,
    );
    control.dataset.column = column;
    filterControls.set(column, control);
    th.append(control);
    filterRow.append(th);
  }
  thead.append(headRow);
  if (filterControls.size) thead.append(filterRow);

  const tbody = document.createElement("tbody");
  table.append(thead, tbody);
  scroll.append(table);

  const pagination = document.createElement("div");
  pagination.className = "table-pagination";

  const rangeLabel = document.createElement("span");
  rangeLabel.className = "pagination-range";

  const pageSizeGroup = document.createElement("label");
  pageSizeGroup.className = "page-size-control";
  pageSizeGroup.append(document.createTextNode("Số dòng/trang"));
  const pageSizeSelect = document.createElement("select");
  pageSizeSelect.setAttribute("aria-label", "Số dòng mỗi trang");
  for (const size of pageSizes) {
    const option = document.createElement("option");
    option.value = String(size);
    option.textContent = String(size);
    option.selected = size === pageSize;
    pageSizeSelect.append(option);
  }
  pageSizeGroup.append(pageSizeSelect);

  const navigation = document.createElement("div");
  navigation.className = "pagination-navigation";
  const previousButton = document.createElement("button");
  previousButton.type = "button";
  previousButton.className = "pagination-button";
  previousButton.textContent = "‹";
  previousButton.title = "Trang trước";
  previousButton.setAttribute("aria-label", "Trang trước");
  const pageLabel = document.createElement("span");
  pageLabel.className = "pagination-page";
  const nextButton = document.createElement("button");
  nextButton.type = "button";
  nextButton.className = "pagination-button";
  nextButton.textContent = "›";
  nextButton.title = "Trang sau";
  nextButton.setAttribute("aria-label", "Trang sau");
  navigation.append(previousButton, pageLabel, nextButton);
  pagination.append(rangeLabel, pageSizeGroup, navigation);

  const filteredRows = () =>
    sourceRows.filter((row) =>
      [...activeFilters.entries()].every(([column, filter]) => {
        const rawValue = String(row[column] ?? "");
        if (filter.mode === "exact") return rawValue === filter.value;
        return normalizeFilterValue(rawValue).includes(filter.value);
      }),
    );

  const renderPage = () => {
    const rows = filteredRows();
    const totalRows = rows.length;
    const totalPages = Math.max(1, Math.ceil(totalRows / pageSize));
    currentPage = Math.min(Math.max(1, currentPage), totalPages);
    const startIndex = (currentPage - 1) * pageSize;
    const endIndex = Math.min(startIndex + pageSize, totalRows);

    const visibleRows = rows.slice(startIndex, endIndex);
    tbody.replaceChildren();
    if (!visibleRows.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.className = "empty-filter-result";
      td.colSpan = columns.length;
      td.textContent = "Không có dữ liệu phù hợp với bộ lọc.";
      tr.append(td);
      tbody.append(tr);
    } else {
      for (const row of visibleRows) {
        const tr = document.createElement("tr");
        for (const column of columns) {
          const td = document.createElement("td");
          const value = row[column];
          td.textContent = formatCellValue(value, column, metadataByName.get(column) || null);
          if (value !== null && value !== undefined) td.title = String(value);
          tr.append(td);
        }
        tbody.append(tr);
      }
    }

    rangeLabel.textContent = totalRows
      ? `Hiển thị ${startIndex + 1}–${endIndex} / ${totalRows}`
      : `Hiển thị 0 / ${sourceRows.length}`;
    pageLabel.textContent = `Trang ${currentPage} / ${totalPages}`;
    previousButton.disabled = currentPage === 1;
    nextButton.disabled = currentPage === totalPages;
    clearFiltersButton.classList.toggle("hidden", activeFilters.size === 0);
    count.textContent = activeFilters.size
      ? `${totalRows} / ${sourceRows.length} dòng`
      : data.truncated
      ? `${sourceRows.length}+ dòng · đã chạm giới hạn an toàn`
      : `${sourceRows.length} dòng`;
    if (typeof onPageChange === "function") {
      onPageChange(visibleRows, {
        currentPage,
        pageSize,
        totalPages,
        filteredRowCount: totalRows,
        filters: Object.fromEntries(activeFilters),
      });
    }
  };

  for (const [column, control] of filterControls.entries()) {
    const eventName = control.tagName === "SELECT" ? "change" : "input";
    control.addEventListener(eventName, () => {
      const value = String(control.value ?? "").trim();
      if (!value) {
        activeFilters.delete(column);
      } else {
        activeFilters.set(column, {
          mode: control.tagName === "SELECT" ? "exact" : "contains",
          value:
            control.tagName === "SELECT"
              ? value
              : normalizeFilterValue(value),
        });
      }
      currentPage = 1;
      renderPage();
    });
  }

  clearFiltersButton.addEventListener("click", () => {
    activeFilters.clear();
    for (const control of filterControls.values()) control.value = "";
    currentPage = 1;
    renderPage();
  });

  previousButton.addEventListener("click", () => {
    currentPage -= 1;
    renderPage();
  });
  nextButton.addEventListener("click", () => {
    currentPage += 1;
    renderPage();
  });
  pageSizeSelect.addEventListener("change", () => {
    pageSize = Number(pageSizeSelect.value) || 20;
    currentPage = 1;
    renderPage();
  });

  renderPage();
  card.append(header, scroll, pagination);
  return card;
}

function renderQueryDetails(result) {
  if (!result?.sql && !result?.explanation && !result?.repair_diagnostic) {
    return null;
  }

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
  if (result.repair_diagnostic) {
    const diagnosticLabel = document.createElement("p");
    diagnosticLabel.className = "query-subtitle";
    diagnosticLabel.textContent =
      result.error_type === "technical_sql"
        ? "Chẩn đoán lỗi kỹ thuật SQL"
        : "Chẩn đoán kiểm chứng nghiệp vụ";
    const diagnostic = document.createElement("pre");
    diagnostic.textContent = JSON.stringify(
      {
        source: result.repair_diagnostic.source,
        phase: result.repair_diagnostic.phase,
        category: result.repair_diagnostic.category,
        location: result.repair_diagnostic.location,
        message: result.repair_diagnostic.message,
      },
      null,
      2,
    );
    content.append(diagnosticLabel, diagnostic);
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

  const table = renderDataTable(
    message.result?.data,
    (visibleRows) => chart?.updateRows?.(visibleRows),
  );
  if (table) body.append(table);
  const details = renderQueryDetails(message.result);
  if (details) body.append(details);

  const meta = document.createElement("div");
  meta.className = "message-meta";
  const badge = document.createElement("span");
  const status = message.result?.status || "answered";
  badge.className = `status-badge ${status === "ok" ? "" : status}`;
  badge.textContent =
    message.result?.error_type === "technical_sql"
      ? "SQL_ERROR"
      : message.result?.error_type === "business_verification"
        ? "VERIFY_ERROR"
        : status;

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
  $("clearHistoryButton").addEventListener("click", clearAllConversations);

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
