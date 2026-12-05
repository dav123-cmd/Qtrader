window.QTCharts = (function () {
  const GREEN = "#26a69a";
  const RED = "#ef5350";
  const BLUE = "#2f6bff";

  Chart.defaults.color = "#7d8aa8";
  Chart.defaults.borderColor = "#1f2a44";
  Chart.defaults.font.family = "system-ui, -apple-system, 'Segoe UI', sans-serif";

  const registry = {};

  function reset(canvasId) {
    if (registry[canvasId]) {
      registry[canvasId].destroy();
      delete registry[canvasId];
    }
  }

  function line(canvasId, labels, values, label) {
    reset(canvasId);
    const ctx = document.getElementById(canvasId).getContext("2d");
    registry[canvasId] = new Chart(ctx, {
      type: "line",
      data: {
        labels: labels,
        datasets: [{
          label: label,
          data: values,
          borderColor: BLUE,
          backgroundColor: "rgba(47,107,255,0.12)",
          fill: true,
          tension: 0.25,
          pointRadius: 0,
          pointHoverRadius: 4,
          borderWidth: 2,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { maxTicksLimit: 8 }, grid: { display: false } },
          y: { grid: { color: "#1f2a44" } },
        },
      },
    });
    return registry[canvasId];
  }

  function bar(canvasId, labels, values, label) {
    reset(canvasId);
    const ctx = document.getElementById(canvasId).getContext("2d");
    registry[canvasId] = new Chart(ctx, {
      type: "bar",
      data: {
        labels: labels,
        datasets: [{
          label: label,
          data: values,
          backgroundColor: values.map((v) => (v >= 0 ? GREEN : RED)),
          borderRadius: 4,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { display: false } },
          y: { grid: { color: "#1f2a44" } },
        },
      },
    });
    return registry[canvasId];
  }

  return { line: line, bar: bar , clear: reset };
})();