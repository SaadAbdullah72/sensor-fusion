
import React, { useEffect, useState } from "react";

import {
  View,
  Text,
  ActivityIndicator,
  StyleSheet,
  Pressable,
  ScrollView,
} from "react-native";

import {
  getObservations,
  getCoverage,
  getSensors,
} from "../api/client";

import {
  FUSION_BBOX,
  DEFAULT_MAP_CENTER,
} from "../config";

import Map from "../components/Map";
import CollapsibleSection from "../components/CollapsibleSection";

import {
  colors,
  spacing,
  typography,
  sensorColors,
  getSensorStatus,
} from "../theme";

/* =========================================================
   MAIN SCREEN
   ========================================================= */

export default function FusionScreen() {
  const [observations, setObservations] = useState([]);
  const [coverageResult, setCoverageResult] = useState(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [sensors, setSensors] = useState([]);
  const [hiddenSensors, setHiddenSensors] = useState([]);

  const [selectedObservation, setSelectedObservation] =
    useState(null);

  /* =========================================================
     LOAD DATA
     ========================================================= */

  useEffect(() => {
    loadFusionData();
  }, []);

  async function loadFusionData() {
    try {
      setLoading(true);
      setError(null);

      const [coverage, allObservations, sensorList] = await Promise.all([
        getCoverage(FUSION_BBOX),
        getObservations(),
        getSensors(),
      ]);

      setSensors(sensorList);
      setCoverageResult(coverage);

      /*
       * coverage.sensors is shaped like:
       *
       * {
       *   "NEXRAD": [8, 9],
       *   "USGS 3DEP": [14, 15]
       * }
       *
       * Each sensor name is the key, and the value is
       * a plain array of observation IDs.
       */

      const fusedObservationIds = new Set();

      if (coverage?.sensors) {
        Object.values(coverage.sensors).forEach((obsIds) => {
          if (Array.isArray(obsIds)) {
            obsIds.forEach((id) =>
              fusedObservationIds.add(id)
            );
          }
        });
      }

      const fusedObservations =
        allObservations.filter((observation) =>
          fusedObservationIds.has(
            observation.observation_id
          )
        );

      setObservations(fusedObservations);
    } catch (err) {
      console.error(err);
      setError("Failed to load fusion data.");
    } finally {
      setLoading(false);
    }
  }

  /* =========================================================
     SENSOR TOGGLE
     ========================================================= */

  function toggleSensor(sensorId) {
    setHiddenSensors((current) =>
      current.includes(sensorId)
        ? current.filter((id) => id !== sensorId)
        : [...current, sensorId]
    );
  }

  /* =========================================================
     FILTER OBSERVATIONS
     ========================================================= */

  const filteredObservations = observations.filter(
    (o) => !hiddenSensors.includes(o.sensor_id)
  );

  /* =========================================================
     SENSOR LIST
     ========================================================= */

  function renderSensorList() {
    return sensors.map((sensor) => {
      const sensorId = sensor.sensor_id;
      const color = sensorColors[sensor.sensor_type] || colors.accent;
      const sensorObs = observations.filter((o) => o.sensor_id === sensorId);

      const lastAcquired = sensorObs.reduce(
        (latest, o) =>
          !latest || new Date(o.acquired_at) > new Date(latest)
            ? o.acquired_at
            : latest,
        null
      );

      const status = getSensorStatus(lastAcquired);
      const isVisible = !hiddenSensors.includes(sensorId);

      return (
        <Pressable
          key={sensorId}
          style={[
            styles.sensorRow,
            sensorObs.length === 0 && styles.sensorRowUnavailable,
          ]}
          onPress={() => toggleSensor(sensorId)}
        >
          <View
            style={[
              styles.dot,
              {
                backgroundColor: isVisible ? color : "transparent",
                borderColor: color,
              },
            ]}
          />

          <View style={styles.sensorInfo}>
            <Text
              style={[
                styles.sensorName,
                !isVisible && styles.sensorNameInactive,
              ]}
            >
              {sensor.name}
            </Text>

            <Text style={[styles.sensorStatus, { color: status.color }]}>
              {status.label}
            </Text>
          </View>

          <Text style={styles.sensorCount}>{sensorObs.length}</Text>
        </Pressable>
      );
    });
  }

  /* =========================================================
     LOADING
     ========================================================= */

  if (loading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={colors.accent} />

        <Text style={styles.loadingText}>
          Loading fusion data...
        </Text>
      </View>
    );
  }

  /* =========================================================
     ERROR
     ========================================================= */

  if (error) {
    return (
      <View style={styles.center}>
        <Text style={styles.errorText}>{error}</Text>

        <Pressable
          style={styles.retryButton}
          onPress={loadFusionData}
        >
          <Text style={styles.retryText}>Retry</Text>
        </Pressable>
      </View>
    );
  }

  /* =========================================================
     RENDER
     ========================================================= */

  return (
    <View style={styles.container}>
      <View style={styles.sidebar}>
        <ScrollView
          contentContainerStyle={styles.sidebarContent}
          showsVerticalScrollIndicator={false}
        >
          <Text style={styles.title}>
            Sensor Fusion
          </Text>

          <Text style={styles.subtitle}>
            Combined observations from available sensors
          </Text>

          {/* =================================================
              FUSION SUMMARY
              ================================================= */}

          <View style={styles.summaryCard}>
            <Text style={styles.summaryLabel}>
              FUSED OBSERVATIONS
            </Text>

            <Text style={styles.summaryValue}>
              {filteredObservations.length}
            </Text>

            <Text style={styles.summarySubtext}>
              observations available for fusion
            </Text>
          </View>

          {/* =================================================
              SENSOR LIST
              ================================================= */}

          <View style={styles.section}>
            <Text style={styles.sectionLabel}>
              SENSORS
            </Text>

            {renderSensorList()}
          </View>

          {/* =================================================
              COVERAGE SUMMARY
              ================================================= */}

          {coverageResult && (
            <View style={styles.coverageCard}>
              <Text style={styles.sectionLabel}>
                COVERAGE
              </Text>

              {coverageResult.sensors &&
                Object.entries(
                  coverageResult.sensors
                ).map(([sensorName, obsIds]) => (
                  <View
                    key={sensorName}
                    style={styles.coverageRow}
                  >
                    <Text
                      style={
                        styles.coverageSensorName
                      }
                    >
                      {sensorName}
                    </Text>

                    <Text
                      style={
                        styles.coverageSensorValue
                      }
                    >
                      {Array.isArray(obsIds)
                        ? obsIds.length
                        : "—"}
                    </Text>
                  </View>
                ))}
            </View>
          )}

          {/* =================================================
              OBSERVATION INSPECTOR
              ================================================= */}

          {selectedObservation && (
            <ObservationInspector
              observation={selectedObservation}
              onClose={() =>
                setSelectedObservation(null)
              }
            />
          )}
        </ScrollView>
      </View>

      {/* =====================================================
          MAP
          ===================================================== */}

      <View style={styles.mapContainer}>
        <Map
          observations={filteredObservations}
          onSelectObservation={setSelectedObservation}
          center={DEFAULT_MAP_CENTER}
          zoom={7}
        />
      </View>
    </View>
  );
}

