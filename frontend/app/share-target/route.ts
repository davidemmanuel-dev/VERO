// Shares normally never reach the server: the service worker takes them (public/sw.js).
// This answers only when it couldn't (not installed yet, or the browser skipped it). The
// shared content is dropped unread, and the app says to open Vero once and share again.
export function POST() {
  return new Response(null, { status: 303, headers: { location: "/?share=unavailable" } });
}

export function GET() {
  return new Response(null, { status: 303, headers: { location: "/" } });
}
