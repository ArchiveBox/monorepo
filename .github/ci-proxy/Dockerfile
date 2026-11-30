FROM mitmproxy/mitmproxy@sha256:2711066c855659b5af8b1dbb84494ed3eff69b42ece439c60b4fe09a2db829d4

# Larger reads amortize HTTP parsing, TLS writes, and event dispatch when many
# CI jobs download cached packages together. Keep reads bounded, and fail the
# build if the pinned upstream implementation no longer matches this change.
RUN server=/usr/local/lib/python3.15/site-packages/mitmproxy/proxy/server.py \
    && test "$(grep -c 'data = await reader.read(65535)' "$server")" = 1 \
    && sed -i 's/data = await reader.read(65535)/data = await reader.read(262144)/' "$server"
