const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("templates/pwa/service-worker.js", "utf8")
    .replace("{% load static %}", "")
    .replace("{{ static_version|escapejs }}", "test-release")
    .replace(/{% static "([^"]+)" %}/g, (_, path) => "/static/" + path.replace(/\.([^.]+)$/, ".0123456789ab.$1"));
const events = {}, calls = [], deleted = [];
const cached = {name: "old"}, fresh = {ok: true, type: "basic", clone() {return this;}};
const cache = {put: async () => {}, addAll: async () => {}};
vm.runInNewContext(source, {
    URL, self: {location: {origin: "https://pfc.events"}, addEventListener(name, fn) {events[name] = fn;},
        clients: {claim: async () => {}}, skipWaiting() {}},
    caches: {match: async () => cached, open: async () => cache,
        keys: async () => ["pfc-app-shell-v1", "pfc-app-shell-v2-test-release", "unrelated"],
        delete: async key => deleted.push(key)},
    fetch: async (req, options) => {calls.push({req, options}); return fresh;}
});
function request(path, mode="cors", method="GET") {
    let response;
    events.fetch({request: {url:"https://pfc.events" + path, method, mode},
        respondWith(value) {response = value;}});
    return response;
}
(async () => {
    let activation;
    events.activate({waitUntil(value) {activation = value;}});
    await activation;
    assert.deepEqual(deleted, ["pfc-app-shell-v1"]);
    assert.equal(await request("/static/js/nearby_courts.js"), fresh);
    assert.equal(calls.at(-1).options.cache, "no-cache");
    assert.equal(await request("/static/js/nearby_courts.0123456789ab.js"), cached);
    assert.equal(calls.length, 1);
    assert.equal(await request("/", "navigate"), fresh);
    assert.equal(request("/api/test"), undefined);
    assert.equal(request("/static/js/nearby_courts.js", "cors", "POST"), undefined);
    console.log("PWA cache regression passed");
})().catch(err => {console.error(err); process.exitCode = 1;});
