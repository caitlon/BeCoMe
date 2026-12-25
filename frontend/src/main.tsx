import { StrictMode } from "react";
import * as Sentry from "@sentry/react";
import App, { preloadPage } from "./App.tsx";
import { reportingOptions } from "@/lib/sentry";
import { ThemeProvider } from "@/components/ThemeProvider";
import { RevealOnCommit } from "@/components/RevealOnCommit";
import i18n, { i18nReady, toSupportedLanguage } from "@/i18n";
import { mountApp } from "@/lib/mount";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/playfair-display/400.css";
import "@fontsource/playfair-display/500.css";
import "@fontsource/playfair-display/600.css";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "@fontsource/jetbrains-mono/700.css";
import "./index.css";

if (import.meta.env.VITE_SENTRY_DSN) {
  Sentry.init({
    dsn: import.meta.env.VITE_SENTRY_DSN,
    environment: import.meta.env.VITE_APP_ENV ?? (import.meta.env.DEV ? "development" : "production"),
    tracesSampleRate: 0.1,
    ...reportingOptions,
  });
}

const rootElement = document.getElementById("root");
if (!rootElement) throw new Error("Root element not found");

const tree = (
  <StrictMode>
    <RevealOnCommit>
      <ThemeProvider defaultTheme="system" storageKey="become-theme">
        <App />
      </ThemeProvider>
    </RevealOnCommit>
  </StrictMode>
);

// A Czech visitor waits for the texts, so the first thing they see is Czech. When the texts did not
// load, the page is English, and the prerendered HTML can be hydrated.
void i18nReady.then(() => mountApp(rootElement, tree, toSupportedLanguage(i18n.language), preloadPage));
