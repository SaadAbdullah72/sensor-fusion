
import React, { useEffect, useMemo, useState } from "react";
import {
  View,
  Text,
  ActivityIndicator,
  StyleSheet,
  Pressable,
} from "react-native";
import { getObservations, API_BASE, opticalCropUrl } from "../api/client";
import CompareMap from "../components/CompareMap";
import { colors, spacing, typography } from "../theme";
import { buildComparisonPairs, boundsFromWkt } from "../utils/comparePairs";

export default function CompareScreen() {
  const [observations, setObservations] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const pairs = useMemo(
    () => buildComparisonPairs(observations),
    [observations]
  );

  const [selectedLabel, setSelectedLabel] = useState(null);

  // "true_color" or "ndvi"
  const [bandMode, setBandMode] = useState("true_color");

  useEffect(() => {
    getObservations()
      .then(setObservations)
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator
          size="large"
          color={colors.accent}
        />
      </View>
    );
  }

  if (error) {
    return (
      <View style={styles.center}>
        <Text style={styles.error}>{error}</Text>
      </View>
    );
  }

  const selectedPair =
    pairs.find((p) => p.label === selectedLabel) || pairs[0];

  if (!selectedPair) {
    return (
      <View style={styles.center}>
        <Text style={styles.error}>
          No comparable observation pairs yet.
        </Text>
      </View>
    );
  }

  const before = observations.find(
    (o) => o.observation_id === selectedPair.beforeId
  );

  const after = observations.find(
    (o) => o.observation_id === selectedPair.afterId
  );

  /*
   * Build the preview URL depending on the selected band mode.
   *
   * True Color:
   *     Uses the normal preview_url stored on the observation.
   *
   * NDVI:
   *     Uses the generated file:
   *     /previews/ndvi_<observation_id>.png
   *
   * NDVI is only available for optical satellite observations.
   */
  const previewUrl = (obs) => {
    if (!obs) {
      return null;
    }

    if (
      bandMode === "ndvi" &&
      obs.sensor_type === "optical_satellite"
    ) {
      return `${API_BASE}/previews/ndvi_${obs.observation_id}.png`;
    }

    if (!obs.preview_url) {
      return null;
    }

    return API_BASE + obs.preview_url;
  };

  const leftPreviewUrl = previewUrl(before);
  const rightPreviewUrl = previewUrl(after);

  const sidebar = (
    <View style={styles.sidebar}>
      <Text style={styles.sectionLabel}>
        COMPARISON PAIRS
      </Text>

      {pairs.map((pair) => {
        const isActive =
          pair.label === selectedPair.label;

        return (
          <Pressable
            key={pair.label}
            style={[
              styles.pairRow,
              isActive && styles.pairRowActive,
            ]}
            onPress={() => {
              setSelectedLabel(pair.label);

              /*
               * Reset to True Color when switching
               * to a non-optical comparison.
               */
              if (pair.label !== "Sentinel-2") {
                setBandMode("true_color");
              }
            }}
          >
            <Text
              style={[
                styles.pairLabel,
                isActive && styles.pairLabelActive,
              ]}
            >
              {pair.label}
            </Text>

            <Text style={styles.pairSublabel}>
              {pair.sublabel}
            </Text>
          </Pressable>
        );
      })}

      {before && after && (
        <>
          <View style={styles.divider} />

          <Text style={styles.sectionLabel}>DATES</Text>

          <View style={styles.dateRow}>
            <Text style={styles.dateLabel}>Before</Text>

            <Text style={styles.dateValue}>
              {new Date(
                before.acquired_at
              ).toLocaleDateString()}
            </Text>
          </View>

          <View style={styles.dateRow}>
            <Text style={styles.dateLabel}>After</Text>

            <Text style={styles.dateValue}>
              {new Date(
                after.acquired_at
              ).toLocaleDateString()}
            </Text>
          </View>

          {before.sensor_type === "optical_satellite" && (
            <>
              <View style={styles.divider} />

              <Text style={styles.sectionLabel}>BAND</Text>

              <View style={styles.modeToggle}>
                <Pressable
                  style={[
                    styles.modeButton,
                    bandMode === "true_color" &&
                      styles.modeButtonActive,
                  ]}
                  onPress={() =>
                    setBandMode("true_color")
                  }
                >
                  <Text
                    style={[
                      styles.modeButtonText,
                      bandMode === "true_color" &&
                        styles.modeButtonTextActive,
                    ]}
                  >
                    True Color
                  </Text>
                </Pressable>

                <Pressable
                  style={[
                    styles.modeButton,
                    bandMode === "ndvi" &&
                      styles.modeButtonActive,
                  ]}
                  onPress={() =>
                    setBandMode("ndvi")
                  }
                >
                  <Text
                    style={[
                      styles.modeButtonText,
                      bandMode === "ndvi" &&
                        styles.modeButtonTextActive,
                    ]}
                  >
                    NDVI
                  </Text>
                </Pressable>
              </View>
            </>
          )}
        </>
      )}
    </View>
  );

  /*
   * For True Color, both observations need preview_url.
   *
   * For NDVI, the preview URL is generated from the
   * observation ID, so preview_url is not required.
   */
  if (!leftPreviewUrl || (!rightPreviewUrl && !selectedPair.cropAfterToBefore)) {
    return (
      <View style={styles.container}>
        {sidebar}

        <View style={styles.center}>
          <Text style={styles.error}>
            Missing preview images for this comparison.
          </Text>
        </View>
      </View>
    );
  }

  const left = {
    previewUrl: leftPreviewUrl,
    bounds: boundsFromWkt(before.footprint_wkt),
  };

  const right = selectedPair.cropAfterToBefore
  ? {
      // Sentinel-2 cut to the LiDAR footprint, so both sides cover the same ground.
      previewUrl: opticalCropUrl(after.observation_id, left.bounds),
      bounds: left.bounds,
    }
  : {
      previewUrl: rightPreviewUrl,
      bounds: boundsFromWkt(after.footprint_wkt),
    };

  const center = [
    (left.bounds[0][0] + left.bounds[1][0]) / 2,
    (left.bounds[0][1] + left.bounds[1][1]) / 2,
  ];

  // Select which observation's bounds the map should fit.
  const fitBounds =
    selectedPair.fit === "before"
      ? left.bounds
      : selectedPair.fit === "after"
      ? right.bounds
      : null;

  return (
    <View style={styles.container}>
      {sidebar}

      <View style={styles.mapContainer}>
        <CompareMap
          left={left}
          right={right}
          center={center}
          zoom={9}
          fitBounds={fitBounds}
        />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    flexDirection: "row",
    backgroundColor: colors.ink,
  },

  sidebar: {
    width: 260,
    backgroundColor: colors.surface,
    borderRightWidth: 1,
    borderRightColor: colors.border,
    padding: spacing.md,
  },

  sectionLabel: {
    ...typography.label,
    color: colors.textMuted,
    marginBottom: spacing.sm,
    letterSpacing: 0.5,
  },

  pairRow: {
    paddingVertical: 8,
    paddingHorizontal: 10,
    borderRadius: 6,
    marginBottom: 2,
  },

  pairRowActive: {
    backgroundColor: colors.surfaceRaised,
  },

  pairLabel: {
    ...typography.body,
    color: colors.textSecondary,
  },

  pairLabelActive: {
    color: colors.accent,
    fontWeight: "600",
  },

  pairSublabel: {
    ...typography.caption,
    color: colors.textMuted,
    marginTop: 1,
  },

  divider: {
    height: 1,
    backgroundColor: colors.border,
    marginVertical: spacing.md,
  },

  dateRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    marginBottom: 4,
  },

  dateLabel: {
    ...typography.caption,
    color: colors.textMuted,
  },

  dateValue: {
    ...typography.data,
    color: colors.textPrimary,
  },

  modeToggle: {
    flexDirection: "row",
    backgroundColor: colors.ink,
    borderRadius: 6,
    padding: 3,
  },

  modeButton: {
    flex: 1,
    paddingVertical: 7,
    paddingHorizontal: 8,
    borderRadius: 4,
    alignItems: "center",
    justifyContent: "center",
  },

  modeButtonActive: {
    backgroundColor: colors.surfaceRaised,
  },

  modeButtonText: {
    ...typography.caption,
    color: colors.textMuted,
    fontWeight: "500",
  },

  modeButtonTextActive: {
    color: colors.accent,
    fontWeight: "600",
  },

  mapContainer: {
    flex: 1,
  },

  center: {
    flex: 1,
    justifyContent: "center",
    alignItems: "center",
    backgroundColor: colors.ink,
  },

  error: {
    color: colors.danger,
  },
});
