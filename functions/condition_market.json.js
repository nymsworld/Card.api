// /condition_market.json: gone for good (Dec 30, 2026). JustTCG's prices are private (update_prices.py JUSTTCG_PRIVATE;
// its terms §7.2), and Cloudflare Pages can keep serving a deleted file from its cache for days, so this answers instead.
export function onRequest() {
  return new Response('Not found', { status: 404, headers: { 'Cache-Control': 'no-store' } });
}
