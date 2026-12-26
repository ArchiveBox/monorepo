const video = document.querySelector(".hero__video");
document.querySelector(".hero__playback").addEventListener("click", () => {
    if (video.paused) video.play();
    else video.pause();
});

const search = document.getElementById("plugin-search");
const cards = document.querySelectorAll(".plugin-card");
function filter() {
    const query = search.value.trim().toLowerCase();
    let count = 0;
    for (const card of cards) {
        card.hidden = !card.dataset.search.includes(query);
        if (!card.hidden) count++;
    }
    document.getElementById("visible-count").textContent = count;
    document.getElementById("empty-state").hidden = count !== 0;
}

// Old hashes address either a plugin or a saved search. Keep new searches
// separate so Back to an exact name doesn't immediately reopen that plugin.
function restore() {
    const url = new URL(location.href);
    let hash;
    try { hash = decodeURIComponent(url.hash.slice(1)); } catch { return; }
    search.value = url.searchParams.get("q") ?? (document.getElementById(hash) ? "" : hash);
    filter();
}
search.addEventListener("input", () => {
    const url = new URL(location.href);
    url.hash = "";
    if (search.value.trim()) url.searchParams.set("q", search.value.trim());
    else url.searchParams.delete("q");
    history.replaceState(history.state, "", url);
    filter();
});
addEventListener("pageshow", restore);
addEventListener("hashchange", restore);
restore();
