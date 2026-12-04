import { env } from "cloudflare:workers";

const PUBLIC_PREFIX = "public/";
const SNAPSHOT_NAME = /^[A-Za-z0-9_-]+\.json$/;
const CACHE_CONTROL = "public, max-age=300, stale-while-revalidate=3600";

const CORS_HEADERS = {
	"Access-Control-Allow-Origin": "*",
	"Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
	"Access-Control-Allow-Headers": "If-None-Match",
	"Access-Control-Max-Age": "86400",
};

function reply(status: number, body: string | null, headers: HeadersInit = {}): Response {
	return new Response(body, { status, headers: { ...CORS_HEADERS, ...headers } });
}

export default {
	async fetch(request) {
		if (request.method === "OPTIONS") return reply(204, null);
		if (request.method !== "GET" && request.method !== "HEAD") {
			return reply(405, "Method Not Allowed", { Allow: "GET, HEAD, OPTIONS" });
		}

		const name = new URL(request.url).pathname.replace(/^\/+/, "");
		if (!SNAPSHOT_NAME.test(name)) return reply(404, "Not Found");

		// Deployed R2 throws on `onlyIf: request.headers` with If-None-Match; snapshots are a few KB, so compare here.
		const object = await env.BUCKET.get(PUBLIC_PREFIX + name);
		if (object === null) return reply(404, "Not Found");

		const headers = new Headers(CORS_HEADERS);
		object.writeHttpMetadata(headers);
		headers.set("ETag", object.httpEtag);
		headers.set("Cache-Control", CACHE_CONTROL);
		headers.set("Content-Type", "application/json; charset=utf-8");

		const ifNoneMatch = request.headers.get("If-None-Match") ?? "";
		const bareEtag = object.httpEtag.replace(/^W\//, "");
		const matches = ifNoneMatch
			.split(",")
			.some((tag) => tag.trim() === "*" || tag.trim().replace(/^W\//, "") === bareEtag);
		if (matches) {
			await object.body.cancel();
			return new Response(null, { status: 304, headers });
		}
		return new Response(request.method === "HEAD" ? null : object.body, { headers });
	},
} satisfies ExportedHandler<Env>;
