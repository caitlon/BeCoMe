import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import jsxA11y from "eslint-plugin-jsx-a11y-x";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "dist-ssr", "coverage", "playwright-report", "test-results"] },
  {
    linterOptions: { reportUnusedDisableDirectives: "error" },
    rules: {
      "no-warning-comments": [
        "error",
        { terms: ["todo", "fixme", "hack", "xxx"], location: "anywhere" },
      ],
    },
  },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ["**/*.{ts,tsx}"],
    languageOptions: {
      ecmaVersion: 2020,
      globals: globals.browser,
    },
    rules: {
      "@typescript-eslint/no-unused-vars": ["error", { "argsIgnorePattern": "^_" }],
    },
  },
  // React plugins everywhere except the Playwright code: no React runs there, and
  // react-hooks reads the `use` callback of a Playwright fixture as React's `use`
  {
    files: ["**/*.{ts,tsx}"],
    ignores: ["e2e/**", "playwright.config.ts"],
    plugins: {
      "react-hooks": reactHooks,
      "react-refresh": reactRefresh,
      "jsx-a11y-x": jsxA11y,
    },
    rules: {
      ...reactHooks.configs["recommended-latest"].rules,
      ...jsxA11y.configs.recommended.rules,
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
    },
  },
  // shadcn/ui primitives export variants alongside components and use
  // {...props} spread: both patterns trigger false positives
  {
    files: ["src/components/ui/**/*.{ts,tsx}"],
    rules: {
      "react-refresh/only-export-components": "off",
      "jsx-a11y-x/heading-has-content": "off",
      "jsx-a11y-x/anchor-has-content": "off",
      // shadcn/ui boilerplate trips React Compiler rules that do not apply here
      "react-hooks/set-state-in-effect": "off",
      "react-hooks/purity": "off",
    },
  },
  // Context providers co-export hooks by design
  {
    files: ["src/contexts/**/*.{ts,tsx}", "src/components/ThemeProvider.tsx"],
    rules: {
      "react-refresh/only-export-components": "off",
    },
  },
  // Test utilities export helpers, not React components
  {
    files: ["tests/**/*.{ts,tsx}"],
    rules: {
      "react-refresh/only-export-components": "off",
      // test helpers intentionally reassign module-level refs across renders
      "react-hooks/globals": "off",
    },
  },
);
