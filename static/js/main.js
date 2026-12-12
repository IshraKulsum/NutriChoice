/**
 * NutriCare shared client-side helpers:
 * - Responsive navigation menu
 * - Non-diagnostic SVG growth chart renderer
 * - Interactive food-safety & hydration learning helpers
 */

(function () {
  "use strict";

  // 1. Mobile navigation toggle
  const navToggle = document.getElementById("nav-toggle");
  const primaryNav = document.getElementById("primary-nav");
  if (navToggle && primaryNav) {
    navToggle.addEventListener("click", () => {
      const isOpen = primaryNav.classList.toggle("open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
    });
  }

  // 1b. Delegated print buttons, confirmation forms, and double-submit guard
  document.addEventListener("click", (event) => {
    const printBtn = event.target.closest("[data-print-page]");
    if (printBtn) {
      event.preventDefault();
      window.print();
    }
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;

    const confirmMsg = form.getAttribute("data-confirm");
    if (confirmMsg && !window.confirm(confirmMsg)) {
      event.preventDefault();
      return;
    }

    // Prevent accidental rapid double-POST on non-AJAX forms
    if ((form.method || "").toLowerCase() === "post" && !form.hasAttribute("data-no-submit-lock")) {
      const submitBtn = form.querySelector('button[type="submit"]:not([disabled])');
      if (submitBtn) {
        submitBtn.dataset.originalLabel = submitBtn.textContent;
        window.setTimeout(() => {
          submitBtn.disabled = true;
          submitBtn.setAttribute("aria-disabled", "true");
        }, 0);
      }
    }
  });

  function escapeSvgText(text) {
    return String(text || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // 2. Non-diagnostic SVG Growth Chart Renderer
  function renderLineChart(containerId, records, field, unit, strokeColor, fillTint) {
    const host = document.getElementById(containerId);
    const detailsHost = document.getElementById(`${containerId}-details`);
    if (!host) return;

    if (!Array.isArray(records) || records.length === 0) {
      host.innerHTML =
        '<div class="empty-state"><p style="margin:0;">No measurements available for this selection yet. Add a dated height and weight entry above.</p></div>';
      if (detailsHost) detailsHost.innerHTML = "";
      return;
    }

    // Sort oldest -> newest chronologically for accurate left-to-right trend
    const sorted = [...records].sort((a, b) => a.date.localeCompare(b.date));
    const values = sorted.map((r) => Number(r[field]));
    const minRaw = Math.min(...values);
    const maxRaw = Math.max(...values);
    const padSpan = maxRaw === minRaw ? Math.max(1, maxRaw * 0.1) : (maxRaw - minRaw) * 0.2;
    const minVal = Math.max(0, minRaw - padSpan);
    const maxVal = maxRaw + padSpan;

    const width = 560;
    const height = 246;
    const padLeft = 56;
    const padRight = 46;
    const padTop = 28;
    const padBottom = 48;
    const plotW = width - padLeft - padRight;
    const plotH = height - padTop - padBottom;

    const timestamps = sorted.map((item) => Date.parse(`${item.date}T00:00:00Z`));
    const allValidDates = timestamps.every((ts) => Number.isFinite(ts));
    const minTime = allValidDates ? Math.min(...timestamps) : 0;
    const maxTime = allValidDates ? Math.max(...timestamps) : 0;
    const spanTime = maxTime - minTime;

    const mapX = (index) => {
      if (sorted.length === 1) return padLeft + plotW / 2;
      if (allValidDates && spanTime > 0) {
        return padLeft + ((timestamps[index] - minTime) / spanTime) * plotW;
      }
      return padLeft + (index / (sorted.length - 1)) * plotW;
    };

    const mapY = (val) => {
      const ratio = (val - minVal) / (maxVal - minVal || 1);
      return padTop + plotH - ratio * plotH;
    };

    const points = sorted.map((item, idx) => ({
      x: mapX(idx),
      y: mapY(Number(item[field])),
      val: Number(item[field]).toFixed(1),
      date: item.date,
      child: item.child_name || "",
    }));

    // Y-axis guide ticks (4 levels)
    let gridLines = "";
    for (let i = 0; i <= 3; i += 1) {
      const tickVal = minVal + ((maxVal - minVal) * i) / 3;
      const y = mapY(tickVal).toFixed(1);
      gridLines += `
        <line x1="${padLeft}" y1="${y}" x2="${width - padRight}" y2="${y}" stroke="#E3EAE5" stroke-dasharray="4 4" />
        <text x="${padLeft - 8}" y="${Number(y) + 4}" text-anchor="end" font-size="11" fill="#4B5C57" font-family="Inter, sans-serif">${tickVal.toFixed(1)}</text>
      `;
    }

    let pathSvg = "";
    if (points.length >= 2) {
      const lineCoords = points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
      const areaCoords = `${points[0].x.toFixed(1)},${(padTop + plotH).toFixed(1)} ${lineCoords} ${points[points.length - 1].x.toFixed(1)},${(padTop + plotH).toFixed(1)}`;
      pathSvg = `
        <polygon points="${areaCoords}" fill="${fillTint}" opacity="0.55" />
        <polyline points="${lineCoords}" fill="none" stroke="${strokeColor}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
      `;
    }

    let lastDateLabelX = -Infinity;
    let lastValLabelX = -Infinity;
    let lastValLabelY = -Infinity;
    const dotsSvg = points
      .map((p, idx) => {
        const isFirst = idx === 0;
        const isLast = idx === points.length - 1;
        let showDate = false;
        if (isFirst || (isLast && p.x - lastDateLabelX >= 68)) {
          showDate = true;
        } else if (!isLast && p.x - lastDateLabelX >= 74 && points[points.length - 1].x - p.x >= 72) {
          showDate = true;
        }
        if (showDate) {
          lastDateLabelX = p.x;
        }
        const dateTag = showDate
          ? `<text x="${p.x.toFixed(1)}" y="${height - 14}" text-anchor="middle" font-size="10.5" fill="#4B5C57" font-family="Inter, sans-serif">${escapeSvgText(p.date)}</text>`
          : "";

        let valLabelY = p.y - 11;
        if (Math.abs(p.x - lastValLabelX) < 58 && Math.abs(valLabelY - lastValLabelY) < 20) {
          valLabelY = Math.min(padTop + plotH - 6, p.y + 18);
        }
        lastValLabelX = p.x;
        lastValLabelY = valLabelY;

        return `
          <g class="chart-point">
            <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="5.5" fill="#FFFFFF" stroke="${strokeColor}" stroke-width="3">
              <title>${escapeSvgText(p.date)}: ${escapeSvgText(p.val)} ${escapeSvgText(unit)}</title>
            </circle>
            <text x="${p.x.toFixed(1)}" y="${valLabelY.toFixed(1)}" text-anchor="middle" font-size="11" font-weight="700" fill="#34433F" font-family="Inter, sans-serif">${escapeSvgText(p.val)} ${escapeSvgText(unit)}</text>
            ${dateTag}
          </g>
        `;
      })
      .join("");

    const singleNote =
      points.length === 1
        ? '<p class="field-hint" style="margin-top:8px;">One dated measurement recorded so far. Add another measurement on a later date to view a connecting line.</p>'
        : "";

    const summaryDesc = points.map((p) => `${p.date}: ${p.val} ${unit}`).join("; ");

    host.innerHTML = `
      <svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="Recorded ${escapeSvgText(field)} in ${escapeSvgText(unit)} over time">
        <desc>${escapeSvgText(summaryDesc)}</desc>
        ${gridLines}
        <line x1="${padLeft}" y1="${padTop + plotH}" x2="${width - padRight}" y2="${padTop + plotH}" stroke="#C9D6CE" />
        ${pathSvg}
        ${dotsSvg}
      </svg>
      ${singleNote}
    `;

    if (detailsHost) {
      detailsHost.innerHTML = "";
      const detailsEl = document.createElement("details");
      const summaryEl = document.createElement("summary");
      summaryEl.textContent = `Accessible ${field} table (${points.length} reading${points.length === 1 ? "" : "s"})`;
      const listEl = document.createElement("ul");
      points.forEach((p) => {
        const li = document.createElement("li");
        li.textContent = `${p.date}: ${p.val} ${unit}`;
        listEl.appendChild(li);
      });
      detailsEl.appendChild(summaryEl);
      detailsEl.appendChild(listEl);
      detailsHost.appendChild(detailsEl);
    }
  }

  const growthDataEl = document.getElementById("growth-chart-data");
  if (growthDataEl) {
    let allRecords = [];
    try {
      allRecords = JSON.parse(growthDataEl.textContent || "[]");
    } catch (e) {
      allRecords = [];
    }

    const filterSelect = document.getElementById("chart-child-filter");
    const updateCharts = () => {
      const selectedId = filterSelect ? filterSelect.value : "";
      const filtered = selectedId
        ? allRecords.filter((item) => String(item.child_id) === String(selectedId))
        : [];
      const chartSummary = document.getElementById("chart-child-summary");

      if (filterSelect && !selectedId) {
        const msg =
          '<div class="empty-state"><p style="margin:0;">Select a registered child above to visualize their dated height and weight measurements over time.</p></div>';
        const hBox = document.getElementById("height-chart");
        const wBox = document.getElementById("weight-chart");
        const hDetails = document.getElementById("height-chart-details");
        const wDetails = document.getElementById("weight-chart-details");
        if (hBox) hBox.innerHTML = msg;
        if (wBox) wBox.innerHTML = msg;
        if (hDetails) hDetails.innerHTML = "";
        if (wDetails) wDetails.innerHTML = "";
        if (chartSummary) chartSummary.textContent = "Choose a child profile to display their personal measurement chart.";
        return;
      }

      if (chartSummary && filtered.length > 0) {
        chartSummary.textContent = `Showing ${filtered.length} recorded measurement(s) for ${filtered[0].child_name}. Units: height in cm, weight in kg.`;
      } else if (chartSummary) {
        chartSummary.textContent = "No measurements recorded for this child yet.";
      }

      renderLineChart("height-chart", filtered, "height", "cm", "#356E64", "#DDF3E4");
      renderLineChart("weight-chart", filtered, "weight", "kg", "#D87355", "#FFE5D6");
    };

    if (filterSelect) {
      filterSelect.addEventListener("change", updateCharts);
    }
    updateCharts();
  }

  // Inline child detail page charts
  const singleChildChartDataEl = document.getElementById("single-child-chart-data");
  if (singleChildChartDataEl) {
    try {
      const childRecords = JSON.parse(singleChildChartDataEl.textContent || "[]");
      renderLineChart("child-height-chart", childRecords, "height", "cm", "#356E64", "#DDF3E4");
      renderLineChart("child-weight-chart", childRecords, "weight", "kg", "#D87355", "#FFE5D6");
    } catch (e) {
      // Ignore malformed JSON gracefully
    }
  }

  // Growth Support Workspace charts (height, weight & multi-indicator WHO Z-score trajectory)
  const gsAnthroEl = document.getElementById("gs-anthro-data");
  if (gsAnthroEl) {
    try {
      const gsRecords = JSON.parse(gsAnthroEl.textContent || "[]");
      renderLineChart("gs-height-chart", gsRecords, "height", "cm", "#356E64", "#DDF3E4");
      renderLineChart("gs-weight-chart", gsRecords, "weight", "kg", "#D87355", "#FFE5D6");
    } catch (e) {
      // Ignore malformed JSON gracefully
    }
  }

  const gsZEl = document.getElementById("gs-zscore-data");
  if (gsZEl) {
    const zHost = document.getElementById("gs-zscore-chart");
    const zDetails = document.getElementById("gs-zscore-chart-details");
    try {
      const zRows = JSON.parse(gsZEl.textContent || "[]");
      if (zHost && Array.isArray(zRows) && zRows.length > 0) {
        const sorted = [...zRows].sort((a, b) => a.date.localeCompare(b.date));
        const width = 640;
        const height = 240;
        const padLeft = 50;
        const padRight = 28;
        const padTop = 26;
        const padBottom = 46;
        const plotW = width - padLeft - padRight;
        const plotH = height - padTop - padBottom;
        const minZ = -4.5;
        const maxZ = 3.5;

        const ts = sorted.map((item) => Date.parse(`${item.date}T00:00:00Z`));
        const validDates = ts.every((t) => Number.isFinite(t));
        const minT = validDates ? Math.min(...ts) : 0;
        const maxT = validDates ? Math.max(...ts) : 0;
        const spanT = maxT - minT;

        const mapX = (idx) => {
          if (sorted.length === 1) return padLeft + plotW / 2;
          if (validDates && spanT > 0) return padLeft + ((ts[idx] - minT) / spanT) * plotW;
          return padLeft + (idx / (sorted.length - 1)) * plotW;
        };
        const mapY = (zVal) => {
          const clamped = Math.max(minZ, Math.min(maxZ, Number(zVal)));
          return padTop + plotH - ((clamped - minZ) / (maxZ - minZ)) * plotH;
        };

        let guides = "";
        [-3, -2, 0, 2].forEach((level) => {
          const y = mapY(level).toFixed(1);
          const stroke = level === -3 ? "#C45740" : level === -2 ? "#D8893A" : "#C9D6CE";
          const dash = level === 0 ? "" : 'stroke-dasharray="4 4"';
          guides += `
            <line x1="${padLeft}" y1="${y}" x2="${width - padRight}" y2="${y}" stroke="${stroke}" ${dash} />
            <text x="${padLeft - 8}" y="${Number(y) + 4}" text-anchor="end" font-size="11" fill="#4B5C57" font-family="Inter, sans-serif">${level > 0 ? `+${level}` : level} SD</text>
          `;
        });

        const seriesDefs = [
          { key: "waz", label: "WAZ", color: "#356E64" },
          { key: "haz", label: "HAZ/LAZ", color: "#5D5292" },
          { key: "whz", label: "WHZ/WLZ", color: "#D87355" },
        ];
        let seriesSvg = "";
        seriesDefs.forEach((s) => {
          const pts = [];
          sorted.forEach((row, idx) => {
            if (row[s.key] !== null && row[s.key] !== undefined) {
              pts.push({ x: mapX(idx), y: mapY(row[s.key]), val: Number(row[s.key]).toFixed(2), date: row.date });
            }
          });
          if (pts.length >= 2) {
            const coords = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
            seriesSvg += `<polyline points="${coords}" fill="none" stroke="${s.color}" stroke-width="2.5" />`;
          }
          pts.forEach((p) => {
            seriesSvg += `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="4.5" fill="#FFFFFF" stroke="${s.color}" stroke-width="2.5"><title>${escapeSvgText(s.label)} on ${escapeSvgText(p.date)}: ${escapeSvgText(p.val)} SD</title></circle>`;
          });
        });

        let lastDX = -Infinity;
        let dateTags = "";
        sorted.forEach((row, idx) => {
          const x = mapX(idx);
          if (idx === 0 || idx === sorted.length - 1 || x - lastDX >= 76) {
            lastDX = x;
            dateTags += `<text x="${x.toFixed(1)}" y="${height - 14}" text-anchor="middle" font-size="10.5" fill="#4B5C57" font-family="Inter, sans-serif">${escapeSvgText(row.date)}</text>`;
          }
        });

        zHost.innerHTML = `
          <svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="WHO Z-score trend chart">
            ${guides}
            ${seriesSvg}
            ${dateTags}
          </svg>
          <div style="display:flex;gap:14px;flex-wrap:wrap;font-size:0.8rem;margin-top:8px;">
            <span style="color:#356E64;font-weight:700;">● WAZ (Weight-for-Age)</span>
            <span style="color:#5D5292;font-weight:700;">● HAZ/LAZ (Length/Height-for-Age)</span>
            <span style="color:#D87355;font-weight:700;">● WHZ/WLZ (Weight-for-Length/Height)</span>
          </div>
        `;

        if (zDetails) {
          zDetails.innerHTML = "";
          const det = document.createElement("details");
          const sum = document.createElement("summary");
          sum.textContent = `Accessible WHO Z-score readings (${sorted.length} visit${sorted.length === 1 ? "" : "s"})`;
          const ul = document.createElement("ul");
          sorted.forEach((r) => {
            const li = document.createElement("li");
            li.textContent = `${r.date}: WAZ=${r.waz ?? "—"}, HAZ=${r.haz ?? "—"}, WHZ=${r.whz ?? "—"}`;
            ul.appendChild(li);
          });
          det.appendChild(sum);
          det.appendChild(ul);
          zDetails.appendChild(det);
        }
      }
    } catch (e) {
      // Ignore malformed JSON gracefully
    }
  }

  // Growth Support form guards: allergy unknown/none sync & MUAC age notice
  const allergySel = document.getElementById("allergy_status");
  const allergenBoxes = document.querySelectorAll('input[name="known_allergens"]');
  if (allergySel && allergenBoxes.length > 0) {
    const syncAllergenCheckboxes = () => {
      const isNoneKnown = allergySel.value === "none_known";
      allergenBoxes.forEach((cb) => {
        if (isNoneKnown) cb.checked = false;
        cb.disabled = isNoneKnown;
      });
    };
    allergySel.addEventListener("change", syncAllergenCheckboxes);
    allergenBoxes.forEach((cb) => {
      cb.addEventListener("change", () => {
        if (cb.checked && allergySel.value !== "has_allergies") {
          allergySel.value = "has_allergies";
        }
      });
    });
    syncAllergenCheckboxes();
  }

  // 3. Interactive Hydration Cup Visual Tracker (/hydration)
  const cupButtons = document.querySelectorAll("[data-water-cup]");
  const cupCounter = document.getElementById("water-cup-count");
  const cupReset = document.getElementById("water-cup-reset");
  if (cupButtons.length > 0 && cupCounter) {
    const refreshCupCount = () => {
      const filled = document.querySelectorAll("[data-water-cup].filled").length;
      cupCounter.textContent = `${filled} of ${cupButtons.length} educational cups tapped`;
    };
    cupButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const isFilled = btn.classList.toggle("filled");
        btn.setAttribute("aria-pressed", String(isFilled));
        refreshCupCount();
      });
    });
    if (cupReset) {
      cupReset.addEventListener("click", () => {
        cupButtons.forEach((btn) => {
          btn.classList.remove("filled");
          btn.setAttribute("aria-pressed", "false");
        });
        refreshCupCount();
      });
    }
  }

  // 4. Interactive Handwashing 5-Step Checklist (/food-safety)
  const handSteps = document.querySelectorAll("[data-hand-step]");
  const handProgress = document.getElementById("handwash-progress");
  if (handSteps.length > 0 && handProgress) {
    const updateHandProgress = () => {
      const checked = document.querySelectorAll("[data-hand-step]:checked").length;
      handProgress.textContent =
        checked === handSteps.length
          ? "All 5 clean-hand steps checked! Great hygiene habit."
          : `${checked} of ${handSteps.length} clean-hand steps checked`;
    };
    handSteps.forEach((cb) => cb.addEventListener("change", updateHandProgress));
  }
})();
