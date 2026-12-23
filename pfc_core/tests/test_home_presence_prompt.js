const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../../static/js/home_presence_prompt.js"), "utf8");
const tick = () => new Promise(resolve => setImmediate(resolve));

function harness({enabled = false, eligible = true, permission = "granted"} = {}) {
    const key = "pfc:presence-hint:1:coarse-consent:v1";
    const local = new Map(enabled ? [[key, "yes"]] : []);
    const session = new Map();
    const storage = map => ({
        getItem: k => map.get(k) || null, setItem: (k,v) => map.set(k,v),
        removeItem: k => map.delete(k),
    });
    function node() {
        return {
            hidden:true, checked:false, disabled:false, textContent:"", children:[], events:{}, dataset:{},
            addEventListener(name, fn) { this.events[name] = fn; },
            append(child) { this.children.push(child); },
            replaceChildren() { this.children = []; },
            querySelector(selector) {
                if (selector === "[name=csrfmiddlewaretoken]") return {value:"token"};
                if (selector === "input:checked") return this.children.flatMap(x=>x.children||[]).find(x=>x.checked)||null;
                return null;
            }
        };
    }
    const ids = {};
    for (const id of ["homePresenceConfig", "homePresenceConsent", "homePresenceOptIn",
        "homePresencePrompt", "homePresenceQuestion", "homePresenceCourts", "homePresenceConfirm",
        "homePresenceDismiss", "homePresenceName", "homePresenceFeedback"]) ids[id] = node();
    ids.homePresenceConfig.textContent = JSON.stringify({player_id:1, radius:200, eligible, show_name:true});
    ids.homePresencePrompt.dataset = {url:"/check-in", candidatesUrl:"/candidates", error:"error", success:"success", questionAt:"Are you at __VENUE__?", questionChoose:"Which venue?", businessLabel:"Business", courtLabel:"Court"};
    if (!eligible) delete ids.homePresencePrompt;
    const pos = {coords:{latitude:37.99487,longitude:23.73491,accuracy:12}, timestamp:Date.now()};
    let locations = 0;
    const requests = [], pending = [];
    const document = {visibilityState:"visible", events:{},
        getElementById: id => ids[id] || null,
        createElement: node, createTextNode: x => x,
        addEventListener(k,v) {this.events[k] = v;}};
    const window = {addEventListener(){},location:{reload(){}}};
    vm.runInNewContext(source, {
        document, window, localStorage:storage(local), sessionStorage:storage(session),
        navigator:{geolocation:{getCurrentPosition(ok){locations++;ok(pos);}},
            permissions:{query: async () => ({state:permission})}},
        fetch:(url,opts) => new Promise(resolve => {
            requests.push({url,opts});pending.push(resolve);
        }),
        AbortController, setTimeout(){},
    });
    const toggle = ids.homePresenceOptIn;
    return {ids, requests, pending, document, local, pos, get locations(){return locations;},
        toggle(value){toggle.checked=value;toggle.events.change();}};
}
function answer(h, index, venues, truncated=false) {
    h.pending[index]({ok:true,json:async()=>({ok:true,venues,truncated})});
}

