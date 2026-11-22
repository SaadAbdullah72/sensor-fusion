import wellknown from "wellknown";

const MIN_OVERLAP = 0.5;

export function boundsFromWkt(wkt) {
  const g = wellknown.parse(wkt);
  if (!g || g.type !== "Polygon") return null;
  const coords = g.coordinates[0];
  const lats = coords.map((c) => c[1]);
  const lons = coords.map((c) => c[0]);
  return [
    [Math.min(...lats), Math.min(...lons)],
    [Math.max(...lats), Math.max(...lons)],
  ];
}

const area = ([[s, w], [n, e]]) => Math.max(0, n - s) * Math.max(0, e - w);

// Intersection area relative to the smaller footprint (1 = fully contained).
function overlap(a, b) {
  const s = Math.max(a[0][0], b[0][0]);
  const w = Math.max(a[0][1], b[0][1]);
  const n = Math.min(a[1][0], b[1][0]);
  const e = Math.min(a[1][1], b[1][1]);
  const inter = Math.max(0, n - s) * Math.max(0, e - w);
  const m = Math.min(area(a), area(b));
  return m > 0 ? inter / m : 0;
}

const withBounds = (observations, type) =>
  observations
    .filter((o) => o.sensor_type === type && o.preview_url)
    .map((o) => ({ o, b: boundsFromWkt(o.footprint_wkt) }))
    .filter((x) => x.b);

const fmt = (o) =>
  new Date(o.acquired_at).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });

const byTime = (a, b) => new Date(a.acquired_at) - new Date(b.acquired_at);

// Earliest vs latest observation of the same place and sensor.
function timePair(observations, type, label, kind) {
  const groups = [];
  for (const item of withBounds(observations, type)) {
    const group = groups.find((g) => overlap(g[0].b, item.b) >= MIN_OVERLAP);
    if (group) group.push(item);
    else groups.push([item]);
  }

  const best = groups
    .filter((g) => g.length >= 2)
    .sort((a, b) => b.length - a.length)[0];
  if (!best) return null;

  const sorted = best.map((x) => x.o).sort(byTime);
  const before = sorted[0];
  const after = sorted[sorted.length - 1];
  if (new Date(before.acquired_at).getTime() === new Date(after.acquired_at).getTime()) {
    return null;
  }

  return {
    label,
    sublabel: `${kind} · ${fmt(before)} vs ${fmt(after)}`,
    beforeId: before.observation_id,
    afterId: after.observation_id,
  };
}

// LiDAR vs the most recent optical scene that fully contains it.
function lidarVsOptical(observations) {
  const lidar = withBounds(observations, "lidar").sort((a, b) =>
    byTime(b.o, a.o)
  )[0];
  if (!lidar) return null;

  const optical = withBounds(observations, "optical_satellite")
    .filter((x) => overlap(lidar.b, x.b) >= 0.99)
    .sort((a, b) => byTime(b.o, a.o))[0];
  if (!optical) return null;

  return {
    label: "LiDAR",
    sublabel: `LiDAR vs Sentinel-2 · ${lidar.o.location_name || "same area"}`,
    beforeId: lidar.o.observation_id,
    afterId: optical.o.observation_id,
    fit: "before",
    cropAfterToBefore: true,
  };
}

export function buildComparisonPairs(observations) {
  return [
    timePair(observations, "optical_satellite", "Sentinel-2", "Optical"),
    timePair(observations, "sar_satellite", "Sentinel-1", "SAR"),
    timePair(observations, "radar", "NEXRAD", "Radar"),
    timePair(observations, "uav_optical", "UAV", "Same flight"),
    lidarVsOptical(observations),
  ].filter(Boolean);
}