import React, { useEffect, useMemo, useState } from "react";
import {
  View,
  Text,
  Image,
  Pressable,
  ScrollView,
  ActivityIndicator,
  StyleSheet,
} from "react-native";

import { getSarScenes, getSarShips, sarChipUrl } from "../api/client";
import ShipsMap from "./ShipsMap";
import { colors, spacing, radius, typography } from "../theme";

const STATUS = {
  ais_confirmed: {
    label: "AIS confirmed",
    color: "#4CAF50",
    note: "Matched to an AIS vessel at the scene time.",
  },
  ais_gfw_conflict: {
    label: "AIS / GFW conflict",
    color: "#E8A33D",
    note: "Matched to an AIS vessel, but nearby Global Fishing Watch detections carry other MMSIs.",
  },
  gfw_corroborated: {
    label: "GFW corroborated",
    color: "#4FC3F7",
    note: "An independent Global Fishing Watch detection lies within 250 m.",
  },
  fixed_object_candidate: {
    label: "Fixed object?",
    color: "#B388FF",
    note: "Detected at the same spot in another scene: possibly a platform or marker.",
  },
  unverified: {
    label: "Unverified",
    color: "#8A94A6",
    note: "No AIS or GFW support. This is not the same as a false alarm.",
  },
};

const STATUS_ORDER = [
  "ais_confirmed",
  "ais_gfw_conflict",
  "gfw_corroborated",
  "fixed_object_candidate",
  "unverified",
];

const colorFor = (status) => (STATUS[status] || STATUS.unverified).color;

function Row({ label, value }) {
  return (
    <View style={styles.row}>
      <Text style={styles.rowLabel}>{label}</Text>
      <Text style={styles.rowValue}>{value}</Text>
    </View>
  );
}

function Inspector({ ship, onClose }) {
  const meta = STATUS[ship.status] || STATUS.unverified;

  return (
    <View style={styles.inspector}>
      <View style={styles.inspectorHeader}>
        <Text style={styles.sectionLabel}>SELECTED SHIP</Text>

        <Pressable onPress={onClose}>
          <Text style={styles.close}>✕</Text>
        </Pressable>
      </View>

      <Image
        source={{ uri: sarChipUrl(ship.id) }}
        style={styles.chip}
        resizeMode="contain"
      />

      <Text style={styles.chipCaption}>
        Sentinel-1 VV amplitude, about 1 km square, in radar geometry (not
        north-up): vertical is the flight direction, horizontal is range. The
        ring marks the detection.
      </Text>

      <View style={[styles.pill, { borderColor: meta.color }]}>
        <View style={[styles.dot, { backgroundColor: meta.color }]} />
        <Text style={styles.pillText}>{meta.label}</Text>
      </View>

      <Text style={styles.note}>{meta.note}</Text>

      <Row
        label="Position"
        value={`${ship.lat.toFixed(5)}, ${ship.lon.toFixed(5)}`}
      />
      <Row
        label="Score (z)"
        value={ship.z_score != null ? ship.z_score.toFixed(1) : "—"}
      />
      <Row
        label="Size in image"
        value={ship.area_px != null ? `${ship.area_px} px` : "—"}
      />

      {ship.ais_mmsi && (
        <>
          <Row
            label="AIS vessel"
            value={`MMSI ${ship.ais_mmsi}${
              ship.ais_length_m != null
                ? ` · ${Math.round(ship.ais_length_m)} m`
                : ""
            }`}
          />
          <Row
            label="AIS offset"
            value={
              ship.ais_offset_m != null
                ? `${Math.round(ship.ais_offset_m)} m`
                : "—"
            }
          />
        </>
      )}

      {ship.gfw_mmsi && (
        <Row
          label="GFW vessel"
          value={`MMSI ${ship.gfw_mmsi}${
            ship.gfw_length_m != null
              ? ` · ${Math.round(ship.gfw_length_m)} m`
              : ""
          }`}
        />
      )}

      {!ship.gfw_mmsi && ship.gfw_length_m != null && (
        <Row
          label="GFW detection"
          value={`${Math.round(ship.gfw_length_m)} m, no AIS`}
        />
      )}

      {ship.gfw_near_mmsis && (
        <Row label="GFW MMSIs nearby" value={ship.gfw_near_mmsis} />
      )}

      <Row
        label="Seen in other scenes"
        value={String(ship.repeats_in_scenes ?? 0)}
      />
    </View>
  );
}

