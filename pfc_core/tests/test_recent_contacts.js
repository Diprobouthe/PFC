const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const hub = fs.readFileSync("invites/templates/invites/invite_hub.html","utf8");
const first = hub.indexOf("  const recentKey =");
const last = hub.indexOf("  function addPlayer",first);
assert.ok(first >= 0 && last > first);
const source = hub.slice(first,last).replace("{{ player.pk|default:'' }}","17");
const storage = new Map(), buttons = [], selected=[];
const wrap = {hidden:true}, list = {replaceChildren(){buttons.length=0;},appendChild(b){buttons.push(b);}};
function context(script) {
    const c = {localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},
        document:{getElementById:id=>id==="ih-recent-contacts"?wrap:list,
            createElement:()=>({addEventListener:(n,fn)=>{selected.push(fn);}})},
        addPlayer:p=>selected.push(p.id)};
    vm.runInNewContext(script,c);
    return c;
}
const c = context(source);
for(let id=1;id<=8;id++)c.rememberContact({id,name:"Player "+id});
assert.equal(buttons.length,6);
assert.deepEqual(JSON.parse(storage.get("pfc:recent-contacts:17")).map(p=>p.id),[8,7,6,5,4,3]);
c.rememberContact({id:5,name:"Updated name"});
assert.deepEqual(JSON.parse(storage.get("pfc:recent-contacts:17")).map(p=>p.id),[5,8,7,6,4,3]);
context(source.replace("pfc:recent-contacts:17","pfc:recent-contacts:18")).renderRecent();
assert.equal(wrap.hidden,true);
context(source).renderRecent();
assert.equal(buttons[0].textContent,"Updated name");
assert.ok(!hub.includes("new WebSocket"));
assert.ok(!hub.includes("setInterval("));
console.log("Recent contacts: local per-player storage, six unique selections and no polling passed");