(async () => {
    const h = harness();
    await tick();
    assert.equal(h.locations,0,"no GPS read before opt-in");
    assert.equal(h.requests.length,0,"no coarse search before opt-in");
    assert.equal(h.ids.homePresenceConsent.hidden,false);
    h.toggle(true);
    await tick();
    assert.equal(h.requests.length,1);
    assert.deepEqual(JSON.parse(h.requests[0].opts.body),{latitude:37.99,longitude:23.73});
    assert.equal(h.requests[0].opts.cache,"no-store");
    assert.equal(h.requests[0].url,"/candidates");
    answer(h,0,[
        {id:1,name:"Actual nearby",latitude:37.995,longitude:23.735},
        {id:2,name:"Too far",latitude:37.983,longitude:23.73}
    ]);
    await tick();
    assert.equal(h.ids.homePresencePrompt.hidden,false);
    assert.equal(h.ids.homePresenceCourts.children.length,1);
    assert.equal(h.ids.homePresenceCourts.children[0].children[0],"Actual nearby");
    h.ids.homePresenceConfirm.events.click();
    assert.equal(h.requests.length,2);
    assert.equal(h.requests[1].url,"/check-in");
    const payload = JSON.parse(h.requests[1].opts.body);
    assert.equal(payload.latitude,h.pos.coords.latitude);
    assert.equal(payload.longitude,h.pos.coords.longitude);
    assert.equal(payload.accuracy,h.pos.coords.accuracy);
    assert.equal(payload.court_id,1);
    h.pending[1]({ok:true,json:async()=>({ok:true})});
    await tick();

    const business = harness({enabled:true});
    await tick();
    answer(business,0,[{id:7,venue_id:"business:7",name:"Godzilla",latitude:37.995,longitude:23.735}]);
    await tick();
    assert.equal(business.ids.homePresenceQuestion.textContent,"Are you at Godzilla?");
    assert.equal(business.ids.homePresenceName.checked,false,"anonymous by default");
    business.ids.homePresenceConfirm.events.click();
    const businessPayload = JSON.parse(business.requests[1].opts.body);
    assert.equal(businessPayload.venue_id,"business:7");
    assert.equal(businessPayload.presence_scope,"all");
    assert.equal(businessPayload.business_show_name,false);
    business.pending[1]({ok:true,json:async()=>({ok:true})});
    await tick();

    const overlapping = harness({enabled:true});
    await tick();
    answer(overlapping,0,[
        {id:7,venue_id:"court:7",name:"Lab",latitude:37.995,longitude:23.735},
        {id:7,venue_id:"business:7",name:"Godzilla",latitude:37.995,longitude:23.735}
    ]);
    await tick();
    assert.equal(overlapping.ids.homePresenceConfirm.disabled,true);
    const radios = overlapping.ids.homePresenceCourts.children.map(label=>label.children[0]);
    assert.deepEqual(radios.map(r=>r.value).sort(),["business:7","court:7"]);
    const selected = radios.find(r=>r.value==="business:7");
    selected.checked = true;
    selected.events.change();
    assert.equal(overlapping.ids.homePresenceQuestion.textContent,"Are you at Godzilla?");
    overlapping.ids.homePresenceConfirm.events.click();
    assert.equal(JSON.parse(overlapping.requests[1].opts.body).venue_id,"business:7");
    overlapping.pending[1]({ok:true,json:async()=>({ok:true})});
    await tick();

    const revoked = harness({enabled:true});
    await tick();
    assert.equal(revoked.requests.length,1);
    revoked.toggle(false);
    assert.equal(revoked.requests[0].opts.signal.aborted,true);
    answer(revoked,0,[{id:1,name:"Late response",latitude:37.995,longitude:23.735}]);
    await tick();
    assert.equal(revoked.ids.homePresencePrompt.hidden,true);
    assert.equal(revoked.local.size,0);

    const hidden = harness({enabled:true});
    await tick();
    hidden.document.visibilityState="hidden";
    hidden.document.events.visibilitychange();
    assert.equal(hidden.requests[0].opts.signal.aborted,true);
    answer(hidden,0,[{id:1,name:"Late response",latitude:37.995,longitude:23.735}]);
    await tick();
    assert.equal(hidden.ids.homePresencePrompt.hidden,true);

    const denied = harness({enabled:true,permission:"prompt"});
    await tick();
    assert.equal(denied.locations,0,"never automatically prompt browser permission");
    const active = harness({enabled:true,eligible:false});
    await tick();
    assert.equal(active.locations,0);
    active.toggle(false);
    assert.equal(active.local.size,0,"consent revocable even with active presence");

    const dense = harness({enabled:true});
    await tick();
    answer(dense,0,[{id:1,name:"Incomplete",latitude:37.995,longitude:23.735}],true);
    await tick();
    assert.equal(dense.ids.homePresencePrompt.hidden,true,"never suggest a truncated list");
    console.log("Home arrival hint: opt-in, coarse lookup, local distance, explicit precise confirmation, revoke, visibility, dense fallback passed");
})().catch(err=>{console.error(err);process.exitCode=1;});
