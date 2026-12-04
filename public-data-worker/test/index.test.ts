import { env, SELF } from "cloudflare:test";
import { beforeAll, expect, it } from "vite-plus/test";

beforeAll(async () => {
	await env.BUCKET.put("public/upcoming_games.json", JSON.stringify({ games: [{ game_id: "1" }] }));
	await env.BUCKET.put("models/latest.json", "{}");
});

it("serves public snapshots with CORS and cache headers", async () => {
	const response = await SELF.fetch("https://example.com/upcoming_games.json");
	expect(response.status).toBe(200);
	expect(response.headers.get("Access-Control-Allow-Origin")).toBe("*");
	expect(response.headers.get("Cache-Control")).toContain("max-age=300");
	expect(await response.json()).toEqual({ games: [{ game_id: "1" }] });
});

it("answers revalidation with 304", async () => {
	const first = await SELF.fetch("https://example.com/upcoming_games.json");
	const etag = first.headers.get("ETag");
	await first.arrayBuffer();
	const second = await SELF.fetch("https://example.com/upcoming_games.json", {
		headers: { "If-None-Match": etag ?? "" },
	});
	expect(second.status).toBe(304);

	const stale = await SELF.fetch("https://example.com/upcoming_games.json", {
		headers: { "If-None-Match": '"not-the-etag"' },
	});
	expect(stale.status).toBe(200);
	expect(await stale.json()).toEqual({ games: [{ game_id: "1" }] });
});

it("never exposes keys outside public/", async () => {
	for (const path of ["/models/latest.json", "/../models/latest.json", "/%2e%2e/models/latest.json", "/"]) {
		const response = await SELF.fetch(`https://example.com${path}`);
		expect(response.status).toBe(404);
		await response.arrayBuffer();
	}
});

it("rejects writes", async () => {
	const response = await SELF.fetch("https://example.com/upcoming_games.json", { method: "PUT", body: "x" });
	expect(response.status).toBe(405);
	await response.arrayBuffer();
});
