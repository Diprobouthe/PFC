/* A foreground hint, not a presence tracker. Coordinates stay on-device
 * until an explicit check-in uses the established manual presence endpoint. */
(function () {
    "use strict";
    const panel = document.getElementById("homePresencePrompt");
    const configEl = document.getElementById("homePresenceConfig");
    if (!panel || !configEl || !navigator.geolocation || !navigator.permissions) return;
    const cfg = JSON.parse(configEl.textContent);
    const courtsEl = document.getElementById("homePresenceCourts");
    const confirm = document.getElementById("homePresenceConfirm");
    const dismiss = document.getElementById("homePresenceDismiss");
    const showName = document.getElementById("homePresenceName");
    const feedback = document.getElementById("homePresenceFeedback");
    const prefix = "pfc:presence-hint:" + cfg.player_id + ":";
    const cooldown = 60 * 1000;
    const deferFor = 30 * 60 * 1000;
    const freshFor = 60 * 1000;
    let position = null, candidates = [], checking = false, submitting = false, done = false;
    let lastAttempt = 0, dismissedUntil = 0;

    function stored(key) {
        try { return Number(sessionStorage.getItem(prefix + key)) || 0; }
        catch (_) { return 0; }
    }
    function remember(key, value) {
        try { sessionStorage.setItem(prefix + key, String(value)); } catch (_) {}
    }
    function distance(lat1, lon1, lat2, lon2) {
        const r = Math.PI / 180;
        const a = Math.sin((lat2-lat1)*r/2)**2 +
            Math.cos(lat1*r)*Math.cos(lat2*r)*Math.sin((lon2-lon1)*r/2)**2;
        return 2*6371000*Math.asin(Math.sqrt(Math.min(1, Math.max(0, a))));
    }
    function nearby(pos) {
        // Conservative suggestion threshold; very poor readings must not
        // suggest remote venues. The server still applies its own full rules.
        const {latitude, longitude, accuracy} = pos.coords;
        if (![latitude, longitude, accuracy].every(Number.isFinite) || accuracy < 0) return [];
        const limit = cfg.radius + Math.min(accuracy, cfg.radius);
        return cfg.courts.map(c => ({...c, metres: distance(latitude, longitude, Number(c.latitude), Number(c.longitude))}))
            .filter(c => c.metres <= limit).sort((a,b) => a.metres-b.metres || a.id-b.id);
    }
    function renderChoices(list) {
        candidates = list;
        courtsEl.replaceChildren();
        list.forEach((court, index) => {
            const label = document.createElement("label");
            if (list.length > 1) {
                const radio = document.createElement("input");
                radio.type = "radio";
                radio.name = "homePresenceVenue";
                radio.value = String(court.id);
                // Ambiguous venues require an explicit choice.
                radio.addEventListener("change", () => { confirm.disabled = false; });
                label.append(radio);
            }
            label.append(document.createTextNode(court.name));
            courtsEl.append(label);
        });
        confirm.disabled = list.length !== 1;
        panel.hidden = !list.length;
    }
    function locate() {
        return new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition(resolve, reject, {
            enableHighAccuracy: true, timeout: 8000, maximumAge: 0
        }));
    }
    async function granted() {
        try { return (await navigator.permissions.query({name:"geolocation"})).state === "granted"; }
        catch (_) { return false; }
    }
    function directStarted() {
        return document.getElementById("homeHereAction")?.dataset.directStarted === "true";
    }
    async function check(force) {
        if (directStarted() || checking || submitting || done || document.visibilityState !== "visible") return;
        const now = Date.now();
        if (!force && (now < Math.max(dismissedUntil, stored("dismissed")) ||
            now - Math.max(lastAttempt, stored("attempt")) < cooldown)) return;
        checking = true;
        lastAttempt = now;
        remember("attempt", now);
        try {
            // Do not trigger a system permission dialog automatically.
            if (!(await granted())) return;
            const pos = await locate();
            if (directStarted() || document.visibilityState !== "visible" || done) return;
            position = pos;
            feedback.textContent = "";
            renderChoices(nearby(pos));
        } catch (_) {
            position = null;
            panel.hidden = true;
        } finally { checking = false; }
    }
    dismiss.addEventListener("click", () => {
        if (submitting) return;
        dismissedUntil = Date.now() + deferFor;
        remember("dismissed", dismissedUntil);
        panel.hidden = true;
        position = null;
    });
    confirm.addEventListener("click", async () => {
        if (directStarted() || submitting || checking || done || !position) return;
        const selected = candidates.length === 1 ? candidates[0].id :
            Number(courtsEl.querySelector("input:checked")?.value);
        if (!selected) return;
        if (Date.now() - position.timestamp > freshFor || Date.now() < position.timestamp) {
            // Refresh the hint, not a check-in: the player confirms the new venue.
            await check(true);
            return;
        }
        submitting = true;
        confirm.disabled = dismiss.disabled = true;
        feedback.textContent = "";
        try {
            const {latitude, longitude, accuracy} = position.coords;
            const response = await fetch(panel.dataset.url, {
                method: "POST", credentials: "same-origin",
                headers: {"Content-Type":"application/json",
                    "X-CSRFToken":panel.querySelector("[name=csrfmiddlewaretoken]").value},
                body: JSON.stringify({latitude, longitude, accuracy,
                    position_timestamp:position.timestamp, is_anonymous:!showName.checked,
                    court_id:selected, confirm_ambiguous_venue:true})
            });
            const data = await response.json();
            if (!data.ok) {
                feedback.textContent = data.error || panel.dataset.error;
                if (data.requires_venue_confirmation && data.verification?.venues?.length) {
                    renderChoices(data.verification.venues);
                }
                return;
            }
            done = true;
            position = null;
            feedback.textContent = panel.dataset.success;
            if (data.accuracy_notice) feedback.textContent += " " + data.accuracy_notice;
            // Keep the original Home experience; update its count normally.
            setTimeout(() => window.location.reload(), data.accuracy_notice ? 3000 : 800);
        } catch (_) { feedback.textContent = panel.dataset.error; }
        finally {
            submitting = false;
            if (!done) {
                dismiss.disabled = false;
                confirm.disabled = candidates.length !== 1 && !courtsEl.querySelector("input:checked");
            }
        }
    });
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible" && !done) {
            if (position && Date.now()-position.timestamp > freshFor && !submitting) {
                position = null;
                panel.hidden = true;
            }
            if (panel.hidden) check(false);
        }
    });
    check(false);
})();
