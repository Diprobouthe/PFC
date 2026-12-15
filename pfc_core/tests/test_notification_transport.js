const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const base = fs.readFileSync("templates/base.html","utf8");
const hub = fs.readFileSync("invites/templates/invites/invite_hub.html","utf8");
const start = base.lastIndexOf("(function () {",base.indexOf("var PLAYER_ID"));
const stop = base.indexOf("</script>",start);
const script = base.slice(start,stop).replace("{{ notify_player_id }}","17")
    .replace(/\{% url "tournament_checkin_pending" %\}/g,"/checkin/pending/");
const tick = () => new Promise(resolve=>setImmediate(resolve));
function setup() {
    const calls=[], intervals=new Map(), timeouts=new Map(), sockets=[], events=[], listeners={}, winListeners={};
    let id=0;
    const topBadge=new Set(), bottomBadge=new Set();
    const badgeNode=s=>({classList:{add:x=>s.add(x),remove:x=>s.delete(x)}});
    const doc={visibilityState:"visible",getElementById:id=>id==="pfc-invite-badge"?badgeNode(topBadge):id==="pfc-bottom-invite-badge"?badgeNode(bottomBadge):null,
        addEventListener:(name,fn)=>(listeners[name] ||= []).push(fn),
        dispatchEvent:event=>{events.push(event);for(const fn of listeners[event.type]||[])fn(event);}};
    class Socket {constructor(){sockets.push(this);} close(){this.onclose?.({code:1006});}}
    class Event {constructor(type,opts={}){this.type=type;this.detail=opts.detail;}}
    const future = new Date(Date.now()+3600000).toISOString();
    const location={protocol:"https:",host:"pfc.test",search:"",pathname:"/"};
    const context={document:doc,window:{location,addEventListener:(n,fn)=>winListeners[n]=fn},
        location,
        WebSocket:Socket,CustomEvent:Event,URLSearchParams,
        setInterval:(fn,delay)=>{intervals.set(++id,{fn,delay});return id;},
        clearInterval:i=>intervals.delete(i),
        setTimeout:(fn,delay)=>{timeouts.set(++id,{fn,delay});return id;},
        clearTimeout:i=>timeouts.delete(i),
        fetch:async url=>{calls.push(url);return {ok:true,json:async()=>url.includes("arrival-reminder")?{due:null,next_arrival_at:future}:{invites:[],pending:[]}};}};
    vm.runInNewContext(script,context);
    return {calls,intervals,timeouts,sockets,events,doc,listeners,winListeners,topBadge,bottomBadge};
}
(async()=>{
    const slow=setup();
    const initial=[...slow.timeouts.values()].find(x=>x.delay===2000);
    initial.fn();await tick();
    assert.equal(slow.calls.filter(x=>x==="/invites/inbox/").length,1,"slow handshake recovers inbox once");
    const s=setup();
    await tick();
    assert.equal(s.sockets.length,1);
    assert.ok([...s.intervals.values()].some(t=>t.delay===180000));
    assert.ok([...s.timeouts.values()].some(t=>t.delay>3500000),"arrival schedules actual deadline");
    s.sockets[0].onopen();await tick();
    assert.equal(s.intervals.size,0,"no HTTP polling while connected");
    assert.equal(s.calls.filter(x=>x==="/invites/inbox/").length,1);
    s.sockets[0].onmessage({data:JSON.stringify({type:"invite.received",sender_name:"A"})});
    s.sockets[0].onmessage({data:JSON.stringify({type:"session.update",session_id:1})});
    assert.ok(s.events.some(e=>e.type==="pfc:invite.received"));
    assert.ok(s.topBadge.has("has-invites") && s.bottomBadge.has("has-invites"),"same event updates both indicators");
    assert.ok(s.events.some(e=>e.type==="pfc:invite.session"));
    assert.equal(s.calls.filter(x=>x==="/invites/inbox/").length,1);
    s.sockets[0].onclose({code:1006});
    assert.equal(s.intervals.size,1,"degraded fallback only on disconnect");
    const fallbackId=[...s.intervals.keys()][0];
    const retry=[...s.timeouts.values()].find(x=>x.delay===2000);
    retry.fn();assert.equal(s.sockets.length,2);
    s.sockets[1].onclose({code:1006});
    assert.equal([...s.intervals.keys()][0],fallbackId,"reconnect failures must not reset fallback interval");
    s.doc.visibilityState="hidden";
    s.listeners.visibilitychange[0]();
    assert.equal(s.intervals.size,0);
    s.doc.visibilityState="visible";
    s.listeners.visibilitychange[0]();await tick();
    assert.equal(s.intervals.size,1);
    assert.equal(s.calls.filter(x=>x==="/invites/inbox/").length,2);
    const retry2=[...s.timeouts.values()].find(x=>x.delay===4000);
    retry2.fn();s.sockets[2].onopen();await tick();
    assert.equal(s.intervals.size,0,"recovery stops fallback");
    assert.equal(s.calls.filter(x=>x==="/invites/inbox/").length,3);
    assert.ok(!hub.includes("new WebSocket"));
    assert.ok(!hub.includes("pollSession"));
    assert.ok(hub.includes("pfc:invite.session"));
    const sessionStart=hub.indexOf("  function refreshSession()");
    const sessionEnd=hub.indexOf("  function renderSession",sessionStart);
    let requests=0, renders=0;
    const timers=[];
    const c={activeSessionToken:"token",sessionRequest:null,sessionRefreshAgain:false,sessionRefreshTimer:null,
        sessionSection:{style:{}},document:{hidden:false},fetch:async()=>{requests++;return {json:async()=>({status:"open"})};},
        renderSession:()=>renders++,setTimeout:fn=>{timers.push(fn);return timers.length;},clearTimeout:()=>{}};
    vm.runInNewContext(hub.slice(sessionStart,sessionEnd),c);
    c.refreshSession();await tick();
    assert.equal(requests,1);assert.equal(renders,1);assert.equal(timers.length,0,"open session must not reschedule itself");
    console.log("Notification transport: connected idle, recovery, deadline, shared socket and event-only team refresh passed");
})().catch(err=>{console.error(err);process.exitCode=1;});
