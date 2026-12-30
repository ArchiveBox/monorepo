// Run inside the app's signed-in Agent page. A healthy HTTP endpoint alone
// misses a reverse proxy dropping WebSocket upgrades or one-way streams.
(async () => {
    if (location.pathname !== '/admin/agent/') throw Error('Expected the ArchiveBox Agent page')
    const json = async (path, options = {}) => {
        const response = await fetch(path, {redirect: 'error', ...options})
        if (!response.ok) throw Error(path + ' returned HTTP ' + response.status)
        return response.json()
    }
    const schema = await json('/api/v1/openapi.json')
    if (!schema.info.title.includes('ArchiveBox') || !Object.keys(schema.paths).some(key => key.endsWith('/core/snapshots'))) {
        throw Error('Missing ArchiveBox snapshot API')
    }
    const frame = document.querySelector('iframe[title="OpenCode Agent"]')
    if (!frame?.contentDocument?.body?.innerText.trim() || !frame.getClientRects().length) {
        throw Error('OpenCode did not render in the viewer')
    }
    const base = '/admin/agent/opencode/pty'
    const {id} = await json(base, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({command: '/bin/cat', args: []}),
    })
    if (!id) throw Error('OpenCode did not create a terminal')
    const path = base + '/' + encodeURIComponent(id)
    try {
        const {ticket} = await json(path + '/connect-token', {method: 'POST', headers: {'x-opencode-ticket': '1'}})
        if (!ticket) throw Error('Missing WebSocket ticket')
        const url = new URL(path + '/connect', location.origin)
        url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
        url.searchParams.set('ticket', ticket)
        const marker = 'archivebox-' + crypto.getRandomValues(new Uint32Array(3)).join('-')
        await new Promise((resolve, reject) => {
            const ws = new WebSocket(url)
            const timer = setTimeout(() => { reject(Error('WebSocket round trip timed out')); ws.close() }, 15000)
            let output = ''
            ws.onopen = () => ws.send(marker + '\n')
            ws.onmessage = async event => {
                output += typeof event.data === 'string' ? event.data : await event.data.text()
                if (output.includes(marker)) { resolve(); ws.close() }
            }
            ws.onclose = () => { clearTimeout(timer); reject(Error('Agent WebSocket closed before the round trip')) }
        })
    } finally {
        const deleted = await fetch(path, {method: 'DELETE', redirect: 'error'})
        if (!deleted.ok) throw Error('Failed to close the test terminal')
    }
    return 'ok'
})()
