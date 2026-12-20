/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        graphite: {
          950: "#0B1017",
          900: "#111923",
          800: "#182330",
          700: "#283543",
          600: "#394B5E",
        },
        fg: {
          text: "#E8EEF5",
          muted: "#9AAABD",
          amber: "#F0B44C",
          red: "#F87171",
          green: "#65C6A0",
        },
      },
      fontFamily: {
        sans: [
          "Inter",
          "Segoe UI",
          "-apple-system",
          "BlinkMacSystemFont",
          "system-ui",
          "sans-serif",
        ],
        mono: [
          "JetBrains Mono",
          "Cascadia Code",
          "Consolas",
          "ui-monospace",
          "SFMono-Regular",
          "monospace",
        ],
      },
    },
  },
  plugins: [],
};
