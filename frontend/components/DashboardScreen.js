
import React, {
  useCallback,
  useEffect,
  useState,
} from "react";

import {
  View,
  Text,
  ActivityIndicator,
  StyleSheet,
  ScrollView,
  Pressable,
} from "react-native";

import {
  getStats,
  getObservations,
  getGlobalAlerts,
} from "../api/client";

import {
  colors,
  spacing,
  radius,
  typography,
  sensorColors,
  getSensorStatus,
} from "../theme";

// ---------------------------------------------------------------------------
// Alert severity colors
// ---------------------------------------------------------------------------

const SEVERITY_COLORS = {
  high: "#E5484D",
  medium: "#E8A33D",
  low: "#8A94A6",
  info: "#4CAF50",
};

export default function DashboardScreen() {
  const [stats, setStats] = useState(null);
  const [recent, setRecent] = useState([]);

  const [alerts, setAlerts] = useState([]);
  const [alertsError, setAlertsError] = useState(null);
  const [alertsLoaded, setAlertsLoaded] = useState(false);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // -------------------------------------------------------------------------
  // Load global alerts independently
  // -------------------------------------------------------------------------

  const loadAlerts = useCallback(() => {
    getGlobalAlerts(5)
      .then((result) => {
        setAlerts(result.alerts || []);
        setAlertsError(null);
      })
      .catch((err) => {
        setAlerts([]);
        setAlertsError({
          offline: !!err.offline,
          message: err.offline
            ? "Alerts are unavailable. Check that the geoai_agent container is running."
            : err.message,
        });
      })
      .finally(() => setAlertsLoaded(true));
  }, []);

  // -------------------------------------------------------------------------
  // Initial dashboard load
  //
  // Stats and observations are required for the Dashboard, so failures
  // there still show the normal Dashboard error state.
  //
  // Global alerts are loaded separately so a GeoAI service failure does
  // NOT prevent the rest of the Dashboard from working.
  // -------------------------------------------------------------------------

  useEffect(() => {
    Promise.all([
      getStats(),
      getObservations(),
    ])
      .then(([statsResult, allObs]) => {
        setStats(statsResult);

        const sorted = [...allObs].sort(
          (a, b) =>
            new Date(b.acquired_at) -
            new Date(a.acquired_at)
        );

        setRecent(sorted.slice(0, 10));
      })
      .catch((err) =>
        setError(err.message)
      )
      .finally(() =>
        setLoading(false)
      );

    loadAlerts();
  }, [loadAlerts]);

  // -------------------------------------------------------------------------
  // Loading state
  // -------------------------------------------------------------------------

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

  // -------------------------------------------------------------------------
  // Error state
  // -------------------------------------------------------------------------

  if (error) {
    return (
      <View style={styles.center}>
        <Text style={styles.error}>
          {error}
        </Text>
      </View>
    );
  }

  // -------------------------------------------------------------------------
  // Dashboard
  // -------------------------------------------------------------------------

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={styles.content}
    >

      {/* ================================================================
          STATISTICS
          ================================================================ */}

      <View style={styles.statRow}>
        <StatCard
          value={stats.total_observations}
          label="Total observations"
        />

        <StatCard
          value={stats.total_sensors}
          label="Sensors integrated"
        />
      </View>

      {/* ================================================================
          GLOBAL ALERTS
          ================================================================ */}

      <Text style={styles.sectionLabel}>ALERTS</Text>

      <View style={styles.alertsList}>
        {alertsError && (
          <View style={styles.offlineBanner}>
            <View style={styles.offlineInfo}>
              <Text style={styles.offlineTitle}>
                {alertsError.offline
                  ? "GeoAI is offline"
                  : "GeoAI error"}
              </Text>

              <Text style={styles.offlineText}>
                {alertsError.message}
              </Text>
            </View>

            <Pressable
              style={styles.retryButton}
              onPress={loadAlerts}
            >
              <Text style={styles.retryText}>
                Retry
              </Text>
            </Pressable>
          </View>
        )}

        {alertsLoaded &&
          !alertsError &&
          alerts.length === 0 && (
            <Text style={styles.noAlerts}>
              No active alerts.
            </Text>
          )}

        {alerts.map((alert) => {
          const severityColor =
            SEVERITY_COLORS[alert.severity] ||
            colors.textMuted;

          return (
            <View
              key={alert.id}
              style={[
                styles.alertCard,
                { borderLeftColor: severityColor },
              ]}
            >
              <View style={styles.alertHeader}>
                <Text style={styles.alertTitle}>
                  {alert.title}
                </Text>

                <Text
                  style={[
                    styles.alertSeverity,
                    { color: severityColor },
                  ]}
                >
                  {(alert.severity || "info").toUpperCase()}
                </Text>
              </View>

              <Text style={styles.alertDescription}>
                {alert.description}
              </Text>
            </View>
          );
        })}
      </View>

      {/* ================================================================
          SENSOR STATUS
          ================================================================ */}

      <Text style={styles.sectionLabel}>
        SENSOR STATUS
      </Text>

      <View style={styles.sensorGrid}>
        {stats.per_sensor.map((s) => {
          const status = getSensorStatus(
            s.last_acquired_at
          );

          return (
            <View
              key={s.sensor_id}
              style={[
                styles.sensorCard,
                {
                  borderLeftColor:
                    sensorColors[s.sensor_type],
                  borderLeftWidth: 3,
                },
              ]}
            >
              <View style={styles.sensorCardHeader}>
                <Text style={styles.sensorCardName}>
                  {s.name}
                </Text>

                <Text
                  style={[
                    styles.statusBadge,
                    {
                      color: status.color,
                    },
                  ]}
                >
                  {status.label}
                </Text>
              </View>

              <Text style={styles.sensorCardCount}>
                {s.count}
              </Text>

              <Text style={styles.sensorCardCountLabel}>
                observations
              </Text>

              {s.last_acquired_at ? (
                <>
                  <Text style={styles.sensorCardMeta}>
                    {new Date(
                      s.last_acquired_at
                    ).toLocaleDateString()}
                  </Text>

                  {s.last_location_name && (
                    <Text
                      style={styles.sensorCardMeta}
                      numberOfLines={1}
                    >
                      {s.last_location_name}
                    </Text>
                  )}
                </>
              ) : (
                <Text style={styles.sensorCardMetaEmpty}>
                  No data yet
                </Text>
              )}
            </View>
          );
        })}
      </View>

      {/* ================================================================
          RECENT OBSERVATIONS
          ================================================================ */}

      <Text style={styles.sectionLabel}>
        RECENT OBSERVATIONS
      </Text>

      <View style={styles.recentList}>
        {recent.map((obs) => (
          <View
            key={obs.observation_id}
            style={[
              styles.recentRow,
              {
                borderLeftColor:
                  sensorColors[obs.sensor_type],
                borderLeftWidth: 3,
              },
            ]}
          >
            <Text style={styles.recentSensor}>
              {obs.sensor_name}
            </Text>

            <Text
              style={styles.recentLocation}
              numberOfLines={1}
            >
              {obs.location_name || "—"}
            </Text>

            <Text style={styles.recentTime}>
              {new Date(
                obs.acquired_at
              ).toLocaleDateString()}
            </Text>
          </View>
        ))}

        {recent.length === 0 && (
          <Text style={styles.sensorCardMetaEmpty}>
            No observations yet
          </Text>
        )}
      </View>

    </ScrollView>
  );
}

