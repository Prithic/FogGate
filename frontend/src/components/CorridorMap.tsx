import { useState } from "react";
import type { Assessment, ForecastEval, ObservationEval } from "../api";

interface CorridorMapProps {
  assessment: Assessment | null;
}

const WAYPOINT_NODES = [
  { id: "noida", label: "Noida Zero Pt", km: "0 km", x: 100, y: 66 },
  { id: "jewar", label: "Jewar", km: "48 km", x: 235, y: 98 },
  { id: "mathura", label: "Mathura", km: "115 km", x: 380, y: 132 },
  { id: "agra", label: "Agra Kuberpur", km: "165 km", x: 505, y: 162 },
] as const;

export function CorridorMap({ assessment }: CorridorMapProps) {
  const [selectedWpId, setSelectedWpId] = useState<string>("noida");

  const fcById = new Map<string, ForecastEval>();
  for (const fc of assessment?.forecasts ?? []) {
    fcById.set(fc.waypoint_id, fc);
  }
  const obsByStation = new Map<string, ObservationEval>();
  for (const obs of assessment?.observations ?? []) {
    obsByStation.set(obs.station_icao, obs);
  }

  const vidp = obsByStation.get("VIDP");
  const viag = obsByStation.get("VIAG");
  const selectedFc = fcById.get(selectedWpId);
  const selectedNode = WAYPOINT_NODES.find((w) => w.id === selectedWpId) ?? WAYPOINT_NODES[0];

  const strokeColor =
    assessment?.risk === "HIGH_RISK"
      ? "#F87171"
      : assessment?.risk === "LOWER_ESTIMATED_RISK"
        ? "#9AAABD"
        : "#F0B44C";

  return (
    <div className="rounded-xl border border-graphite-700 bg-graphite-900 p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold tracking-wide text-fg-text">
            Yamuna Expressway Corridor Schematic
          </h2>
          <p className="text-xs text-fg-muted">
            Offline local SVG · NW→SE orientation · Click any waypoint for model coverage
          </p>
        </div>
        <span className="rounded border border-graphite-700 bg-graphite-950 px-2 py-0.5 font-mono text-[11px] text-fg-muted">
          Coverage: {assessment?.covered_forecast_waypoints.length ?? 0}/4 waypoints
        </span>
      </div>

      <svg
        viewBox="0 0 640 220"
        className="w-full rounded-lg border border-graphite-700 bg-graphite-950"
        role="img"
        aria-label="Schematic of the 165 km Yamuna Expressway corridor from Noida Zero Point to Agra Kuberpur with VIDP and VIAG airport proxy stations"
      >
        {/* Subtle grid */}
        <g stroke="#182330" strokeWidth="1">
          <line x1="0" y1="55" x2="640" y2="55" />
          <line x1="0" y1="110" x2="640" y2="110" />
          <line x1="0" y1="165" x2="640" y2="165" />
          <line x1="160" y1="0" x2="160" y2="220" />
          <line x1="320" y1="0" x2="320" y2="220" />
          <line x1="480" y1="0" x2="480" y2="220" />
        </g>

        {/* Corridor spine (NW -> SE) */}
        <path
          d="M 100 66 L 235 98 L 380 132 L 505 162"
          fill="none"
          stroke="#283543"
          strokeWidth="10"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M 100 66 L 235 98 L 380 132 L 505 162"
          fill="none"
          stroke={strokeColor}
          strokeWidth="3"
          strokeLinecap="round"
          strokeLinejoin="round"
        />

        {/* Airport Proxy: VIDP (West of Noida) */}
        <g>
          <line
            x1="56"
            y1="130"
            x2="100"
            y2="66"
            stroke="#394B5E"
            strokeWidth="1.2"
            strokeDasharray="4 3"
          />
          <rect
            x="16"
            y="130"
            width="142"
            height="44"
            rx="6"
            fill="#111923"
            stroke={vidp ? "#F0B44C" : "#283543"}
            strokeWidth="1.2"
          />
          <text x="26" y="147" className="fill-fg-text font-mono text-[10px] font-semibold">
            METAR · VIDP
          </text>
          <text x="26" y="163" className="fill-fg-muted font-mono text-[9.5px]">
            {vidp
              ? `${vidp.effective_visibility_m ?? "?"}m · ${vidp.distance_to_nearest_waypoint_km.toFixed(1)}km`
              : "No obs · ~28.5km"}
          </text>
        </g>

        {/* Airport Proxy: VIAG (SW of Agra) */}
        <g>
          <line
            x1="440"
            y1="190"
            x2="505"
            y2="162"
            stroke="#394B5E"
            strokeWidth="1.2"
            strokeDasharray="4 3"
          />
          <rect
            x="298"
            y="168"
            width="142"
            height="44"
            rx="6"
            fill="#111923"
            stroke={viag ? "#F0B44C" : "#283543"}
            strokeWidth="1.2"
          />
          <text x="308" y="185" className="fill-fg-text font-mono text-[10px] font-semibold">
            METAR · VIAG
          </text>
          <text x="308" y="201" className="fill-fg-muted font-mono text-[9.5px]">
            {viag
              ? `${viag.effective_visibility_m ?? "?"}m · ${viag.distance_to_nearest_waypoint_km.toFixed(1)}km`
              : "No obs · ~5.3km"}
          </text>
        </g>

        {/* Interactive Waypoints */}
        {WAYPOINT_NODES.map((wp) => {
          const fc = fcById.get(wp.id);
          const isSelected = wp.id === selectedWpId;
          const isFresh = fc?.freshness === "FRESH" && fc.visibility_m !== null;
          const nodeStroke = isFresh ? "#65C6A0" : "#F0B44C";
          return (
            <g
              key={wp.id}
              onClick={() => setSelectedWpId(wp.id)}
              className="cursor-pointer"
              role="button"
              tabIndex={0}
              aria-label={`Inspect ${wp.label} (${wp.km})`}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  setSelectedWpId(wp.id);
                }
              }}
            >
              {isSelected && (
                <circle cx={wp.x} cy={wp.y} r="14" fill="none" stroke="#F0B44C" strokeWidth="1.5" />
              )}
              <circle
                cx={wp.x}
                cy={wp.y}
                r="8"
                fill="#0B1017"
                stroke={nodeStroke}
                strokeWidth="2.5"
              />
              <text
                x={wp.x + 12}
                y={wp.y - 24}
                className="fill-fg-text text-[11px] font-semibold"
              >
                {wp.label}
              </text>
              <text
                x={wp.x + 12}
                y={wp.y - 11}
                className="fill-fg-muted font-mono text-[9.5px]"
              >
                {wp.km} · {fc?.visibility_m != null ? `${fc.visibility_m.toFixed(0)}m` : "missing"}
              </text>
            </g>
          );
        })}
      </svg>

      {/* Selected Waypoint Detail Bar */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-graphite-700 bg-graphite-950 px-3.5 py-2.5 text-xs">
        <div>
          <span className="font-semibold text-fg-text">{selectedNode.label}</span>{" "}
          <span className="font-mono text-fg-muted">({selectedNode.km})</span>
        </div>
        {selectedFc ? (
          <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-fg-muted">
            <span>
              vis:{" "}
              <strong className="text-fg-text">
                {selectedFc.visibility_m !== null
                  ? `${selectedFc.visibility_m.toFixed(0)} ${selectedFc.visibility_unit}`
                  : "MISSING"}
              </strong>
            </span>
            <span>freshness: {selectedFc.freshness}</span>
            <span>provenance: {selectedFc.provenance}</span>
          </div>
        ) : (
          <span className="font-mono text-[11px] text-fg-amber">
            No forecast reading loaded for this waypoint (fail-closed)
          </span>
        )}
      </div>
    </div>
  );
}
