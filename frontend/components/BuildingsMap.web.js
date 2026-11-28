// components/BuildingsMap.web.js

import React, { useEffect } from "react";
import { MapContainer, TileLayer, Polygon, useMap } from "react-leaflet";

function FitTo({ bounds, token }) {
  const map = useMap();

  useEffect(() => {
    if (bounds) {
      map.invalidateSize();
      map.fitBounds(bounds, { padding: [30, 30], maxZoom: 18, animate: false });
    }
  }, [map, token]);

  return null;
}

export default function BuildingsMap({
  buildings,
  footprint,
  selectedId,
  onSelect,
  fitBounds,
  fitToken,
  colorFor,
}) {
  return (
    <MapContainer
      center={[27.95, -82.83]}
      zoom={15}
      style={{ height: "100%", width: "100%" }}
    >
      <TileLayer
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        attribution="&copy; OpenStreetMap contributors"
      />

      {footprint && footprint.length > 2 && (
        <Polygon
          positions={footprint}
          pathOptions={{
            color: "#E8A33D",
            weight: 1,
            fill: false,
            dashArray: "6",
          }}
        />
      )}

      <FitTo bounds={fitBounds} token={fitToken} />

      {buildings.map((b) => {
        const selected = b.id === selectedId;

        return (
          <Polygon
            key={b.id}
            positions={b.ring}
            pathOptions={{
              color: selected ? "#FFFFFF" : colorFor(b.status),
              weight: selected ? 3 : 1,
              fillColor: colorFor(b.status),
              fillOpacity: 0.45,
            }}
            eventHandlers={{ click: () => onSelect(b) }}
          />
        );
      })}
    </MapContainer>
  );
}