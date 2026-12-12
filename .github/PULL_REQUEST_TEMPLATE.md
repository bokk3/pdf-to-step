## Summary
- What does this PR change and why?

## Architecture & Safety Checklist
- [ ] Follows the 5-Layer Philosophy (`docs/ARCHITECTUUR_FILOSOFIE_V6.md`) — no unnecessary schema bloat
- [ ] Preserves native B-Rep STEP (`build123d`/OCCT), loopback-only security (`127.0.0.1`), and CNC safety gates (`F = S × pitch`, `G50` before `G96`, `READY_FOR_CAM_REVIEW`, safety headers)
- [ ] No personal `.env`, `wrangler.local.toml`, `data/`, or proprietary drawings in `docs/Examples/` committed

## Verification
- [ ] Backend `pytest` passing (run **before** frontend build)
- [ ] Frontend `npm run typecheck && npm run build` passing
- [ ] `docker compose config` valid (if Docker/Compose files changed)
