// Run with node --test match_tracking/test_live_stats.js (no browser dependencies).
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.join(__dirname, 'templates', 'match_tracking');
const shared = fs.readFileSync(path.join(root, 'tracking_shared.html'), 'utf8');
const single = fs.readFileSync(path.join(root, 'tracking_page.html'), 'utf8');
const multi = fs.readFileSync(path.join(root, 'multi_tracking_page.html'), 'utf8');
const statsJS = shared.split("{% elif part == 'stats_js' %}")[1].split('{% endif %}')[0];
function element() {
    const classes = new Set();
    return {textContent:'—', style:{display:'none'}, classList:{
        remove(c){classes.delete(c);}, toggle(c, yes){if(yes) classes.add(c); else classes.delete(c);}
    }};
}
function stats(shots, hits, points, goods) {
    return {shooting:{total:shots, hits, carreaux:0, petit_carreaux:0, misses:shots-hits, accuracy:shots?100*hits/shots:0},
        pointing:{total:points, goods, perfects:0, petit_perfects:0, fairs:points-goods, fars:0, accuracy:points?100*goods/points:0}};
}
test('both live cards display independent counts, including no attempts and true zero', () => {
    const els = new Map();
    for (const id of ['acc-1','card-s-1','card-s-value-1','card-p-1','card-p-value-1','stat-s-acc-1','stat-p-acc-1']) els.set(id, element());
    const ctx = vm.createContext({document:{getElementById:id=>els.get(id)}});
    vm.runInContext(statsJS,ctx);
    ctx._updateStatsDisplay(1,stats(0,0,4,3));
    assert.equal(els.get('card-s-value-1').textContent,'—');
    assert.equal(els.get('card-p-value-1').textContent,'75% (3/4)');
    assert.equal(els.get('acc-1').style.display,'');
    ctx._updateStatsDisplay(1,stats(2,0,4,3));
    assert.equal(els.get('card-s-value-1').textContent,'0% (0/2)');
    assert.equal(els.get('card-p-value-1').textContent,'75% (3/4)');
    ctx._updateStatsDisplay(1,stats(0,0,0,0));
    assert.equal(els.get('card-s-value-1').textContent,'—');
    assert.equal(els.get('card-p-value-1').textContent,'—');
    assert.equal(els.get('stat-p-acc-1').textContent,'—');
    assert.equal((single.match(/with part="card_stats"/g)||[]).length,2);
    assert.ok(multi.includes("['p', 'pointing'"));
    assert.ok(multi.includes("['s', 'shooting'"));
});
function mutationContext() {
    const requests=[], updates=[];
    const context=vm.createContext({
        window:{}, MATCH_TYPE:'match', MATCH_PK:7, CSRF:'test', STATS_BASE:'/stats/',
        pendingPlayerMutations:{}, playerStatsRevision:{}, playerStatsRequest:{},
        selectedPlayerId:1, authorizedPlayers:{1:{name:'A'},2:{name:'B'}},
        currentMode:'pointing', TRACKING_I18N:{networkError:'network',undoFailed:'undo failed'},
        _showShotFeedback:()=>{}, _updateStatsDisplay:(id,value)=>updates.push([id,value]),
        fetch:(url,opts)=>new Promise(resolve=>requests.push({url,opts,reply:data=>resolve({json:()=>Promise.resolve(data)})}))
    });
    vm.runInContext(single.slice(single.indexOf('function _queuePlayerMutation'),single.indexOf('function _showShotFeedback')), context);
    vm.runInContext(single.slice(single.indexOf('function _fetchPlayerStats'),single.indexOf('{% include "match_tracking/tracking_shared.html" with part="stats_js" %}')),context);
    return {context,requests,updates};
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
test('single tracking retains tap-time player, queues undo, and ignores stale polling',async()=>{
    const {context:c,requests:r,updates:u}=mutationContext();
    c._fetchPlayerStats(1);
    const first=c.window.recordShot('good');
    const undo=c.window.undoLastShot();
    c.selectedPlayerId=2;
    await tick();
    assert.equal(r.length,2);
    assert.equal(JSON.parse(r[1].opts.body).player_id,1);
    assert.equal(JSON.parse(r[1].opts.body).mode,'pointing');
    r[0].reply({ok:true,stats:'stale'});
    r[1].reply({ok:true,stats:'shot'});
    await first; await tick();
    assert.equal(r.length,3);
    assert.ok(r[2].url.endsWith('/undo/'));
    assert.equal(JSON.parse(r[2].opts.body).player_id,1);
    r[2].reply({ok:true,stats:'undo'});
    await undo; await tick();
    assert.deepEqual(u,[[1,'shot'],[1,'undo']]);
    assert.ok(r[3].url.includes('/stats/1/'));
    r[3].reply({ok:true,stats:'fresh'});
    await tick();
    assert.deepEqual(u,[[1,'shot'],[1,'undo'],[1,'fresh']]);
});
test('request tracking is initialized before restored authorizations',()=>{
    assert.ok(single.indexOf('var pendingPlayerMutations = {};') < single.indexOf('(RESTORED_AUTHORIZATIONS || []).forEach'));
});