export default function ShipsScreen() {
  const [scenes, setScenes] = useState([]);
  const [sceneId, setSceneId] = useState(null);
  const [ships, setShips] = useState([]);
  const [loading, setLoading] = useState(true);
  const [shipsLoading, setShipsLoading] = useState(false);
  const [error, setError] = useState(null);
  const [hidden, setHidden] = useState([]);
  const [selected, setSelected] = useState(null);
  const [fit, setFit] = useState({ bounds: null, token: 0 });

  useEffect(() => {
    getSarScenes()
      .then((list) => {
        setScenes(list);

        const best = [...list].sort(
          (a, b) =>
            (b.counts?.ais_confirmed || 0) - (a.counts?.ais_confirmed || 0) ||
            b.ships - a.ships
        )[0];

        if (best) {
          setSceneId(best.observation_id);
        }
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (sceneId == null) {
      return undefined;
    }

    let cancelled = false;

    setShipsLoading(true);
    setSelected(null);

    getSarShips(sceneId)
      .then((data) => {
        if (cancelled) return;

        setShips(data);

        const scene = scenes.find((s) => s.observation_id === sceneId);
        const pts = data.length
          ? data.map((s) => [s.lat, s.lon])
          : scene?.footprint || [];

        let bounds = null;

        if (pts.length) {
          const lats = pts.map((p) => p[0]);
          const lons = pts.map((p) => p[1]);
          bounds = [
            [Math.min(...lats), Math.min(...lons)],
            [Math.max(...lats), Math.max(...lons)],
          ];
        }

        setFit((f) => ({ bounds, token: f.token + 1 }));
      })
      .catch((err) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setShipsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [sceneId]);

  const scene = scenes.find((s) => s.observation_id === sceneId) || null;

  const counts = useMemo(() => {
    const c = {};
    for (const s of ships) {
      c[s.status] = (c[s.status] || 0) + 1;
    }
    return c;
  }, [ships]);

  const visible = useMemo(
    () => ships.filter((s) => !hidden.includes(s.status)),
    [ships, hidden]
  );

  function toggle(status) {
    setHidden((cur) =>
      cur.includes(status) ? cur.filter((s) => s !== status) : [...cur, status]
    );
  }

  if (loading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={colors.accent} />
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

  return (
    <View style={styles.container}>
      <View style={styles.sidebar}>
        <ScrollView
          contentContainerStyle={styles.sidebarContent}
          showsVerticalScrollIndicator={false}
        >
          <Text style={styles.title}>SAR Ships</Text>
          <Text style={styles.subtitle}>
            Ship candidates from Sentinel-1, with the evidence behind each one.
          </Text>

          <Text style={styles.sectionLabel}>SCENES</Text>

          {scenes.map((s) => {
            const active = s.observation_id === sceneId;

            return (
              <Pressable
                key={s.observation_id}
                style={[styles.sceneRow, active && styles.sceneRowActive]}
                onPress={() => setSceneId(s.observation_id)}
              >
                <Text style={[styles.sceneTitle, active && styles.sceneTitleActive]}>
                  {new Date(s.acquired_at).toLocaleDateString()} · {s.ships} ships
                </Text>

                <Text style={styles.sceneSub} numberOfLines={1}>
                  Observation #{s.observation_id}
                  {s.location_name ? ` · ${s.location_name}` : ""}
                </Text>
              </Pressable>
            );
          })}

          <Text style={[styles.sectionLabel, { marginTop: spacing.md }]}>
            EVIDENCE
          </Text>

          {STATUS_ORDER.map((status) => {
            const meta = STATUS[status];
            const on = !hidden.includes(status);

            return (
              <Pressable
                key={status}
                style={styles.statusRow}
                onPress={() => toggle(status)}
              >
                <View
                  style={[
                    styles.dot,
                    {
                      backgroundColor: on ? meta.color : "transparent",
                      borderColor: meta.color,
                    },
                  ]}
                />

                <Text style={[styles.statusName, !on && styles.statusNameOff]}>
                  {meta.label}
                </Text>

                <Text style={styles.statusCount}>{counts[status] || 0}</Text>
              </Pressable>
            );
          })}

          {selected && (
            <Inspector ship={selected} onClose={() => setSelected(null)} />
          )}

          <Text style={[styles.sectionLabel, { marginTop: spacing.md }]}>
            RANKED BY SCORE
          </Text>

          {visible.length === 0 && (
            <Text style={styles.note}>No ships to show for this scene.</Text>
          )}

          {visible.slice(0, 40).map((s, i) => (
            <Pressable
              key={s.id}
              style={[
                styles.listRow,
                selected && selected.id === s.id && styles.listRowActive,
              ]}
              onPress={() => setSelected(s)}
            >
              <View style={[styles.dot, { backgroundColor: colorFor(s.status) }]} />

              <Text style={styles.listText}>
                #{i + 1} · z {s.z_score != null ? s.z_score.toFixed(1) : "—"}
                {s.ais_length_m != null
                  ? ` · ${Math.round(s.ais_length_m)} m`
                  : s.gfw_length_m != null
                  ? ` · ${Math.round(s.gfw_length_m)} m`
                  : ""}
              </Text>
            </Pressable>
          ))}

          <Text style={styles.footnote}>
            Open water at least 2 km from land only; ships in ports and at
            berths are not searched. Scores are heuristic z-scores, not
            probabilities. Moving ships appear displaced along the radar
            azimuth. Unverified does not mean false alarm: no reference data
            exists for scenes without AIS or GFW coverage.
          </Text>
        </ScrollView>
      </View>

      <View style={styles.mapContainer}>
        <ShipsMap
          ships={visible}
          footprint={scene ? scene.footprint : null}
          selectedId={selected ? selected.id : null}
          onSelect={setSelected}
          fitBounds={fit.bounds}
          fitToken={fit.token}
          colorFor={colorFor}
        />

        {shipsLoading && (
          <View style={styles.mapLoading}>
            <ActivityIndicator color={colors.accent} />
            <Text style={styles.mapLoadingText}>Loading ships...</Text>
          </View>
        )}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, flexDirection: "row", backgroundColor: colors.background },

  sidebar: {
    width: 340,
    backgroundColor: colors.surface,
    borderRightWidth: 1,
    borderRightColor: colors.border,
  },

  sidebarContent: { padding: spacing.lg },

  title: { ...typography.h2, color: colors.text },

  subtitle: {
    ...typography.body,
    color: colors.textSecondary,
    marginTop: 4,
    marginBottom: spacing.lg,
  },

  sectionLabel: {
    ...typography.caption,
    color: colors.textMuted,
    fontWeight: "700",
    letterSpacing: 0.8,
    marginBottom: spacing.sm,
  },

  sceneRow: {
    paddingVertical: 8,
    paddingHorizontal: 10,
    borderRadius: radius.sm,
    marginBottom: 2,
  },

  sceneRowActive: { backgroundColor: colors.surfaceRaised },

  sceneTitle: { ...typography.body, color: colors.textSecondary },

  sceneTitleActive: { color: colors.accent, fontWeight: "600" },

  sceneSub: { ...typography.caption, color: colors.textMuted, marginTop: 1 },

  statusRow: {
    flexDirection: "row",
    alignItems: "center",
    paddingVertical: 7,
    gap: spacing.sm,
  },

  dot: { width: 10, height: 10, borderRadius: 5, borderWidth: 2, borderColor: "transparent" },

  statusName: { ...typography.body, color: colors.text, flex: 1 },

  statusNameOff: { color: colors.textMuted },

  statusCount: { ...typography.caption, color: colors.textMuted },

  inspector: {
    marginTop: spacing.md,
    padding: spacing.md,
    backgroundColor: colors.background,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
  },

  inspectorHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },

  close: { color: colors.textMuted, fontSize: 16, padding: 4 },

  chip: {
    width: "100%",
    height: 240,
    backgroundColor: colors.ink,
    borderRadius: radius.sm,
    marginTop: spacing.sm,
  },

  chipCaption: {
    ...typography.caption,
    color: colors.textMuted,
    lineHeight: 15,
    marginTop: 4,
    marginBottom: spacing.sm,
  },
  pill: {
    flexDirection: "row",
    alignItems: "center",
    alignSelf: "flex-start",
    gap: 6,
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 10,
    paddingVertical: 4,
    marginBottom: spacing.sm,
  },

  pillText: { ...typography.caption, color: colors.text, fontWeight: "600" },

  note: {
    ...typography.caption,
    color: colors.textSecondary,
    lineHeight: 17,
    marginBottom: spacing.sm,
  },

  row: {
    flexDirection: "row",
    justifyContent: "space-between",
    gap: spacing.md,
    paddingVertical: 6,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },

  rowLabel: { ...typography.caption, color: colors.textMuted, flex: 0.9 },

  rowValue: { ...typography.caption, color: colors.text, flex: 1.1, textAlign: "right" },

  listRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    paddingVertical: 6,
    paddingHorizontal: 6,
    borderRadius: radius.sm,
  },

  listRowActive: { backgroundColor: colors.surfaceRaised },

  listText: { ...typography.caption, color: colors.textSecondary },

  footnote: {
    ...typography.caption,
    color: colors.textMuted,
    lineHeight: 16,
    marginTop: spacing.lg,
  },

  mapContainer: { flex: 1 },

  mapLoading: {
    position: "absolute",
    top: spacing.lg,
    left: "50%",
    transform: [{ translateX: -80 }],
    width: 160,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: spacing.sm,
    padding: spacing.sm,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
  },

  mapLoadingText: { ...typography.caption, color: colors.text },

  center: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.background,
  },

  error: { ...typography.body, color: "#E5484D" },
});