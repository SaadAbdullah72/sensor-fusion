
import { API_BASE, GEOAI_BASE } from "../config";

export { API_BASE };

// ---------------------------------------------------------------------------
// Get all sensors
// ---------------------------------------------------------------------------

export async function getSensors() {
  const res = await fetch(`${API_BASE}/sensors`);

  if (!res.ok) {
    throw new Error(`Failed to fetch sensors: ${res.status}`);
  }

  return res.json();
}

// ---------------------------------------------------------------------------
// Get all observations
// ---------------------------------------------------------------------------

export async function getObservations() {
  const res = await fetch(`${API_BASE}/observations`);

  if (!res.ok) {
    throw new Error(
      `Failed to fetch observations: ${res.status}`
    );
  }

  return res.json();
}

// ---------------------------------------------------------------------------
// Get system statistics
// ---------------------------------------------------------------------------

export async function getStats() {
  const res = await fetch(`${API_BASE}/stats`);

  if (!res.ok) {
    throw new Error(
      `Failed to fetch stats: ${res.status}`
    );
  }

  return res.json();
}

// ---------------------------------------------------------------------------
// Get scheduler status
// ---------------------------------------------------------------------------

export async function getSchedulerStatus() {
  const res = await fetch(`${API_BASE}/scheduler/status`);

  if (!res.ok) {
    throw new Error(
      `Failed to fetch scheduler status: ${res.status}`
    );
  }

  return res.json();
}

// ---------------------------------------------------------------------------
// Get coverage
// ---------------------------------------------------------------------------

export async function getCoverage({
  minLon,
  minLat,
  maxLon,
  maxLat,
  start,
  end,
} = {}) {
  const params = new URLSearchParams();

  if (minLon !== undefined)
    params.set("min_lon", minLon);

  if (minLat !== undefined)
    params.set("min_lat", minLat);

  if (maxLon !== undefined)
    params.set("max_lon", maxLon);

  if (maxLat !== undefined)
    params.set("max_lat", maxLat);

  if (start)
    params.set("start", start);

  if (end)
    params.set("end", end);

  const res = await fetch(
    `${API_BASE}/observations/coverage?${params}`
  );

  if (!res.ok) {
    throw new Error(
      `Failed to fetch coverage: ${res.status}`
    );
  }

  return res.json();
}

// ---------------------------------------------------------------------------
// Get heatmap
// ---------------------------------------------------------------------------

export async function getHeatmap(layer, bbox, params = {}) {
  const query = new URLSearchParams({
    layer,
    min_lon: bbox.minLon,
    min_lat: bbox.minLat,
    max_lon: bbox.maxLon,
    max_lat: bbox.maxLat,
    ...params,
  });

  const res = await fetch(`${API_BASE}/heatmap?${query}`);

  if (!res.ok) {
    throw new Error(`Failed to fetch heatmap: ${res.status}`);
  }

  return res.json();
}

// ---------------------------------------------------------------------------
// Get detections
// ---------------------------------------------------------------------------

export async function getDetections(bbox, params = {}) {
  const query = new URLSearchParams({
    min_lon: bbox.minLon,
    min_lat: bbox.minLat,
    max_lon: bbox.maxLon,
    max_lat: bbox.maxLat,
    ...params,
  });

  const res = await fetch(`${API_BASE}/detections?${query}`);

  if (!res.ok) {
    throw new Error(`Failed to fetch detections: ${res.status}`);
  }

  return res.json();
}

// Get detection crop image URL
export const detectionCropUrl = (id) =>
  `${API_BASE}/detections/${id}/crop`;
// bounds = [[south, west], [north, east]]
export function opticalCropUrl(observationId, bounds) {
  const query = new URLSearchParams({
    min_lon: bounds[0][1],
    min_lat: bounds[0][0],
    max_lon: bounds[1][1],
    max_lat: bounds[1][0],
  });

  return `${API_BASE}/observations/${observationId}/crop?${query}`;
}
export function reportUrl(bbox) {
  const query = new URLSearchParams({
    min_lon: bbox.minLon,
    min_lat: bbox.minLat,
    max_lon: bbox.maxLon,
    max_lat: bbox.maxLat,
  });

  return `${API_BASE}/reports/area?${query}`;
}

// ---------------------------------------------------------------------------
// GeoAI (all calls share one helper so offline vs. error is detected once)
// ---------------------------------------------------------------------------

async function geoaiGet(path, params = {}) {
  let res;

  try {
    res = await fetch(
      `${GEOAI_BASE}${path}?${new URLSearchParams(params)}`
    );
  } catch {
    const err = new Error("GeoAI service is offline or unreachable.");
    err.offline = true;
    throw err;
  }

  if (!res.ok) {
    let detail;

    try {
      detail = (await res.json()).detail;
    } catch {}

    const err = new Error(
      typeof detail === "string"
        ? detail
        : `GeoAI request failed (${res.status})`
    );

    err.status = res.status;
    throw err;
  }

  return res.json();
}

const bboxParams = (b) => ({
  min_lon: b.minLon,
  min_lat: b.minLat,
  max_lon: b.maxLon,
  max_lat: b.maxLat,
});

export const getGeoAIAnalysis = (bbox, params = {}) =>
  geoaiGet("/analyze", {
    ...bboxParams(bbox),
    ...params,
  });

// Area comes from the place named in the question.
export const askGeoAI = (question, params = {}) =>
  geoaiGet("/ask", {
    question,
    ...params,
  });

export const getGlobalAlerts = (limit = 5) =>
  geoaiGet("/global-alerts", {
    limit,
  });

// ---------------------------------------------------------------------------
// SAR ships (Sentinel-1 detections with evidence)
// ---------------------------------------------------------------------------

export async function getSarScenes() {
  const res = await fetch(`${API_BASE}/sar-ships/scenes`);

  if (!res.ok) {
    throw new Error(`Failed to fetch SAR scenes: ${res.status}`);
  }

  return res.json();
}

export async function getSarShips(observationId) {
  const res = await fetch(
    `${API_BASE}/sar-ships?observation_id=${observationId}`
  );

  if (!res.ok) {
    throw new Error(`Failed to fetch SAR ships: ${res.status}`);
  }

  return res.json();
}


// SAR ship detection image chip (Sentinel-1 amplitude around one detection)
export const sarChipUrl = (id) => `${API_BASE}/sar-ships/${id}/chip`;


// ---------------------------------------------------------------------------
// LiDAR buildings (footprints with evaluation against OpenStreetMap)
// ---------------------------------------------------------------------------

export async function getLidarScenes() {
  const res = await fetch(`${API_BASE}/lidar-buildings/scenes`);

  if (!res.ok) {
    throw new Error(`Failed to fetch LiDAR scenes: ${res.status}`);
  }

  return res.json();
}

export async function getLidarBuildings(observationId, method) {
  const res = await fetch(
    `${API_BASE}/lidar-buildings?observation_id=${observationId}&method=${method}`
  );

  if (!res.ok) {
    throw new Error(`Failed to fetch LiDAR buildings: ${res.status}`);
  }

  return res.json();
}

export async function getLidarEvaluation(observationId) {
  const res = await fetch(
    `${API_BASE}/lidar-buildings/evaluation?observation_id=${observationId}`
  );

  if (!res.ok) {
    throw new Error(`Failed to fetch LiDAR evaluation: ${res.status}`);
  }

  return res.json();
}


// LiDAR building footprint image (hillshade + height above ground)
export const lidarChipUrl = (id) => `${API_BASE}/lidar-buildings/${id}/chip`;