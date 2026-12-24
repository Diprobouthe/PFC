(() => {
    const root = document.getElementById("smart-discovery");
    if (!root) return;
    const button = document.getElementById("smart-locate");
    const status = document.getElementById("smart-location-status");
    const labels = document.getElementById("smart-labels").dataset;
    const businesses = document.getElementById("smart-businesses");
    const fallback = [...businesses.childNodes].map(n => n.cloneNode(true));
    const sections = ["tournaments", "friendlies", "courts"];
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
    function rank(rows, p, personalized = false) {
        const seen = new Set();
        return rows.map(row => ({...row, distance: distance(p, row)}))
            .filter(row => row.distance <= 5).sort((a,b) => {
                if (personalized) {
                    const utility = r => (r.match_utility ?? 0.5) -
                        0.15 * (r.distance_weight ?? 1) * r.distance / 5;
                    const delta = utility(b) - utility(a);
                    if (delta) return delta;
                }
                return a.distance - b.distance;
            })
            .filter(row => { if (seen.has(row.url)) return false; seen.add(row.url); return true; }).slice(0,5);
    }
    function fill(target, rows) {
        target.replaceChildren();
        for (const row of rows) {
            const a = document.createElement("a");
            a.className = "list-group-item list-group-item-action";
            a.href = row.url;
            a.textContent = row.name + (row.is_pick ? " · PFC Pick" : "") + " · " + row.distance.toFixed(1) + " km" +
                (row.count ? " · " + labels.players + ": " + row.count : "");
            target.append(a);
        }
    }
    async function search(p, explicit = false) {
        try {
            const response = await fetch(root.dataset.url, {
                method: "POST", credentials: "same-origin", cache: "no-store",
                headers: {"Content-Type": "application/json", "X-CSRFToken": root.querySelector("[name=csrfmiddlewaretoken]").value},
                body: JSON.stringify({latitude: Number(p.latitude.toFixed(2)), longitude: Number(p.longitude.toFixed(2)), suggest: explicit})
            });
            if (!response.ok) throw Error();
            const data = await response.json();
            if (!data.ok) throw Error();
            const local = rank(data.businesses, p, true);
            if (local.length) fill(businesses, local);
            status.textContent = local.length ? labels.nearby : labels.empty;
            sections.forEach(key => {
                const section = document.getElementById("smart-" + key);
                const rows = rank(data[key], p);
                fill(section.querySelector(".list-group"), rows);
                section.hidden = !rows.length;
            });
        } catch (_) { clear(); status.textContent = labels.error; }
        finally { button.disabled = false; }
    }
    function locate(explicit = false) {
        if (button.disabled) return;
        clear();
        if (!navigator.geolocation) { status.textContent = labels.error; return; }
        button.disabled = true;
        status.textContent = labels.searching;
        navigator.geolocation.getCurrentPosition(p => search(p.coords, explicit === true), () => {
            button.disabled = false; status.textContent = labels.error;
        }, {enableHighAccuracy: false, timeout: 10000, maximumAge: 30000});
    }
    button.addEventListener("click", locate);
    document.getElementById("smart-suggest")?.addEventListener("click", () => {
        businesses.scrollIntoView({block: "center"});
        locate(true);
    });
    // Never automatically prompt a user who has not granted permission.
    if (navigator.permissions) navigator.permissions.query({name:"geolocation"})
        .then(p => { if (p.state === "granted") locate(); }).catch(() => {});
})();
