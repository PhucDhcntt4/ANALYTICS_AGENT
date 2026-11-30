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
  const categories = spec.rows.map((row) =>
    spec.isTimeSeries
      ? formatTimeDimensionValue(row[spec.dimension], spec.dimension)
      : String(row[spec.dimension] ?? "—"),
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
      rotate: !horizontal && categories.length > 8 ? 28 : 0,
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

  const series = spec.measures.map((measure, index) => ({
    name: formatColumnLabel(measure),
    type: spec.type,
    smooth: spec.type === "line",
    showSymbol: spec.type === "line" && spec.rows.length <= 20,
    symbolSize: 7,
    barMaxWidth: 42,
    data: spec.rows.map((row) => toNumber(row[measure])),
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
    areaStyle:
      spec.type === "line"
        ? {
            opacity: 0.08,
          }
        : undefined,
    emphasis: {
      focus: "series",
    },
  }));

  const tooltipFormatter = (parameters) => {
    const items = Array.isArray(parameters) ? parameters : [parameters];

    const first = items[0];

    if (!first) {
      return "";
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
          formatCellValue(row[measure], measure),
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
      show: spec.measures.length > 1,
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
            formatCellValue(row[measure], measure),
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

export function renderDataChart(result) {
  const spec = buildChartSpec(result);

  if (!spec || !window.echarts) {
    return null;
  }

  const card = document.createElement("section");
  card.className = "chart-card";

  const header = document.createElement("div");
  header.className = "chart-card-header";

  const title = document.createElement("strong");
  title.className = "chart-card-title";

  const percentMeasures = spec.measures.filter(
    (measure) => spec.valueFormats[measure] === "percent",
  );
  const primaryMeasures = spec.measures.filter(
    (measure) => spec.valueFormats[measure] !== "percent",
  );
  const hasSecondaryPercentage =
    percentMeasures.length > 0 && primaryMeasures.length > 0;

  title.textContent = hasSecondaryPercentage
    ? `${formatColumnLabel(primaryMeasures[0])} và ${formatColumnLabel(
        percentMeasures[0],
      )}`
    : spec.title;

  const type = document.createElement("span");
  type.className = "chart-type";
  type.textContent =
    CHART_LABELS[hasSecondaryPercentage ? "combined" : spec.type] || "Biểu đồ";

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
    container.style.height = "380px";
    panel.append(container);
    layout.append(panel);
    renderPlans.push({ container, spec: panelSpec });
  };

  if (hasSecondaryPercentage) {
    layout.classList.add("has-secondary");

    appendPanel("Giá trị", {
      ...spec,
      measures: primaryMeasures,
      type: spec.type === "doughnut" ? "bar" : spec.type,
    });

    const useDoughnut =
      !spec.isTimeSeries &&
      spec.isPercentageShare &&
      percentMeasures.length === 1;

    appendPanel(useDoughnut ? "Cơ cấu tỷ trọng" : "Tỷ lệ phần trăm", {
      ...spec,
      measures: percentMeasures,
      type: useDoughnut ? "doughnut" : spec.isTimeSeries ? "line" : "bar",
      orientation: "vertical",
      compact: useDoughnut,
      colorOffset: 2,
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

export function disposeAllCharts() {
  for (const { chart, observer } of chartRegistry.values()) {
    observer.disconnect();

    if (!chart.isDisposed()) {
      chart.dispose();
    }
  }

  chartRegistry.clear();
}
