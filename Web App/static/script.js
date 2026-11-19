const maxRows = 100;
const maxPoints = 100;
const columns = ["id", "timestamp", "lat", "lon", "gps_qual", "num_sats", "hdop", "alt", "alt_units", "geo_sep", "geo_sep_units", "data_age", "ref_station_id"];
const fixes = {
    0: "No Fix",
    1: "Standalone",
    2: "DGPS",
    4: "RTK Fixed",
    5: "RTK Float",
    6: "Estimated"
};
const positions = [];
let lastId = null;
let origin = null;
let plotReady = false;
let plotBusy = false;
let plotDirty = false;
let pointerDown = false;
let interactionUntil = 0;
let fittedView = null;
let plotLayout;
let plotTraces;
let resizeObserver;

function number(value) {
    return value == null || value === "" ? NaN : Number(value);
}

function median(values) {
    const sorted = [...values].sort((a, b) => a - b);
    const middle = Math.floor(sorted.length / 2);
    return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

function filterPositions(points) {
    if (points.length < 8) return points;
    const keys = ["x", "y", "z"];
    const centers = keys.map(key => median(points.map(point => point[key])));
    const scales = keys.map((key, index) => {
        const deviations = points.map(point => Math.abs(point[key] - centers[index]));
        return Math.max(1.4826 * median(deviations), 0.05);
    });
    return points.filter(point =>
        keys.every((key, index) =>
            Math.abs(point[key] - centers[index]) <= 4.5 * scales[index]
        )
    );
}

function fitView(points) {
    const axes = ["x", "y", "z"].map(key => {
        const values = points.map(point => point[key]);
        const min = Math.min(...values);
        const max = Math.max(...values);
        return { min, max, center: (min + max) / 2, span: max - min };
    });
    const half = Math.max(...axes.map(axis => axis.span), 0.5) * 0.7;
    const outside = fittedView && axes.some((axis, index) =>
        axis.min < fittedView.center[index] - fittedView.half * 0.9 ||
        axis.max > fittedView.center[index] + fittedView.half * 0.9
    );
    if (!fittedView || outside || half < fittedView.half * 0.6) {
        fittedView = { center: axes.map(axis => axis.center), half };
    }
    return fittedView.center.map(center => [
        center - fittedView.half,
        center + fittedView.half
    ]);
}

async function initPlot() {
    const graph = document.getElementById("coord-plot");
    if (!graph || typeof Plotly === "undefined") return;
    const axis = {
        autorange: false,
        range: [-0.5, 0.5],
        showline: true,
        linecolor: "#004b38",
        linewidth: 2,
        gridcolor: "#aab8b1",
        zerolinecolor: "#578b76",
        showbackground: false
    };
    plotLayout = {
        autosize: true,
        uirevision: "keep-camera",
        scene: {
            uirevision: "keep-camera",
            aspectmode: "cube",
            camera: { eye: { x: -1.57, y: 1.36, z: 0.58 } },
            xaxis: { ...axis, title: { text: "East (m)" } },
            yaxis: { ...axis, title: { text: "North (m)" } },
            zaxis: { ...axis, title: { text: "Relative Height (m)" } },
            bgcolor: "#C8C8C8"
        },
        paper_bgcolor: "#C8C8C8",
        font: { color: "#004b38", family: "Arial, sans-serif" },
        margin: { l: 0, r: 0, t: 0, b: 0 },
        showlegend: false
    };
    plotTraces = [{
        type: "surface",
        x: [-0.5, 0.5],
        y: [-0.5, 0.5],
        z: [[-0.5, -0.5], [-0.5, -0.5]],
        colorscale: [[0, "#004b38"], [1, "#004b38"]],
        opacity: 0.15,
        showscale: false,
        hoverinfo: "skip"
    }, {
        type: "cone",
        x: [],
        y: [],
        z: [],
        u: [],
        v: [],
        w: [],
        sizemode: "absolute",
        sizeref: 0.1,
        anchor: "tail",
        colorscale: [[0, "#004b38"], [1, "#004b38"]],
        showscale: false,
        hoverinfo: "skip"
    }, {
        type: "scatter3d",
        mode: "lines+markers",
        x: [],
        y: [],
        z: [],
        line: { color: "#578b76", width: 3 },
        marker: { color: "#004b38", size: 4 },
        hovertemplate: "East: %{x:.3f} m<br>North: %{y:.3f} m<br>Height: %{z:.3f} m<extra></extra>",
        showlegend: false
    }];
    await Plotly.newPlot(graph, plotTraces, plotLayout, {
        responsive: true,
        displaylogo: false
    });
    plotReady = true;
    graph.addEventListener("pointerdown", function () {
        pointerDown = true;
    });
    const release = function () {
        if (!pointerDown) return;
        pointerDown = false;
        interactionUntil = Date.now() + 600;
    };
    window.addEventListener("pointerup", release);
    window.addEventListener("pointercancel", release);
    window.addEventListener("blur", release);
    graph.addEventListener("wheel", function () {
        interactionUntil = Date.now() + 600;
    }, { passive: true });
    graph.on("plotly_relayouting", function () {
        if (!plotBusy) interactionUntil = Date.now() + 600;
    });
    graph.on("plotly_relayout", function (event) {
        if (event["scene.camera"]) {
            plotLayout.scene.camera = event["scene.camera"];
        }
    });
    let previousWidth = graph.clientWidth;
    let previousHeight = graph.clientHeight;
    resizeObserver = new ResizeObserver(() => {
        const width = graph.clientWidth;
        const height = graph.clientHeight;
        if (width && height && (width !== previousWidth || height !== previousHeight)) {
            previousWidth = width;
            previousHeight = height;
            Plotly.Plots.resize(graph);
        }
    });
    resizeObserver.observe(graph);
    setInterval(function () {
        updatePlot().catch(console.error);
    }, 250);
}

function addPositions(rows) {
    for (const row of rows) {
        const lat = number(row.lat);
        const lon = number(row.lon);
        const alt = number(row.alt);
        if (![lat, lon, alt].every(Number.isFinite)) continue;
        if (!(Number(row.gps_qual) > 0)) continue;
        if (!origin) origin = { lat, lon, alt };
        const radians = Math.PI / 180;
        positions.push({
            x: (lon - origin.lon) * radians * 6378137 * Math.cos(origin.lat * radians),
            y: (lat - origin.lat) * radians * 6378137,
            z: alt - origin.alt,
            u: number(row.u),
            v: number(row.v),
            w: number(row.w)
        });
        plotDirty = true;
    }
    positions.splice(0, Math.max(0, positions.length - maxPoints));
}

async function updatePlot() {
    if (!plotReady || plotBusy || !plotDirty || pointerDown || Date.now() < interactionUntil) return;
    const points = filterPositions(positions);
    if (!points.length) return;
    const [xr, yr, zr] = fitView(points);
    const arrows = points.filter(point =>
        [point.u, point.v, point.w].every(Number.isFinite) &&
        Math.hypot(point.u, point.v, point.w) > 0
    ).map(point => {
        const magnitude = Math.hypot(point.u, point.v, point.w);
        return {
            ...point,
            u: point.u / magnitude,
            v: point.v / magnitude,
            w: point.w / magnitude
        };
    });
    plotTraces = [{
        ...plotTraces[0],
        x: xr,
        y: yr,
        z: [[zr[0], zr[0]], [zr[0], zr[0]]]
    }, {
        ...plotTraces[1],
        x: arrows.map(point => point.x),
        y: arrows.map(point => point.y),
        z: arrows.map(point => point.z),
        u: arrows.map(point => point.u),
        v: arrows.map(point => point.v),
        w: arrows.map(point => point.w),
        sizeref: fittedView.half * 0.18
    }, {
        ...plotTraces[2],
        x: points.map(point => point.x),
        y: points.map(point => point.y),
        z: points.map(point => point.z)
    }];
    plotLayout = {
        ...plotLayout,
        scene: {
            ...plotLayout.scene,
            xaxis: { ...plotLayout.scene.xaxis, range: xr },
            yaxis: { ...plotLayout.scene.yaxis, range: yr },
            zaxis: { ...plotLayout.scene.zaxis, range: zr }
        }
    };
    plotBusy = true;
    plotDirty = false;
    try {
        await Plotly.react("coord-plot", plotTraces, plotLayout, {
            responsive: true,
            displaylogo: false
        });
    } catch (error) {
        plotDirty = true;
        throw error;
    } finally {
        plotBusy = false;
    }
}

function updateStatus(row) {
    $("#gnss-fix").text(fixes[row.gps_qual] ?? "Unknown");
    $("#gnss-lat").text(Number.isFinite(number(row.lat)) ? `${number(row.lat).toFixed(8)}°` : "—");
    $("#gnss-lon").text(Number.isFinite(number(row.lon)) ? `${number(row.lon).toFixed(8)}°` : "—");
    $("#gnss-alt").text(row.alt == null ? "—" : `${row.alt} ${row.alt_units ?? "m"}`);
    $("#gnss-sats").text(row.num_sats ?? "—");
    $("#gnss-hdop").text(row.hdop ?? "—");
    $("#gnss-correction-age").text(Number.isFinite(number(row.data_age)) ? `${row.data_age} s` : "—");
}

function updateTable(rows) {
    const tbody = $("#gnss-rows");
    if (!tbody.length) return;
    for (const row of rows) {
        const tr = $("<tr>");
        for (const key of columns) {
            $("<td>").text(row[key] ?? "—").appendTo(tr);
        }
        tbody.prepend(tr);
    }
    tbody.children("tr").slice(maxRows).remove();
}

async function updateGNSS() {
    try {
        const params = { limit: maxRows };
        if (lastId !== null) params.after = lastId;
        const rows = await $.getJSON("/api/gnss", params);
        if (!Array.isArray(rows)) throw new Error("Expected GNSS rows");
        if (rows.length) {
            const latest = rows[rows.length - 1];
            updateStatus(latest);
            updateTable(rows);
            addPositions(rows);
            lastId = latest.id;
        }
    } catch (error) {
        console.error("GNSS request failed:", error);
    } finally {
        setTimeout(updateGNSS, 1000);
    }
}

$(function () {
    initPlot().catch(console.error);
    updateGNSS();
});