// theme.js

export const colors = {
  ink: "#12161C",             // deep slate — main chrome background
  surface: "#1B212B",         // panel background (sidebar, cards)
  surfaceRaised: "#232B38",   // hover/active state on surface
  border: "#2A3240",          // hairline dividers
  accent: "#E8A33D",          // signal amber — primary interactive accent
  textPrimary: "#EDEFF2",
  textSecondary: "#8A94A6",
  textMuted: "#5B6474",
  danger: "#E5484D",

  // Backward-compatible aliases.
  // These allow screens using the newer token names
  // to continue working without changing every screen.
  background: "#12161C",      // same value as `ink`
  text: "#EDEFF2",            // same value as `textPrimary`
};

// Sensor colors stay exactly as they are used by Map.web.js.
// Keeping them here allows every screen to use the same colors.
export const sensorColors = {
  optical_satellite: "#2196F3",
  sar_satellite: "#9C27B0",
  lidar: "#795548",
  radar: "#F44336",
  uav_optical: "#4CAF50",
};

export const spacing = {
  xs: 4,
  sm: 8,
  md: 16,
  lg: 24,
  xl: 32,
};

export const radius = {
  sm: 4,
  md: 8,
};

// Space Grotesk is loaded in App.js on web.
// Used only for display/header typography.
const displayFont =
  "'Space Grotesk', system-ui, sans-serif";

export const typography = {
  header: {
    fontSize: 18,
    fontWeight: "600",
    letterSpacing: 0.2,
    fontFamily: displayFont,
  },

  label: {
    fontSize: 13,
    fontWeight: "600",
    letterSpacing: 0.4,
    fontFamily: displayFont,
  },

  // Body text stays system sans.
  body: {
    fontSize: 14,
    fontWeight: "400",
  },

  // Caption text stays system sans.
  caption: {
    fontSize: 12,
    fontWeight: "400",
  },

  // Monospace-ish for coordinates/IDs/timestamps.
  // Tabular figures where supported.
  data: {
    fontSize: 13,
    fontFamily: "monospace",
  },

  // Backward-compatible alias.
  // Same styling as `header`.
  h2: {
    fontSize: 18,
    fontWeight: "600",
    letterSpacing: 0.2,
    fontFamily: displayFont,
  },
};

export function getSensorStatus(
  lastAcquiredAt
) {
  if (!lastAcquiredAt) {
    return {
      label: "No data",
      color: colors.textMuted,
    };
  }

  const ageDays =
    (Date.now() -
      new Date(
        lastAcquiredAt
      ).getTime()) /
    (1000 * 60 * 60 * 24);

  if (ageDays < 30) {
    return {
      label: "Active",
      color: "#4CAF50",
    };
  }

  return {
    label: `Stale · ${Math.round(ageDays)}d`,
    color: colors.textMuted,
  };
}
