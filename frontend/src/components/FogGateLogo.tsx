export function FogGateLogo({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 40 40"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      <rect
        x="1.5"
        y="1.5"
        width="37"
        height="37"
        rx="9"
        fill="#111923"
        stroke="#283543"
        strokeWidth="1.5"
      />
      {/* Visibility haze bands */}
      <path d="M9 12H31" stroke="#9AAABD" strokeOpacity="0.35" strokeWidth="1.5" strokeLinecap="round" />
      <path d="M12 16H28" stroke="#F0B44C" strokeOpacity="0.65" strokeWidth="1.5" strokeLinecap="round" />
      {/* Converging expressway lanes */}
      <path d="M13 33L17.5 19" stroke="#E8EEF5" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M27 33L22.5 19" stroke="#E8EEF5" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M20 32V27.5" stroke="#9AAABD" strokeWidth="1.5" strokeLinecap="round" />
      {/* Protective fail-closed gate bar */}
      <rect x="8" y="20.5" width="24" height="3.2" rx="1.6" fill="#F87171" />
      <circle cx="10.5" cy="22.1" r="1.1" fill="#0B1017" />
      <circle cx="29.5" cy="22.1" r="1.1" fill="#0B1017" />
    </svg>
  );
}
