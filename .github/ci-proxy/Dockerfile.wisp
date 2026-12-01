FROM ghcr.io/astral-sh/uv:0.13.5 AS uv
FROM python:3.13-slim-bookworm
COPY --from=uv /uv /usr/local/bin/uv
RUN uv pip install --system --no-cache wisp-python==0.11.0
# HTTP CONNECT must retain the requested hostname for the proxy's TLS
# certificate. Keep Wisp's local address validation before handing it off;
# archivebox-proxy also validates the destination after its own DNS lookup.
RUN uv run --no-project --no-managed-python python - <<'PY'
from pathlib import Path
import wisp.server.net
path = Path(wisp.server.net.__file__)
source = path.read_text()
before = "proxy_dest = self.hostname if proxy_dns else addr_str"
after = 'proxy_dest = self.hostname if proxy_dns or proxy_url.startswith("http:") else addr_str'
assert source.count(before) == 1, "Review Wisp HTTP CONNECT fix after upgrades"
path.write_text(source.replace(before, after))
PY
USER 10000:10000
ENTRYPOINT ["python", "-m", "wisp.server"]
