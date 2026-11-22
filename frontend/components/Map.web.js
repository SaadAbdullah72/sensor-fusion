// components/Map.web.js

import React, { useEffect } from "react";

import {
  MapContainer,
  TileLayer,
  GeoJSON,
  CircleMarker,
  Rectangle,
  useMapEvents,
  useMap,
} from "react-leaflet";

import L from "leaflet";
import { HeatLayer as LeafletHeatLayer } from "leaflet.heat";
import wellknown from "wellknown";

// Register Leaflet globally before loading the heat plugin.
if (typeof window !== "undefined") {
  window.L = L;
  require("leaflet.heat");
}
import { sensorColors } from "../theme";


/* =========================================================
   GET APPROXIMATE CENTROID
   ========================================================= */

function getCentroid(geojson) {
  const coords =
    geojson.type === "Polygon"
      ? geojson.coordinates[0]
      : [geojson.coordinates];

  const lats = coords.map(
    (coordinate) => coordinate[1]
  );

  const lons = coords.map(
    (coordinate) => coordinate[0]
  );

  return [
    (Math.min(...lats) + Math.max(...lats)) / 2,
    (Math.min(...lons) + Math.max(...lons)) / 2,
  ];
}


/* =========================================================
   GET FOOTPRINT SIZE
   ========================================================= */

function getSpan(geojson) {
  // Points do not have a meaningful span.
  if (geojson.type !== "Polygon") {
    return 0;
  }

  const coords = geojson.coordinates[0];

  const lats = coords.map(
    (coordinate) => coordinate[1]
  );

  const lons = coords.map(
    (coordinate) => coordinate[0]
  );

  const latitudeSpan =
    Math.max(...lats) - Math.min(...lats);

  const longitudeSpan =
    Math.max(...lons) - Math.min(...lons);

  return Math.max(
    latitudeSpan,
    longitudeSpan
  );
}


/* =========================================================
   BUFFER SIZE BASED ON MAP ZOOM
   =========================================================

   Roughly scales the query box to match what's visibly
   "nearby" on screen at the current zoom level.

   Low zoom:
     Large visible area → larger query buffer

   High zoom:
     Small visible area → smaller query buffer
   */

function bufferForZoom(zoom) {
  if (zoom <= 4) return 2.0;
  if (zoom <= 6) return 1.0;
  if (zoom <= 8) return 0.5;
  if (zoom <= 10) return 0.25;
  return 0.1;
}


/* =========================================================
   MAP CLICK LISTENER
   =========================================================

   Listens for clicks directly on the map.

   Observation footprints stop the click from propagating
   only when observationsInteractive is enabled.

   This allows Coverage and GeoAI modes to receive clicks
   even when the user clicks inside a visible footprint.

   The query buffer is calculated from the current map
   zoom level so the requested area scales appropriately
   with what the user can see on screen.
   */

function MapClickListener({ onMapClick }) {
  const map = useMapEvents({
    click(event) {
      if (onMapClick) {
        const buffer = bufferForZoom(
          map.getZoom()
        );

        onMapClick(
          event.latlng.lat,
          event.latlng.lng,
          buffer
        );
      }
    },
  });

  return null;
}


/* =========================================================
   GEOAI FLY-TO HIGHLIGHT
   =========================================================

   When MapScreen selects a GeoAI recommendation or a
   nearest observation, this component moves the Leaflet
   map to that location.

   The map keeps the current zoom if it is already closer
   than level 9. Otherwise it zooms in to level 9.
   */

function FlyToHighlight({ highlight }) {
  const map = useMapEvents({});

  useEffect(() => {
    if (highlight) {
      map.flyTo(
        [highlight.lat, highlight.lon],
        Math.max(map.getZoom(), 9),
        { duration: 1 }
      );
    }
  }, [highlight]);

  return null;
}

/* =========================================================
   HEAT LAYER
   ========================================================= */
