import { formatColumnLabel } from "./formatters.js";

const NUMERIC_VALUE = /^-?\d+(?:\.\d+)?$/;

const TIME_COLUMN =
  /(^|_)(date|time|day|week|month|quarter|year|period|ngay|tuan|thang|quy|nam)($|_)/i;

const MONEY_COLUMN =
  /(revenue|amount|order_value|aov|price|sales|doanh_thu|gia_tri)/i;

const PERCENT_COLUMN =
  /(_pct|percent|percentage|rate|ratio|contribution|growth|ty_le)/i;

const SHARE_MEASURE =
  /(contribution|share|ty_trong|dong_gop|co_cau)/i;

const COUNT_COLUMN = /(count|orders|qty|quantity|units|so_luong|total_qty)/i;

const IDENTIFIER_COLUMN = /(^id$|_id$)/i;

const PRODUCT_DIMENSION = /(product|category|san_pham|danh_muc)/i;

const SHARE_DIMENSION =
  /(state|status|contribution|share|trang_thai|ty_trong)/i;

const NUMERIC_SEMANTIC_TYPES = new Set([
  "currency",
  "count",
  "number",
  "percentage",
]);

const DIMENSION_SEMANTIC_TYPES = new Set([
  "dimension",
  "text",
  "boolean",
]);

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

function metadataMap(data) {
  return new Map(
    (Array.isArray(data.column_metadata) ? data.column_metadata : [])
      .filter((item) => item && item.name)
      .map((item) => [item.name, item]),
  );
}

function semanticType(metadata) {
  return String(metadata?.semantic_type || "").toLowerCase();
}

function isTimeColumn(column, metadata) {
  return ["date", "time"].includes(semanticType(metadata)) ||
    TIME_COLUMN.test(column);
}

function isIdentifierColumn(column, metadata) {
  return ["identifier", "phone"].includes(semanticType(metadata)) ||
    IDENTIFIER_COLUMN.test(column);
}

function detectValueFormat(column, metadata = null) {
  const type = semanticType(metadata);

  if (type === "percentage" || PERCENT_COLUMN.test(column)) {
    return "percent";
  }

  if (type === "currency" || MONEY_COLUMN.test(column)) {
    return "currency_vnd";
  }

  if (type === "count" || COUNT_COLUMN.test(column)) {
    return "number";
  }

  return "number";
}

function buildTitle(dimension, measure) {
  return `${formatColumnLabel(measure)} theo ${formatColumnLabel(
    dimension,
  ).toLowerCase()}`;
}

export function buildChartSpec(result, options = {}) {
  if (!result || !["ok", "partial"].includes(result.status)) {
    return null;
  }

  const data = result.data;

  if (!data || !Array.isArray(data.rows) || data.rows.length < 2) {
    return null;
  }

  const allRows = data.rows;
  const probeRows = allRows.slice(0, 100);

  const columns = Array.isArray(data.columns)
    ? data.columns
    : Object.keys(allRows[0] || {});

  if (columns.length < 2) {
    return null;
  }

  const metadataByName = metadataMap(data);
  const timeColumns = columns.filter((column) =>
    isTimeColumn(column, metadataByName.get(column)),
  );
  const categoricalColumns = columns.filter((column) => {
    const metadata = metadataByName.get(column);
    if (isTimeColumn(column, metadata) || isIdentifierColumn(column, metadata)) {
      return false;
    }
    return DIMENSION_SEMANTIC_TYPES.has(semanticType(metadata)) ||
      !isNumericColumn(probeRows, column);
  });

  // Ưu tiên trục thời gian, sau đó mới đến chiều phân loại.
  const dimension = timeColumns[0] || categoricalColumns[0];

  if (!dimension) {
    return null;
  }

  const measures = columns
    .filter(
      (column) => {
        const metadata = metadataByName.get(column);
        if (column === dimension || isIdentifierColumn(column, metadata)) {
          return false;
        }
        const type = semanticType(metadata);
        return NUMERIC_SEMANTIC_TYPES.has(type) ||
          ((!type || type === "unknown") &&
            isNumericColumn(probeRows, column));
      },
    )
    .slice(0, 4);

  if (!measures.length) {
    return null;
  }

  const primaryMeasure = measures[0];
  const isTimeSeries = isTimeColumn(dimension, metadataByName.get(dimension));
  const seriesDimension = isTimeSeries
    ? categoricalColumns.find((column) => column !== dimension) || null
    : null;
  const orderedRows = isTimeSeries
    ? sortTimeSeriesRows(allRows, dimension)
    : allRows;
  const requestedLimit = Number(options.rowLimit);
  const rowLimit = Number.isFinite(requestedLimit) && requestedLimit > 0
    ? Math.floor(requestedLimit)
    : orderedRows.length;
  const chartRows = orderedRows.slice(0, rowLimit);
  const seriesValues = seriesDimension
    ? [
        ...new Set(
          chartRows
            .map((row) => row[seriesDimension])
            .filter((value) => value !== null && value !== undefined && value !== "")
            .map(String),
        ),
      ]
    : [];
  const usableSeriesDimension = seriesValues.length <= 16
    ? seriesDimension
    : null;
  const usableSeriesValues = usableSeriesDimension ? seriesValues : [];
  const isGroupedTimeSeries = Boolean(
    isTimeSeries && usableSeriesDimension && usableSeriesValues.length > 0,
  );
  const percentageMeasure = measures.find(
    (measure) =>
      detectValueFormat(measure, metadataByName.get(measure)) === "percent",
  );
  const percentageTotal = percentageMeasure
    ? chartRows.reduce(
        (total, row) =>
          total + Number(row[percentageMeasure] || 0),
        0,
      )
    : 0;
  const isPercentageShare = Boolean(
    percentageMeasure &&
      (SHARE_MEASURE.test(percentageMeasure) ||
        Math.abs(percentageTotal - 100) <= 1),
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
      (isShareData && chartRows.length <= 8))
  ) {
    type = "doughnut";
  } else if (PRODUCT_DIMENSION.test(dimension) || chartRows.length > 8) {
    type = "bar";
    orientation = "horizontal";
  }

  return {
    type,
    orientation,
    title: buildTitle(dimension, primaryMeasure),
    dimension,
    seriesDimension: usableSeriesDimension,
    seriesValues: usableSeriesValues,
    measures,
    isTimeSeries,
    isGroupedTimeSeries,
    isPercentageShare,
    columnMetadata: Object.fromEntries(
      columns.map((column) => [column, metadataByName.get(column) || null]),
    ),
    valueFormats: Object.fromEntries(
      measures.map((measure) => [
        measure,
        detectValueFormat(measure, metadataByName.get(measure)),
      ]),
    ),
    rows: chartRows,
    sourceRowCount: allRows.length,
    displayedRowCount: chartRows.length,
    truncated: Boolean(data.truncated),
  };
}
