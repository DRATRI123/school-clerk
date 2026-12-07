import next from "eslint-config-next";

const config = [...next, { ignores: ["out/**", ".next/**", "e2e/**"] }];

export default config;
