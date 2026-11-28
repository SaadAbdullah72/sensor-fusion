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
import {
  getLidarScenes,
  getLidarBuildings,
  getLidarEvaluation,
  lidarChipUrl,
} from "../api/client";
import BuildingsMap from "./BuildingsMap";
import { colors, spacing, radius, typography } from "../theme";

const METHODS = [
  {
    key: "lidar-ndsm",
    label: "LiDAR detector",
    note: "Height above ground, return structure and surface roughness.",
  },
  {
    key: "las-class6",
    label: "Provider class 6",
    note: "The data provider's own building classification, for comparison.",
  },
];

const STATUS = {
  osm_confirmed: {
    label: "Inside reference buildings",
    color: "#4CAF50",
    note: "At least half of this footprint lies inside OpenStreetMap or Overture Maps buildings.",
  },
  osm_partial: {
    label: "Partly in reference",
    color: "#E8A33D",
    note: "10 to 50% inside reference buildings: merged buildings or a partly mapped one.",
  },
  other_method: {
    label: "Other LiDAR method agrees",
    color: "#B388FF",
    note: "Not in the reference datasets, but the second LiDAR method also finds a building here: likely new or unmapped. Supporting evidence only, since both methods use the same point cloud.",
  },
  not_in_osm: {
    label: "No independent support",
    color: "#E5484D",
    note: "Not in the reference datasets and not found by the other method: an unmapped building or a false detection such as a bridge or crane.",
  },
  no_reference: {
    label: "No reference",
    color: "#8A94A6",
    note: "No reference building data was available for this scene.",
  },
};

const STATUS_ORDER = [
  "osm_confirmed",
  "osm_partial",
  "other_method",
  "not_in_osm",
  "no_reference",
];

const colorFor = (status) => (STATUS[status] || STATUS.no_reference).color;

const pct = (v) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);

function Row({ label, value }) {
  return (
    <View style={styles.row}>
      <Text style={styles.rowLabel}>{label}</Text>
      <Text style={styles.rowValue}>{value}</Text>
    </View>
  );
}

function Evaluation({ m }) {
  if (!m || !m.reference) {
    return (
      <Text style={styles.note}>
        No reference evaluation is stored for this scene and method.
      </Text>
    );
  }

  return (
    <View>
      <Text style={styles.note}>Reference: {m.reference}</Text>
      <Row label="Pixel precision" value={pct(m.pixel_precision)} />
      <Row label="Pixel recall" value={pct(m.pixel_recall)} />
      <Row label="Pixel IoU" value={pct(m.pixel_iou)} />
      <Row label="Relaxed (±2 m) precision" value={pct(m.relaxed_precision)} />
      <Row label="Relaxed (±2 m) recall" value={pct(m.relaxed_recall)} />
      <Row
        label="Footprints inside reference"
        value={`${m.objects_confirmed}/${m.objects} (${pct(m.objects_confirmed_share)})`}
      />
      <Row
        label="Reference buildings found"
        value={`${m.ref_found}/${m.ref_total} (${pct(m.ref_recall)})`}
      />
      <Row
        label="Found within ±2 m"
        value={
          m.ref_found_relaxed != null
            ? `${m.ref_found_relaxed}/${m.ref_total}`
            : "—"
        }
      />
      {m.recall_by_size &&
        Object.entries(m.recall_by_size).map(([k, v]) => (
          <Row key={k} label={`  ${k}`} value={`${v[0]}/${v[1]}`} />
        ))}
      <Row
        label="Missed, lower than threshold"
        value={String(m.ref_missed_below_height_threshold)}
      />
      {m.by_reference && Object.keys(m.by_reference).length > 0 && (
        <Text style={[styles.sectionLabel, { marginTop: spacing.sm }]}>
          PER REFERENCE
        </Text>
      )}
      {m.by_reference &&
        Object.entries(m.by_reference).map(([name, r]) => (
          <View key={name}>
            <Row
              label={`${name}: precision / recall`}
              value={`${pct(r.pixel_precision)} / ${pct(r.pixel_recall)}`}
            />
            <Row
              label={`${name}: buildings found`}
              value={`${r.ref_found}/${r.ref_total}`}
            />
          </View>
        ))}
    </View>
  );
}

