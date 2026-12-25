import { StrictMode } from "react";
import App, { preloadPage } from "./App.tsx";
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

// The app of a Czech visitor waits for its texts, so that it starts in Czech over a Czech page. When they
// did not load, it is English, and draws the page anew.
void i18nReady.then(() => mountApp(rootElement, tree, toSupportedLanguage(i18n.language), preloadPage));
