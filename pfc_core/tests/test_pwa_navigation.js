const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const modeScript = fs.readFileSync("templates/partials/pwa_display_mode.html", "utf8");
const css = fs.readFileSync("static/css/pwa_navigation.css", "utf8");
const nav = fs.readFileSync("templates/partials/pwa_bottom_navigation.html", "utf8");
function mode(standalone, ios) {
    const state = {matches:standalone, addEventListener(name, fn) { this.change = fn; }};
    const classes = new Set();
    vm.runInNewContext(modeScript, {
        window:{matchMedia:()=>state}, navigator:{standalone:ios},
        document:{documentElement:{classList:{toggle:(name,on)=>on?classes.add(name):classes.delete(name)}}}
    });
    return {state,classes};
}
let m=mode(false,false);
assert.ok(!m.classes.has("pfc-app-mode"));
m.state.matches=true;m.state.change();assert.ok(m.classes.has("pfc-app-mode"));
m.state.matches=false;m.state.change();assert.ok(!m.classes.has("pfc-app-mode"));
assert.ok(mode(true,false).classes.has("pfc-app-mode"));
assert.ok(mode(false,true).classes.has("pfc-app-mode"));
assert.ok(css.includes(".pfc-bottom-nav, .pfc-nav-scan-feedback, .pfc-pwa-menu { display: none; }"));
assert.ok(css.includes("env(safe-area-inset-bottom"));
assert.ok(css.includes("body.pfc-has-bottom-nav > main"));
assert.ok(!nav.includes("my_matches_list"));
assert.ok(nav.includes("practice:practice_home"));
assert.ok(nav.includes("invites:hub"));
assert.ok(nav.includes("friendly_games:create_game"));
assert.ok(nav.indexOf("practice:practice_home") < nav.indexOf("friendly_games:create_game"));
assert.ok(nav.indexOf("friendly_games:create_game") < nav.indexOf("data-pfc-player-scan"));
assert.ok(css.includes("repeat(5, minmax(0, 1fr))"));
assert.ok(css.includes(".pfc-bottom-nav-no-wallet { grid-template-columns: repeat(4, minmax(0, 1fr))"));
const playerScan=fs.readFileSync("templates/partials/player_action_scan.html","utf8");
const start=playerScan.indexOf("// Same player-card Smart action");
const end=playerScan.indexOf("</script>",start);
const script=playerScan.slice(start,end)
    .replaceAll("{% url 'pfc_qr_next_action' %}","/my-matches/qr-next-action/");
function setup(lazy=false) {
    const calls=[], events={}, nav=[], status={textContent:"",classList:{toggle(){}}};
    const buttons=[{dataset:{feedback:"status"},addEventListener(n,fn){this.click=fn;}},{dataset:{feedback:"status"},addEventListener(n,fn){this.click=fn;}}];
    let opens=0, scripts=0;
    const window={location:{assign:url=>nav.push(url)},openQrScanner:()=>opens++,addEventListener(){}};
    if(!lazy)window.jsQR=()=>{};
    const doc={
        querySelectorAll:()=>buttons, getElementById:()=>status, cookie:"csrftoken=test",
        addEventListener:(name,fn)=>events[name]=fn,
        createElement:()=>({remove(){}}),
        head:{appendChild(el){scripts++;window.jsQR=()=>{};el.onload();}}
    };
    vm.runInNewContext(script,{window,document:doc,fetch:async(url,opts)=>{
        calls.push({url,opts});return {json:async()=>({ok:true,next_url:"/matches/detail/7/"})};
    }});
    return {buttons,calls,events,nav,window,counts:()=>({opens,scripts})};
}
(async()=>{
    for(const lazy of [false,true]){
        const x=setup(lazy);
        assert.equal(x.counts().scripts,0);
        assert.equal(x.counts().opens,0);
        await x.buttons[1].click();
        assert.equal(x.counts().opens,1);
        assert.equal(x.counts().scripts,lazy?1:0);
        assert.equal(x.calls.length,0);
        x.events.qrPlayerResolved({detail:{player_name:"Player"}});
        await new Promise(resolve=>setImmediate(resolve));
        assert.equal(x.calls.length,1);
        assert.equal(x.calls[0].url,"/my-matches/qr-next-action/");
        assert.equal(x.calls[0].opts.headers["X-CSRFToken"],"test");
        assert.deepEqual(x.nav,["/matches/detail/7/"]);
        const team=setup(lazy);
        assert.equal(await team.window.pfcOpenTeamQrScanner(),true);
        team.events.qrPlayerResolved({detail:{player_name:"Team player"}});
        await new Promise(resolve=>setImmediate(resolve));
        assert.equal(team.calls.length,0,"team scan must not call Smart endpoint");
        assert.equal(team.window.pfcPlayerScanFlow,"team");
    }
    console.log("PWA mode, navigation and shared player QR passed");
})().catch(err=>{console.error(err);process.exitCode=1;});
