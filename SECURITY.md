# Security Policy

## Architectural Security Boundaries

Chamfer is designed as a **local-first workshop platform**:

1. **Loopback-Only Binding:** Outside Docker (`CHAMFER_IN_CONTAINER=1`), the FastAPI server refuses to bind to non-loopback addresses (`127.0.0.1` / `::1`). In Docker Compose, the published host port is strictly bound to `127.0.0.1:${CHAMFER_PORT:-8620}`.
2. **Server-Side API Keys:** `DEEPSEEK_API_KEY` and printer credentials stay strictly on the server (`.env` / `./data`) and are never sent to the browser.
3. **Zero-Trust Remote Access:** Remote access happens exclusively through **Tailscale Serve** (Tailnet identity & ACLs) or the optional **Cloudflare Worker + Tunnel** gateway (`cloudflare-gateway/`) with password + TOTP 2FA and fail-closed HMAC-SHA256 bridge authentication (`BridgeAuthMiddleware`).
4. **Sandboxed Complex-3D Execution:** Any LLM-generated `build123d` fallback code executes in an isolated subprocess sandbox (`cad_sandbox.py`) with strict timeouts and AST/import restrictions.
5. **Workshop Physical Safety:** Automated NC programs and FEM pre-checks are engineering aids — every NC program carries a mandatory machine-simulation safety header, and 3D print queues enforce a physical *"Bed clear?"* gate (`HTTP 409`).

## Reporting a Vulnerability

If you discover a security issue, please **do not** open a public GitHub issue. Use GitHub's private Security Advisories on `bokk3/Chamfer` (or contact the repository owner directly) with reproduction details so we can patch it before disclosure.
