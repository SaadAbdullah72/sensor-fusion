// components/MapScreen.js

import React, { useEffect, useMemo, useState } from "react";
import {
  View,
  Text,
  Image,
  ActivityIndicator,
  StyleSheet,
  Pressable,
  ScrollView,
  TextInput,
  Linking,
} from "react-native";

import {
  getObservations,
  getCoverage,
  getGeoAIAnalysis,
  askGeoAI,
  getSensors,
  getHeatmap,
  getDetections,
  detectionCropUrl,
  reportUrl,
} from "../api/client";

import { DEFAULT_MAP_CENTER, FUSION_BBOX } from "../config";
import Map from "../components/Map";
import CollapsibleSection from "../components/CollapsibleSection";

import {
  colors,
  spacing,
  radius,
  typography,
  sensorColors,
  getSensorStatus,
} from "../theme";


/* =========================================================
   GEOAI SEVERITY COLORS
   ========================================================= */

const SEVERITY_COLORS = {
  high: "#E5484D",
  medium: "#E8A33D",
  low: "#8A94A6",
  info: "#4CAF50",
};


/* =========================================================
   GEOAI QUESTION HELPERS
   ========================================================= */

const EXAMPLE_QUESTIONS = [
  "Are there any coverage gaps?",
  "How many sensors are in this area?",
  "Is the data stale?",
];


function classifyQuestion(text) {
  const t = text.toLowerCase();

  if (/gap|coverage|missing/.test(t)) {
    return "coverage_gap";
  }

  if (
    /how many sensor|which sensor|sensor type|diversity/.test(t)
  ) {
    return "sensor_diversity";
  }

  if (
    /stale|old|outdated|fresh|recent|refresh/.test(t)
  ) {
    return "staleness";
  }

  return "general";
}


function answerFromResult(intent, result) {
  const recommendations =
    result?.recommendations || [];

  const gapRec = recommendations.find(
    (r) => r.id === "sparse-coverage"
  );

  const diversityRec = recommendations.find(
    (r) => r.id === "low-sensor-diversity"
  );

  const staleRecs = recommendations.filter(
    (r) => r.category === "maintenance"
  );


  if (intent === "coverage_gap") {
    return gapRec
      ? `Yes — ${gapRec.description}`
      : "No significant coverage gap detected in this area.";
  }


  if (intent === "sensor_diversity") {
    return diversityRec
      ? diversityRec.description
      : result?.summary;
  }


  if (intent === "staleness") {
    return staleRecs.length
      ? `${staleRecs.length} sensor(s) have stale data: ${staleRecs
          .map((r) =>
            r.title
              .replace("Stale ", "")
              .replace(" data", "")
          )
          .join(", ")}.`
      : "All sensor data in this area is within the freshness threshold.";
  }


  return result?.summary;
}


function categoryForIntent(intent) {
  if (
    intent === "coverage_gap" ||
    intent === "sensor_diversity"
  ) {
    return "coverage_gap";
  }

  if (intent === "staleness") {
    return "maintenance";
  }

  return null;
}


const SEVERITY_ORDER = {
  high: 0,
  medium: 1,
  low: 2,
};

const HEAT_OPTIONS = [
  { key: "off", label: "Off" },
  { key: "observations", label: "Observations" },
  { key: "detections", label: "Detections" },
];

/* =========================================================
   MAIN SCREEN
   ========================================================= */