function Inspector({ b, onClose }) {
  const meta = STATUS[b.status] || STATUS.no_reference;

  return (
    <View style={styles.inspector}>
      <View style={styles.inspectorHeader}>
        <Text style={styles.sectionLabel}>SELECTED FOOTPRINT</Text>

        <Pressable onPress={onClose}>
          <Text style={styles.close}>✕</Text>
        </Pressable>
      </View>

      <Image
        source={{ uri: lidarChipUrl(b.id) }}
        style={styles.chip}
        resizeMode="contain"
      />

      <Text style={styles.chipCaption}>
        Left: hillshade of the LiDAR surface. Right: height above ground. Yellow:
        this footprint. Cyan: reference buildings (OpenStreetMap / Overture Maps). North is up.
      </Text>

      <View style={[styles.pill, { borderColor: meta.color }]}>
        <View style={[styles.dot, { backgroundColor: meta.color }]} />
        <Text style={styles.pillText}>{meta.label}</Text>
      </View>

      <Text style={styles.note}>{meta.note}</Text>

      <Row
        label="Area"
        value={b.area_m2 != null ? `${Math.round(b.area_m2)} m²` : "—"}
      />
      <Row
        label="Height above ground"
        value={b.height_m != null ? `${b.height_m.toFixed(1)} m` : "—"}
      />
      <Row label="Inside reference buildings" value={pct(b.osm_overlap)} />
      <Row label="Inside the other method" value={pct(b.provider_overlap)} />
    </View>
  );
}

