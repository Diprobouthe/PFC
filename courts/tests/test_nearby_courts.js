const assert = require("node:assert/strict");
const {distanceKm, rank, directions, searchCentre} = require("../../static/js/nearby_courts.js");
assert.equal(distanceKm(0, 0, 0, 0), 0);
assert.ok(Math.abs(distanceKm(0, 0, 0, 1) - 111.195) < 0.01);
assert.ok(distanceKm(0, 179.99, 0, -179.99) < 3);
assert.ok(Number.isFinite(distanceKm(0, 0, 0, 180)));
const venues = [
    {id: 3, latitude: 0, longitude: 0.3},
    {id: 2, latitude: 0, longitude: 0.04},
    {id: 1, latitude: 0, longitude: 0.01},
    {id: 4, latitude: null, longitude: 0},
];
assert.deepEqual(rank(venues, 0, 0, 5).inside.map(v => v.id), [1, 2]);
assert.deepEqual(rank(venues, 0, 0, 50).inside.map(v => v.id), [1, 2, 3]);
assert.equal(rank(venues, 0, 0, 0.5).nearestOutside.id, 1);
assert.equal(rank([], 0, 0, 25).nearestOutside, null);
assert.deepEqual(rank(venues, NaN, 0, 25).inside, []);
assert.equal(directions(venues[0]), "https://www.google.com/maps/dir/?api=1&destination=0%2C0.3");
console.log("Nearby courts distance, radius, nearest outside and directions tests passed");

assert.deepEqual(searchCentre(37.983812, 23.727539, 5), {latitude:37.98, longitude:23.73, radius:5});
assert.equal(searchCentre(NaN, 0, 5), null);
assert.equal(searchCentre(0, 181, 5), null);
assert.equal(searchCentre(0, 0, 0), null);

const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("static/js/nearby_courts.js", "utf8");

async function testDiscoveryUI() {
    const requests = [], pending = [];
    let radius = 5, change, locate;
    const status = {textContent:""}, results = {items:[], replaceChildren(){this.items=[];},
        append(...nodes){this.items.push(...nodes);}};
    const button = {disabled:false, addEventListener(_, fn){locate=fn;}};
    const root = {dataset:{searchUrl:"/nearby/search/", autoLocate:"false",
        searching:"Searching", searchError:"Error", empty:"Empty", noVenues:"None",
        truncated:"Limited", locating:"Locating", nearest:"Nearest", courts:"Courts",
        details:"Details", directions:"Directions"},
        querySelector(sel){return sel.includes("csrf")?{value:"csrf"}:{value:radius};},
        querySelectorAll(){return [{addEventListener(_,fn){change=fn;}}];}};
    const document = {documentElement:{lang:"en"},getElementById(id){
        return {"nearby-courts":root,"nearby-locate":button,
            "nearby-status":status,"nearby-results":results}[id];
    },createElement(){return {append(){},textContent:""};}};
    vm.runInNewContext(source,{document, Number, Math, Intl, AbortController,
        navigator:{geolocation:{getCurrentPosition(ok){ok({coords:{
            latitude:37.983812,longitude:23.727539}});}}},
        fetch:(url,opts)=>new Promise(resolve=>{requests.push({url,opts});pending.push(resolve);})
    });
    locate();
    assert.equal(requests.length,1);
    assert.deepEqual(JSON.parse(requests[0].opts.body),{latitude:37.98,longitude:23.73,radius:5});
    assert.equal(requests[0].opts.headers["X-CSRFToken"],"csrf");
    radius=10; change();
    assert.equal(requests.length,2);
    assert.ok(requests[0].opts.signal.aborted);
    const tick=()=>new Promise(resolve=>setImmediate(resolve));
    pending[1]({ok:true,json:async()=>({ok:true,venues:[],truncated:false})});
    await tick();
    assert.equal(status.textContent,"None");
    pending[0]({ok:true,json:async()=>({ok:true,venues:[{id:1,name:"Stale",
        latitude:37.98,longitude:23.73,detail_url:"/court/1"}],truncated:false})});
    await tick();
    assert.equal(status.textContent,"None");
    assert.equal(results.items.length,0);
    radius=25; change();
    pending[2]({ok:false});
    await tick();
    assert.equal(status.textContent,"Error");
}
testDiscoveryUI().then(()=>console.log("Coarse-only requests and stale response handling passed"))
    .catch(error=>{console.error(error);process.exitCode=1;});