export default function MapScreen() {
  const [observations, setObservations] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [heatLayer, setHeatLayer] = useState("off");
  const [heatData, setHeatData] = useState(null);
  const [heatError, setHeatError] = useState(null);
  const [showObjects, setShowObjects] = useState(false);
const [detData, setDetData] = useState(null);
const [detError, setDetError] = useState(null);
const [hiddenClasses, setHiddenClasses] = useState([]);
const [minConf, setMinConf] = useState(0.5);
const [selectedDetection, setSelectedDetection] = useState(null);
const [focus, setFocus] = useState({ bounds: null, token: 0 });


  const [sensors, setSensors] = useState([]);
  const [hiddenSensors, setHiddenSensors] = useState([]);

  const [selectedObservation, setSelectedObservation] =
    useState(null);

  const [mode, setMode] = useState("browse");

  const [coverageResult, setCoverageResult] =
    useState(null);

  const [coverageBounds, setCoverageBounds] =
    useState(null);

  const [coverageLoading, setCoverageLoading] =
    useState(false);

  const [geoaiResult, setGeoaiResult] =
    useState(null);

  const [geoaiBounds, setGeoaiBounds] =
    useState(null);

  const [geoaiLoading, setGeoaiLoading] =
  useState(false);

  const [geoaiError, setGeoaiError] = useState(null);

// "map" = user clicked an area, "place" = area resolved from a place name
  const [areaSource, setAreaSource] = useState(null);


  /* =========================================================
     GEOAI QUESTION STATE
     ========================================================= */

  const [geoaiQuestion, setGeoaiQuestion] =
    useState("");

  const [geoaiAnswer, setGeoaiAnswer] =
    useState(null);

  const [geoaiIntent, setGeoaiIntent] =
    useState(null);


  /* =========================================================
     GEOAI PARAMETERS
     ========================================================= */

  const [geoaiParams, setGeoaiParams] =
    useState({
      min_sensor_diversity: 2,
      min_observation_count: 3,
      stale_low_days: 30,
    });


  /* =========================================================
     GEOAI HIGHLIGHT + HISTORY
     ========================================================= */

  /*
   * Stores the location that should currently be highlighted
   * on the map.
   *
   * Shape:
   *
   * {
   *   lat: number,
   *   lon: number
   * }
   */

  const [geoaiHighlight, setGeoaiHighlight] =
    useState(null);


  /*
   * Session-only log of GeoAI questions and answers.
   *
   * New entries are added to the beginning of the array.
   * Maximum history size = 10.
   */

  const [geoaiHistory, setGeoaiHistory] =
    useState([]);


  /* =========================================================
     GEOAI LOCATE HANDLERS
     ========================================================= */

  function handleLocateRecommendation(rec) {
    if (
      rec?.lat == null ||
      rec?.lon == null
    ) {
      return;
    }

    setGeoaiHighlight({
      lat: rec.lat,
      lon: rec.lon,
    });
  }


  function handleLocateNearest(obs) {
    if (
      obs?.centroid?.lat == null ||
      obs?.centroid?.lon == null
    ) {
      return;
    }

    setGeoaiHighlight({
      lat: obs.centroid.lat,
      lon: obs.centroid.lon,
    });
  }


/* =========================================================
   LOAD OBSERVATIONS
   ========================================================= */

useEffect(() => {
  loadObservations();
}, []);
useEffect(() => {
  if (heatLayer === "off") {
    setHeatData(null);
    setHeatError(null);
    return undefined;
  }

  let cancelled = false;
  setHeatError(null);

  getHeatmap(heatLayer, FUSION_BBOX)
    .then((data) => {
      if (!cancelled) setHeatData(data);
    })
    .catch((err) => {
      if (!cancelled) {
        setHeatData(null);
        setHeatError(err.message);
      }
    });

  return () => {
    cancelled = true;
  };
}, [heatLayer]);
useEffect(() => {
  if (!showObjects || detData) {
    return undefined;
  }

  let cancelled = false;

  getDetections(FUSION_BBOX)
    .then((data) => {
      if (cancelled) return;
      setDetData(data);
      setDetError(null);
      zoomToObjects(data);
    })
    .catch((err) => {
      if (!cancelled) setDetError(err.message);
    });

  return () => {
    cancelled = true;
  };
}, [showObjects]);

const classCounts = useMemo(() => {
  const counts = {};

  for (const d of detData?.items ?? []) {
    if (d.confidence >= minConf) {
      counts[d.class_name] = (counts[d.class_name] || 0) + 1;
    }
  }

  return counts;
}, [detData, minConf]);

const visibleDetections = useMemo(
  () =>
    (detData?.items ?? []).filter(
      (d) => d.confidence >= minConf && !hiddenClasses.includes(d.class_name)
    ),
  [detData, minConf, hiddenClasses]
);

function zoomToObjects(data = detData) {
  if (data && data.extent) {
    setFocus((f) => ({ bounds: data.extent, token: f.token + 1 }));
  }
}

function toggleClass(name) {
  setHiddenClasses((current) =>
    current.includes(name)
      ? current.filter((n) => n !== name)
      : [...current, name]
  );
}
async function loadObservations() {
  try {
    setLoading(true);
    setError(null);

    const [result, sensorList] = await Promise.all([
      getObservations(),
      getSensors(),
    ]);

    setObservations(result || []);
    setSensors(sensorList);
  } catch (err) {
    console.error(err);
    setError("Failed to load observations.");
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
     MAP CLICK
     ========================================================= */

  async function handleMapClick(lat, lon, buffer = 0.25) {
  if (mode === "browse") {
    return;
  }

  const bounds = {
    minLon: lon - buffer,
    minLat: lat - buffer,
    maxLon: lon + buffer,
    maxLat: lat + buffer,
  };

  if (mode === "coverage") {
    try {
      setCoverageLoading(true);
      setCoverageBounds(bounds);

      const result = await getCoverage(bounds);

      setCoverageResult(result);
    } catch (err) {
      console.error(err);
      setCoverageResult(null);
    } finally {
      setCoverageLoading(false);
    }

    return;
  }

  if (mode === "geoai") {
    setAreaSource("map");
    setGeoaiBounds(bounds);
    await runGeoAI(bounds);
  }
}

// bounds = map area; null = resolve the area from the place in the question
async function runGeoAI(bounds) {
  const question = geoaiQuestion.trim();

  if (!bounds && !question) {
    setGeoaiError("Type a question that names a place, or click the map.");
    return;
  }

  try {
    setGeoaiLoading(true);
    setGeoaiError(null);
    setGeoaiHighlight(null);

    const result = bounds
      ? await getGeoAIAnalysis(bounds, geoaiParams)
      : await askGeoAI(question, geoaiParams);

    if (!bounds) {
      const b = result.bbox;

      setGeoaiBounds({
        minLon: b.min_lon,
        minLat: b.min_lat,
        maxLon: b.max_lon,
        maxLat: b.max_lat,
      });
      setAreaSource("place");
      setGeoaiHighlight({
        lat: (b.min_lat + b.max_lat) / 2,
        lon: (b.min_lon + b.max_lon) / 2,
      });
    }

    setGeoaiResult(result);

    if (question) {
      const intent = classifyQuestion(question);
      const answer =
        result.nl_answer ||
        answerFromResult(intent, result) ||
        "No answer available.";

      setGeoaiIntent(intent);
      setGeoaiAnswer(answer);
      setGeoaiHistory((prev) =>
        [{ question, answer, timestamp: Date.now() }, ...prev].slice(0, 10)
      );
    } else {
      setGeoaiIntent(null);
      setGeoaiAnswer(null);
    }
  } catch (err) {
    console.error(err);
    setGeoaiResult(null);
    setGeoaiAnswer(null);
    setGeoaiIntent(null);
    setGeoaiError(
      err.offline
        ? "GeoAI service is offline. Start it and try again."
        : err.message
    );
  } finally {
    setGeoaiLoading(false);
  }
}

function handleAsk() {
  if (geoaiLoading) return;
  runGeoAI(areaSource === "map" ? geoaiBounds : null);
}

function clearGeoAIArea() {
  setGeoaiBounds(null);
  setAreaSource(null);
  setGeoaiResult(null);
  setGeoaiAnswer(null);
  setGeoaiIntent(null);
  setGeoaiHighlight(null);
  setGeoaiError(null);
}


  /* =========================================================
     FILTER OBSERVATIONS
     ========================================================= */

  const filteredObservations = observations.filter(
  (observation) => !hiddenSensors.includes(observation.sensor_id)
);


  /* =========================================================
     SENSOR LIST
     ========================================================= */

  function renderSensorList() {
  return sensors.map((sensor) => {
    const sensorId = sensor.sensor_id;
    const color = sensorColors[sensor.sensor_type] || colors.accent;

    const sensorObs = observations.filter(
      (o) => o.sensor_id === sensorId
    );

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
        style={styles.sensorRow}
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
     LOADING STATE
     ========================================================= */

  if (loading) {
    return (
      <View style={styles.center}>

        <ActivityIndicator
          color={colors.accent}
        />

        <Text
          style={styles.loadingText}
        >
          Loading observations...
        </Text>

      </View>
    );
  }


  /* =========================================================
     ERROR STATE
     ========================================================= */

  if (error) {
    return (
      <View style={styles.center}>

        <Text
          style={styles.errorText}
        >
          {error}
        </Text>

        <Pressable
          style={styles.retryButton}
          onPress={loadObservations}
        >
          <Text
            style={styles.retryText}
          >
            Retry
          </Text>
        </Pressable>

      </View>
    );
  }


  /* =========================================================
     MAIN UI
     ========================================================= */

  return (
    <View
      style={styles.container}
    >

      {/* =====================================================
          SIDEBAR
          ===================================================== */}

      <View
        style={styles.sidebar}
      >

        <ScrollView
          contentContainerStyle={
            styles.sidebarContent
          }
          showsVerticalScrollIndicator={
            false
          }
        >

          <Text
            style={styles.title}
          >
            Sensor Map
          </Text>

          <Text
            style={styles.subtitle}
          >
            Explore observations across all sensors
          </Text>


          {/* =================================================
              MODE SELECTOR
              ================================================= */}

          <View
            style={styles.modeContainer}
          >

            {/* Browse */}

            <Pressable
              style={[
                styles.modeButton,
                mode === "browse" &&
                  styles.modeButtonActive,
              ]}
              onPress={() => {
                setMode("browse");
                setGeoaiError(null);
                setAreaSource(null);

                setCoverageResult(null);
                setCoverageBounds(null);

                setGeoaiResult(null);
                setGeoaiBounds(null);

                setGeoaiAnswer(null);
                setGeoaiIntent(null);

                setGeoaiHighlight(null);
              }}
            >
              <Text
                style={[
                  styles.modeText,
                  mode === "browse" &&
                    styles.modeTextActive,
                ]}
              >
                Browse
              </Text>
            </Pressable>


            {/* Coverage */}

            <Pressable
              style={[
                styles.modeButton,
                mode === "coverage" &&
                  styles.modeButtonActive,
              ]}
              onPress={() => {
                setMode("coverage");
                setGeoaiError(null);
                setAreaSource(null);
                setSelectedObservation(null);

                setGeoaiResult(null);
                setGeoaiAnswer(null);
                setGeoaiIntent(null);
                setGeoaiBounds(null);
                setGeoaiHighlight(null);
              }}
            >
              <Text
                style={[
                  styles.modeText,
                  mode === "coverage" &&
                    styles.modeTextActive,
                ]}
              >
                Coverage
              </Text>
            </Pressable>


            {/* GeoAI */}

            <Pressable
              style={[
                styles.modeButton,
                mode === "geoai" &&
                  styles.modeButtonActive,
              ]}
              onPress={() => {
                setMode("geoai");
                setGeoaiError(null);
                setAreaSource(null);

                setSelectedObservation(null);

                setGeoaiResult(null);
                setGeoaiAnswer(null);
                setGeoaiIntent(null);
                setGeoaiBounds(null);
                setGeoaiHighlight(null);
              }}
            >
              <Text
                style={[
                  styles.modeText,
                  mode === "geoai" &&
                    styles.modeTextActive,
                ]}
              >
                GeoAI
              </Text>
            </Pressable>

          </View>


          {/* =================================================
              MODE HINT
              ================================================= */}

          {mode === "browse" && (
            <Text
              style={styles.hint}
            >
              Click an observation marker to inspect it.
            </Text>
          )}

          {mode === "coverage" && (
            <Text
              style={styles.hint}
            >
              Click anywhere on the map to query sensor
              coverage.
            </Text>
          )}

          {mode === "geoai" && (
  <Text style={styles.hint}>
    Type a question and press Enter or Ask. Name a place, or click the map to pick an area.
  </Text>
)}


          {/* =================================================
              GEOAI PANEL
              ================================================= */}

          {mode === "geoai" && (
  <GeoAIPanel
    params={geoaiParams}
    setParams={setGeoaiParams}
    question={geoaiQuestion}
    setQuestion={setGeoaiQuestion}
    onAsk={handleAsk}
    loading={geoaiLoading}
    hasArea={!!geoaiBounds}
    onClearArea={clearGeoAIArea}
  />
)}
{/* =================================================
    HEATMAP
    ================================================= */}

<View style={styles.section}>
  <Text style={styles.sectionLabel}>HEATMAP</Text>

  <View style={styles.modeContainer}>
    {HEAT_OPTIONS.map((option) => (
      <Pressable
        key={option.key}
        style={[
          styles.modeButton,
          heatLayer === option.key && styles.modeButtonActive,
        ]}
        onPress={() => setHeatLayer(option.key)}
      >
        <Text
          style={[
            styles.modeText,
            heatLayer === option.key && styles.modeTextActive,
          ]}
        >
          {option.label}
        </Text>
      </Pressable>
    ))}
  </View>

  {heatError && (
    <Text style={styles.errorText}>{heatError}</Text>
  )}

  {heatData && (
    <Text style={styles.hint}>
      {heatLayer === "observations"
        ? `Overlapping observations per cell (peak: ${heatData.max}).`
        : `${heatData.count} detected objects.`}
    </Text>
  )}
</View>
{/* =================================================
    DETECTED OBJECTS
    ================================================= */}

<View style={styles.section}>
  <Text style={styles.sectionLabel}>DETECTED OBJECTS</Text>

  <View style={styles.modeContainer}>
    {[
      ["Hide", false],
      ["Show", true],
    ].map(([label, value]) => (
      <Pressable
        key={label}
        style={[
          styles.modeButton,
          showObjects === value && styles.modeButtonActive,
        ]}
        onPress={() => {
          setShowObjects(value);
          if (!value) setSelectedDetection(null);
        }}
      >
        <Text
          style={[
            styles.modeText,
            showObjects === value && styles.modeTextActive,
          ]}
        >
          {label}
        </Text>
      </Pressable>
    ))}
  </View>

  {detError && <Text style={styles.errorText}>{detError}</Text>}

  {showObjects && detData && (
    <>
      <Text style={styles.hint}>Minimum confidence</Text>

      <View style={styles.chipRow}>
        {[0.3, 0.5, 0.7].map((v) => (
          <Pressable
            key={v}
            style={[styles.chip, minConf === v && styles.chipActive]}
            onPress={() => setMinConf(v)}
          >
            <Text
              style={[
                styles.chipText,
                minConf === v && styles.chipTextActive,
              ]}
            >
              {Math.round(v * 100)}%
            </Text>
          </Pressable>
        ))}
      </View>

      {detData.classes.map((c) => {
        const visible = !hiddenClasses.includes(c.name);

        return (
          <Pressable
            key={c.name}
            style={styles.sensorRow}
            onPress={() => toggleClass(c.name)}
          >
            <View
              style={[
                styles.dot,
                {
                  backgroundColor: visible ? c.color : "transparent",
                  borderColor: c.color,
                },
              ]}
            />

            <View style={styles.sensorInfo}>
              <Text
                style={[
                  styles.sensorName,
                  !visible && styles.sensorNameInactive,
                ]}
              >
                {c.name}
              </Text>
            </View>

            <Text style={styles.sensorCount}>
              {classCounts[c.name] || 0}
            </Text>
          </Pressable>
        );
      })}

      <Pressable
        style={[styles.locateButton, { marginTop: spacing.sm }]}
        onPress={() => zoomToObjects()}
      >
        <Text style={styles.locateButtonText}>Zoom to objects →</Text>
      </Pressable>
    </>
  )}
</View>
{/* =================================================
    REPORT
    ================================================= */}

<View style={styles.section}>
  <Text style={styles.sectionLabel}>REPORT</Text>

  <Pressable
    style={styles.retryButton}
    onPress={() =>
      Linking.openURL(
        reportUrl(geoaiBounds || coverageBounds || FUSION_BBOX)
      )
    }
  >
    <Text style={styles.retryText}>Generate PDF report</Text>
  </Pressable>

  <Text style={[styles.hint, { marginTop: spacing.sm }]}>
    Uses the area selected in Coverage or GeoAI mode, otherwise the demo area.
  </Text>
</View>

          {/* =================================================
              SENSOR LIST
              ================================================= */}

          <View
            style={styles.section}
          >

            <Text
              style={styles.sectionLabel}
            >
              SENSORS
            </Text>

            {renderSensorList()}

          </View>


          {/* =================================================
              SUMMARY
              ================================================= */}

          <View
            style={styles.summaryCard}
          >

            <Text
              style={styles.summaryLabel}
            >
              VISIBLE OBSERVATIONS
            </Text>

            <Text
              style={styles.summaryValue}
            >
              {
                filteredObservations.length
              }
            </Text>

            <Text
              style={styles.summarySubtext}
            >
              of {observations.length} total observations
            </Text>

          </View>


          {/* =================================================
              COVERAGE RESULTS
              ================================================= */}

          {mode === "coverage" && (
            <CoveragePanel
              result={
                coverageResult
              }
              loading={
                coverageLoading
              }
            />
          )}


          {/* =================================================
              GEOAI RESULTS
              ================================================= */}

          {mode === "geoai" && (
            <GeoAIResultsPanel
  result={geoaiResult}
  loading={geoaiLoading}
  error={geoaiError}
  answer={geoaiAnswer}
              intent={
                geoaiIntent
              }
              onLocate={
                handleLocateRecommendation
              }
              onLocateNearest={
                handleLocateNearest
              }
            />
          )}


          {/* =================================================
              DEPLOYMENT SUGGESTIONS
              ================================================= */}

          {mode === "geoai" && (
            <DeploymentSuggestions
              suggestions={
                geoaiResult?.deployment_suggestions
              }
              onLocate={
                setGeoaiHighlight
              }
            />
          )}


          {/* =================================================
              SESSION HISTORY
              ================================================= */}

          {mode === "geoai" && (
            <GeoAIHistory
              history={
                geoaiHistory
              }
            />
          )}


          {/* =================================================
              OBSERVATION INSPECTOR
              ================================================= */}

          {selectedObservation &&
            mode === "browse" && (
              <ObservationInspector
                observation={
                  selectedObservation
                }
                onClose={() =>
                  setSelectedObservation(
                    null
                  )
                }
              />
            )}
            {selectedDetection && (
  <DetectionInspector
    detection={selectedDetection}
    onClose={() => setSelectedDetection(null)}
  />
)}

        </ScrollView>

      </View>


      {/* =====================================================
          MAP
          ===================================================== */}

      <View
        style={styles.mapContainer}
      >

        <Map

          observations={filteredObservations}

          onSelectObservation={
            setSelectedObservation
          }
          selectedDetectionId={selectedDetection ? selectedDetection.id : null}
onSelectDetection={setSelectedDetection}
detections={showObjects ? visibleDetections : null}
focusBounds={focus.bounds}
focusToken={focus.token}

          onMapClick={
            handleMapClick
          }

          coverageQueryBounds={
            mode === "coverage"
              ? coverageBounds
              : mode === "geoai"
                ? geoaiBounds
                : null
          }

          geoaiRecommendations={
            mode === "geoai"
              ? geoaiResult?.recommendations ||
                []
              : []
          }

          deploymentSuggestions={
            mode === "geoai"
              ? geoaiResult?.deployment_suggestions ||
                []
              : []
          }

          /*
           * Tells Map.web.js which GeoAI location
           * should be flown to.
           */

          geoaiHighlight={
            mode === "geoai"
              ? geoaiHighlight
              : null
          }

          observationsInteractive={
  mode === "browse"
}

heatPoints={heatData ? heatData.points : null}
heatMax={heatData ? heatData.max : 1}
heatRadius={heatLayer === "observations" ? 30 : 16}

center={DEFAULT_MAP_CENTER}

zoom={11}
        />


        {/* ===================================================
            GEOAI LOADING INDICATOR
            =================================================== */}

        {mode === "geoai" &&
          geoaiLoading && (
            <View
              style={styles.mapLoading}
            >

              <ActivityIndicator
                color={
                  colors.accent
                }
              />

              <Text
                style={
                  styles.mapLoadingText
                }
              >
                Running GeoAI analysis...
              </Text>

            </View>
          )}

      </View>

    </View>
  );
}


/* =========================================================
   GEOAI PANEL
   ========================================================= */

function GeoAIPanel({
  params,
  setParams,
  question,
  setQuestion,
  onAsk,
  loading,
  hasArea,
  onClearArea,
}) {

  function updateParam(
    key,
    amount,
    min,
    max
  ) {
    setParams((current) => ({
      ...current,
      [key]: Math.max(
        min,
        Math.min(
          max,
          current[key] + amount
        )
      ),
    }));
  }


  return (
    <View
      style={styles.geoaiCard}
    >

      <Text
        style={styles.geoaiTitle}
      >
        Ask GeoAI
      </Text>


      {/* QUERY INPUT */}

<View style={styles.askRow}>
  <TextInput
    style={[styles.queryInput, styles.askInput]}
    placeholder="e.g. Coverage gaps near Oklahoma City?"
    placeholderTextColor={colors.textMuted}
    value={question}
    onChangeText={setQuestion}
    onSubmitEditing={onAsk}
    returnKeyType="search"
  />

  <Pressable
    style={[styles.askButton, loading && styles.askButtonDisabled]}
    onPress={onAsk}
    disabled={loading}
  >
    <Text style={styles.askButtonText}>
      {loading ? "…" : "Ask"}
    </Text>
  </Pressable>
</View>


      {/* EXAMPLE QUESTIONS */}

      <View
        style={styles.chipRow}
      >

        {EXAMPLE_QUESTIONS.map(
          (q) => (
            <Pressable
              key={q}
              style={styles.chip}
              onPress={() =>
                setQuestion(q)
              }
            >
              <Text
                style={
                  styles.chipText
                }
              >
                {q}
              </Text>
            </Pressable>
          )
        )}

      </View>


      {/* QUERY HINT */}

<Text style={styles.hint}>
  Uses the area you clicked on the map, or the place named in your question.
</Text>

{hasArea && (
  <Pressable onPress={onClearArea}>
    <Text style={styles.clearAreaText}>
      ✕ Clear selected area
    </Text>
  </Pressable>
)}


      {/* ADVANCED PARAMETERS */}

      <CollapsibleSection
        title="Advanced parameters"
      >

        {/* MIN SENSOR DIVERSITY */}

        <Text
          style={
            styles.parameterLabel
          }
        >
          Min Sensor Diversity
        </Text>

        <View
          style={styles.stepper}
        >

          <Pressable
            style={
              styles.stepperButton
            }
            onPress={() =>
              updateParam(
                "min_sensor_diversity",
                -1,
                1,
                5
              )
            }
          >
            <Text
              style={
                styles.stepperText
              }
            >
              −
            </Text>
          </Pressable>

          <Text
            style={
              styles.stepperValue
            }
          >
            {
              params.min_sensor_diversity
            }
          </Text>

          <Pressable
            style={
              styles.stepperButton
            }
            onPress={() =>
              updateParam(
                "min_sensor_diversity",
                1,
                1,
                5
              )
            }
          >
            <Text
              style={
                styles.stepperText
              }
            >
              +
            </Text>
          </Pressable>

        </View>


        {/* MIN OBSERVATION COUNT */}

        <Text
          style={
            styles.parameterLabel
          }
        >
          Min Observation Count
        </Text>

        <View
          style={styles.stepper}
        >

          <Pressable
            style={
              styles.stepperButton
            }
            onPress={() =>
              updateParam(
                "min_observation_count",
                -1,
                1,
                20
              )
            }
          >
            <Text
              style={
                styles.stepperText
              }
            >
              −
            </Text>
          </Pressable>

          <Text
            style={
              styles.stepperValue
            }
          >
            {
              params.min_observation_count
            }
          </Text>

          <Pressable
            style={
              styles.stepperButton
            }
            onPress={() =>
              updateParam(
                "min_observation_count",
                1,
                1,
                20
              )
            }
          >
            <Text
              style={
                styles.stepperText
              }
            >
              +
            </Text>
          </Pressable>

        </View>


        {/* STALE THRESHOLD */}

        <Text
          style={
            styles.parameterLabel
          }
        >
          Stale Threshold (days)
        </Text>

        <View
          style={styles.stepper}
        >

          <Pressable
            style={
              styles.stepperButton
            }
            onPress={() =>
              updateParam(
                "stale_low_days",
                -7,
                7,
                365
              )
            }
          >
            <Text
              style={
                styles.stepperText
              }
            >
              −
            </Text>
          </Pressable>

          <Text
            style={
              styles.stepperValue
            }
          >
            {
              params.stale_low_days
            }
          </Text>

          <Pressable
            style={
              styles.stepperButton
            }
            onPress={() =>
              updateParam(
                "stale_low_days",
                7,
                7,
                365
              )
            }
          >
            <Text
              style={
                styles.stepperText
              }
            >
              +
            </Text>
          </Pressable>

        </View>

      </CollapsibleSection>

    </View>
  );
}


/* =========================================================
   GEOAI RESULTS PANEL
   ========================================================= */

function GeoAIResultsPanel({
  result,
  loading,
  error,
  answer,
  intent,
  onLocate,
  onLocateNearest,
}) {

  if (loading) {
    return (
      <View
        style={styles.coverageCard}
      >

        <ActivityIndicator
          color={
            colors.accent
          }
        />

        <Text
          style={
            styles.coverageLoadingText
          }
        >
          Running GeoAI analysis...
        </Text>

      </View>
    );
  }
  if (error) {
  return (
    <View style={styles.errorCard}>
      <Text style={styles.errorCardText}>
        {error}
      </Text>
    </View>
  );
}

  if (!result) {
    return null;
  }


  /* =======================================================
     DETERMINE CATEGORY TO DISPLAY
     ======================================================= */

  const category =
    categoryForIntent(intent);


  /* =======================================================
     FILTER + SORT RECOMMENDATIONS
     ======================================================= */

  const recs = [
    ...(result.recommendations || []),
  ]
    .filter(
      (r) =>
        !category ||
        r.category === category
    )
    .sort(
      (a, b) =>
        (SEVERITY_ORDER[
          a.severity
        ] ?? 99) -
        (SEVERITY_ORDER[
          b.severity
        ] ?? 99)
    );


  return (
    <View>

      {/* =================================================
          DIRECT ANSWER
          ================================================= */}

      {answer && (
        <View
          style={styles.answerCard}
        >

          <Text
            style={styles.answerText}
          >
            {answer}
          </Text>

        </View>
      )}


      {/* =================================================
          NEAREST DATA FALLBACK
          ================================================= */}

      <NearestDataCard
        nearest={
          result.nearest
        }
        onLocate={
          onLocateNearest
        }
      />


      {/* =================================================
          SUPPORTING DATA / ANALYSIS
          ================================================= */}

      <Text
        style={styles.sectionLabel}
      >
        {answer
          ? "SUPPORTING DATA"
          : "ANALYSIS"}
      </Text>


      <Text style={styles.analysisSummary}>
  {result.summary}
</Text>


      {/* =================================================
          RECOMMENDATION CARDS
          ================================================= */}

      {recs.length === 0 ? (

        result.nearest &&
        result.nearest.length > 0 ? (

          <Text
            style={styles.hint}
          >
            No observations were found inside this area.
          </Text>

        ) : (

          <Text
            style={styles.hint}
          >
            No issues flagged for this area.
          </Text>

        )

      ) : (

        recs.map(
          (rec) => (
            <RecommendationCard
              key={rec.id}
              rec={rec}
              onLocate={
                onLocate
              }
            />
          )
        )

      )}

    </View>
  );
}


/* =========================================================
   RECOMMENDATION CARD
   ========================================================= */

function RecommendationCard({
  rec,
  onLocate,
}) {

  const severityColor =
    SEVERITY_COLORS[
      rec.severity
    ] ||
    colors.textMuted;


  return (
    <View
      style={
        styles.recommendationCard
      }
    >

      {/* =================================================
          HEADER
          ================================================= */}

      <View
        style={
          styles.recommendationHeader
        }
      >

        <View
          style={[
            styles.severityDot,
            {
              backgroundColor:
                severityColor,
            },
          ]}
        />

        <Text
          style={
            styles.recommendationTitle
          }
        >
          {rec.title}
        </Text>

        <Text
          style={[
            styles.severityText,
            {
              color:
                severityColor,
            },
          ]}
        >
          {rec.severity}
        </Text>

      </View>


      {/* =================================================
          DESCRIPTION
          ================================================= */}

      <Text
        style={
          styles.recommendationDescription
        }
      >
        {rec.description}
      </Text>


      {/* =================================================
          REASONING TRACE
          ================================================= */}

      <CollapsibleSection
        title="Why this was flagged"
      >

        <InspectorRow
          label="Rule"
          value={
            rec.rule || "—"
          }
        />

        <InspectorRow
          label="Threshold"
          value={
            rec.threshold != null
              ? String(
                  rec.threshold
                )
              : "—"
          }
        />

        <InspectorRow
          label="Measured"
          value={
            rec.measured != null
              ? String(
                  rec.measured
                )
              : "—"
          }
        />

        <InspectorRow
          label="Category"
          value={
            rec.category || "—"
          }
        />

      </CollapsibleSection>


      {/* =================================================
          LOCATE BUTTON
          ================================================= */}

      <Pressable
        style={
          styles.locateButton
        }
        onPress={() =>
          onLocate(rec)
        }
      >

        <Text
          style={
            styles.locateButtonText
          }
        >
          Show on map →
        </Text>

      </Pressable>

    </View>
  );
}


/* =========================================================
   DEPLOYMENT SUGGESTIONS
   ========================================================= */

function DeploymentSuggestions({
  suggestions,
  onLocate,
}) {
  if (
    !suggestions ||
    suggestions.length === 0
  ) {
    return null;
  }


  return (
    <View>

      <Text
        style={styles.sectionLabel}
      >
        SUGGESTED DEPLOYMENT AREAS
      </Text>


      {suggestions.map(
        (sug, i) => (
          <Pressable
            key={i}
            style={
              styles.deploySuggestionCard
            }
            onPress={() =>
              onLocate({
                lat: sug.lat,
                lon: sug.lon,
              })
            }
          >

            <Text
              style={
                styles.deploySuggestionTitle
              }
            >
              {Number(sug.lat).toFixed(4)},{" "}
              {Number(sug.lon).toFixed(4)}
            </Text>

            <Text
              style={
                styles.deploySuggestionReason
              }
            >
              {sug.reason}
            </Text>

          </Pressable>
        )
      )}

    </View>
  );
}


/* =========================================================
   NEAREST DATA CARD
   ========================================================= */

function NearestDataCard({
  nearest,
  onLocate,
}) {

  if (
    !nearest ||
    nearest.length === 0
  ) {
    return null;
  }


  return (
    <View
      style={styles.answerCard}
    >

      <Text
        style={styles.nearestTitle}
      >
        No data in this area. Nearest observations:
      </Text>


      {nearest.map(
        (obs, index) => {

          const sensorName =
  obs.sensor_name || obs.sensor_type || "Unknown sensor";


          const distance =
            Number(
              obs.distance_km
            );


          return (
            <Pressable
              key={
                obs.observation_id ??
                `${sensorName}-${index}`
              }
              style={
                styles.nearestRow
              }
              onPress={() =>
                onLocate(obs)
              }
            >

              <View
                style={
                  styles.nearestInfo
                }
              >

                <Text
                  style={
                    styles.nearestSensor
                  }
                >
                  {sensorName}
                </Text>

                {obs.observation_id !=
                  null && (
                  <Text
                    style={
                      styles.nearestObservationId
                    }
                  >
                    Observation #
                    {obs.observation_id}
                  </Text>
                )}

              </View>


              <Text
                style={
                  styles.nearestDistance
                }
              >
                {Number.isFinite(
                  distance
                )
                  ? `${distance.toLocaleString()} km`
                  : "—"}
              </Text>

            </Pressable>
          );
        }
      )}

    </View>
  );
}


/* =========================================================
   GEOAI HISTORY
   ========================================================= */

function GeoAIHistory({
  history,
}) {

  if (
    !history ||
    history.length === 0
  ) {
    return null;
  }


  return (
    <CollapsibleSection
      title={`Session history (${history.length})`}
    >

      {history.map(
        (entry, index) => (

          <View
            key={
              `${entry.timestamp}-${index}`
            }
            style={
              styles.historyRow
            }
          >

            <Text
              style={
                styles.historyQuestion
              }
            >
              {entry.question}
            </Text>

            <Text
              style={
                styles.historyAnswer
              }
              numberOfLines={2}
            >
              {entry.answer}
            </Text>

          </View>

        )
      )}

    </CollapsibleSection>
  );
}


/* =========================================================
   COVERAGE PANEL
   ========================================================= */

function CoveragePanel({
  result,
  loading,
}) {

  if (loading) {
    return (
      <View
        style={
          styles.coverageCard
        }
      >

        <ActivityIndicator
          color={
            colors.accent
          }
        />

        <Text
          style={
            styles.coverageLoadingText
          }
        >
          Checking coverage...
        </Text>

      </View>
    );
  }


  if (!result) {
    return null;
  }


  return (
    <View
      style={
        styles.coverageCard
      }
    >

      <Text
        style={
          styles.sectionLabel
        }
      >
        COVERAGE
      </Text>


      {result.sensors &&
        Object.entries(
          result.sensors
        ).map(
          ([sensorName, obsIds]) => (

            <View
              key={sensorName}
              style={
                styles.coverageRow
              }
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
                {Array.isArray(
                  obsIds
                )
                  ? obsIds.length
                  : "—"}
              </Text>

            </View>

          )
        )}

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

      <View
        style={
          styles.inspectorHeader
        }
      >

        <Text
          style={
            styles.sectionLabel
          }
        >
          OBSERVATION
        </Text>

        <Pressable
          onPress={onClose}
        >

          <Text
            style={
              styles.closeButton
            }
          >
            ✕
          </Text>

        </Pressable>

      </View>


      {/* DETAILS */}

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
          value={
            observation.sensor_type
          }
        />

        <InspectorRow
          label="Acquired"
          value={
            new Date(
              observation.acquired_at
            ).toLocaleString()
          }
        />

        <InspectorRow
          label="Location"
          value={
            observation.location_name ||
            "—"
          }
        />

      </CollapsibleSection>


      {/* TECHNICAL */}

      <CollapsibleSection
        title="Technical"
      >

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
          value={
            observation.crs ||
            "—"
          }
        />

        <InspectorRow
          label="Format"
          value={
            observation.file_format
          }
        />

        <InspectorRow
          label="Observation ID"
          value={
            `#${observation.observation_id}`
          }
        />

      </CollapsibleSection>

    </View>
  );
}
function DetectionInspector({ detection, onClose }) {
  return (
    <View>
      <View style={styles.inspectorHeader}>
        <Text style={styles.sectionLabel}>DETECTED OBJECT</Text>

        <Pressable onPress={onClose}>
          <Text style={styles.closeButton}>✕</Text>
        </Pressable>
      </View>

      {detection.filename && (
        <Image
          source={{ uri: detectionCropUrl(detection.id) }}
          style={styles.detectionCrop}
          resizeMode="contain"
        />
      )}

      <InspectorRow label="Class" value={detection.class_name} />
      <InspectorRow
        label="Confidence"
        value={`${Math.round(detection.confidence * 100)}%`}
      />
      <InspectorRow label="Latitude" value={detection.lat.toFixed(6)} />
      <InspectorRow label="Longitude" value={detection.lon.toFixed(6)} />
      <InspectorRow label="Source photo" value={detection.filename || "—"} />
    </View>
  );
}

/* =========================================================
   INSPECTOR ROW
   ========================================================= */

function InspectorRow({
  label,
  value,
}) {

  return (
    <View
      style={
        styles.inspectorRow
      }
    >

      <Text
        style={
          styles.inspectorLabel
        }
      >
        {label}
      </Text>

      <Text
        style={
          styles.inspectorValue
        }
      >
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
    backgroundColor:
      colors.background,
  },


  /* =======================================================
     SIDEBAR
     ======================================================= */

  sidebar: {
    width: 340,
    backgroundColor:
      colors.surface,
    borderRightWidth: 1,
    borderRightColor:
      colors.border,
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
    color:
      colors.textSecondary,
    marginTop: 4,
    marginBottom:
      spacing.lg,
  },


  /* =======================================================
     MODE SELECTOR
     ======================================================= */

  modeContainer: {
    flexDirection: "row",
    backgroundColor:
      colors.background,
    borderRadius:
      radius.md,
    padding: 3,
    marginBottom:
      spacing.sm,
  },

  modeButton: {
    flex: 1,
    alignItems: "center",
    paddingVertical: 8,
    borderRadius:
      radius.sm,
  },

  modeButtonActive: {
    backgroundColor:
      colors.accent,
  },

  modeText: {
    ...typography.caption,
    color:
      colors.textSecondary,
    fontWeight: "600",
  },

  modeTextActive: {
    color: "#fff",
  },


  /* =======================================================
     HINT
     ======================================================= */

  hint: {
    ...typography.caption,
    color: colors.textMuted,
    marginBottom:
      spacing.md,
    lineHeight: 17,
  },


  /* =======================================================
     SECTION
     ======================================================= */

  section: {
    marginTop:
      spacing.md,
    marginBottom:
      spacing.md,
  },

  sectionLabel: {
    ...typography.caption,
    color: colors.textMuted,
    fontWeight: "700",
    letterSpacing: 0.8,
    marginBottom:
      spacing.sm,
  },


  /* =======================================================
     SENSOR LIST
     ======================================================= */

  sensorRow: {
    flexDirection: "row",
    alignItems: "flex-start",
    paddingVertical: 8,
    gap: spacing.sm,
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


  /* =======================================================
     SUMMARY
     ======================================================= */

  summaryCard: {
    backgroundColor:
      colors.background,
    borderWidth: 1,
    borderColor:
      colors.border,
    borderRadius:
      radius.md,
    padding: spacing.md,
    marginBottom:
      spacing.md,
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
    color:
      colors.textSecondary,
    marginTop: 2,
  },


  /* =======================================================
     MAP
     ======================================================= */

  mapContainer: {
    flex: 1,
  },

  mapLoading: {
    position: "absolute",
    top: spacing.lg,
    left: "50%",
    transform: [
      {
        translateX: -100,
      },
    ],
    width: 200,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: spacing.sm,
    padding: spacing.sm,
    backgroundColor:
      colors.surface,
    borderRadius:
      radius.md,
    borderWidth: 1,
    borderColor:
      colors.border,
  },

  mapLoadingText: {
    ...typography.caption,
    color: colors.text,
  },


  /* =======================================================
     GEOAI CARD
     ======================================================= */

  geoaiCard: {
    backgroundColor:
      colors.background,
    borderWidth: 1,
    borderColor:
      colors.border,
    borderRadius:
      radius.md,
    padding: spacing.md,
    marginBottom:
      spacing.md,
  },

  geoaiTitle: {
    ...typography.body,
    color: colors.text,
    fontWeight: "700",
    marginBottom:
      spacing.md,
  },


  /* =======================================================
     GEOAI QUERY INPUT
     ======================================================= */

  queryInput: {
    backgroundColor:
      colors.surface,
    borderWidth: 1,
    borderColor:
      colors.border,
    borderRadius:
      radius.sm,
    paddingHorizontal: 10,
    paddingVertical: 8,
    color:
      colors.textPrimary,
    fontSize: 13,
    marginBottom:
      spacing.sm,
  },


  /* =======================================================
     EXAMPLE QUESTION CHIPS
     ======================================================= */

  chipRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 6,
    marginBottom:
      spacing.sm,
  },

  chip: {
    backgroundColor:
      colors.surfaceRaised,
    borderRadius: 12,
    paddingHorizontal: 10,
    paddingVertical: 5,
  },

  chipText: {
    ...typography.caption,
    fontSize: 11,
    color:
      colors.textSecondary,
  },
  chipActive: {
  backgroundColor: colors.accent,
},

  chipTextActive: {
  color: "#fff",
  fontWeight: "600",
},


  /* =======================================================
     GEOAI ANSWER
     ======================================================= */

  answerCard: {
    backgroundColor:
      colors.surfaceRaised,
    borderLeftWidth: 3,
    borderLeftColor:
      colors.accent,
    borderRadius:
      radius.sm,
    padding: spacing.sm,
    marginBottom:
      spacing.md,
  },

  answerText: {
    ...typography.body,
    color:
      colors.textPrimary,
    fontWeight: "600",
    lineHeight: 19,
  },
  analysisSummary: {
  ...typography.body,
  color: colors.textPrimary,
  marginBottom: spacing.sm,
  lineHeight: 19,
},


  /* =======================================================
     NEAREST DATA
     ======================================================= */

  nearestTitle: {
    ...typography.body,
    color:
      colors.textPrimary,
    fontWeight: "600",
    marginBottom:
      spacing.sm,
  },

  nearestRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent:
      "space-between",
    paddingVertical: 9,
    borderTopWidth: 1,
    borderTopColor:
      colors.border,
  },

  nearestInfo: {
    flex: 1,
    marginRight:
      spacing.sm,
  },

  nearestSensor: {
    ...typography.caption,
    color:
      colors.textPrimary,
    fontWeight: "600",
    textTransform:
      "capitalize",
  },

  nearestObservationId: {
    ...typography.caption,
    color:
      colors.textMuted,
    fontSize: 10,
    marginTop: 2,
  },

  nearestDistance: {
    ...typography.caption,
    color:
      colors.accent,
    fontWeight: "700",
  },


  /* =======================================================
     GEOAI PARAMETERS
     ======================================================= */

  parameterLabel: {
    ...typography.caption,
    color:
      colors.textSecondary,
    marginBottom: 5,
    marginTop: 6,
  },

  stepper: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent:
      "space-between",
  },

  stepperButton: {
    width: 30,
    height: 30,
    alignItems: "center",
    justifyContent:
      "center",
    backgroundColor:
      colors.surface,
    borderWidth: 1,
    borderColor:
      colors.border,
    borderRadius:
      radius.sm,
  },

  stepperText: {
    color: colors.text,
    fontSize: 18,
  },

  stepperValue: {
    ...typography.body,
    color: colors.text,
    fontWeight: "600",
  },


  /* =======================================================
     RECOMMENDATION CARD
     ======================================================= */

  recommendationCard: {
    backgroundColor:
      colors.background,
    borderWidth: 1,
    borderColor:
      colors.border,
    borderRadius:
      radius.md,
    padding: spacing.md,
    marginBottom:
      spacing.sm,
  },

  recommendationHeader: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
  },

  severityDot: {
    width: 8,
    height: 8,
    borderRadius: 4,
  },

  recommendationTitle: {
    flex: 1,
    ...typography.body,
    color: colors.text,
    fontWeight: "600",
  },

  severityText: {
    ...typography.caption,
    textTransform:
      "uppercase",
    fontWeight: "700",
  },

  recommendationDescription: {
    ...typography.caption,
    color:
      colors.textSecondary,
    marginTop:
      spacing.sm,
    lineHeight: 18,
  },


  /* =======================================================
     LOCATE BUTTON
     ======================================================= */

  locateButton: {
    marginTop:
      spacing.sm,
    paddingVertical: 8,
    paddingHorizontal: 10,
    borderRadius:
      radius.sm,
    backgroundColor:
      colors.surfaceRaised,
    borderWidth: 1,
    borderColor:
      colors.border,
    alignItems: "center",
    alignSelf: "flex-start",
  },

  locateButtonText: {
    ...typography.caption,
    color:
      colors.accent,
    fontWeight: "600",
  },


  /* =======================================================
     DEPLOYMENT SUGGESTIONS
     ======================================================= */

  deploySuggestionCard: {
    backgroundColor:
      colors.surfaceRaised,
    borderLeftWidth: 3,
    borderLeftColor:
      "#4FC3F7",
    borderRadius:
      radius.sm,
    padding: spacing.sm,
    marginBottom:
      spacing.sm,
  },

  deploySuggestionTitle: {
    ...typography.data,
    fontSize: 12,
    color:
      colors.textPrimary,
    fontWeight: "600",
  },

  deploySuggestionReason: {
    ...typography.caption,
    color:
      colors.textSecondary,
    marginTop: 2,
    lineHeight: 16,
  },


  /* =======================================================
     GEOAI HISTORY
     ======================================================= */

  historyRow: {
    paddingVertical: 6,
    borderBottomWidth: 1,
    borderBottomColor:
      colors.border,
  },

  historyQuestion: {
    ...typography.caption,
    color:
      colors.textPrimary,
    fontWeight: "600",
  },

  historyAnswer: {
    ...typography.caption,
    color:
      colors.textSecondary,
    marginTop: 2,
  },


  /* =======================================================
     COVERAGE
     ======================================================= */

  coverageCard: {
    backgroundColor:
      colors.background,
    borderWidth: 1,
    borderColor:
      colors.border,
    borderRadius:
      radius.md,
    padding: spacing.md,
    marginBottom:
      spacing.md,
  },

  coverageLoadingText: {
    ...typography.caption,
    color:
      colors.textSecondary,
    textAlign: "center",
    marginTop:
      spacing.sm,
  },

  coverageRow: {
    flexDirection: "row",
    justifyContent:
      "space-between",
    paddingVertical: 7,
    borderBottomWidth: 1,
    borderBottomColor:
      colors.border,
  },

  coverageSensorName: {
    ...typography.caption,
    color: colors.text,
  },

  coverageSensorValue: {
    ...typography.caption,
    color:
      colors.textSecondary,
  },


  /* =======================================================
     OBSERVATION INSPECTOR
     ======================================================= */
  detectionCrop: {
  width: "100%",
  height: 200,
  backgroundColor: colors.ink,
  borderRadius: radius.sm,
  marginBottom: spacing.sm,
},
  inspectorHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent:
      "space-between",
    marginTop:
      spacing.md,
  },

  closeButton: {
    color:
      colors.textMuted,
    fontSize: 16,
    padding: 4,
  },

  inspectorRow: {
    flexDirection: "row",
    justifyContent:
      "space-between",
    gap: spacing.md,
    paddingVertical: 6,
    borderBottomWidth: 1,
    borderBottomColor:
      colors.border,
  },

  inspectorLabel: {
    ...typography.caption,
    color:
      colors.textMuted,
    flex: 0.8,
  },

  inspectorValue: {
    ...typography.caption,
    color: colors.text,
    flex: 1.2,
    textAlign: "right",
  },


  /* =======================================================
     LOADING / ERROR
     ======================================================= */

  center: {
    flex: 1,
    alignItems: "center",
    justifyContent:
      "center",
    backgroundColor:
      colors.background,
  },

  loadingText: {
    ...typography.body,
    color:
      colors.textSecondary,
    marginTop:
      spacing.sm,
  },

  errorText: {
    ...typography.body,
    color: "#E5484D",
    marginBottom:
      spacing.md,
  },

  retryButton: {
    backgroundColor:
      colors.accent,
    paddingHorizontal:
      spacing.lg,
    paddingVertical:
      spacing.sm,
    borderRadius:
      radius.sm,
  },

  retryText: {
  color: "#fff",
  fontWeight: "600",
},

// GEOAI ASK BUTTON

askRow: {
  flexDirection: "row",
  gap: spacing.sm,
  marginBottom: spacing.sm,
},

askInput: {
  flex: 1,
  marginBottom: 0,
},

askButton: {
  paddingHorizontal: spacing.md,
  justifyContent: "center",
  borderRadius: radius.sm,
  backgroundColor: colors.accent,
},

askButtonDisabled: {
  opacity: 0.5,
},

askButtonText: {
  ...typography.body,
  color: "#fff",
  fontWeight: "700",
},

clearAreaText: {
  ...typography.caption,
  color: colors.accent,
  marginBottom: spacing.sm,
},

errorCard: {
  backgroundColor: colors.surfaceRaised,
  borderLeftWidth: 3,
  borderLeftColor: colors.danger,
  borderRadius: radius.sm,
  padding: spacing.sm,
  marginBottom: spacing.md,
},

errorCardText: {
  ...typography.body,
  color: colors.textPrimary,
},

});