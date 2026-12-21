(() => {
    "use strict";
    const root = document.querySelector("[data-pfc-control-center]");
    if (!root) return;
    const search = root.querySelector("[data-pfc-searches]");
    if (search) search.hidden = false;
    const filter = root.querySelector("#pfc-admin-filter");
    const groups = [...root.querySelectorAll("[data-pfc-group]")];
    const noResults = root.querySelector("#pfc-admin-no-results");
    const normalize = value => value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    if (filter) filter.addEventListener("input", () => {
        const words = normalize(filter.value.trim()).split(/\s+/).filter(Boolean);
        let count = 0;
        for (const group of groups) {
            let groupVisible = false;
            const groupTitle = group.querySelector("h2").textContent;
            for (const app of group.querySelectorAll("[data-pfc-app]")) {
                let appVisible = false;
                const appTitle = app.querySelector("h3").textContent;
                for (const item of app.querySelectorAll("[data-pfc-model]")) {
                    const haystack = normalize([groupTitle, appTitle, item.querySelector(".pfc-admin-model-name").textContent].join(" "));
                    item.hidden = !words.every(word => haystack.includes(word));
                    if (!item.hidden) { appVisible = true; count++; }
                }
                app.hidden = !appVisible;
                groupVisible ||= appVisible;
            }
            group.hidden = !groupVisible;
        }
        noResults.hidden = count > 0;
    });
    const form = root.querySelector("#pfc-admin-record-search");
    if (form) form.addEventListener("submit", event => {
        event.preventDefault();
        const target = new URL(root.querySelector("#pfc-admin-search-target").value, location.origin);
        if (target.origin !== location.origin) return;
        target.searchParams.set("q", root.querySelector("#pfc-admin-query").value.trim());
        location.assign(target.href);
    });
})();
