// Exercise the actual inline boot handlers with a minimal browser double.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const key = "pfc:home-here-intent";
const now = 1760000000000;
const home = fs.readFileSync("templates/home.html", "utf8");
const billboard = fs.readFileSync("billboard/templates/billboard/billboard_list.html", "utf8");
const homeStart = home.indexOf("    var here = document.getElementById('homeHereShortcut');");
const homeEnd = home.indexOf("    var weather =", homeStart);
assert.ok(homeStart >= 0 && homeEnd > homeStart);
const bootStart = billboard.indexOf("document.addEventListener('DOMContentLoaded',async()=>{");
const bootEnd = billboard.indexOf("\nasync function fetchDefaults", bootStart);
assert.ok(bootStart >= 0 && bootEnd > bootStart);
const boot = billboard.slice(bootStart, bootEnd)
    .replace(/^[ \t]*\{% if courts %\}.*\{% endif %\}[^\n]*\n/m, "");
function storage() {
    const data = new Map();
    return {
        getItem: k => data.has(k) ? data.get(k) : null,
        setItem: (k, v) => data.set(k, String(v)),
        removeItem: k => data.delete(k),
    };
}
function tapHome(s, event = {}) {
    let handler;
    vm.runInNewContext(home.slice(homeStart, homeEnd), {
        document: {getElementById: () => ({addEventListener: (name, cb) => {handler = cb;}})},
        sessionStorage: s, Date: {now: () => now},
    });
    handler(event);
}
async function load(url, s, ready = true, time = now) {
    let handler, here = 0, going = 0;
    const window = {location: new URL(url, "https://pfc.events")};
    const BB = {defaultsReady: false};
    const history = {state: null, replaceState: (state, title, href) => {window.location = new URL(href);}};
    vm.runInNewContext(boot, {
        document: {addEventListener: (name, cb) => {handler = cb;}, getElementById: () => null},
        window, history, sessionStorage: s, Date: {now: () => time}, URL, URLSearchParams, BB,
        fetchDefaults: async () => {BB.defaultsReady = ready;},
        _initCommunityPresence: () => {},
        oneTapHere: () => {here++;},
        oneTapGoingOpen: () => {going++;},
        setTimeout: fn => fn(),
    });
    await handler();
    return {here, going, url: window.location.href};
}
(async () => {
    const s = storage();
    tapHome(s);
    assert.equal(s.getItem(key), String(now));
    let first = await load("/billboard/?action=here", s);
    assert.equal(first.here, 1);
    assert.equal(s.getItem(key), null);
    assert.equal(new URL(first.url).searchParams.has("action"), false);
    assert.equal((await load(first.url, s)).here, 0);
    assert.equal((await load("/billboard/?action=here", s)).here, 0);
    tapHome(s, {ctrlKey: true});
    assert.equal(s.getItem(key), null);
    tapHome(s);
    assert.equal((await load("/billboard/?action=here", s, true, now + 60001)).here, 0);
    tapHome(s);
    assert.equal((await load("/billboard/?action=here", s, false)).here, 0);
    assert.equal(s.getItem(key), null);
    assert.equal((await load("/billboard/", s)).here, 0);
    assert.equal((await load("/billboard/?action=going", s)).going, 1);
    assert.equal((await load("/billboard/?action=arrival&going_entry_id=42", s)).here, 1);
    console.log("Home check-in intent and existing Billboard entry points passed");
})().catch(err => {console.error(err); process.exitCode = 1;});
