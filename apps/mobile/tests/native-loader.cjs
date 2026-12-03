// Load the real controller with native storage and HTTP replaced at test boundaries.
const fs = require("node:fs");
const babel = require("@babel/core");
const { createRequire } = require("node:module");
module.exports = function load(path, mocks) {
  const file = require.resolve(path),
    local = createRequire(file),
    module = { exports: {} };
  const { code } = babel.transformSync(fs.readFileSync(file, "utf8"), {
    babelrc: false,
    configFile: false,
    plugins: [
      "@babel/plugin-transform-react-jsx",
      "@babel/plugin-transform-modules-commonjs",
    ],
  });
  Function(
    "require",
    "module",
    "exports",
    code,
  )(
    (name) => (Object.hasOwn(mocks, name) ? mocks[name] : local(name)),
    module,
    module.exports,
  );
  return module.exports;
};
