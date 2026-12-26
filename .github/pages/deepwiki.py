"""Read abxpkg's published Markdown and sidebar from DeepWiki's public MCP API."""

import json
import re
import subprocess
import sys
from pathlib import Path


def diagram(text):
    # DeepWiki uses anonymous nodes such as [file.py:10-12] and "Binary
    # Dependency". Mermaid requires an ID even where the label is unique.
    def node(match):
        label = match[2][1:-1]
        return match[1] + "node_" + re.sub(r"\W", "_", label) + '["' + label + '"]'

    if text.startswith("graph "):
        text = re.sub(r'(^[ \t]+|--> )(\[[\w./:-]+\]|"[^"\n]+")(?= |$)', node, text, flags=re.M)
    if text.startswith("sequenceDiagram"):
        # A bare break is shorthand in the upstream sequence, whereas
        # Mermaid expects an explicitly terminated break block.
        text = re.sub(r"^([ \t]+)break$", r"\1break\n\1end", text, flags=re.M)
    return text


def read(tool):
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": {"repoName": "ArchiveBox/abxpkg"}},
    }
    result = subprocess.check_output(
        [
            "curl",
            "--fail",
            "--silent",
            "--show-error",
            "--max-time",
            "60",
            "-H",
            "Content-Type: application/json",
            "-H",
            "Accept: application/json, text/event-stream",
            "https://mcp.deepwiki.com/mcp",
            "-d",
            json.dumps(request),
        ]
    ).decode()
    # Streamable HTTP returns either a JSON response or an SSE message.
    if result.lstrip().startswith(("{", "[")):
        message = json.loads(result)
    else:
        message = next(json.loads(line[6:]) for line in result.splitlines() if line.startswith("data: "))
    return message["result"]["content"][0]["text"]


def pages(root):
    sidebar = (root / "structure.md").read_text()
    chapters = re.findall(r"^- ([\d.]+) (.+)$", "\n".join(s.strip() for s in sidebar.splitlines()), re.M)
    parts = re.split(r"^# Page: (.+)$", (root / "contents.md").read_text(), flags=re.M)
    # Never join a refreshed sidebar to stale chapters by position.
    if not chapters or [title for _, title in chapters] != parts[1::2]:
        raise ValueError("DeepWiki contents do not match the abxpkg sidebar")
    return {
        key: (title, text.strip().removesuffix("---").strip()) for (key, title), text in zip(chapters, parts[2::2], strict=True)
    }


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    for name in ("structure", "contents"):
        (root / (name + ".md")).write_text(read("read_wiki_" + name))
    print(f"Read {len(pages(root))} DeepWiki pages")
