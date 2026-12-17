import nextCoreWebVitals from "eslint-config-next/core-web-vitals";
import nextTypeScript from "eslint-config-next/typescript";

const eslintConfig = [
  ...nextCoreWebVitals,
  ...nextTypeScript,
  {
    // These data-loading effects set a loading state before starting async work.
    // Keep that established UI pattern until the pages are refactored around a
    // dedicated query/cache layer; the rule otherwise rejects that transition.
    rules: { "react-hooks/set-state-in-effect": "off" },
  },
];

export default eslintConfig;
