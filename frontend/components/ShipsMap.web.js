// components/ShipsMap.web.js

import React, { useEffect } from "react";
import {
  MapContainer,
  TileLayer,
  CircleMarker,
  Polygon,
  useMap,
} from "react-leaflet";

function FitTo({ bounds, token }) {
  const map = useMap();

  useEffect(() => {
    if (bounds) {
      map.invalidateSize();
      map.fitBounds(bounds, { padding: [40, 40], maxZoom: 12, animate: false });
    }
  }, [map, token]);

  return null;
}

export default function ShipsMap({
  ships,
  footprint,
  selectedId,
  onSelect,
  fitBounds,
  fitToken,
  colorFor,
}) {
  return (
    <MapContainer
      center={[27.6, -83.0]}
      zoom={8}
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

      {ships.map((s) => {
        const selected = s.id === selectedId;

        return (
          <CircleMarker
            key={s.id}
            center={[s.lat, s.lon]}
            radius={selected ? 9 : 6}
            pathOptions={{
              color: selected ? "#FFFFFF" : "#12161C",
              weight: selected ? 3 : 1,
              fillColor: colorFor(s.status),
              fillOpacity: 0.9,
            }}
            eventHandlers={{ click: () => onSelect(s) }}
          />
        );
      })}
    </MapContainer>
  );
}