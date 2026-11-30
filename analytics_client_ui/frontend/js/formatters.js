const COLUMN_LABELS = {
  store_name: "Cửa hàng",
  product_name: "Sản phẩm",
  category_name: "Danh mục",
  year: "Năm",
  state: "Trạng thái",
  total_revenue: "Tổng doanh thu",
  revenue: "Doanh thu",
  total_orders: "Tổng số đơn",
  total_orders_all_states: "Tổng số đơn",
  order_count: "Số đơn",
  cancelled_orders: "Số đơn hủy",
  paid_orders: "Số đơn đã thanh toán",
  cancellation_rate_pct: "Tỷ lệ đơn hủy",
  paid_order_rate_pct: "Tỷ lệ đơn đã thanh toán",
  order_state_rate_pct: "Tỷ lệ trạng thái đơn",
  total_order_value: "Tổng giá trị đơn",
  order_value_by_state: "Tổng giá trị đơn theo trạng thái",
  average_order_amount: "Giá trị đơn trung bình",
  average_order_amount_by_state: "Giá trị đơn trung bình theo trạng thái",
  average_order_value: "AOV",
  aov: "AOV",
  total_qty: "Số lượng bán",
  units_sold: "Số lượng bán",
  revenue_change_pct: "Tăng/giảm doanh thu",
  growth_rate: "Tỷ lệ tăng trưởng",
  store_revenue: "Doanh thu cửa hàng",
  previous_revenue: "Doanh thu kỳ trước",
  current_revenue: "Doanh thu kỳ hiện tại",
  revenue_growth_pct: "Tăng/giảm doanh thu",
  revenue_contribution_pct: "Tỷ trọng doanh thu",
};

const NUMERIC_VALUE = /^-?\d+(?:\.\d+)?$/;
const MONEY_COLUMN = /(revenue|amount|order_value|aov|average_order_value|price|sales|doanh_thu|gia_tri)/i;
const PERCENT_COLUMN = /(_pct|percent|percentage|rate|ratio|ty_le)/i;
const COUNT_COLUMN = /(count|orders|qty|quantity|units|so_luong|total_qty)/i;
const YEAR_COLUMN = /(^|_)(year|nam)($|_)/i;
const MONTH_COLUMN = /(^|_)(month|thang)($|_)/i;
const QUARTER_COLUMN = /(^|_)(quarter|quy)($|_)/i;
const DATE_COLUMN =
  /(^|_)(date|time|day|week|period|ngay|tuan)($|_)/i;
const ANALYTICS_TIMEZONE = "Asia/Ho_Chi_Minh";

function dateParts(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;

  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: ANALYTICS_TIMEZONE,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);

  return Object.fromEntries(
    parts
      .filter((part) => part.type !== "literal")
      .map((part) => [part.type, part.value]),
  );
}

export function formatTimeDimensionValue(value, column) {
  if (value === null || value === undefined || value === "") return "—";

  const raw = String(value).trim();
  const columnName = String(column || "");

  if (YEAR_COLUMN.test(columnName) && /^\d{4}$/.test(raw)) {
    return raw;
  }

  if (MONTH_COLUMN.test(columnName) && /^(?:[1-9]|1[0-2])$/.test(raw)) {
    return `Tháng ${raw.padStart(2, "0")}`;
  }

  if (QUARTER_COLUMN.test(columnName) && /^[1-4]$/.test(raw)) {
    return `Quý ${raw}`;
  }

  const parts = dateParts(raw);
  if (!parts) return raw;

  if (QUARTER_COLUMN.test(columnName)) {
    const quarter = Math.floor((Number(parts.month) - 1) / 3) + 1;
    return `Quý ${quarter}/${parts.year}`;
  }

  if (MONTH_COLUMN.test(columnName) || /period/i.test(columnName)) {
    return `Tháng ${parts.month}/${parts.year}`;
  }

  if (DATE_COLUMN.test(columnName)) {
    return `${parts.day}/${parts.month}/${parts.year}`;
  }

  return raw;
}

export function formatColumnLabel(column) {
  const key = String(column || "").toLowerCase();
  if (COLUMN_LABELS[key]) return COLUMN_LABELS[key];

  const words = key.replaceAll("_", " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Giá trị";
}

export function formatCellValue(value, column) {
  if (value === null || value === undefined || value === "") return "—";

  const raw = String(value).trim();
  if (!NUMERIC_VALUE.test(raw)) return raw;

  const numeric = Number(raw);
  if (!Number.isFinite(numeric)) return raw;

  const columnName = String(column || "");

  // Năm là nhãn thời gian, không phải đại lượng cần phân tách hàng nghìn.
  if (YEAR_COLUMN.test(columnName)) {
    return String(Math.trunc(numeric));
  }

  let maximumFractionDigits = 4;
  let suffix = "";

  if (PERCENT_COLUMN.test(columnName)) {
    maximumFractionDigits = 2;
    suffix = "%";
  } else if (MONEY_COLUMN.test(columnName)) {
    maximumFractionDigits = 2;
    suffix = " VND";
  } else if (COUNT_COLUMN.test(columnName)) {
    maximumFractionDigits = 2;
  }

  const formatted = new Intl.NumberFormat("vi-VN", {
    minimumFractionDigits: 0,
    maximumFractionDigits,
  }).format(numeric);

  return `${formatted}${suffix}`;
}

export function formatResponseTime(milliseconds) {
  const value = Number(milliseconds);
  if (!Number.isFinite(value) || value < 0) return "";

  if (value < 1000) return `${Math.round(value)} ms`;

  const seconds = value / 1000;
  if (seconds < 60) {
    return `${new Intl.NumberFormat("vi-VN", {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    }).format(seconds)} giây`;
  }

  const minutes = Math.floor(seconds / 60);
  const remainingSeconds = Math.round(seconds % 60);
  return `${minutes} phút ${remainingSeconds} giây`;
}
