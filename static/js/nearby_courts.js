/* Discovery: only a rounded search centre is sent; exact ranking stays here. */
(function () {
    "use strict";
    const rad = n => n * Math.PI / 180;
    function valid(lat, lon) {
        return typeof lat === "number" && typeof lon === "number" &&
            Number.isFinite(lat) && Number.isFinite(lon) &&
            Math.abs(lat) <= 90 && Math.abs(lon) <= 180;
    }
    function distanceKm(lat, lon, otherLat, otherLon) {
        const a = Math.sin(rad(otherLat - lat) / 2) ** 2 +
            Math.cos(rad(lat)) * Math.cos(rad(otherLat)) *
            Math.sin(rad(otherLon - lon) / 2) ** 2;
        return 2 * 6371 * Math.asin(Math.sqrt(Math.max(0, Math.min(1, a))));
    }
    function rank(venues, lat, lon, radius) {
        if (!valid(lat, lon) || !Number.isFinite(radius) || radius <= 0)
            return {inside: [], nearestOutside: null};
        const sorted = venues.filter(v => valid(v.latitude, v.longitude))
            .map(v => ({...v, distance: distanceKm(lat, lon, v.latitude, v.longitude)}))
            .sort((a, b) => a.distance - b.distance || a.id - b.id);
        const inside = sorted.filter(v => v.distance <= radius);
        return {inside, nearestOutside: !inside.length && sorted.length ? sorted[0] : null};
    }
    function searchCentre(latitude, longitude, radius) {
        if (!valid(latitude, longitude) || !Number.isFinite(radius) || radius <= 0) return null;
        return {latitude: Number(latitude.toFixed(2)), longitude: Number(longitude.toFixed(2)), radius};
    }
    function directions(v) {
        return "https://www.google.com/maps/dir/?api=1&destination=" +
            encodeURIComponent(v.latitude + "," + v.longitude);
    }
    if (typeof module !== "undefined" && module.exports) {
        module.exports = {distanceKm, rank, directions, searchCentre};
    }
    if (typeof document === "undefined") return;
    const root = document.getElementById("nearby-courts");
    if (!root) return;
    const csrf = root.querySelector("[name=csrfmiddlewaretoken]").value;
    const button = document.getElementById("nearby-locate");
    const status = document.getElementById("nearby-status");
    const results = document.getElementById("nearby-results");
    const labels = root.dataset;
    const locale = document.documentElement.lang || "en";
    const number = new Intl.NumberFormat(locale, {maximumFractionDigits: 1});
    let position = null;
    let generation = 0;
    let controller = null;
    function invalidateSearch() {
        generation++;
        if (controller) controller.abort();
        controller = null;
    }
    function el(tag, cls, value) {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (value !== undefined) node.textContent = value;
        return node;
    }
    function venueCard(v) {
        const card = el("article", "card shadow-sm border-0 mb-2");
        const body = el("div", "card-body");
        const heading = el("div", "d-flex justify-content-between align-items-start gap-2");
        heading.append(el("h2", "h6 mb-1", v.name + (v.is_pick ? " · PFC Pick" : "")),
            el("strong", "text-success text-nowrap",
                v.distance < 1 ? number.format(Math.round(v.distance * 1000)) + " m" :
                    number.format(v.distance) + " km"));
        const links = el("div", "d-flex flex-wrap gap-2");
        const details = el("a", "btn btn-sm btn-outline-secondary", labels.details);
        details.href = v.detail_url;
        const map = el("a", "btn btn-sm btn-success", labels.directions);
        map.href = directions(v);
        map.target = "_blank";
        map.rel = "noopener noreferrer";
        links.append(details, map);
        body.append(heading);
        if (v.address) {
            body.append(el("p", "small text-muted mb-2", v.address));
        } else if (v.courts !== undefined) {
            body.append(el("p", "small text-muted mb-2", labels.courts + ": " + v.courts));
        }
        body.append(links);
        card.append(body);
        return card;
    }
    async function render() {
        if (!position) return;
        invalidateSearch();
        const current = generation;
        const radius = Number(root.querySelector("input[name=nearby-radius]:checked").value);
        const centre = searchCentre(position.latitude, position.longitude, radius);
        if (!centre) return;
        controller = new AbortController();
        results.replaceChildren();
        status.textContent = labels.searching;
        try {
            const response = await fetch(labels.searchUrl, {
                method: "POST", credentials: "same-origin", cache: "no-store",
                headers: {"Content-Type": "application/json", "X-CSRFToken": csrf},
                body: JSON.stringify(centre), signal: controller.signal,
            });
            if (!response.ok) throw new Error("Discovery unavailable");
            const data = await response.json();
            if (current !== generation || !position) return;
            if (!data.ok || !Array.isArray(data.venues)) throw new Error("Discovery unavailable");
            const {inside, nearestOutside} = rank(data.venues, position.latitude, position.longitude, radius);
            status.textContent = inside.length ? "" : (data.venues.length ? labels.empty : labels.noVenues);
            if (data.truncated) status.textContent += (status.textContent ? " " : "") + labels.truncated;
            inside.forEach(v => results.append(venueCard(v)));
            if (nearestOutside) {
                results.append(el("p", "small fw-semibold mt-3", labels.nearest), venueCard(nearestOutside));
            }
        } catch (_) {
            if (current === generation) status.textContent = labels.searchError;
        } finally {
            if (current === generation) controller = null;
        }
    }
    function locate() {
        if (button.disabled) return;
        invalidateSearch();
        position = null;
        results.replaceChildren();
        if (!navigator.geolocation) {status.textContent = labels.unavailable; return;}
        button.disabled = true;
        status.textContent = labels.locating;
        navigator.geolocation.getCurrentPosition(p => {
            button.disabled = false;
            if (!valid(p.coords.latitude, p.coords.longitude)) {
                status.textContent = labels.unavailable;
                return;
            }
            position = {latitude: p.coords.latitude, longitude: p.coords.longitude};
            render();
        }, err => {
            button.disabled = false;
            status.textContent = err.code === 1 ? labels.denied : labels.unavailable;
        }, {enableHighAccuracy: false, timeout: 10000, maximumAge: 30000});
    }
    button.addEventListener("click", locate);
    root.querySelectorAll("input[name=nearby-radius]").forEach(input =>
        input.addEventListener("change", render));
    if (labels.autoLocate === "true") locate();
})();
