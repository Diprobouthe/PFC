const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const script = fs.readFileSync("static/js/home_direct_checkin.js", "utf8");
const billboard = fs.readFileSync("billboard/templates/billboard/billboard_list.html", "utf8");
const now = Date.now();
function el() {
    return {textContent:"", dataset:{}, hidden:false, disabled:false, children:[],
        addEventListener(name, fn) { this[name] = fn; },
        replaceChildren() { this.children = []; },
        append(child) { this.children.push(child); },
        querySelector() { return {value:"token"}; }};
}
function setup(responses, errors=[]) {
    const ids = Object.fromEntries(["homeHereAction","homeHereShortcut","homeHereFeedback","homeHereChoices"].map(id=>[id,el()]));
    Object.assign(ids.homeHereAction.dataset,{url:"/billboard/api/im-here/",anonymous:"true",
        busy:"Locating",success:"Here",error:"Request failed",locationError:"Location failed",
        permissionError:"Permission denied",unsupported:"Unsupported",confirm:"Confirm"});
    ids.homeHereShortcut.textContent = "I'm here";
    const requests=[], gps=[], nav=[];
    vm.runInNewContext(script,{
        document:{getElementById:id=>ids[id]||null,createElement:()=>el()},
        navigator:{geolocation:{getCurrentPosition(ok,fail,opts){
            gps.push(opts);
            if(errors.length) fail({code:errors.shift()});
            else ok({coords:{latitude:37.99,longitude:23.73,accuracy:12},timestamp:now});
        }}},
        fetch:async (url,opts)=>{
            requests.push({url,opts,body:JSON.parse(opts.body)});
            const d=responses.shift();
            if(d instanceof Error) throw d;
            return {ok:d.ok,json:async()=>d};
        },
        window:{location:{reload:()=>nav.push("home-reload")}},
        setTimeout:fn=>fn(),Date:{now:()=>now}
    });
    return {ids,requests,gps,nav,tap:()=>ids.homeHereShortcut.click()};
}
const start=billboard.indexOf("document.addEventListener('DOMContentLoaded',async()=>{");
const end=billboard.indexOf("\nasync function fetchDefaults",start);
const boot=billboard.slice(start,end).replace(/^[ \t]*\{% if courts %\}.*\{% endif %\}[^\n]*\n/m,"");
async function load(url) {
    let handler,here=0,going=0;
    vm.runInNewContext(boot,{
        document:{addEventListener:(n,cb)=>handler=cb,getElementById:()=>null},
        window:{location:new URL(url,"https://pfc.events")},URLSearchParams,URL,
        fetchDefaults:async()=>{},_initCommunityPresence:()=>{},
        oneTapHere:()=>here++,oneTapGoingOpen:()=>going++,setTimeout:fn=>fn()
    });
    await handler();
    return {here,going};
}
(async()=>{
    let x=setup([{ok:true,court:"PETA"}]);
    assert.equal(x.gps.length,0);
    assert.equal(x.requests.length,0);
    await x.tap();
    assert.equal(x.gps.length,1);
    assert.equal(x.requests.length,1);
    assert.equal(x.requests[0].url,"/billboard/api/im-here/");
    assert.equal(x.requests[0].opts.headers["X-CSRFToken"],"token");
    assert.equal(x.requests[0].body.is_anonymous,true);
    assert.equal("court_id" in x.requests[0].body,false);
    assert.equal(x.ids.homeHereShortcut.textContent,"Here");
    assert.deepEqual(x.nav,["home-reload"]);
    await x.tap();assert.equal(x.requests.length,1);
    x=setup([{ok:false,error:"Not at courts"}]);
    await x.tap();
    assert.equal(x.ids.homeHereFeedback.textContent,"Not at courts");
    assert.equal(x.ids.homeHereShortcut.disabled,false);
    assert.equal(x.nav.length,0);
    x=setup([{ok:false,requires_venue_confirmation:true,verification:{venues:[{id:7,name:"A"},{id:8,name:"B"}]}},{ok:true,court:"B"}]);
    await x.tap();
    assert.equal(x.ids.homeHereChoices.hidden,false);
    assert.equal(x.nav.length,0);
    await x.ids.homeHereChoices.children[2].click();
    assert.equal(x.requests[1].body.court_id,8);
    assert.equal(x.requests[1].body.confirm_ambiguous_venue,true);
    assert.deepEqual(x.nav,["home-reload"]);
    x=setup([{ok:true,court:"PETA"}],[2]);
    await x.tap();assert.equal(x.gps.length,2);assert.equal(x.requests.length,1);
    assert.equal(x.gps[0].timeout,15000);assert.equal(x.gps[1].timeout,20000);
    x=setup([],[1]);await x.tap();assert.equal(x.requests.length,0);
    assert.equal(x.ids.homeHereFeedback.textContent,"Permission denied");
    x=setup([new Error("offline")]);await x.tap();
    assert.equal(x.ids.homeHereFeedback.textContent,"Request failed");assert.equal(x.nav.length,0);
    assert.deepEqual(await load("/billboard/"),{here:0,going:0});
    assert.deepEqual(await load("/billboard/?action=here"),{here:0,going:0});
    assert.deepEqual(await load("/billboard/?action=going"),{here:0,going:1});
    assert.deepEqual(await load("/billboard/?action=arrival&going_entry_id=42"),{here:1,going:0});
    console.log("Direct Home GPS, failure, confirmation, retry and Billboard flows passed");
})().catch(err=>{console.error(err);process.exitCode=1;});
