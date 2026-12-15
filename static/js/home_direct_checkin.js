/* Explicit Home check-in. Uses the same GPS-protected endpoint as Billboard.
 * No navigation, background tracking, local venue guessing or alternate reward path. */
(function () {
    "use strict";
    const panel = document.getElementById("homeHereAction");
    if (!panel) return;
    const button = document.getElementById("homeHereShortcut");
    const feedback = document.getElementById("homeHereFeedback");
    const choices = document.getElementById("homeHereChoices");
    const label = button.textContent;
    let busy = false, done = false;
    function locate(timeout) {
        return new Promise((resolve, reject) => {
            if (!navigator.geolocation) { reject({code:"unsupported"}); return; }
            navigator.geolocation.getCurrentPosition(resolve, reject, {
                enableHighAccuracy:true, timeout, maximumAge:0
            });
        });
    }
    async function locateWithRetry() {
        try { return await locate(15000); }
        catch (err) {
            if (err?.code !== 2 && err?.code !== 3) throw err;
            return await locate(20000);
        }
    }
    function clearChoices() {
        choices.replaceChildren();
        choices.hidden = true;
    }
    function showChoices(data, position) {
        const venues = data.verification?.venues || [];
        if (!venues.length) return;
        choices.hidden = false;
        const title = document.createElement("strong");
        title.textContent = panel.dataset.confirm;
        choices.append(title);
        for (const venue of venues) {
            const option = document.createElement("button");
            option.type = "button";
            option.className = "home-nearby-btn";
            option.textContent = venue.name;
            option.addEventListener("click", () => {
                if (Date.now() - position.timestamp > 60000 || Date.now() < position.timestamp) {
                    run(null, null);
                } else {
                    run(position, Number(venue.id));
                }
            });
            choices.append(option);
        }
    }
    async function run(position, confirmedCourtId) {
        if (busy || done || document.getElementById("homePresenceDismiss")?.disabled) return;
        // The separate proximity hint must not submit concurrently with this action.
        panel.dataset.directStarted = "true";
        const hint = document.getElementById("homePresencePrompt");
        if (hint) hint.hidden = true;
        busy = true;
        button.disabled = true;
        button.textContent = panel.dataset.busy;
        feedback.textContent = "";
        clearChoices();
        try {
            try { position = position || await locateWithRetry(); }
            catch (err) {
                feedback.textContent = err?.code === 1 ? panel.dataset.permissionError :
                    err?.code === "unsupported" ? panel.dataset.unsupported : panel.dataset.locationError;
                return;
            }
            const {latitude, longitude, accuracy} = position.coords;
            const payload = {latitude, longitude, accuracy, position_timestamp:position.timestamp,
                is_anonymous:panel.dataset.anonymous === "true"};
            if (confirmedCourtId) {
                payload.court_id = confirmedCourtId;
                payload.confirm_ambiguous_venue = true;
            }
            const response = await fetch(panel.dataset.url, {
                method:"POST", credentials:"same-origin",
                headers:{"Content-Type":"application/json",
                    "X-CSRFToken":panel.querySelector("[name=csrfmiddlewaretoken]").value},
                body:JSON.stringify(payload)
            });
            const data = await response.json();
            if (!response.ok || !data.ok) {
                feedback.textContent = data.error || panel.dataset.error;
                if (data.requires_venue_confirmation) showChoices(data, position);
                return;
            }
            done = true;
            button.textContent = panel.dataset.success;
            feedback.textContent = [data.court, data.accuracy_notice].filter(Boolean).join(" · ");
            // Refresh Home only so the confirmed court and occupancy are server-rendered.
            setTimeout(() => window.location.reload(), data.accuracy_notice ? 3000 : 800);
        } catch (_) {
            feedback.textContent = panel.dataset.error;
        } finally {
            busy = false;
            if (!done) {
                button.textContent = label;
                button.disabled = false;
            }
        }
    }
    button.addEventListener("click", () => run(null, null));
    button.disabled = false;
})();
