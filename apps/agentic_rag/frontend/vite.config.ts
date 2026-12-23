import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = process.env.VITE_DEV_API ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/v1": backend,
      "/a2a": backend,
      "/upload": backend,
      "/agent_card": backend,
      "/events": backend,
      "/sync": backend,
    },
  },
});
