import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, readFileSync, rmdirSync } from "node:fs";
import { createConnection, createServer, isIPv4 } from "node:net";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const invocation = process.argv.slice(2);
if (!invocation.length) throw new Error("Pass a command to run in the isolated network namespace.");

function relay(connect) {
  const connections = new Set();
  const server = createServer((client) => {
    const target = connect();
    for (const socket of [client, target]) {
      connections.add(socket);
      socket.once("close", () => connections.delete(socket));
      socket.once("error", () => {
        client.destroy();
        target.destroy();
      });
    }
    client.pipe(target).pipe(client);
  });
  return {
    server,
    close() {
      for (const socket of connections) socket.destroy();
      server.close();
    },
  };
}

async function run(command, args, env = process.env, input) {
  const child = spawn(command, args, { env, stdio: [input ? "pipe" : "inherit", "inherit", "inherit"] });
  if (input) child.stdin.end(input);
  const [status] = await once(child, "exit");
  process.exitCode = status ?? 1;
}

if (invocation[0] === "--namespace") {
  const [, bridgePath, command, ...args] = invocation;
  const bridge = relay(() => createConnection(bridgePath));
  try {
    bridge.server.listen(0, "127.0.0.1");
    await once(bridge.server, "listening");
    const proxy = `http://127.0.0.1:${bridge.server.address().port}`;
    // Ubuntu's sudo-rs ignores --preserve-env. Restore the job environment
    // only after dropping privileges, retaining the namespace's private /run.
    const env = JSON.parse(readFileSync(0, "utf8"));
    env.XDG_RUNTIME_DIR = process.env.XDG_RUNTIME_DIR;
    for (const key of ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"]) {
      env[key] = proxy;
    }
    env.NO_PROXY = env.no_proxy = "localhost,127.0.0.1,::1,.localhost";
    const chrome = JSON.parse(env.CHROME_ARGS_EXTRA || "[]");
    env.CHROME_ARGS_EXTRA = JSON.stringify([
      ...chrome.filter((arg) => !arg.startsWith("--proxy-server=")),
      `--proxy-server=${proxy}`,
    ]);
    await run(command, args, env);
  } finally {
    bridge.close();
  }
} else {
  const proxy = new URL(process.env.CI_REPLAY_PROXY || process.env.HTTPS_PROXY || "");
  if (proxy.protocol !== "http:" || !isIPv4(proxy.hostname) || proxy.port !== "3129") {
    throw new Error("Configure the numeric replay-only proxy endpoint on port 3129 first.");
  }
  // Loopback inside a namespace has no route to the runner. Cross it over a
  // Unix socket whose host-side destination is fixed to the replay listener.
  const directory = mkdtempSync("/tmp/ci-network-");
  const bridgePath = join(directory, "proxy.sock");
  const bridge = relay(() => createConnection(Number(proxy.port), proxy.hostname));
  try {
    bridge.server.listen(bridgePath);
    await once(bridge.server, "listening");
    await run("sudo", [
      "-n", "--", "unshare", "--mount", "--net", "--",
      "bash", "-c",
      `set -e
      ip link set lo up
      # Hide host service sockets that could perform network operations on the test's behalf.
      mount -t tmpfs -o mode=0755 tmpfs /run
      uid=$1; gid=$2; path=$3; home=$4; shift 4
      # The fresh /run also hides the caller's runtime directory. Recreate a
      # private writable directory for browser IPC and abxbus semaphores without
      # exposing any of the host service sockets hidden above.
      runtime=/run/user/$uid
      install -d -m 0700 -o "$uid" -g "$gid" "$runtime"
      exec setpriv --reuid "$uid" --regid "$gid" --init-groups --no-new-privs -- \\
        /usr/bin/env "PATH=$path" "HOME=$home" "XDG_RUNTIME_DIR=$runtime" "$@"`,
      "ci-network", String(process.getuid()), String(process.getgid()),
      process.env.PATH, process.env.HOME,
      process.execPath, fileURLToPath(import.meta.url), "--namespace", bridgePath, ...invocation,
    ], process.env, JSON.stringify(process.env));
  } finally {
    bridge.close();
    rmdirSync(directory);
  }
}
