// Both real templates include the same GPS implementation and button.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const home = fs.readFileSync("templates/home.html", "utf8");
const billboard = fs.readFileSync("billboard/templates/billboard/billboard_list.html", "utf8");
const source = fs.readFileSync("templates/partials/manual_here_script.html", "utf8");
const button = fs.readFileSync("templates/partials/manual_here_button.html", "utf8");
for (const page of [home,billboard]) {
    assert.ok(page.includes('{% include "partials/manual_here_script.html" %}'));
    assert.ok(page.includes('{% include "partials/manual_here_button.html"'));
    assert.ok(!page.includes("pfc:home-here-intent"));
    assert.ok(!page.includes("async function oneTapHere()"));
}
assert.ok(button.includes('onclick="oneTapHere()"'));
// Translation tags are the only Django syntax in the shared script.
const shared = source.replace("{% load i18n %}","")
    .replace(/\{% translate "([^"]*)" %\}/g, (_, value)=>value.replace(/'/g,"\\'"));
function adapter(page) {
    const start=page.indexOf("function manualHereSuccess(d){");
    const end=page.indexOf("\n}",start)+2;
    assert.ok(start>=0&&end>start);
    return page.slice(start,end);
}
function setup(page,responses,errors=[],url="/",typed=false) {
    const now=Date.now();
    const requests=[],gps=[],nav=[],messages=[],options=[];
    const button={dataset:{readyLabel:"Ready",busyLabel:"Busy",successLabel:"Success"},style:{},setAttribute(){}};
    if(typed)button.dataset.presenceScope="all";
    const label={};
    const panel={style:{},innerHTML:"",querySelectorAll(){return options;}};
    const option={dataset:{confirmVenue:typed?"business:8":"8"},addEventListener(n,fn){this.click=fn;}};
    options.push(option);
    const elements={"btn-im-here":button,"here-label":label,"bb-venue-confirmation":panel,"anon-toggle":{checked:false}};
    const location=new URL(url,"https://pfc.events");
    location.replace=href=>nav.push(href);
    location.reload=()=>nav.push("home-reload");
    const context=vm.createContext({
        document:{getElementById:id=>elements[id]||null,cookie:"csrftoken=test-token"},
        navigator:{geolocation:{getCurrentPosition(ok,fail,opts){
            gps.push(opts);
            if(errors.length)fail({code:errors.shift()});
            else ok({coords:{latitude:37.99,longitude:23.73,accuracy:12},timestamp:now});
        }}},
        fetch:async(url,opts)=>{
            requests.push({url,headers:opts.headers,body:JSON.parse(opts.body)});
            const data=responses.shift();
            if(data instanceof Error)throw data;
            return {json:async()=>data};
        },
        window:{location},URL,URLSearchParams,toast:msg=>messages.push(msg),
        setTimeout:fn=>fn()
    });
    vm.runInContext(shared+"\n"+adapter(page)+"\nmanualHereState.available=true;updateManualHereAvailability();",context);
    return {tap:()=>vm.runInContext("oneTapHere()",context),requests,gps,nav,messages,button,label,panel,option};
}
async function boot(url) {
    const start=billboard.indexOf("document.addEventListener('DOMContentLoaded',async()=>{");
    const end=billboard.indexOf("\nasync function fetchDefaults",start);
    let handler,here=0,going=0;
    vm.runInNewContext(billboard.slice(start,end).replace(/^[ \t]*\{% if courts %\}.*\{% endif %\}[^\n]*\n/m,""),{
        document:{addEventListener:(n,cb)=>handler=cb,getElementById:()=>null},
        window:{location:new URL(url,"https://pfc.events")},URLSearchParams,URL,
        fetchDefaults:async()=>{},_initCommunityPresence:()=>{},
        oneTapHere:()=>here++,oneTapGoingOpen:()=>going++,setTimeout:fn=>fn()
    });
    await handler();
    return {here,going};
}
(async()=>{
    // Same exact API, GPS and anonymity on both pages; only the success adapter differs.
    for(const page of [home,billboard]){
        const isHome=page===home;
        let x=setup(page,[{ok:true,court:"PETA",court_id:1}],[],isHome?"/":"/billboard/?action=arrival&going_entry_id=42");
        assert.equal(x.gps.length,0);assert.equal(x.requests.length,0);
        await x.tap();
        assert.equal(x.gps.length,1);assert.equal(x.requests.length,1);
        assert.equal(x.requests[0].url,"/billboard/api/im-here/");
        assert.equal(x.requests[0].headers["X-CSRFToken"],"test-token");
        assert.equal(x.requests[0].body.is_anonymous,true);
        assert.equal(x.requests[0].body.accuracy,12);
        assert.equal("court_id" in x.requests[0].body,false);
        assert.equal(x.requests[0].body.going_entry_id,isHome?undefined:42);
        assert.equal(x.label.textContent,"Success");assert.equal(x.button.disabled,true);
        assert.deepEqual(x.nav,[isHome?"home-reload":"https://pfc.events/billboard/?court_id=1"]);
        await x.tap();assert.equal(x.requests.length,1);
        x=setup(page,[{ok:false,error:"Not at courts"}]);
        await x.tap();assert.ok(x.messages.at(-1).includes("Not at courts"));
        assert.equal(x.nav.length,0);assert.equal(x.button.disabled,false);
        x=setup(page,[{ok:false,requires_venue_confirmation:true,verification:{venues:[{id:8,name:"B"}]}},{ok:true,court:"B",court_id:8}]);
        await x.tap();assert.equal(x.panel.style.display,"flex");assert.equal(x.nav.length,0);
        await x.option.click();
        assert.equal(x.requests[1].body.court_id,8);
        assert.equal(x.requests[1].body.confirm_ambiguous_venue,true);
        assert.equal(x.nav.length,1);
        x=setup(page,[{ok:true,court:"PETA"}],[2]);
        await x.tap();assert.equal(x.gps.length,2);assert.equal(x.requests.length,1);
        assert.equal(x.gps[0].timeout,15000);assert.equal(x.gps[1].timeout,20000);
        x=setup(page,[],[1]);await x.tap();assert.equal(x.requests.length,0);
        assert.ok(x.messages.at(-1).includes("location permission"));
        x=setup(page,[new Error("offline")]);await x.tap();assert.equal(x.nav.length,0);
        assert.ok(x.messages.at(-1).includes("check-in request could not be completed"));
    }
    const typed = setup(home,[{ok:false,requires_venue_confirmation:true,verification:{venues:[
        {id:8,venue_id:"court:8",name:"Lab"},
        {id:8,venue_id:"business:8",name:"Godzilla"}
    ]}},{ok:true,venue:"Godzilla",business_id:8}],[],"/",true);
    await typed.tap();
    assert.equal(typed.requests[0].body.presence_scope,"all");
    await typed.option.click();
    assert.equal(typed.requests[1].body.venue_id,"business:8");
    assert.equal(typed.messages.at(-1),"✅ You're at Godzilla!");
    assert.deepEqual(await boot("/billboard/"),{here:0,going:0});
    assert.deepEqual(await boot("/billboard/?action=here"),{here:0,going:0});
    assert.deepEqual(await boot("/billboard/?action=going"),{here:0,going:1});
    assert.deepEqual(await boot("/billboard/?action=arrival&going_entry_id=42"),{here:1,going:0});
    console.log("Shared I'm Here GPS, API, retry, confirmation and page adapters passed");
})().catch(err=>{console.error(err);process.exitCode=1;});
