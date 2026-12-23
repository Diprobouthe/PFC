/* Foreground, opt-in arrival hints. The venue lookup shares only a coarse
 * grid cell; precise coordinates stay on-device until explicit check-in. */
(function () {
    "use strict";
    const panel = document.getElementById("homePresencePrompt");
    const configEl = document.getElementById("homePresenceConfig");
    const consent = document.getElementById("homePresenceConsent");
    const optIn = document.getElementById("homePresenceOptIn");
    if (!configEl || !consent || !optIn || !navigator.geolocation) return;
    const cfg = JSON.parse(configEl.textContent);
    const courtsEl = document.getElementById("homePresenceCourts");
    const confirm = document.getElementById("homePresenceConfirm");
    const dismiss = document.getElementById("homePresenceDismiss");
    const showName = document.getElementById("homePresenceName");
    const question = document.getElementById("homePresenceQuestion");
    const feedback = document.getElementById("homePresenceFeedback");
    const prefix = "pfc:presence-hint:" + cfg.player_id + ":";
    const consentKey = prefix + "coarse-consent:v1";
    let enabled = false;
    try { enabled = localStorage.getItem(consentKey) === "yes"; } catch (_) {}
    optIn.checked = enabled;
    consent.hidden = false;
    const cooldown = 60 * 1000;
    const deferFor = 30 * 60 * 1000;
    const freshFor = 60 * 1000;
    let position = null, candidates = [], checking = false, submitting = false, done = false;
    let lastAttempt = 0, dismissedUntil = 0;
    let generation = 0, lookup = null;

    function clearHint() {
        generation++;
        if (lookup) lookup.abort();
        lookup = null;
        checking = false;
        position = null;
        candidates = [];
        if (panel) panel.hidden = true;
    }
    function setEnabled(value, explicit) {
        enabled = value;
        optIn.checked = value;
        if (!value) clearHint();
        else if (panel) check(explicit, explicit);
    }
    optIn.addEventListener("change", () => {
        try {
            if (optIn.checked) localStorage.setItem(consentKey, "yes");
            else localStorage.removeItem(consentKey);
        } catch (_) {}
        setEnabled(optIn.checked, true);
    });
    window.addEventListener("storage", event => {
        if (event.key === consentKey || event.key === null) {
            let value = false;
            try { value = localStorage.getItem(consentKey) === "yes"; } catch (_) {}
            setEnabled(value, false);
        }
    });
    // The preference remains revocable while a player already has presence.
    if (!panel || !cfg.eligible) return;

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
    const venueKey = venue => String(venue.venue_id || venue.id);
    const isBusiness = venue => venueKey(venue).startsWith("business:");
    function updateChoice(venue) {
        // Business visits are private unless the user explicitly opts to show their name.
        showName.checked = venue && isBusiness(venue) ? false : cfg.show_name;
        if (question) {
            question.textContent = venue ? panel.dataset.questionAt.replace("__VENUE__", venue.name) :
                panel.dataset.questionChoose;
        }
    }
    function nearby(pos, venues) {
        // Conservative suggestion threshold; very poor readings must not
        // suggest remote venues. The server still applies its own full rules.
        const {latitude, longitude, accuracy} = pos.coords;
        if (![latitude, longitude, accuracy].every(Number.isFinite) || accuracy < 0) return [];
        const limit = cfg.radius + Math.min(accuracy, cfg.radius);
        return venues.map(c => ({...c, metres: distance(latitude, longitude, Number(c.latitude), Number(c.longitude))}))
            .filter(c => c.metres <= limit).sort((a,b) => a.metres-b.metres || venueKey(a).localeCompare(venueKey(b)));
    }
    function renderChoices(list) {
        candidates = list;
        courtsEl.replaceChildren();
        updateChoice(list.length === 1 ? list[0] : null);
        if (question) courtsEl.hidden = list.length === 1;
        list.forEach((court, index) => {
            const label = document.createElement("label");
            if (list.length > 1) {
                const radio = document.createElement("input");
                radio.type = "radio";
                radio.name = "homePresenceVenue";
                radio.value = venueKey(court);
                // Ambiguous venues require an explicit choice.
                radio.addEventListener("change", () => { updateChoice(court); confirm.disabled = false; });
                label.append(radio);
            }
            label.append(document.createTextNode(court.name + (list.length > 1 && court.venue_id && panel.dataset.businessLabel ?
                " (" + (isBusiness(court) ? panel.dataset.businessLabel : panel.dataset.courtLabel) + ")" : "")));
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
    async function check(force, explicit = false) {
        if (!enabled || checking || submitting || done || document.visibilityState !== "visible") return;
        const now = Date.now();
        if (!force && (now < Math.max(dismissedUntil, stored("dismissed")) ||
            now - Math.max(lastAttempt, stored("attempt")) < cooldown)) return;
        checking = true;
        const attempt = ++generation;
        lastAttempt = now;
        remember("attempt", now);
        try {
            // Only enabling the control explicitly may request browser permission.
            if (!explicit && !(await granted())) return;
            if (!enabled || attempt !== generation || document.visibilityState !== "visible") return;
            const pos = await locate();
            if (!enabled || attempt !== generation || document.visibilityState !== "visible" || done) return;
            const {latitude, longitude, accuracy} = pos.coords;
            if (![latitude, longitude, accuracy].every(Number.isFinite) ||
                    Math.abs(latitude) > 90 || Math.abs(longitude) > 180 || accuracy < 0) return;
            lookup = new AbortController();
            const response = await fetch(panel.dataset.candidatesUrl, {
                method: "POST", credentials: "same-origin", cache: "no-store",
                headers: {"Content-Type":"application/json",
                    "X-CSRFToken":panel.querySelector("[name=csrfmiddlewaretoken]").value},
                body: JSON.stringify({latitude: Number(latitude.toFixed(2)),
                    longitude: Number(longitude.toFixed(2))}),
                signal: lookup.signal
            });
            const data = await response.json();
            if (!enabled || attempt !== generation || document.visibilityState !== "visible" || done) return;
            if (!response.ok || !data.ok || data.truncated || !Array.isArray(data.venues)
                    || Date.now() - pos.timestamp > freshFor || Date.now() < pos.timestamp) {
                clearHint();
                return;
            }
            position = pos;
            feedback.textContent = "";
            renderChoices(nearby(pos, data.venues));
        } catch (_) {
            if (attempt === generation) clearHint();
        } finally {
            if (attempt === generation) {
                lookup = null;
                checking = false;
            }
        }
    }
    dismiss.addEventListener("click", () => {
        if (submitting) return;
        dismissedUntil = Date.now() + deferFor;
        remember("dismissed", dismissedUntil);
        panel.hidden = true;
        position = null;
    });
    confirm.addEventListener("click", async () => {
        if (typeof manualHereState !== "undefined" && (manualHereState.busy || manualHereState.succeeded)) return;
        if (!enabled || submitting || checking || done || !position) return;
        const selected = candidates.length === 1 ? candidates[0] :
            candidates.find(venue => venueKey(venue) === courtsEl.querySelector("input:checked")?.value);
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
                    ...(selected.venue_id ? {presence_scope:"all", venue_id:selected.venue_id,
                        business_show_name:isBusiness(selected) && showName.checked} : {court_id:selected.id}),
                    confirm_ambiguous_venue:true})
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
        if (document.visibilityState !== "visible") {
            if (!submitting) clearHint();
            return;
        }
        if (!done) {
            if (position && Date.now()-position.timestamp > freshFor && !submitting) {
                position = null;
                panel.hidden = true;
            }
            if (panel.hidden) check(false);
        }
    });
    check(false);
})();
