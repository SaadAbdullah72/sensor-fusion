// App.js

import { useEffect, useState } from "react";

import {
  Platform,
  View,
  Text,
  Pressable,
  StyleSheet,
} from "react-native";

import DashboardScreen from "./components/DashboardScreen";
import MapScreen from "./components/MapScreen";
import FusionScreen from "./components/FusionScreen";
import CompareScreen from "./components/CompareScreen";
import ShipsScreen from "./components/ShipsScreen";
import BuildingsScreen from "./components/BuildingsScreen";

import {
  getStats,
  getSchedulerStatus,
} from "./api/client";

import {
  colors,
  spacing,
  typography,
} from "./theme";

const TABS = [
  {
    key: "Overview",
    label: "Overview",
    component: DashboardScreen,
  },
  {
    key: "Map",
    label: "Map",
    component: MapScreen,
  },
  {
    key: "Fusion",
    label: "Fusion",
    component: FusionScreen,
  },
  {
    key: "Compare",
    label: "Compare",
    component: CompareScreen,
  },
  {
    key: "Ships",
    label: "SAR Ships",
    component: ShipsScreen,
  },
  {
    key: "LiDAR",
    label: "LiDAR",
    component: BuildingsScreen,
  },
];

// Slim context bar showing real-time system information
function ContextBar({
  activeTabLabel,
}) {
  const [stats, setStats] =
    useState(null);

  const [scheduler, setScheduler] =
    useState(null);

  const [now, setNow] =
    useState(Date.now());

  useEffect(() => {
    const fetchData = () => {
      getStats()
        .then(setStats)
        .catch(() => {});

      getSchedulerStatus()
        .then(setScheduler)
        .catch(() => {});
    };

    // Initial fetch
    fetchData();

    // Refresh data every 30 seconds
    const refreshInterval =
      setInterval(
        fetchData,
        30000
      );

    // Update countdown every second
    const tickInterval =
      setInterval(() => {
        setNow(Date.now());
      }, 1000);

    return () => {
      clearInterval(
        refreshInterval
      );

      clearInterval(
        tickInterval
      );
    };
  }, []);

  const nextRun =
    scheduler?.jobs?.[0]
      ?.next_run_time;

  let nextSyncLabel = "—";

  if (nextRun) {
    const secondsLeft =
      Math.max(
        0,
        Math.round(
          (new Date(
            nextRun
          ).getTime() -
            now) /
            1000
        )
      );

    nextSyncLabel = `${secondsLeft}s`;
  }

  return (
    <View style={styles.contextBar}>
      <Text
        style={styles.contextText}
      >
        {stats
          ? `${stats.total_observations} observations`
          : "…"}

        {"  ·  "}

        {stats
          ? `${stats.total_sensors} sensors`
          : "…"}
      </Text>

      <View
        style={styles.contextRight}
      >
        <Text
          style={styles.contextText}
        >
          {scheduler?.running
            ? `Next sync: ${nextSyncLabel}`
            : "Scheduler offline"}
        </Text>

        <Text
          style={styles.contextDivider}
        >
          |
        </Text>

        <Text
          style={styles.contextText}
        >
          {activeTabLabel}
        </Text>
      </View>
    </View>
  );
}

export default function App() {
  // Overview is the default/first screen
  const [activeTab, setActiveTab] =
    useState("Overview");

  useEffect(() => {
    if (Platform.OS === "web") {
      // Load Leaflet CSS
      const linkId =
        "leaflet-css";

      if (
        !document.getElementById(
          linkId
        )
      ) {
        const link =
          document.createElement(
            "link"
          );

        link.id = linkId;
        link.rel = "stylesheet";
        link.href =
          "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";

        document.head.appendChild(
          link
        );
      }

      // Load Space Grotesk font
      const fontLinkId =
        "space-grotesk-font";

      if (
        !document.getElementById(
          fontLinkId
        )
      ) {
        const fontLink =
          document.createElement(
            "link"
          );

        fontLink.id = fontLinkId;
        fontLink.rel = "stylesheet";
        fontLink.href =
          "https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600;700&display=swap";

        document.head.appendChild(
          fontLink
        );
      }
    }
  }, []);

  const activeTabData =
    TABS.find(
      (tab) =>
        tab.key === activeTab
    );

  const ActiveComponent =
    activeTabData.component;

  return (
    <View style={styles.app}>
      {/* Persistent Top Navigation */}
      <View style={styles.header}>
        {/* Application Title */}
        <Text
          style={styles.title}
        >
          SENSOR FUSION
        </Text>

        {/* Navigation Tabs */}
        <View style={styles.tabs}>
          {TABS.map((tab) => {
            const isActive =
              activeTab === tab.key;

            return (
              <Pressable
                key={tab.key}
                onPress={() =>
                  setActiveTab(
                    tab.key
                  )
                }
                style={[
                  styles.tab,
                  isActive &&
                    styles.tabActive,
                ]}
              >
                <Text
                  style={[
                    styles.tabText,
                    isActive &&
                      styles.tabTextActive,
                  ]}
                >
                  {tab.label}
                </Text>
              </Pressable>
            );
          })}
        </View>
      </View>

      {/* Live System Context Bar */}
      <ContextBar
        activeTabLabel={
          activeTabData.label
        }
      />

      {/* Active Screen */}
      <View
        style={styles.content}
      >
        <ActiveComponent />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  app: {
    flex: 1,
    backgroundColor:
      colors.ink,
  },

  header: {
    height: 52,
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal:
      spacing.md,
    backgroundColor:
      colors.surface,
    borderBottomWidth: 1,
    borderBottomColor:
      colors.border,
  },

  title: {
    ...typography.header,
    color: colors.textPrimary,
    marginRight:
      spacing.lg,
  },

  tabs: {
    flexDirection: "row",
    gap: spacing.xs,
  },

  tab: {
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 4,
  },

  tabActive: {
    backgroundColor:
      colors.surfaceRaised,
  },

  tabText: {
    ...typography.body,
    color:
      colors.textSecondary,
  },

  tabTextActive: {
    color: colors.accent,
    fontWeight: "600",
  },

  contextBar: {
    height: 36,
    flexDirection: "row",
    alignItems: "center",
    justifyContent:
      "space-between",
    paddingHorizontal:
      spacing.md,
    backgroundColor:
      colors.ink,
    borderBottomWidth: 1,
    borderBottomColor:
      colors.border,
  },

  contextText: {
    ...typography.data,
    fontSize: 13,
    color: colors.textMuted,
  },

  contextRight: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
  },

  contextDivider: {
    color: colors.border,
    fontSize: 13,
  },

  content: {
    flex: 1,
  },
});
