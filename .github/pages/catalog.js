const video = document.querySelector(".hero__video");
document.querySelector(".hero__playback")?.addEventListener("click", () => {
    if (video.paused) video.play();
    else video.pause();
});

const header = document.querySelector(".abx-header");
const search = document.getElementById("plugin-search");
const results = document.getElementById("plugin-results");
const cards = document.querySelectorAll("a.plugin-card");
const visible = document.getElementById("visible-count");
let selected = -1;
let catalog;

// The navigation wraps at different widths and scrolls away on mobile.
function offset() {
    const height = getComputedStyle(header).position === "sticky" ? header.offsetHeight : 0;
    document.documentElement.style.setProperty("--nav-height", height + "px");
}
new ResizeObserver(offset).observe(header);
offset();

// Reuse the catalog's actual icons and searchable metadata. Load it once on
// demand on detail pages. A template keeps its scripts and screenshots inert.
async function loadCatalog() {
    if (cards.length) return cards;
    const response = await fetch("/plugins/");
    if (!response.ok) throw Error(response.status);
    const template = document.createElement("template");
    template.innerHTML = await response.text();
    return template.content.querySelectorAll("a.plugin-card");
}

function closeResults() {
    results.hidden = true;
    selected = -1;
    search.removeAttribute("aria-activedescendant");
    search.setAttribute("aria-expanded", "false");
}

function select(index) {
    results.children[selected]?.setAttribute("aria-selected", "false");
    selected = index;
    const option = results.children[index];
    option.setAttribute("aria-selected", "true");
    search.setAttribute("aria-activedescendant", option.id);
    option.scrollIntoView({block: "nearest", behavior: "instant"});
}

function highlight(tag, text, query) {
    const el = document.createElement(tag);
    const lower = text.toLowerCase();
    let start = 0;
    for (let i = lower.indexOf(query); i >= 0; i = lower.indexOf(query, start)) {
        const mark = document.createElement("mark");
        mark.textContent = text.slice(i, i + query.length);
        el.append(text.slice(start, i), mark);
        start = i + query.length;
    }
    el.append(text.slice(start));
    return el;
}

function suggestion({card, title, description}, query) {
    const option = document.createElement("a");
    option.href = card.getAttribute("href");
    option.id = "result-" + card.id;
    option.role = "option";
    option.tabIndex = -1;
    const copy = document.createElement("div");
    copy.append(highlight("strong", title, query));
    if (card.id !== title.toLowerCase()) copy.append(highlight("small", card.id, query));
    copy.append(highlight("p", description, query));
    // A config key or hook can match even when the visible description doesn't.
    if (!copy.querySelector("mark")) {
        const text = card.dataset.search;
        const i = text.indexOf(query);
        const from = text.lastIndexOf(" ", i) + 1;
        const end = text.indexOf(" ", i + query.length);
        copy.append(highlight("code", text.slice(from, end < 0 ? undefined : end), query));
    }
    option.append(card.querySelector(".plugin-icon").cloneNode(true), copy);
    return option;
}

async function suggest() {
    closeResults();
    const query = search.value.trim().toLowerCase();
    if (!query) return;
    let items;
    try {
        items = await (catalog ??= loadCatalog());
    } catch {
        catalog = null;
        return;
    }
    if (document.activeElement !== search || query !== search.value.trim().toLowerCase()) return;
    const matches = [];
    for (const card of items) {
        if (!card.dataset.search.includes(query)) continue;
        const title = card.querySelector("h2").textContent.trim();
        const description = card.querySelector(".plugin-summary-description").textContent.trim();
        const names = [card.id, title.toLowerCase()];
        // Prefer the hook for a host like Codeberg over incidental mentions
        // in other plugins' configuration defaults.
        const domain = card.dataset.domains?.split(" ").some(host => host.startsWith(query));
        const rank = names.includes(query) ? 0 : names.some(n => n.startsWith(query)) ? 1 :
            domain || names.some(n => n.includes(query)) ? 2 : description.toLowerCase().includes(query) ? 3 : 4;
        matches.push({card, title, description, rank});
    }
    matches.sort((a, b) => a.rank - b.rank || a.title.localeCompare(b.title));
    results.replaceChildren(...matches.map(match => suggestion(match, query)));
    if (!matches.length) {
        const empty = document.createElement("p");
        empty.textContent = "No plugins match the current filter.";
        results.append(empty);
    }
    results.hidden = false;
    search.setAttribute("aria-expanded", "true");
}

function filter() {
    const query = search.value.trim().toLowerCase();
    let count = 0;
    for (const card of cards) {
        card.hidden = !card.dataset.search.includes(query);
        if (!card.hidden) count++;
    }
    visible.textContent = count;
    document.getElementById("empty-state").hidden = count !== 0;
}

// Old hashes address either a plugin or a saved search. Keep new searches
// separate so Back to an exact name doesn't immediately reopen that plugin.
function restore() {
    closeResults();
    if (!visible) return;
    const url = new URL(location.href);
    let hash;
    try { hash = decodeURIComponent(url.hash.slice(1)); } catch { return; }
    search.value = url.searchParams.get("q") ?? (document.getElementById(hash) ? "" : hash);
    filter();
}
document.querySelector('.abx-header a[href="#plugin-search"]').addEventListener("click", event => {
    event.preventDefault();
    search.focus({preventScroll: true});
    search.select();
});
search.addEventListener("input", () => {
    suggest();
    if (!visible) return;
    const url = new URL(location.href);
    url.hash = "";
    if (search.value.trim()) url.searchParams.set("q", search.value.trim());
    else url.searchParams.delete("q");
    history.replaceState(history.state, "", url);
    filter();
});
search.addEventListener("focus", () => {
    if (search.value) suggest();
    else catalog ??= loadCatalog().catch(() => { catalog = null; return []; });
});
search.addEventListener("keydown", event => {
    if (event.isComposing) return;
    if (event.key === "Escape" && !results.hidden) {
        event.preventDefault();
        closeResults();
    }
    if (event.key === "Tab") closeResults();
    if (results.hidden || !results.firstElementChild?.matches("a")) return;
    if (event.key === "Enter") {
        event.preventDefault();
        results.children[Math.max(0, selected)].click();
    }
    if (["ArrowUp", "ArrowDown"].includes(event.key)) {
        event.preventDefault();
        const n = results.children.length;
        select(event.key === "ArrowDown" ? (selected + 1) % n : selected <= 0 ? n - 1 : selected - 1);
    }
});
document.addEventListener("pointerdown", event => {
    if (!event.target.closest(".searchbox")) closeResults();
});
document.addEventListener("keydown", event => {
    if (event.key === "/" && !event.metaKey && !event.ctrlKey && !event.altKey &&
        !event.target.closest("input, textarea, [contenteditable]")) {
        event.preventDefault();
        search.focus({preventScroll: true});
        search.select();
    }
});
addEventListener("pageshow", restore);
addEventListener("hashchange", restore);
restore();