export default function BuildingsScreen() {
  const [scenes, setScenes] = useState([]);
  const [sceneId, setSceneId] = useState(null);
  const [method, setMethod] = useState("lidar-ndsm");
  const [buildings, setBuildings] = useState([]);
  const [evaluation, setEvaluation] = useState({});
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [hidden, setHidden] = useState([]);
  const [selected, setSelected] = useState(null);
  const [fit, setFit] = useState({ bounds: null, token: 0 });

  useEffect(() => {
    getLidarScenes()
      .then((list) => {
        setScenes(list);

        const best = [...list].sort(
          (a, b) =>
            (b.counts?.["lidar-ndsm"] || 0) - (a.counts?.["lidar-ndsm"] || 0)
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

    setBusy(true);
    setSelected(null);

    Promise.all([
      getLidarBuildings(sceneId, method),
      getLidarEvaluation(sceneId),
    ])
      .then(([rows, ev]) => {
        if (cancelled) return;

        setBuildings(rows);
        setEvaluation(ev || {});

        const pts = rows.flatMap((r) => r.ring);
        const scene = scenes.find((s) => s.observation_id === sceneId);
        const source = pts.length ? pts : scene?.footprint || [];

        let bounds = null;

        if (source.length) {
          const lats = source.map((p) => p[0]);
          const lons = source.map((p) => p[1]);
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
        if (!cancelled) setBusy(false);
      });

    return () => {
      cancelled = true;
    };
  }, [sceneId, method]);

  const scene = scenes.find((s) => s.observation_id === sceneId) || null;

  const counts = useMemo(() => {
    const c = {};
    for (const b of buildings) {
      c[b.status] = (c[b.status] || 0) + 1;
    }
    return c;
  }, [buildings]);

  const visible = useMemo(
    () => buildings.filter((b) => !hidden.includes(b.status)),
    [buildings, hidden]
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

  const methodInfo = METHODS.find((m) => m.key === method);

  return (
    <View style={styles.container}>
      <View style={styles.sidebar}>
        <ScrollView
          contentContainerStyle={styles.sidebarContent}
          showsVerticalScrollIndicator={false}
        >
          <Text style={styles.title}>LiDAR Buildings</Text>
          <Text style={styles.subtitle}>
            Building footprints from the point cloud, checked against OpenStreetMap and Overture Maps.
          </Text>

          <Text style={styles.sectionLabel}>SCENES</Text>

          {scenes.map((s) => {
            const active = s.observation_id === sceneId;
            const n = s.counts?.["lidar-ndsm"] || 0;

            return (
              <Pressable
                key={s.observation_id}
                style={[styles.sceneRow, active && styles.sceneRowActive]}
                onPress={() => setSceneId(s.observation_id)}
              >
                <Text style={[styles.sceneTitle, active && styles.sceneTitleActive]}>
                  Survey {new Date(s.acquired_at).getFullYear()} · {n} footprints                </Text>

                <Text style={styles.sceneSub} numberOfLines={1}>
                  Observation #{s.observation_id}
                  {s.location_name ? ` · ${s.location_name}` : ""}
                </Text>
              </Pressable>
            );
          })}

          <Text style={[styles.sectionLabel, { marginTop: spacing.md }]}>
            METHOD
          </Text>

          <View style={styles.methodBar}>
            {METHODS.map((m) => (
              <Pressable
                key={m.key}
                style={[styles.methodButton, method === m.key && styles.methodActive]}
                onPress={() => setMethod(m.key)}
              >
                <Text
                  style={[styles.methodText, method === m.key && styles.methodTextActive]}
                >
                  {m.label}
                </Text>
              </Pressable>
            ))}
          </View>

          <Text style={styles.note}>{methodInfo.note}</Text>

          <Text style={[styles.sectionLabel, { marginTop: spacing.md }]}>
            AGREEMENT WITH REFERENCE BUILDINGS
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

          {selected && <Inspector b={selected} onClose={() => setSelected(null)} />}

          <Text style={[styles.sectionLabel, { marginTop: spacing.md }]}>
            EVALUATION VS REFERENCE BUILDINGS
          </Text>

          <Evaluation m={evaluation[method]} />

          <Text style={styles.footnote}>
            Footprints are blobs: touching buildings may be merged, and courtyards are filled. Buildings lower than 2.5 m above ground cannot be detected by design. The references (OpenStreetMap and Overture Maps) are independent of the LiDAR but not perfect: omissions, mapping dates and generalisation, so "no independent support" is not the same as a false detection. "Other LiDAR method agrees" is supporting, not independent, evidence. Bridges, cranes and elevated structures are expected false positives.
          </Text>
        </ScrollView>
      </View>

      <View style={styles.mapContainer}>
        <BuildingsMap
          buildings={visible}
          footprint={scene ? scene.footprint : null}
          selectedId={selected ? selected.id : null}
          onSelect={setSelected}
          fitBounds={fit.bounds}
          fitToken={fit.token}
          colorFor={colorFor}
        />

        {busy && (
          <View style={styles.mapLoading}>
            <ActivityIndicator color={colors.accent} />
            <Text style={styles.mapLoadingText}>Loading...</Text>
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

  methodBar: {
    flexDirection: "row",
    backgroundColor: colors.background,
    borderRadius: radius.md,
    padding: 3,
    marginBottom: spacing.sm,
  },

  methodButton: {
    flex: 1,
    alignItems: "center",
    paddingVertical: 8,
    borderRadius: radius.sm,
  },

  methodActive: { backgroundColor: colors.accent },

  methodText: {
    ...typography.caption,
    color: colors.textSecondary,
    fontWeight: "600",
  },

  methodTextActive: { color: "#fff" },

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
    aspectRatio: 560 / 298,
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

  rowLabel: { ...typography.caption, color: colors.textMuted, flex: 1 },

  rowValue: { ...typography.caption, color: colors.text, flex: 1, textAlign: "right" },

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
    transform: [{ translateX: -70 }],
    width: 140,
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