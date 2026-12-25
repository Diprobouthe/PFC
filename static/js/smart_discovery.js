(() => {
    const root = document.getElementById("smart-discovery");
    if (!root) return;
    const prompt = document.getElementById("smart-review-prompt");
    if (prompt) {
        const key = "smart-review-later:" + prompt.dataset.business;
        try { if (Number(sessionStorage.getItem(key)) > Date.now()) prompt.hidden = true; } catch (_) {}
        document.getElementById("smart-review-later").addEventListener("click", () => {
            prompt.hidden = true;
            try { sessionStorage.setItem(key, String(Date.now() + 86400000)); } catch (_) {}
        });
    }
    const button = document.getElementById("smart-locate");
    const status = document.getElementById("smart-location-status");
    const labels = document.getElementById("smart-labels").dataset;
    const businesses = document.getElementById("smart-businesses");
    const fallback = [...businesses.childNodes].map(n => n.cloneNode(true));
    const sections = ["tournaments", "friendlies", "courts"];
    const playStatus = document.getElementById("smart-play-status");
    const playPanel = document.getElementById("smart-activities");
    const playHero = document.getElementById("smart-play-hero");
    const businessPanel = document.getElementById("smart-business-panel");
    const menu = document.getElementById("smart-menu");
    const menuBack = document.getElementById("smart-menu-back");
    const preferences = document.getElementById("smart-preferences");
    let mode = "menu";
    let generation = 0;
    function select(next, push = true) {
        if (push && next !== mode) history.pushState({...history.state, smartView:next}, "", location.href);
        mode = next;
        ++generation;
        menu.hidden = next !== "menu";
        menuBack.hidden = next === "menu";
        preferences.hidden = next !== "preferences";
        businessPanel.hidden = next !== "out" && next !== "both";
        playPanel.hidden = next !== "play" && next !== "both";
        window.scrollTo(0,0);
        if (next === "menu" || next === "preferences") return;
        playHero.hidden = true;
        document.getElementById("smart-play-events").replaceChildren();
        playStatus.textContent = labels.searching;
        locate(next === "both");
    }
    function promote(data, p) {
        const nearby = rank(data.play_courts || [], p, false, 5);
        const occupied = nearby.find(row => row.count > 0);
        const best = occupied || rank(data.play_courts || [], p, false, Infinity)[0];
        playHero.hidden = !best;
        if (best) {
            playHero.href = best.url;
            document.getElementById("smart-play-live").textContent = (best.count ? labels.playLive + ": " + best.count + " · " : "") + best.distance.toFixed(1) + " km";
            document.getElementById("smart-play-name").textContent = best.name;
            document.getElementById("smart-play-message").textContent = best.count ? labels.playInvite : labels.playNearest;
        }
        const events = document.getElementById("smart-play-events");
        fill(events, rank(data.tournaments, p));
        if (events.children.length) {
            const heading = document.createElement("h3");
            heading.className = "h6 mt-2";
            heading.textContent = labels.playEvents;
            events.prepend(heading);
        }
        playStatus.textContent = best ? "" : labels.playEmpty;
    }
    function clear() {
        businesses.replaceChildren(...fallback.map(n => n.cloneNode(true)));
        sections.forEach(key => { document.getElementById("smart-" + key).hidden = true; });
    }
    function distance(p, row) {
        const rad = n => n * Math.PI / 180;
        const h = Math.sin(rad(row.latitude - p.latitude) / 2) ** 2 +
            Math.cos(rad(p.latitude)) * Math.cos(rad(row.latitude)) *
            Math.sin(rad(row.longitude - p.longitude) / 2) ** 2;
        return 12742 * Math.asin(Math.sqrt(Math.min(1, Math.max(0, h))));
    }
    function rank(rows, p, personalized = false, radius = 5) {
        const seen = new Set();
        return rows.map(row => ({...row, distance: distance(p, row)}))
            .filter(row => row.distance <= radius).sort((a,b) => {
                if (personalized) {
                    const utility = r => (r.match_utility ?? 0.5) -
                        0.15 * (r.distance_weight ?? 1) * r.distance / 5 +
                        (r.is_pick ? 0 : 0.10) + (r.has_benefit ? 0.05 * (r.benefit_weight ?? 1) : 0);
                    const delta = utility(b) - utility(a);
                    if (delta) return delta;
                }
                return a.distance - b.distance;
            })
            .filter(row => { if (seen.has(row.url)) return false; seen.add(row.url); return true; }).slice(0,5);
    }
    function fill(target, rows) {
        target.replaceChildren();
        for (const [index, row] of rows.entries()) {
            const a = document.createElement("a");
            a.className = "list-group-item list-group-item-action";
            a.href = row.url;
            a.textContent = row.name + (row.is_pick ? " · PFC Pick" : "") + " · " + row.distance.toFixed(1) + " km" +
                (row.count ? " · " + labels.players + ": " + row.count : "");
            if (target === businesses) {
                a.classList.add("d-flex", "align-items-center", "gap-3", "py-3");
                if (index === 0) a.classList.add("smart-featured");
                a.textContent = "";
                if (!row.is_pick && row.photo_url) {
                    const img = document.createElement("img");
                    img.src = row.photo_url;
                    img.alt = "";
                    img.loading = "lazy";
                    img.width = 88;
                    img.height = 88;
                    img.className = "rounded smart-result-media";
                    img.style.objectFit = "cover";
                    a.append(img);
                } else {
                    const icon = document.createElement("i");
                    const icons = {food:"fa-utensils", accommodation:"fa-bed", transport:"fa-bus", sports:"fa-trophy", shopping:"fa-shopping-bag", health:"fa-heartbeat", entertainment:"fa-theater-masks", services:"fa-tools"};
                    icon.className = "fas " + (icons[row.categories?.[0]?.key] || "fa-store") + " fa-2x text-secondary";
                    icon.setAttribute("aria-hidden", "true");
                    a.append(icon);
                }
                const body = document.createElement("div");
                body.className = "smart-result-body";
                const label = document.createElement("div");
                label.className = row.is_pick ? "small text-muted" : "small text-success";
                label.textContent = row.is_pick ? "PFC Pick" : labels.partner;
                const name = document.createElement("strong");
                name.textContent = row.name;
                const details = document.createElement("div");
                details.className = "small text-muted";
                details.textContent = [...(row.categories || []).map(c => c.label), row.distance.toFixed(1) + " km"].join(" · ");
                body.append(label, name, details);
                if (row.has_benefit) {
                    const hint = document.createElement("div");
                    hint.className = "small text-success";
                    hint.textContent = "🎁 " + labels.benefit;
                    body.append(hint);
                }
                if (index === 0 && !row.is_pick && row.public_description) {
                    const desc = document.createElement("div");
                    desc.className = "small smart-result-description";
                    desc.textContent = row.public_description.replace(/\*\*/g, "").replace(/\s+/g, " ").trim();
                    body.append(desc);
                }
                a.append(body);
            }
            target.append(a);
        }
    }
    async function search(p, explicit = false, requestId) {
        try {
            const response = await fetch(root.dataset.url, {
                method: "POST", credentials: "same-origin", cache: "no-store",
                headers: {"Content-Type": "application/json", "X-CSRFToken": root.querySelector("[name=csrfmiddlewaretoken]").value},
                body: JSON.stringify({latitude: Number(p.latitude.toFixed(2)), longitude: Number(p.longitude.toFixed(2)), suggest: explicit})
            });
            if (!response.ok) throw Error();
            const data = await response.json();
            if (!data.ok) throw Error();
            if (requestId !== generation) return;
            const local = rank(data.businesses, p, true, 5);
            if (mode !== "play") { fill(businesses, local); businesses.hidden = false; }
            if (mode !== "play" && explicit && local.length && "IntersectionObserver" in window) {
                const observer = new IntersectionObserver(entries => {
                    const tokens = [];
                    for (const entry of entries) {
                        if (!entry.isIntersecting || entry.intersectionRatio < 0.5) continue;
                        const token = entry.target.dataset.predictionToken;
                        if (token) tokens.push(token);
                        observer.unobserve(entry.target);
                    }
                    if (tokens.length) fetch(root.dataset.impressionsUrl, {
                        method: "POST", credentials: "same-origin", keepalive: true,
                        headers: {"Content-Type": "application/json", "X-CSRFToken": root.querySelector("[name=csrfmiddlewaretoken]").value},
                        body: JSON.stringify(tokens)
                    }).catch(() => {});
                }, {threshold: 0.5});
                [...businesses.children].forEach((node, i) => {
                    if (local[i]?.prediction_token) {
                        node.dataset.predictionToken = local[i].prediction_token;
                        observer.observe(node);
                    }
                });
            }
            status.textContent = local.length ? labels.nearby : labels.empty;
            if (mode !== "out") promote(data, p);
        } catch (_) {
            if (requestId !== generation) return;
            clear(); businesses.hidden = false; status.textContent = labels.error; playStatus.textContent = labels.error;
        } finally { if (requestId === generation) button.disabled = false; }
    }
    function locate(explicit = false) {
        const requestId = ++generation;
        clear();
        businesses.hidden = true;
        if (!navigator.geolocation) { businesses.hidden = false; status.textContent = labels.error; playStatus.textContent = labels.error; return; }
        button.disabled = true;
        status.textContent = labels.searching;
        navigator.geolocation.getCurrentPosition(p => {
            if (requestId === generation) search(p.coords, explicit === true, requestId);
        }, () => {
            if (requestId !== generation) return;
            button.disabled = false; businesses.hidden = false; status.textContent = labels.error; playStatus.textContent = labels.error;
        }, {enableHighAccuracy: false, timeout: 10000, maximumAge: 30000});
    }
    button.addEventListener("click", () => locate(mode === "both"));
    document.getElementById("smart-play").addEventListener("click", e => { e.preventDefault(); select("play"); });
    document.getElementById("smart-out").addEventListener("click", e => { e.preventDefault(); select("out"); });
    document.getElementById("smart-suggest").addEventListener("click", () => select("both"));
    document.querySelector('a[href="#smart-preferences"]').addEventListener("click", e => { e.preventDefault(); select("preferences"); });
    menuBack.addEventListener("click", () => history.back());
    root.addEventListener("smart-preferences-done", () => { if (mode === "preferences") history.back(); });
    window.addEventListener("popstate", e => select(e.state?.smartView || "menu", false));
    history.replaceState({...history.state, smartView:"menu"}, "", location.href);
})();
