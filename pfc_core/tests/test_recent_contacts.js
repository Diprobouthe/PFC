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

// Conversation renderer uses text nodes, sorts both directions, and ignores
// unrelated rows. Refresh is explicit/event-driven and stale replies cannot
// overwrite the selected contact.
const mergeStart = hub.indexOf("  function mergeThreadRows");
const mergeEnd = hub.indexOf("  function renderUnreadContacts", mergeStart);
assert.ok(mergeStart >= 0 && mergeEnd > mergeStart);
let calls = [], pending = [], rendered = [], inboxLoads = 0;
const log = {scrollHeight:100,scrollTop:0,replaceChildren(){rendered.length=0;},
  appendChild(x){rendered.push(x);},textContent:""};
const older = {addEventListener(n,fn){this.click=fn;}};
const peer = {id:2};
const tc = {threadPeer:peer,threadRows:[],threadHasMore:false,threadInitialized:false,
  threadBusy:false,threadAgain:false,threadReconcile:false,threadRevision:1,currentType:"message",
  conversationList:log,olderButton:older,THREAD_EMPTY:"Empty",THREAD_ERROR:"Error",
  document:{hidden:false,createElement:()=>({appendChild(x){this.stamp=x;}})},
  fmtTime:s=>s,getCsrf:()=>"test",loadInbox:()=>inboxLoads++,loadAcceptedHistory:()=>{},
  fetch:(url,opts)=>{calls.push({url,opts});return new Promise(resolve=>pending.push(resolve));}};
vm.createContext(tc);
vm.runInContext(hub.slice(mergeStart,mergeEnd),tc);
const row=(id, sender, recipient, outgoing)=>({id,sender_id:sender,recipient_id:recipient,outgoing,
  message:"<b>text "+id+"</b>",created_at:"2026-12-16T10:00:"+String(id).padStart(2,"0")+"Z"});
tc.mergeThreadRows([row(3,2,1,false),row(1,1,2,true),row(4,3,1,false),row(1,1,2,true)]);
assert.deepEqual(Array.from(tc.threadRows,x=>x.id),[1,3]);
tc.renderConversation(true);
assert.equal(rendered[0].className,"ih-message-bubble outgoing");
assert.equal(rendered[1].className,"ih-message-bubble");
assert.equal(rendered[0].textContent,"<b>text 1</b>");
tc.refreshConversation(false,true);
assert.equal(calls.length,1);
assert.equal(calls[0].url,"/invites/conversation/2/");
assert.equal(calls[0].opts.headers["X-CSRFToken"],"test");
tc.threadPeer={id:3};tc.threadRows=[];tc.threadRevision++;
tc.refreshConversation();
pending.shift()({json:async()=>({ok:true,messages:[row(5,2,1,false)],read_count:1,has_more:false})});
(async()=>{
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.length,2);
  assert.equal(calls[1].url,"/invites/conversation/3/");
  assert.equal(tc.threadRows.length,0);
  pending.shift()({json:async()=>({ok:true,messages:[row(6,3,1,false)],read_count:0,has_more:true})});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(Array.from(tc.threadRows,x=>x.id),[6]);
  assert.equal(inboxLoads,1);
  assert.equal(calls.length,2,"no recurring request");
  assert.equal(older.hidden,false);
  older.click();
  assert.equal(calls[2].url,"/invites/conversation/3/?before=6");
  pending.shift()({json:async()=>({ok:true,messages:[],read_count:0,has_more:false})});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(older.hidden,true);
  console.log("Conversation: chronological, safe text, peer isolation, cursor and event-only loading passed");
})().catch(err=>{console.error(err);process.exitCode=1;});

// Multi mode never shares a draft or transcript with an individual contact.
const ms=hub.indexOf("  function isPrivateMessage()");
const me=hub.indexOf("  if (multiToggle) multiToggle.addEventListener",ms);
const mc={currentType:"message",multiMessage:false,multiDraft:"",sending:false,
  MAX_GROUP_SIZE:20,MAX_RECIPIENTS:20,purchaseOffer:"",taskId:"",taskSize:0,
  teamSizeInput:{value:"8"},taskInclude:{checked:true},
  selectedPlayers:[{id:2}],msgInput:{value:"private draft"},msgCount:{},
  multiToggle:{},multiHint:{},resizeComposer(){},renderSelected(){},updateSendBtn(){},
  saveDraft(){this.privateSaved=true;},clearConversation(){this.threadCleared=true;},
  openConversation(){this.msgInput.value="private draft";}};
vm.createContext(mc);
vm.runInContext(hub.slice(ms,me),mc);
assert.equal(mc.recipientLimit(),1);
mc.setMultiMessage(true);
assert.equal(mc.multiMessage,true);
assert.equal(mc.msgInput.value,"");
assert.equal(mc.recipientLimit(),20);
mc.msgInput.value="bulk draft";
mc.selectedPlayers=[{id:2},{id:3}];
mc.setMultiMessage(false);
assert.equal(mc.selectedPlayers.length,0);
assert.equal(mc.msgInput.value,"");
assert.equal(mc.multiDraft,"bulk draft");
mc.setMultiMessage(true);
assert.equal(mc.msgInput.value,"bulk draft");
mc.currentType="team_build";
assert.equal(mc.recipientLimit(),7);
mc.teamSizeInput.value="21";
assert.equal(mc.recipientLimit(),0);
mc.purchaseOffer="offer";
assert.equal(mc.recipientLimit(),19);
console.log("Multi-recipient mode: private draft isolation and group limits passed");
