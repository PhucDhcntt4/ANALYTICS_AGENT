import { formatColumnLabel } from "./formatters.js";

const NUMERIC_VALUE = /^-?\d+(?:\.\d+)?$/;

const TIME_COLUMN =
  /(^|_)(date|time|day|week|month|quarter|year|period|ngay|tuan|thang|quy|nam)($|_)/i;

const MONEY_COLUMN =
  /(revenue|amount|order_value|aov|price|sales|doanh_thu|gia_tri)/i;

const PERCENT_COLUMN =
  /(_pct|percent|percentage|rate|ratio|contribution|growth|ty_le)/i;

const COUNT_COLUMN = /(count|orders|qty|quantity|units|so_luong|total_qty)/i;

const IDENTIFIER_COLUMN = /(^id$|_id$)/i;

const PRODUCT_DIMENSION = /(product|category|san_pham|danh_muc)/i;

const SHARE_DIMENSION =
  /(state|status|contribution|share|trang_thai|ty_trong)/i;

function timeSortValue(value) {
  if (value === null || value === undefined || value === "") {
    return Number.POSITIVE_INFINITY;
  }

  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }

  const raw = String(value).trim();

  // Cột năm thường là số nguyên, không nên để Date.parse suy diễn.
  if (/^\d{4}$/.test(raw)) {
    return Number(raw);
  }

  const parsed = Date.parse(raw);
  return Number.isNaN(parsed) ? Number.POSITIVE_INFINITY : parsed;
}

function sortTimeSeriesRows(rows, dimension) {
  return [...rows].sort((left, right) => {
    const difference =
      timeSortValue(left[dimension]) - timeSortValue(right[dimension]);

    return Number.isNaN(difference) ? 0 : difference;
  });
}

function isNumericValue(value) {
  if (value === null || value === undefined || value === "") {
    return false;
  }

  return NUMERIC_VALUE.test(String(value).trim());
}

function isNumericColumn(rows, column) {
  const values = rows
    .map((row) => row[column])
    .filter((value) => value !== null && value !== undefined && value !== "");

  return values.length > 0 && values.every(isNumericValue);
}

function detectValueFormat(column) {
  if (PERCENT_COLUMN.test(column)) {
    return "percent";
  }

  if (MONEY_COLUMN.test(column)) {
    return "currency_vnd";
  }

  if (COUNT_COLUMN.test(column)) {
    return "number";
  }

  return "number";
}

function buildTitle(dimension, measure) {
  return `${formatColumnLabel(measure)} theo ${formatColumnLabel(
    dimension,
  ).toLowerCase()}`;
}

export function buildChartSpec(result) {
  if (!result || !["ok", "partial"].includes(result.status)) {
    return null;
  }

  const data = result.data;

  if (!data || !Array.isArray(data.rows) || data.rows.length < 2) {
    return null;
  }

  const rows = data.rows.slice(0, 50);

  const columns = Array.isArray(data.columns)
    ? data.columns
    : Object.keys(rows[0] || {});

  if (columns.length < 2) {
    return null;
  }

  const dimensionColumns = columns.filter(
    (column) => TIME_COLUMN.test(column) || !isNumericColumn(rows, column),
  );

  const dimension = dimensionColumns[0];

  if (!dimension) {
    return null;
  }

  const measures = columns
    .filter(
      (column) =>
        column !== dimension &&
        !IDENTIFIER_COLUMN.test(column) &&
        isNumericColumn(rows, column),
    )
    .slice(0, 3);

  if (!measures.length) {
    return null;
  }

  const primaryMeasure = measures[0];
  const isTimeSeries = TIME_COLUMN.test(dimension);
  const chartRows = isTimeSeries
    ? sortTimeSeriesRows(rows, dimension)
    : rows;
  const percentageMeasure = measures.find(
    (measure) =>
      detectValueFormat(measure) === "percent",
  );
  const percentageTotal = percentageMeasure
    ? rows.reduce(
        (total, row) =>
          total + Number(row[percentageMeasure] || 0),
        0,
      )
    : 0;
  const isPercentageShare = Boolean(
    percentageMeasure &&
      Math.abs(percentageTotal - 100) <= 1,
  );
  const isShareData =
    PERCENT_COLUMN.test(primaryMeasure) || SHARE_DIMENSION.test(dimension);

  let type = "bar";
  let orientation = "vertical";

  if (isTimeSeries) {
    type = "line";
  } else if (
    measures.length === 1 &&
    (isPercentageShare ||
      (isShareData && rows.length <= 8))
  ) {
    type = "doughnut";
  } else if (PRODUCT_DIMENSION.test(dimension) || rows.length > 8) {
    type = "bar";
    orientation = "horizontal";
  }

  return {
    type,
    orientation,
    title: buildTitle(dimension, primaryMeasure),
    dimension,
    measures,
    isTimeSeries,
    isPercentageShare,
    valueFormats: Object.fromEntries(
      measures.map((measure) => [measure, detectValueFormat(measure)]),
    ),
    rows: chartRows,
    truncated: Boolean(data.truncated),
  };
}