// ---------------------------------------------------------------------------
// Statistic card
// ---------------------------------------------------------------------------

function StatCard({
  value,
  label,
}) {
  return (
    <View style={styles.statCard}>
      <Text style={styles.statValue}>
        {value}
      </Text>

      <Text style={styles.statLabel}>
        {label}
      </Text>
    </View>
  );
}

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const styles = StyleSheet.create({

  container: {
    flex: 1,
    backgroundColor: colors.ink,
  },

  content: {
    padding: spacing.lg,
  },

  // -------------------------------------------------------------------------
  // Statistics
  // -------------------------------------------------------------------------

  statRow: {
    flexDirection: "row",
    gap: spacing.md,
    marginBottom: spacing.lg,
  },

  statCard: {
    flex: 1,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
    padding: spacing.md,
  },

  statValue: {
    fontSize: 32,
    fontWeight: "700",
    color: colors.accent,
  },

  statLabel: {
    ...typography.caption,
    color: colors.textSecondary,
    marginTop: 4,
  },

  // -------------------------------------------------------------------------
  // Section labels
  // -------------------------------------------------------------------------

  sectionLabel: {
    ...typography.label,
    color: colors.textMuted,
    marginBottom: spacing.sm,
    letterSpacing: 0.5,
  },

  // -------------------------------------------------------------------------
  // Global alerts
  // -------------------------------------------------------------------------

  alertsList: {
    marginBottom: spacing.lg,
  },

  alertCard: {
    backgroundColor: colors.surface,
    borderLeftWidth: 3,
    borderRadius: radius.md,
    padding: spacing.md,
    marginBottom: spacing.sm,
  },

  alertHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "flex-start",
  },

  alertTitle: {
    ...typography.body,
    color: colors.textPrimary,
    fontWeight: "600",
    flex: 1,
  },

  alertSeverity: {
    ...typography.caption,
    fontSize: 10,
    fontWeight: "700",
    letterSpacing: 0.3,
  },

  alertDescription: {
    ...typography.caption,
    color: colors.textSecondary,
    marginTop: 4,
    lineHeight: 16,
  },

  // -------------------------------------------------------------------------
  // GeoAI offline / error banner
  // -------------------------------------------------------------------------

  offlineBanner: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    backgroundColor: colors.surface,
    borderLeftWidth: 3,
    borderLeftColor: colors.danger,
    borderRadius: radius.md,
    padding: spacing.md,
  },

  offlineInfo: {
    flex: 1,
  },

  offlineTitle: {
    ...typography.body,
    color: colors.danger,
    fontWeight: "700",
  },

  offlineText: {
    ...typography.caption,
    color: colors.textSecondary,
    marginTop: 2,
  },

  retryButton: {
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: radius.sm,
    backgroundColor: colors.surfaceRaised,
    borderWidth: 1,
    borderColor: colors.border,
  },

  retryText: {
    ...typography.caption,
    color: colors.accent,
    fontWeight: "600",
  },

  noAlerts: {
    ...typography.caption,
    color: colors.textMuted,
    fontStyle: "italic",
  },

  // -------------------------------------------------------------------------
  // Sensor grid
  // -------------------------------------------------------------------------

  sensorGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.md,
    marginBottom: spacing.lg,
  },

  sensorCard: {
    width: 180,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
    padding: spacing.md,
  },

  sensorCardHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    marginBottom: spacing.sm,
  },

  statusBadge: {
    ...typography.caption,
    fontSize: 10,
    fontWeight: "700",
    letterSpacing: 0.3,
  },

  sensorCardName: {
    ...typography.body,
    color: colors.textPrimary,
    fontWeight: "600",
    flex: 1,
  },

  sensorCardCount: {
    fontSize: 24,
    fontWeight: "700",
    color: colors.textPrimary,
  },

  sensorCardCountLabel: {
    ...typography.caption,
    color: colors.textMuted,
    marginBottom: spacing.sm,
  },

  sensorCardMeta: {
    ...typography.data,
    fontSize: 11,
    color: colors.textSecondary,
  },

  sensorCardMetaEmpty: {
    ...typography.caption,
    color: colors.textMuted,
    fontStyle: "italic",
  },

  // -------------------------------------------------------------------------
  // Recent observations
  // -------------------------------------------------------------------------

  recentList: {
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
  },

  recentRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    paddingVertical: 10,
    paddingHorizontal: spacing.md,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },

  recentSensor: {
    ...typography.body,
    color: colors.textPrimary,
    width: 100,
  },

  recentLocation: {
    ...typography.body,
    color: colors.textSecondary,
    flex: 1,
  },

  recentTime: {
    ...typography.data,
    color: colors.textMuted,
  },

  // -------------------------------------------------------------------------
  // Loading / error
  // -------------------------------------------------------------------------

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
