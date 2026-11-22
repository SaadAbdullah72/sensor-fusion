// Set in frontend/.env (EXPO_PUBLIC_* values are inlined at build time).
export const API_BASE =
  process.env.EXPO_PUBLIC_API_URL || "http://localhost:8000";
export const GEOAI_BASE =
  process.env.EXPO_PUBLIC_GEOAI_URL || "http://localhost:8001";

// Demo area: Clearwater, FL (all five sensors overlap here).
export const FUSION_BBOX = {
  minLon: -82.872,
  minLat: 27.919,
  maxLon: -82.792,
  maxLat: 27.999,
};
export const DEFAULT_MAP_CENTER = [27.959, -82.832];