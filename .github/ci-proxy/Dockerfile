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

# Profiling CI traffic shows substantial time dispatching events to addons
# without matching hooks. Skip those empty calls before creating a coroutine
# and exception context; retain normal traversal for addons with children.
RUN manager=/usr/local/lib/python3.15/site-packages/mitmproxy/addonmanager.py \
    && test "$(sed -n '/^    async def trigger_event(/,/^    def trigger(/p' "$manager" | grep -Fxc '        for i in self.chain:')" = 1 \
    && sed -i '/^    async def trigger_event(/,/^    def trigger(/s/^        for i in self.chain:$/&\n            if not hasattr(i, event.name) and not hasattr(i, "addons"):\n                continue/' "$manager"

# mitmproxy reuses the CA's RSA key for every leaf certificate and handshake.
# Keep the existing CA and its signatures, but use an ephemeral P-256 leaf key
# so concurrent clients do not queue behind RSA signing on the event loop.
RUN certs=/usr/local/lib/python3.15/site-packages/mitmproxy/certs.py \
    && test "$(grep -Fxc '    crl_url: str | None = None,' "$certs")" = 1 \
    && test "$(grep -Fxc '    builder = builder.public_key(cacert.public_key())' "$certs")" = 1 \
    && test "$(grep -Fxc '        self.default_privatekey = default_privatekey' "$certs")" = 1 \
    && test "$(grep -Fxc '                    crl_url,' "$certs")" = 1 \
    && test "$(grep -Fxc '                privatekey=self.default_privatekey,' "$certs")" = 1 \
    && sed -i \
        -e 's/^    crl_url: str | None = None,$/&\n    publickey: ec.EllipticCurvePublicKey | None = None,/' \
        -e 's/builder.public_key(cacert.public_key())/builder.public_key(publickey or cacert.public_key())/' \
        -e 's/^        self.default_privatekey = default_privatekey$/&\n        self.default_leafkey = ec.generate_private_key(ec.SECP256R1())/' \
        -e 's/^                    crl_url,$/&\n                    publickey=self.default_leafkey.public_key(),/' \
        -e 's/privatekey=self.default_privatekey,/privatekey=self.default_leafkey,/' "$certs"
