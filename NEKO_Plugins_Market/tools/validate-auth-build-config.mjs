import { pathToFileURL } from "node:url";

const REQUIRED_NAMES = [
  "VITE_ORY_HYDRA_PUBLIC_URL",
  "VITE_ORY_AUTH_WEB_URL",
  "VITE_OAUTH_CLIENT_ID",
  "VITE_OAUTH_REDIRECT_URI",
  "VITE_OAUTH_SCOPES",
];
const REQUIRED_SCOPES = ["openid", "email", "profile", "offline"];
const LOCAL_DEVELOPMENT_CLIENT_ID = "neko-plugin-market-web-dev";

function requiredValue(environment, name) {
  const value = environment[name]?.trim();
  if (!value) {
    throw new Error(`${name} is required for a production frontend build`);
  }
  return value;
}

function requireHttps(value, name) {
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new Error(`${name} must be an absolute URL`);
  }
  if (url.protocol !== "https:") {
    throw new Error(`${name} must use HTTPS`);
  }
  return url;
}

export function validateAuthBuildConfig(environment) {
  const config = Object.fromEntries(
    REQUIRED_NAMES.map((name) => [name, requiredValue(environment, name)]),
  );

  requireHttps(config.VITE_ORY_HYDRA_PUBLIC_URL, "VITE_ORY_HYDRA_PUBLIC_URL");
  requireHttps(config.VITE_ORY_AUTH_WEB_URL, "VITE_ORY_AUTH_WEB_URL");
  const callback = requireHttps(config.VITE_OAUTH_REDIRECT_URI, "VITE_OAUTH_REDIRECT_URI");
  if (callback.pathname !== "/oauth/callback" || callback.search || callback.hash) {
    throw new Error("VITE_OAUTH_REDIRECT_URI must use path /oauth/callback without query or hash");
  }

  const scopes = config.VITE_OAUTH_SCOPES.split(/\s+/).filter(Boolean);
  if (
    scopes.length !== REQUIRED_SCOPES.length
    || REQUIRED_SCOPES.some((scope) => !scopes.includes(scope))
  ) {
    throw new Error(`VITE_OAUTH_SCOPES must contain exactly: ${REQUIRED_SCOPES.join(" ")}`);
  }

  if (!/^[a-z0-9][a-z0-9._-]*$/i.test(config.VITE_OAUTH_CLIENT_ID)) {
    throw new Error("VITE_OAUTH_CLIENT_ID contains unsupported characters");
  }
  if (config.VITE_OAUTH_CLIENT_ID === LOCAL_DEVELOPMENT_CLIENT_ID) {
    throw new Error("VITE_OAUTH_CLIENT_ID must not use the local development client");
  }

  return config;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    validateAuthBuildConfig(process.env);
    process.stdout.write("production Auth build configuration verified\n");
  } catch (error) {
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
    process.exitCode = 1;
  }
}
