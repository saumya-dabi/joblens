# Spike 001: Source Reachability Verdict

Tested public APIs and ATS board endpoints from the Hermes VM (`hermes-a1`):

1. **Remotive API**: HTTP 200, 131KB JSON. Works cleanly without auth.
2. **Arbeitnow API**: HTTP 200, ~2MB JSON. Works cleanly without auth.
3. **RemoteOK API**: HTTP 200, ~640KB JSON. Works cleanly without auth.
4. **Jobicy API**: HTTP 200, 40KB JSON. Works cleanly without auth.
5. **Himalayas API**: HTTP 200, 32KB JSON. Works cleanly without auth.
6. **The Muse API**: HTTP 200, 123KB JSON. Works cleanly without auth.
7. **Greenhouse Boards** (e.g., Stripe): HTTP 200, 454KB JSON. Works cleanly without auth.
8. **Lever Boards** (e.g., Spotify): HTTP 200, 850KB JSON. Works cleanly without auth. (Netflix handle was invalid/inactive).
9. **Ashby Boards** (e.g., Linear): HTTP 200, 426KB JSON. Works cleanly without auth. (Figma handle was invalid/inactive).
10. **SmartRecruiters Boards**: HTTP 200 JSON. Works without auth.
11. **USAJobs API**: HTTP 401 Unauthorized (requires free API key/header).

## Verdict
Global index ingestion (Phase P2) is fully viable using Remotive, Arbeitnow, RemoteOK, Jobicy, Himalayas, The Muse, plus targeted company ATS boards (Greenhouse, Lever, Ashby, SmartRecruiters) without requiring any paid API keys or violating ToS.
