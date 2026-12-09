import { buildChartSpec } from "./chart-builder.js";
import {
  formatCellValue,
  formatColumnLabel,
  formatTimeDimensionValue,
} from "./formatters.js";

const chartRegistry = new Map();

const CHART_LABELS = {
  line: "Biểu đồ đường",
  bar: "Biểu đồ cột",
  doughnut: "Biểu đồ tỷ trọng",
  combined: "Biểu đồ kết hợp",
};

function cssVariable(name, fallback) {
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();

  return value || fallback;
}

function themeColors() {
  return {
    text: cssVariable("--text", "#161923"),
    muted: cssVariable("--muted", "#6d7280"),
    line: cssVariable("--line", "#e3e5eb"),
    surface: cssVariable("--surface", "#ffffff"),
    palette: [
      "#625bf6",
      "#22a06b",
      "#f59e0b",
      "#3b82f6",
      "#ec4899",
      "#14b8a6",
      "#8b5cf6",
      "#ef4444",
      "#84cc16",
      "#06b6d4",
    ],
  };
}

function toNumber(value) {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
}

function formatAxisValue(value) {
  const numeric = Number(value);

  if (!Number.isFinite(numeric)) {
    return String(value ?? "");
  }

  return new Intl.NumberFormat("vi-VN", {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(numeric);
}

function aggregateRows(rows, measure, valueFormat) {
  const values = rows
    .map((row) => toNumber(row[measure]))
    .filter((value) => value !== null);

  if (!values.length) return null;
  if (valueFormat === "percent") {
    return values.reduce((total, value) => total + value, 0) / values.length;
  }
  return values.reduce((total, value) => total + value, 0);
}

function columnMetadata(spec, column) {
  return spec.columnMetadata?.[column] || null;
}

function buildToolbox(colors) {
  return {
    show: true,
    right: 8,
    top: 4,
    feature: {
      saveAsImage: {
        title: "Tải ảnh",
        name: "analytics-chart",
        backgroundColor: colors.surface,
        pixelRatio: 2,
      },
      restore: {
        title: "Khôi phục",
      },
    },
    iconStyle: {
      borderColor: colors.muted,
    },
    emphasis: {
      iconStyle: {
        borderColor: colors.text,
      },
    },
  };
}

function buildCartesianOption(spec, colors) {
  const rawCategories = spec.isGroupedTimeSeries
    ? [...new Set(spec.rows.map((row) => String(row[spec.dimension] ?? "—")))]
    : spec.rows.map((row) => row[spec.dimension]);
  const categories = rawCategories.map((value) =>
    spec.isTimeSeries
      ? formatTimeDimensionValue(value, spec.dimension)
      : String(value ?? "—"),
  );

  const horizontal = spec.orientation === "horizontal";
  const percentOnly = spec.measures.every(
    (measure) => spec.valueFormats[measure] === "percent",
  );

  const categoryAxis = {
    type: "category",
    data: categories,
    inverse: horizontal,
    axisTick: {
      show: false,
    },
    axisLine: {
      lineStyle: {
        color: colors.line,
      },
    },
    axisLabel: {
      color: colors.muted,
      interval: 0,
      rotate: !horizontal && categories.length > 10 ? 32 : 0,
      width: horizontal ? 150 : 90,
      overflow: "truncate",
    },
  };

  const valueAxis = {
    type: "value",
    axisLine: {
      show: false,
    },
    axisTick: {
      show: false,
    },
    axisLabel: {
      color: colors.muted,
      formatter: percentOnly
        ? (value) => `${formatAxisValue(value)}%`
        : formatAxisValue,
    },
    splitLine: {
      lineStyle: {
        color: colors.line,
        type: "dashed",
      },
    },
  };

  const buildSeriesStyle = (name, index, data, measure) => ({
    name,
    type: spec.type,
    smooth: spec.type === "line" ? 0.18 : false,
    showSymbol: spec.type === "line" && categories.length <= 20,
    symbolSize: 7,
    barMaxWidth: 26,
    data,
    itemStyle: {
      color:
        colors.palette[
          (index + (spec.colorOffset || 0)) % colors.palette.length
        ],
      borderRadius:
        spec.type === "bar" ? (horizontal ? [0, 6, 6, 0] : [6, 6, 0, 0]) : 0,
    },
    lineStyle: {
      width: 3,
    },
    areaStyle: undefined,
    markLine:
      index === 0 &&
      (spec.valueFormats[measure] === "percent" ||
        /(diff|change|growth|chenh|tang_giam)/i.test(measure))
        ? {
            silent: true,
            symbol: "none",
            lineStyle: {
              color: colors.muted,
              type: "dashed",
              opacity: 0.7,
            },
            label: { show: false },
            data: [{ yAxis: 0 }],
          }
        : undefined,
    emphasis: {
      focus: "series",
    },
  });

  const series = spec.isGroupedTimeSeries
    ? spec.seriesValues.flatMap((seriesValue, seriesIndex) =>
        spec.measures.map((measure, measureIndex) =>
          buildSeriesStyle(
            spec.measures.length > 1
              ? `${seriesValue} · ${formatColumnLabel(
                  measure,
                  columnMetadata(spec, measure),
                )}`
              : seriesValue,
            seriesIndex * spec.measures.length + measureIndex,
            rawCategories.map((category) => {
              const matchingRows = spec.rows.filter(
                (candidate) =>
                  String(candidate[spec.dimension] ?? "—") === String(category) &&
                  String(candidate[spec.seriesDimension] ?? "—") === seriesValue,
              );
              return aggregateRows(
                matchingRows,
                measure,
                spec.valueFormats[measure],
              );
            }),
            measure,
          ),
        ),
      )
    : spec.measures.map((measure, index) =>
        buildSeriesStyle(
          formatColumnLabel(measure, columnMetadata(spec, measure)),
          index,
          spec.rows.map((row) => toNumber(row[measure])),
          measure,
        ),
      );

  const tooltipFormatter = (parameters) => {
    const items = Array.isArray(parameters) ? parameters : [parameters];

    const first = items[0];

    if (!first) {
      return "";
    }

    if (spec.isGroupedTimeSeries) {
      const category = rawCategories[first.dataIndex];
      const lines = [formatTimeDimensionValue(category, spec.dimension)];
      for (const item of items) {
        const measure = spec.measures[item.seriesIndex % spec.measures.length];
        const seriesName = spec.measures.length > 1
          ? String(item.seriesName).split(" · ")[0]
          : item.seriesName;
        const matchingRows = spec.rows.filter(
          (candidate) =>
            String(candidate[spec.dimension] ?? "—") === String(category) &&
            String(candidate[spec.seriesDimension] ?? "—") === seriesName,
        );
        const value = aggregateRows(
          matchingRows,
          measure,
          spec.valueFormats[measure],
        );
        if (value === null) continue;
        lines.push(
          `${spec.measures.length > 1 ? item.seriesName : seriesName}: ` +
            formatCellValue(value, measure, columnMetadata(spec, measure)),
        );
      }
      return lines.join("\n");
    }

    const row = spec.rows[first.dataIndex] || {};
    const lines = [String(row[spec.dimension] ?? "—")];

    for (const item of items) {
      const measure = spec.measures[item.seriesIndex];

      if (!measure) {
        continue;
      }

      lines.push(
        `${formatColumnLabel(measure)}: ` +
          formatCellValue(
            row[measure],
            measure,
            columnMetadata(spec, measure),
          ),
      );
    }

    return lines.join("\n");
  };

  // Với một số lượng vừa phải, hiển thị toàn bộ danh mục sẽ dễ đọc hơn.
  // Khi cần zoom, horizontal bar phải điều khiển trục danh mục Y; nếu để
  // ECharts tự chọn, nó sẽ gắn vào trục giá trị X và có thể lọc mất các bar.
  const needsZoom = categories.length > 20;

  const dataZoom = !needsZoom
    ? []
    : horizontal
      ? [
          {
            type: "inside",
            yAxisIndex: 0,
            start: 0,
            end: 55,
          },
          {
            type: "slider",
            yAxisIndex: 0,
            orient: "vertical",
            right: 8,
            top: 58,
            bottom: 28,
            width: 16,
            borderColor: colors.line,
            fillerColor: "rgba(98, 91, 246, 0.15)",
            textStyle: {
              color: colors.muted,
            },
          },
        ]
      : [
          {
            type: "inside",
            xAxisIndex: 0,
            start: 0,
            end: 60,
          },
          {
            type: "slider",
            xAxisIndex: 0,
            height: 18,
            bottom: 14,
            borderColor: colors.line,
            fillerColor: "rgba(98, 91, 246, 0.15)",
            textStyle: {
              color: colors.muted,
            },
          },
        ];

  return {
    color: colors.palette,
    animationDuration: 450,
    backgroundColor: "transparent",

    aria: {
      enabled: true,
      decal: {
        show: false,
      },
    },

    textStyle: {
      color: colors.text,
      fontFamily: "Inter, Segoe UI, sans-serif",
    },

    grid: {
      top: 54,
      left: 20,
      right: needsZoom && horizontal ? 54 : 24,
      bottom: needsZoom && !horizontal ? 70 : 30,
      containLabel: true,
    },

    legend: {
      show: spec.isGroupedTimeSeries || spec.measures.length > 1,
      type: "scroll",
      top: 8,
      left: 8,
      textStyle: {
        color: colors.muted,
      },
    },

    tooltip: {
      trigger: "axis",
      renderMode: "richText",
      confine: true,
      formatter: tooltipFormatter,
      backgroundColor: colors.surface,
      borderColor: colors.line,
      textStyle: {
        color: colors.text,
      },
    },

    toolbox: buildToolbox(colors),

    xAxis: horizontal ? valueAxis : categoryAxis,

    yAxis: horizontal ? categoryAxis : valueAxis,

    dataZoom,

    series,
  };
}

function buildDoughnutOption(spec, colors) {
  const measure = spec.measures[0];
  const compact = Boolean(spec.compact);

  const data = spec.rows.map((row) => ({
    name: String(row[spec.dimension] ?? "—"),
    value: toNumber(row[measure]),
  }));

  return {
    color: colors.palette,
    animationDuration: 450,
    backgroundColor: "transparent",

    aria: {
      enabled: true,
    },

    textStyle: {
      color: colors.text,
      fontFamily: "Inter, Segoe UI, sans-serif",
    },

    tooltip: {
      trigger: "item",
      renderMode: "richText",
      confine: true,
      formatter: (parameter) => {
        const row = spec.rows[parameter.dataIndex] || {};

        return [
          String(row[spec.dimension] ?? "—"),
          `${formatColumnLabel(measure)}: ` +
            formatCellValue(
              row[measure],
              measure,
              columnMetadata(spec, measure),
            ),
        ].join("\n");
      },
      backgroundColor: colors.surface,
      borderColor: colors.line,
      textStyle: {
        color: colors.text,
      },
    },

    legend: {
      type: "scroll",
      orient: compact ? "horizontal" : "vertical",
      left: compact ? "center" : 8,
      top: compact ? undefined : "middle",
      bottom: compact ? 4 : undefined,
      textStyle: {
        color: colors.muted,
      },
    },

    toolbox: buildToolbox(colors),

    series: [
      {
        name: formatColumnLabel(measure),
        type: "pie",
        radius: compact ? ["40%", "65%"] : ["48%", "72%"],
        center: compact ? ["50%", "43%"] : ["65%", "52%"],
        avoidLabelOverlap: true,

        itemStyle: {
          borderColor: colors.surface,
          borderWidth: 3,
          borderRadius: 6,
        },

        label: {
          show: !compact && data.length <= 8,
          color: colors.text,
          formatter: "{b}\n{d}%",
        },

        emphasis: {
          scale: true,
          scaleSize: 8,
        },

        data,
      },
    ],
  };
}

function initializeChart(container, spec) {
  if (!container.isConnected || !window.echarts) {
    return;
  }

  const colors = themeColors();

  const chart = window.echarts.init(container, null, {
    renderer: "canvas",
  });

  const option =
    spec.type === "doughnut"
      ? buildDoughnutOption(spec, colors)
      : buildCartesianOption(spec, colors);

  chart.setOption(option);

  const observer = new ResizeObserver(() => {
    chart.resize();
  });

  observer.observe(container);

  chartRegistry.set(container, {
    chart,
    observer,
  });
}

function renderDataChartCard(result, rowLimit) {
  const spec = buildChartSpec(result, { rowLimit });

  if (!spec || !window.echarts) {
    return null;
  }

  const card = document.createElement("section");
  card.className = "chart-card";

  const header = document.createElement("div");
  header.className = "chart-card-header";

  const title = document.createElement("strong");
  title.className = "chart-card-title";

  const measureGroups = [...spec.measures.reduce((groups, measure) => {
    const format = spec.valueFormats[measure] || "number";
    // Hai chỉ số tiền tệ (ví dụ doanh thu và chênh lệch) thường lệch nhau
    // nhiều bậc độ lớn. Tách chúng ra để đường nhỏ không bị ép sát trục 0.
    const groupKey = format === "currency_vnd"
      ? `${format}:${measure}`
      : format;
    if (!groups.has(groupKey)) groups.set(groupKey, []);
    groups.get(groupKey).push(measure);
    return groups;
  }, new Map()).entries()];
  const hasMixedUnits = measureGroups.length > 1;
  const isGroupedMonthlyReport =
    spec.isGroupedTimeSeries && spec.measures.length > 1;

  title.textContent = isGroupedMonthlyReport
    ? `${formatColumnLabel(
        spec.dimension,
        columnMetadata(spec, spec.dimension),
      )} theo ${formatColumnLabel(
        spec.seriesDimension,
        columnMetadata(spec, spec.seriesDimension),
      ).toLowerCase()}`
    : hasMixedUnits
    ? `${formatColumnLabel(
        spec.dimension,
        columnMetadata(spec, spec.dimension),
      )} · ${spec.measures.length} chỉ số`
    : spec.title;

  const type = document.createElement("span");
  type.className = "chart-type";
  type.textContent = isGroupedMonthlyReport
    ? `${spec.measures.length} biểu đồ`
    : CHART_LABELS[hasMixedUnits ? "combined" : spec.type] || "Biểu đồ";

  header.append(title, type);

  const layout = document.createElement("div");
  layout.className = "chart-layout";
  const renderPlans = [];

  const appendPanel = (labelText, panelSpec) => {
    const panel = document.createElement("div");
    panel.className = "chart-panel";

    if (labelText) {
      const label = document.createElement("div");
      label.className = "chart-panel-label";
      label.textContent = labelText;
      panel.append(label);
    }

    const container = document.createElement("div");
    container.className = "result-chart";
    const categoryCount = panelSpec.isGroupedTimeSeries
      ? new Set(panelSpec.rows.map((row) => row[panelSpec.dimension])).size
      : panelSpec.rows.length;
    const dynamicHeight = panelSpec.orientation === "horizontal"
      ? Math.min(560, Math.max(320, 150 + categoryCount * 25))
      : 380;
    container.style.height = `${dynamicHeight}px`;
    panel.append(container);
    layout.append(panel);
    renderPlans.push({ container, spec: panelSpec });
  };

  if (isGroupedMonthlyReport) {
    layout.classList.add("is-stacked-report");
    for (const measure of spec.measures) {
      const isDifference = /(diff|change|chenh|tang_giam)/i.test(measure);
      appendPanel(formatColumnLabel(measure), {
        ...spec,
        measures: [measure],
        type: isDifference && spec.valueFormats[measure] !== "percent"
          ? "bar"
          : "line",
        orientation: "vertical",
      });
    }
  } else if (hasMixedUnits) {
    layout.classList.add(measureGroups.length === 2
      ? "has-secondary"
      : "is-stacked-report");

    measureGroups.forEach(([, measures], index) => {
      const format = spec.valueFormats[measures[0]] || "number";
      const useDoughnut =
        format === "percent" &&
        !spec.isTimeSeries &&
        spec.isPercentageShare &&
        measures.length === 1;

      appendPanel(
        measures
          .map((measure) =>
            formatColumnLabel(measure, columnMetadata(spec, measure)),
          )
          .join(" · "),
        {
          ...spec,
          measures,
          type: useDoughnut
            ? "doughnut"
            : spec.type === "doughnut"
              ? "bar"
              : spec.type,
          orientation: useDoughnut ? "vertical" : spec.orientation,
          compact: useDoughnut,
          colorOffset: index * 2,
        },
      );
    });
  } else {
    appendPanel("", spec);
  }

  card.append(header, layout);

  requestAnimationFrame(() => {
    for (const plan of renderPlans) {
      initializeChart(plan.container, plan.spec);
    }
  });

  return card;
}

function disposeChartsWithin(root) {
  for (const [container, entry] of chartRegistry.entries()) {
    if (!root.contains(container)) continue;
    entry.observer.disconnect();
    if (!entry.chart.isDisposed()) entry.chart.dispose();
    chartRegistry.delete(container);
  }
}

export function renderDataChart(result) {
  const sourceRows = result?.data?.rows;
  if (!Array.isArray(sourceRows) || sourceRows.length < 2) return null;

  const resultForRows = (rows) => ({
    ...result,
    data: {
      ...result.data,
      rows,
    },
  });
  const initialRows = sourceRows.slice(0, 20);
  const card = renderDataChartCard(
    resultForRows(initialRows),
    initialRows.length,
  );
  if (!card) return null;

  card.updateRows = (rows) => {
    if (!Array.isArray(rows)) return;
    disposeChartsWithin(card);
    const replacement = renderDataChartCard(
      resultForRows(rows),
      rows.length,
    );
    if (!replacement) {
      card.hidden = true;
      return;
    }
    card.hidden = false;
    card.replaceChildren(...replacement.childNodes);
  };

  return card;
}

export function disposeAllCharts() {
  for (const { chart, observer } of chartRegistry.values()) {
    observer.disconnect();

    if (!chart.isDisposed()) {
      chart.dispose();
    }
  }

  chartRegistry.clear();
}
