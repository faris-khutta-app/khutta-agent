import React, { useEffect, useRef } from "react";
import L from "leaflet";

// Leaflet's default marker icons do not resolve under bundlers, so use an inline circle marker.
export default function MapPanel({ notes }) {
  const el = useRef(null);
  const map = useRef(null);
  const layer = useRef(null);
  const places = notes.filter((n) => n.lat != null && n.lon != null);

  useEffect(() => {
    if (!places.length) return;
    if (!map.current) {
      map.current = L.map(el.current, { keyboard: false }).setView([places[0].lat, places[0].lon], 11);
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: "© OpenStreetMap", maxZoom: 19 }).addTo(map.current);
      layer.current = L.layerGroup().addTo(map.current);
    }
    layer.current.clearLayers();
    const pts = places.map((p) => {
      L.circleMarker([p.lat, p.lon], { radius: 9, color: "#b91c1c", fillOpacity: 0.7 }).bindPopup(p.title).addTo(layer.current);
      return [p.lat, p.lon];
    });
    map.current.fitBounds(pts, { maxZoom: 14, padding: [30, 30] });
  }, [JSON.stringify(places.map((p) => [p.id, p.lat, p.lon]))]);

  if (!places.length) return null;
  return (
    <section aria-label="الخريطة">
      <h2>الخريطة</h2>
      <ul role="list" aria-label="الأماكن على الخريطة">{places.map((p) => <li key={p.id}>{p.title}: خط العرض {p.lat.toFixed(4)}، خط الطول {p.lon.toFixed(4)}</li>)}</ul>
      <div ref={el} className="map" aria-hidden="true" inert="" />
    </section>
  );
}
