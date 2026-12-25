import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the page is served on :5173 and the API on :8000. The proxy
// makes /api look same-origin to the browser, so the session cookie just
// works with no CORS setup.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": "http://localhost:8000" },
  },
});
