// Solo fallos, no estilo. Cómo se usa: .github/workflows/unitarias.yml
import globals from "globals";

export default [
  { ignores: ["web/novnc/**", "web/ironrdp/**"] },
  {
    files: ["web/**/*.js"],
    languageOptions: { ecmaVersion: 2024, sourceType: "module", globals: globals.browser },
    rules: {
      "no-undef": "error", "no-dupe-keys": "error", "no-dupe-args": "error", "no-redeclare": "error",
      "no-const-assign": "error", "no-unreachable": "error", "no-unused-vars": "warn",
    },
  },
];
