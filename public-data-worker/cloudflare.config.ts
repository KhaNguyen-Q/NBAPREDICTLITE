import { bindings, defineConfig } from "cf/config";
import * as entrypoint from "./src/index.ts" with { type: "cf-worker" };

export default defineConfig({
	worker: {
		name: "nba-public-data",
		compatibilityDate: "2026-11-27",
		entrypoint,
		workersDev: true,
		env: {
			// Same private bucket the API syncs from; the Worker only ever reads keys under public/.
			BUCKET: bindings.r2({ name: "nba-stat-data" }),
		},
	},
});