/* =========================================================
   OBSERVATION INSPECTOR
   ========================================================= */

function ObservationInspector({
  observation,
  onClose,
}) {
  return (
    <View>
      <View style={styles.inspectorHeader}>
        <Text style={styles.sectionLabel}>
          OBSERVATION
        </Text>

        <Pressable onPress={onClose}>
          <Text style={styles.closeButton}>✕</Text>
        </Pressable>
      </View>

      <CollapsibleSection
        title="Details"
        defaultOpen
      >
        <InspectorRow
          label="Sensor"
          value={observation.sensor_name}
        />

        <InspectorRow
          label="Type"
          value={observation.sensor_type}
        />

        <InspectorRow
          label="Acquired"
          value={new Date(
            observation.acquired_at
          ).toLocaleString()}
        />

        <InspectorRow
          label="Location"
          value={observation.location_name || "—"}
        />
      </CollapsibleSection>

      <CollapsibleSection title="Technical">
        <InspectorRow
          label="Resolution"
          value={
            observation.resolution_m
              ? `${observation.resolution_m}m`
              : "—"
          }
        />

        <InspectorRow
          label="CRS"
          value={observation.crs || "—"}
        />

        <InspectorRow
          label="Format"
          value={observation.file_format}
        />

        <InspectorRow
          label="Observation ID"
          value={`#${observation.observation_id}`}
        />
      </CollapsibleSection>
    </View>
  );
}