function HeatLayer({ points, max, radius }) {
  const map = useMap();

  useEffect(() => {
    if (!points || points.length === 0) {
      return undefined;
    }

    const layer = new LeafletHeatLayer(points, {
      radius,
      blur: Math.round(radius * 0.8),
      max,
      minOpacity: 0.35,
    });

    layer.addTo(map);

    return () => {
      map.removeLayer(layer);
    };
  }, [map, points, max, radius]);

  return null;
}

/* =========================================================
   FIT MAP TO BOUNDS (re-runs whenever `token` changes)
   ========================================================= */

function FitToBounds({ bounds, token }) {
  const map = useMap();

  useEffect(() => {
    if (bounds) {
      map.fitBounds(bounds, {
        padding: [40, 40],
        maxZoom: 18,
        animate: true,
      });
    }
  }, [map, token]);

  return null;
}
/* =========================================================
   MAP COMPONENT
   ========================================================= */

export default function Map({
  observations,
  onSelectObservation,
  onMapClick,
  coverageQueryBounds,
  geoaiRecommendations,
  deploymentSuggestions,
  geoaiHighlight,
  heatPoints,
  heatMax = 1,
  heatRadius = 25,
  observationsInteractive = true,
  center = [20, 0],
  zoom = 2,
  detections,
  selectedDetectionId,
  onSelectDetection,
  focusBounds,
  focusToken = 0,
}) {
  return (
    <MapContainer
      center={center}
      zoom={zoom}
      style={{
        height: "100%",
        width: "100%",
      }}
    >

      {/* ===================================================
          BASE MAP
          =================================================== */}

      <TileLayer
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        attribution="&copy; OpenStreetMap contributors"
      />
      {heatPoints && (
  <HeatLayer
    points={heatPoints}
    max={heatMax}
    radius={heatRadius}
  />
)}
{focusBounds && (
  <FitToBounds
    bounds={focusBounds}
    token={focusToken}
  />
)}

      {/* ===================================================
          MAP CLICK LISTENER
          ===================================================

          Used by Coverage and GeoAI modes.
          */}

      {onMapClick && (
        <MapClickListener
          onMapClick={onMapClick}
        />
      )}


      {/* ===================================================
          GEOAI FLY-TO HIGHLIGHT
          ===================================================

          When MapScreen sets geoaiHighlight, the map flies
          to that recommendation or nearest observation.
          */}

      {geoaiHighlight && (
        <FlyToHighlight
          highlight={geoaiHighlight}
        />
      )}


      {/* ===================================================
          COVERAGE QUERY AREA
          ===================================================

          coverageQueryBounds comes from MapScreen in this
          format:

          {
            minLon: ...,
            minLat: ...,
            maxLon: ...,
            maxLat: ...
          }

          Leaflet's Rectangle expects:

          [
            [south, west],
            [north, east]
          ]

          Therefore we convert the bounds here.
          */}

      {coverageQueryBounds && (
        <Rectangle
          bounds={[
            [
              coverageQueryBounds.minLat,
              coverageQueryBounds.minLon,
            ],
            [
              coverageQueryBounds.maxLat,
              coverageQueryBounds.maxLon,
            ],
          ]}
          pathOptions={{
            color: "#E8A33D",
            weight: 2,
            fillOpacity: 0.08,
          }}
        />
      )}


      {/* ===================================================
          GEOAI RECOMMENDATION MARKERS
          ===================================================

          Each GeoAI recommendation is displayed as a
          colored CircleMarker at its latitude/longitude.

          Severity determines the marker color:

            high   → red
            medium → orange
            low    → gray
          */}

      {geoaiRecommendations &&
        geoaiRecommendations.map((rec) => {
          const color =
            rec.severity === "high"
              ? "#E5484D"
              : rec.severity === "medium"
                ? "#E8A33D"
                : "#8A94A6";

          return (
            <CircleMarker
              key={rec.id}
              center={[
                rec.lat,
                rec.lon,
              ]}
              radius={8}
              pathOptions={{
                color: color,
                fillColor: color,
                fillOpacity: 0.7,
              }}
            />
          );
        })}


      {/* ===================================================
          DEPLOYMENT SUGGESTION MARKERS
          ===================================================

          These represent proposed sensor deployment
          locations generated by the GeoAI spatial
          coverage heuristic.

          They are intentionally visually different from:

            - Real sensor observations
            - GeoAI recommendation markers

          Cyan + dashed outline + low opacity means:
            "Suggested / proposed location"
          */}

      {deploymentSuggestions &&
        deploymentSuggestions.map((sug, i) => (
          <CircleMarker
            key={`deploy-${i}`}
            center={[
              sug.lat,
              sug.lon,
            ]}
            radius={10}
            pathOptions={{
              color: "#4FC3F7",
              fillColor: "#4FC3F7",
              fillOpacity: 0.3,
              dashArray: "4",
            }}
          />
        ))}


      {/* ===================================================
          OBSERVATIONS
          =================================================== */}

      {observations.map((obs) => {

        // Convert the observation WKT footprint into
        // GeoJSON so Leaflet can display it.
        const geojson = wellknown.parse(
          obs.footprint_wkt
        );

        // Ignore observations with invalid or missing
        // geometry.
        if (!geojson) {
          return null;
        }


        // Get the color assigned to this sensor.
        const color =
          sensorColors[obs.sensor_type] || "#999";


        // Very small footprints receive an additional
        // CircleMarker so they are easier to click.
        const isSmall =
          getSpan(geojson) < 0.15;


        /* =================================================
           OBSERVATION CLICK HANDLER
           =================================================

           Only used when observationsInteractive is true.

           Browse mode:
             Click observation
                  ↓
             Select observation

           Coverage / GeoAI mode:
             Click footprint
                  ↓
             Map click continues normally
           */

        const handleClick = (event) => {

          L.DomEvent.stopPropagation(event);

          if (onSelectObservation) {
            onSelectObservation(obs);
          }
        };


        return (
          <React.Fragment
            key={obs.observation_id}
          >

            {/* =============================================
                OBSERVATION FOOTPRINT
                ============================================= */}

            <GeoJSON
              data={geojson}
              style={{
                color: color,
                weight: 2,
                fillOpacity: 0.15,
              }}
              eventHandlers={
                observationsInteractive
                  ? { click: handleClick }
                  : undefined
              }
            />


            {/* =============================================
                SMALL FOOTPRINT MARKER
                =============================================

                Very small footprints can be difficult to
                see or click, so place a CircleMarker at
                their approximate center.
                */}

            {isSmall && (
              <CircleMarker
                center={getCentroid(geojson)}
                radius={6}
                pathOptions={{
                  color: color,
                  fillColor: color,
                  fillOpacity: 0.9,
                }}
                eventHandlers={
                  observationsInteractive
                    ? { click: handleClick }
                    : undefined
                }
              />
            )}

          </React.Fragment>
        );
      })}
    {/* ===================================================
    DETECTION MARKERS
    =================================================== */}

{detections &&
  detections.map((d) => {
    const selected = d.id === selectedDetectionId;

    return (
      <CircleMarker
        key={`det-${d.id}`}
        center={[d.lat, d.lon]}
        radius={selected ? 9 : 5}
        pathOptions={{
          color: selected ? "#FFFFFF" : "#1B212B",
          weight: selected ? 3 : 1,
          fillColor: d.color,
          fillOpacity: 0.9,
        }}
        eventHandlers={
          observationsInteractive
            ? {
                click: (event) => {
                  L.DomEvent.stopPropagation(event);

                  if (onSelectDetection) {
                    onSelectDetection(d);
                  }
                },
              }
            : undefined
        }
      />
    );
  })}
    </MapContainer>
  );
}