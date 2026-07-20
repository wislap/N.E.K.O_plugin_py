import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { validateAuthBuildConfig } from "./validate-auth-build-config.mjs";

const validEnvironment = {
  VITE_ORY_HYDRA_PUBLIC_URL: "https://auth.neko.test",
  VITE_ORY_AUTH_WEB_URL: "https://auth.neko.test",
  VITE_OAUTH_CLIENT_ID: "neko-plugin-market-web",
  VITE_OAUTH_REDIRECT_URI: "https://market.neko.test/oauth/callback",
  VITE_OAUTH_SCOPES: "openid email profile offline",
};

describe("production Auth build configuration", () => {
  it("accepts a complete production-shaped public configuration", () => {
    assert.deepEqual(validateAuthBuildConfig(validEnvironment), validEnvironment);
  });

  for (const name of Object.keys(validEnvironment)) {
    it(`rejects a build missing ${name}`, () => {
      assert.throws(
        () => validateAuthBuildConfig({ ...validEnvironment, [name]: "" }),
        new RegExp(`${name} is required`),
      );
    });
  }

  it("requires HTTPS public and callback URLs", () => {
    assert.throws(
      () => validateAuthBuildConfig({
        ...validEnvironment,
        VITE_OAUTH_REDIRECT_URI: "http://market.neko.test/oauth/callback",
      }),
      /VITE_OAUTH_REDIRECT_URI must use HTTPS/,
    );
  });

  it("requires the exact frozen browser-auth-v1 scopes", () => {
    assert.throws(
      () => validateAuthBuildConfig({
        ...validEnvironment,
        VITE_OAUTH_SCOPES: "openid profile",
      }),
      /VITE_OAUTH_SCOPES must contain exactly: openid email profile offline/,
    );
  });

  it("requires the registered callback path", () => {
    assert.throws(
      () => validateAuthBuildConfig({
        ...validEnvironment,
        VITE_OAUTH_REDIRECT_URI: "https://market.neko.test/callback",
      }),
      /VITE_OAUTH_REDIRECT_URI must use path \/oauth\/callback/,
    );
  });

  it("rejects the local development OAuth client in production builds", () => {
    assert.throws(
      () => validateAuthBuildConfig({
        ...validEnvironment,
        VITE_OAUTH_CLIENT_ID: "neko-plugin-market-web-dev",
      }),
      /VITE_OAUTH_CLIENT_ID must not use the local development client/,
    );
  });
});
