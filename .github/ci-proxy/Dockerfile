FROM mitmproxy/mitmproxy@sha256:2711066c855659b5af8b1dbb84494ed3eff69b42ece439c60b4fe09a2db829d4

# Larger reads amortize HTTP parsing, TLS writes, and event dispatch when many
# CI jobs download cached packages together. Read the TLS output in matching
# chunks so encryption does not split every write back into 64 KiB events.
# Keep reads bounded, and fail if the pinned implementation changes.
RUN server=/usr/local/lib/python3.15/site-packages/mitmproxy/proxy/server.py \
    && tls=/usr/local/lib/python3.15/site-packages/mitmproxy/proxy/layers/tls.py \
    && test "$(grep -c 'data = await reader.read(65535)' "$server")" = 1 \
    && test "$(grep -c 'self.tls.bio_read(65535)' "$tls")" = 1 \
    && sed -i 's/data = await reader.read(65535)/data = await reader.read(1048576)/' "$server" \
    && sed -i 's/self.tls.bio_read(65535)/self.tls.bio_read(1048576)/' "$tls"