/* =========================================================
   INSPECTOR ROW
   ========================================================= */

function InspectorRow({ label, value }) {
  return (
    <View style={styles.inspectorRow}>
      <Text style={styles.inspectorLabel}>
        {label}
      </Text>

      <Text style={styles.inspectorValue}>
        {value}
      </Text>
    </View>
  );
}

/* =========================================================
   STYLES
   ========================================================= */

const styles = StyleSheet.create({
  container: {
    flex: 1,
    flexDirection: "row",
    backgroundColor: colors.background,
  },

  sidebar: {
    width: 340,
    backgroundColor: colors.surface,
    borderRightWidth: 1,
    borderRightColor: colors.border,
  },

  sidebarContent: {
    padding: spacing.lg,
  },

  title: {
    ...typography.h2,
    color: colors.text,
  },

  subtitle: {
    ...typography.body,
    color: colors.textSecondary,
    marginTop: 4,
    marginBottom: spacing.lg,
  },

  section: {
    marginTop: spacing.md,
    marginBottom: spacing.md,
  },

  sectionLabel: {
    ...typography.caption,
    color: colors.textMuted,
    fontWeight: "700",
    letterSpacing: 0.8,
    marginBottom: spacing.sm,
  },

  sensorRow: {
    flexDirection: "row",
    alignItems: "flex-start",
    paddingVertical: 8,
    gap: spacing.sm,
  },

  sensorRowUnavailable: {
    opacity: 0.55,
  },

  dot: {
    width: 10,
    height: 10,
    borderRadius: 5,
    borderWidth: 2,
    marginTop: 4,
  },

  sensorInfo: {
    flex: 1,
  },

  sensorName: {
    ...typography.body,
    color: colors.text,
  },

  sensorNameInactive: {
    color: colors.textMuted,
  },

  sensorStatus: {
    ...typography.caption,
    fontSize: 11,
    marginTop: 1,
  },

  sensorCount: {
    ...typography.caption,
    color: colors.textMuted,
    marginTop: 2,
  },

  summaryCard: {
    backgroundColor: colors.background,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 10,
    padding: spacing.md,
    marginBottom: spacing.md,
  },

  summaryLabel: {
    ...typography.caption,
    color: colors.textMuted,
  },

  summaryValue: {
    fontSize: 28,
    fontWeight: "700",
    color: colors.text,
    marginTop: 4,
  },

  summarySubtext: {
    ...typography.caption,
    color: colors.textSecondary,
    marginTop: 2,
  },

  coverageCard: {
    backgroundColor: colors.background,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 10,
    padding: spacing.md,
    marginBottom: spacing.md,
  },

  coverageRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    paddingVertical: 7,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },

  coverageSensorName: {
    ...typography.caption,
    color: colors.text,
  },

  coverageSensorValue: {
    ...typography.caption,
    color: colors.textSecondary,
  },

  mapContainer: {
    flex: 1,
  },

  inspectorHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    marginTop: spacing.md,
  },

  closeButton: {
    color: colors.textMuted,
    fontSize: 16,
    padding: 4,
  },

  inspectorRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    gap: spacing.md,
    paddingVertical: 6,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },

  inspectorLabel: {
    ...typography.caption,
    color: colors.textMuted,
    flex: 0.8,
  },

  inspectorValue: {
    ...typography.caption,
    color: colors.text,
    flex: 1.2,
    textAlign: "right",
  },

  center: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.background,
  },

  loadingText: {
    ...typography.body,
    color: colors.textSecondary,
    marginTop: spacing.sm,
  },

  errorText: {
    ...typography.body,
    color: "#E5484D",
    marginBottom: spacing.md,
  },

  retryButton: {
    backgroundColor: colors.accent,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
    borderRadius: 6,
  },

  retryText: {
    color: "#fff",
    fontWeight: "600",
  },
});
