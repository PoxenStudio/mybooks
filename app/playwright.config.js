const { defineConfig, devices } = require("@playwright/test");

const baseURL = "http://127.0.0.1:9000";

module.exports = defineConfig({
    testDir: "./tests/e2e",
    fullyParallel: true,
    workers: 1,
    reporter: "list",
    use: {
        ...devices["Desktop Chrome"],
        baseURL,
        trace: "retain-on-failure",
    },
    webServer: {
        command: "npm run dev",
        url: `${baseURL}/login/`,
        reuseExistingServer: !process.env.CI,
        timeout: 120000,
    },
});
