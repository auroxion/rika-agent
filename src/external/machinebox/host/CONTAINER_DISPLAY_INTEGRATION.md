# Container display integration

MachineBox currently provides the runtime-neutral primitives needed for container display streaming:

- `DisplaySource` and `CommandPngDisplaySource` for bounded, validated PNG capture.
- `display_stream_from_source()` for demand-driven shared capture.
- `DisplayStreamLifecycle` for attaching and releasing one source per runtime lifecycle.

These primitives do **not** yet provide Docker/Podman management or a real container screenshot helper. Do not interpret a successful unit test as proof of end-to-end container capture.

The staged architecture, security requirements, capture strategy decision points, and acceptance tests are tracked in `docs/IMPLEMENTATION_PLAN.md` under **Managed container display integration plan**. The intended MVP is read-only PNG capture through a fixed-argv in-container helper invoked by a host-side OCI runtime adapter. Xvfb is a headless test target; Wayland and optional read-only RFB support follow only when verified use cases require them.

Important constraints:

- No `shell=True`, arbitrary shell strings, or unbounded subprocess output.
- Never mount a container-engine socket into guests or the web frontend.
- Capture only while at least one Agent Lens subscriber exists.
- Close subscriptions and helper processes before stopping/removing a container.
- No pointer/keyboard injection in the screenshot integration.
