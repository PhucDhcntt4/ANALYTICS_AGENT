const COLUMN_LABELS = {
  period: "Kỳ",
  period_month: "Tháng",
  month: "Tháng",
  quarter: "Quý",
  date: "Ngày",
  id: "Mã khách hàng",
  ma_khach_hang: "Mã khách hàng",
  customer_id: "Mã khách hàng",
  customer_code: "Mã khách hàng",
  customer_name: "Khách hàng",
  phone: "Số điện thoại",
  province: "Tỉnh thành",
  province_name: "Tỉnh thành",
  tinh_thanh: "Tỉnh thành",
  tinh_thanh_moi: "Tỉnh thành",
  order_id: "Mã đơn hàng",
  ma_don: "Mã đơn hàng",
  line_id: "Mã dòng hàng",
  order_source: "Nguồn đơn hàng",
  kenh: "Nhóm kênh",
  channel: "Nhóm kênh",
  cua_hang: "Cửa hàng",
  store_name: "Cửa hàng",
  product_name: "Sản phẩm",
  product: "Sản phẩm",
  category: "Danh mục",
  category_name: "Danh mục",
  parent_category: "Danh mục cha",
  brand: "Thương hiệu",
  supplier: "Nhà cung cấp",
  year: "Năm",
  state: "Trạng thái",
  loai_don: "Loại đơn",
  sales_amount: "Doanh thu",
  doanh_thu: "Doanh thu",
  tong_doanh_thu: "Tổng doanh thu",
  total_revenue: "Tổng doanh thu",
  revenue: "Doanh thu",
  revenue_share_pct: "Tỷ trọng doanh thu",
  contribution_pct: "Tỷ lệ đóng góp",
  total_orders: "Tổng số đơn",
  total_orders_all_states: "Tổng số đơn",
  order_count: "Số đơn",
  sales_order_count: "Số đơn bán",
  total_customers: "Tổng số khách hàng",
  unique_customers: "Khách hàng duy nhất",
  customers_with_phone: "Khách có số điện thoại",
  customers_without_phone: "Khách không có số điện thoại",
  new_customers: "Khách hàng mới",
  returning_customers: "Khách hàng cũ",
  old_customers: "Khách hàng cũ",
  returning_offline: "Khách cũ - lần mua gần nhất Offline",
  returning_online: "Khách cũ - lần mua gần nhất Online",
  returning_ecom: "Khách cũ - lần mua gần nhất E-commerce",
  returning_s2d: "Khách cũ - lần mua gần nhất S2D",
  returning_tttm: "Khách cũ - lần mua gần nhất TTTM",
  frequency: "Tần suất mua hàng",
  monetary: "Giá trị chi tiêu",
  recency_days: "Số ngày từ lần mua gần nhất",
  r_score: "Điểm R",
  f_score: "Điểm F",
  m_score: "Điểm M",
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

// Dùng cho alias do AI sinh động. Từ điển này chỉ đổi nhãn
// hiển thị; tên cột thật và giá trị gửi lại bộ lọc không thay đổi.
const COLUMN_WORDS = {
  total: "tổng",
  count: "số lượng",
  unique: "duy nhất",
  customer: "khách hàng",
  customers: "khách hàng",
  new: "mới",
  returning: "cũ",
  old: "cũ",
  with: "có",
  without: "không có",
  phone: "số điện thoại",
  order: "đơn hàng",
  orders: "đơn hàng",
  sales: "bán hàng",
  revenue: "doanh thu",
  amount: "giá trị",
  contribution: "đóng góp",
  share: "tỷ trọng",
  rate: "tỷ lệ",
  percentage: "tỷ lệ",
  pct: "(%)",
  growth: "tăng trưởng",
  change: "chênh lệch",
  diff: "chênh lệch",
  previous: "kỳ trước",
  current: "kỳ hiện tại",
  period: "kỳ",
  month: "tháng",
  quarter: "quý",
  year: "năm",
  date: "ngày",
  latest: "gần nhất",
  first: "đầu tiên",
  last: "gần nhất",
  purchase: "mua hàng",
  quantity: "số lượng",
  qty: "số lượng",
  product: "sản phẩm",
  category: "danh mục",
  parent: "cha",
  store: "cửa hàng",
  channel: "kênh",
  source: "nguồn",
  province: "tỉnh thành",
  name: "tên",
  code: "mã",
  score: "điểm",
  average: "trung bình",
  value: "giá trị",
  rank: "xếp hạng",
  offline: "Offline",
  online: "Online",
  ecom: "E-commerce",
  s2d: "S2D",
  tttm: "TTTM",
};

const DISPLAY_VALUES = {
  true: "Có",
  false: "Không",
  nu: "Nữ",
  nam: "Nam",
};

const NUMERIC_VALUE = /^-?\d+(?:\.\d+)?$/;
const MONEY_COLUMN = /(revenue|amount|order_value|aov|average_order_value|price|sales|doanh_thu|gia_tri)/i;
const PERCENT_COLUMN = /(_pct|percent|percentage|rate|ratio|ty_le)/i;
const COUNT_COLUMN = /(count|orders|qty|quantity|units|so_luong|total_qty)/i;
// Identifier có thể được BigQuery trả dưới dạng số nhưng không
// phải đại lượng để định dạng. Giữ nguyên chuỗi cũng giúp không
// làm mất số 0 ở đầu của phone, SKU, barcode hoặc mã nghiệp vụ.
const IDENTIFIER_COLUMN =
  /(^id$|_id$|^ma_|(^|_)(code|sku|barcode|phone|sdt|dien_thoai)($|_))/i;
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

export function formatColumnLabel(column, metadata = null) {
  const declaredLabel = metadata?.label || metadata?.display_label;
  if (declaredLabel) return String(declaredLabel);

  const key = String(column || "").toLowerCase();
  if (COLUMN_LABELS[key]) return COLUMN_LABELS[key];

  const words = key
    .replaceAll(".", "_")
    .split("_")
    .filter(Boolean)
    .map((word) => COLUMN_WORDS[word] || word)
    .join(" ")
    .trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Giá trị";
}

export function formatCellValue(value, column, metadata = null) {
  if (value === null || value === undefined || value === "") return "—";

  const raw = String(value).trim();
  const columnName = String(column || "");

  const displayValue = DISPLAY_VALUES[raw.toLowerCase()];
  if (displayValue) return displayValue;

  // ID/mã là nhãn phân loại: 1255 phải hiển thị là "1255",
  // không phải "1.255"; phone "090..." phải giữ số 0 đầu.
  if (["identifier", "phone"].includes(metadata?.semantic_type) || IDENTIFIER_COLUMN.test(columnName)) return raw;

  if (!NUMERIC_VALUE.test(raw)) return raw;

  const numeric = Number(raw);
  if (!Number.isFinite(numeric)) return raw;

  // Năm là nhãn thời gian, không phải đại lượng cần phân tách hàng nghìn.
  if (YEAR_COLUMN.test(columnName)) {
    return String(Math.trunc(numeric));
  }

  let maximumFractionDigits = 4;
  let suffix = "";

  if (metadata?.semantic_type === "percentage" || (!metadata && PERCENT_COLUMN.test(columnName))) {
    maximumFractionDigits = 2;
    suffix = "%";
  } else if (metadata?.semantic_type === "count" || (!metadata && COUNT_COLUMN.test(columnName))) {
    maximumFractionDigits = 2;
  } else if (metadata?.semantic_type === "currency" || (!metadata && MONEY_COLUMN.test(columnName))) {
    maximumFractionDigits = 2;
    suffix = " VND";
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
