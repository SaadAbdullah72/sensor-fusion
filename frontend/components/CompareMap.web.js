
// components/CompareMap.web.js

import React, { useEffect } from "react";
import {
  MapContainer,
  TileLayer,
  useMap,
} from "react-leaflet";

import L from "leaflet";
import "leaflet-side-by-side";


/* =========================================================
   LEAFLET SIDE-BY-SIDE STYLE OVERRIDE
   ========================================================= */

const sideBySideStyleOverride = `
  .leaflet-sbs-divider {
    background-color: #E8A33D !important;
  }

  .leaflet-sbs-range {
    background: transparent !important;
  }

  .leaflet-sbs-range::-webkit-slider-thumb {
    background-color: #E8A33D !important;
    border: 2px solid #12161C !important;
  }

  .leaflet-sbs-range::-moz-range-thumb {
    background-color: #E8A33D !important;
    border: 2px solid #12161C !important;
  }
`;

/* =========================================================
   CLIP TARGET FOR IMAGE OVERLAYS

   leaflet-side-by-side writes clip rectangles in map-pane
   coordinates. For an <img> overlay, CSS `clip` is measured
   from the image's own top-left corner, so the rectangle must
   be shifted by the overlay's position.
   ========================================================= */

function clipTarget(layer, map) {
  return {
    style: {
      set clip(value) {
        const el = layer.getElement();

        if (!el) {
          return;
        }

        const nums = String(value).match(/-?\d+(\.\d+)?/g);

        if (!nums || nums.length < 4) {
          el.style.clip = "";
          return;
        }

        const origin = map.latLngToLayerPoint(
          layer.getBounds().getNorthWest()
        );
        const [top, right, bottom, left] = nums.map(Number);

        el.style.clip =
          `rect(${top - origin.y}px, ${right - origin.x}px, ` +
          `${bottom - origin.y}px, ${left - origin.x}px)`;
      },
    },
  };
}


/* =========================================================
   SIDE-BY-SIDE IMAGE LAYERS
   ========================================================= */

function SideBySideLayers({
  leftUrl,
  leftBounds,
  rightUrl,
  rightBounds,
  fitBounds,
}) {
  const map = useMap();

  useEffect(() => {

    /* =====================================================
       CREATE IMAGE OVERLAYS
       ===================================================== */

    const leftLayer = L.imageOverlay(
      leftUrl,
      leftBounds
    );

    const rightLayer = L.imageOverlay(
      rightUrl,
      rightBounds
    );


    /* =====================================================
       ADD IMAGE LAYERS TO MAP
       ===================================================== */

    leftLayer.addTo(map);
    rightLayer.addTo(map);


    /* =====================================================
       COMPATIBILITY FIX

       leaflet-side-by-side expects layers to expose
       getContainer(), while Leaflet ImageOverlay provides
       getElement().

       Alias getContainer() to getElement() so the plugin
       can work with ImageOverlay.
       ===================================================== */

    leftLayer.getContainer = () => clipTarget(leftLayer, map);
    rightLayer.getContainer = () => clipTarget(rightLayer, map);


    /* =====================================================
       CREATE SIDE-BY-SIDE CONTROL
       ===================================================== */

    const control = L.control
      .sideBySide(
        leftLayer,
        rightLayer
      )
      .addTo(map);
    // Overlays are repositioned after a zoom; recompute the clip afterwards.
    const refreshClip = () => {
  if (control._updateClip) {
    control._updateClip();
  }
};

    map.on("zoomend moveend", refreshClip);
    refreshClip();


    /* =====================================================
       AUTOMATIC MAP FITTING

       If fitBounds is provided, use those bounds.

       Otherwise, calculate bounds covering both
       the left and right image overlays.

       invalidateSize() ensures Leaflet knows the
       actual dimensions of the map container.
       ===================================================== */

    const target = fitBounds
      ? L.latLngBounds(fitBounds)
      : L.latLngBounds(leftBounds).extend(rightBounds);

    map.invalidateSize();

    map.fitBounds(
      target.pad(0.2),
      {
        maxZoom: 16,
        animate: false,
      }
    );


    /* =====================================================
       CLEANUP
       ===================================================== */

    return () => {
      map.off("zoomend moveend", refreshClip);
      control.remove();

      if (map.hasLayer(leftLayer)) {
        map.removeLayer(leftLayer);
      }

      if (map.hasLayer(rightLayer)) {
        map.removeLayer(rightLayer);
      }

    };

  }, [
    map,
    leftUrl,
    rightUrl,
    JSON.stringify(leftBounds),
    JSON.stringify(rightBounds),
    JSON.stringify(fitBounds),
  ]);

  return null;
}


/* =========================================================
   COMPARE MAP
   ========================================================= */

export default function CompareMap({
  left,
  right,
  center,
  fitBounds,
  zoom = 11,
}) {

  /* =======================================================
     INJECT SLIDER STYLES
     ======================================================= */

  useEffect(() => {

    /*
     * Inject the slider styles into the document.
     */

    const styleTag = document.createElement("style");

    styleTag.setAttribute(
      "data-side-by-side-style",
      "true"
    );

    styleTag.textContent = sideBySideStyleOverride;

    document.head.appendChild(styleTag);


    /* =====================================================
       CLEANUP STYLE
       ===================================================== */

    return () => {

      if (styleTag.parentNode) {
        styleTag.parentNode.removeChild(styleTag);
      }

    };

  }, []);


  /* =======================================================
     MAP
     ======================================================= */

  return (
    <MapContainer
      center={center}
      zoom={zoom}
      style={{
        height: "100%",
        width: "100%",
      }}
    >

      {/* =================================================
          BASE MAP
          ================================================= */}

      <TileLayer
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        attribution="&copy; OpenStreetMap contributors"
      />


      {/* =================================================
          BEFORE / AFTER IMAGE COMPARISON
          ================================================= */}

      <SideBySideLayers
        leftUrl={left.previewUrl}
        leftBounds={left.bounds}
        rightUrl={right.previewUrl}
        rightBounds={right.bounds}
        fitBounds={fitBounds}
      />

    </MapContainer>
  );
}
