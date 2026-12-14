"""The panel's page: one file, no build, nothing loaded from outside.

The page opens on the flow of work: the intake bot on top, the locators in the
middle, the judge at the bottom, joined by pipes that run downwards. Opening a
bot shows what it said to the other bots; nothing on the page is a
conversation with a person. Every mark is drawn here as SVG.
"""

PAGE = r'''<!doctype html>
<html lang="zh-CN" data-zcode-design data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>HLJ 编排面板</title>
<style>
:root{
  color-scheme:light;
  --font:"Avenir Next","Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans",sans-serif;
  --mono:"SF Mono",ui-monospace,"Cascadia Mono",Menlo,Consolas,monospace;
  /* Warm paper, one green accent: nothing here is a dark-blue dashboard. */
  --bg:#f3efe6;--panel:#ebe6da;--card:#fffcf5;--raised:#f8f4ea;
  --ink:#26221b;--muted:#6d6556;--faint:#9b927e;
  --line:rgba(42,33,22,.12);--line-strong:rgba(42,33,22,.22);--input:rgba(42,33,22,.28);
  --accent:#17736a;--accent-fg:#ffffff;--accent-soft:rgba(23,115,106,.12);--ring:#17736a;
  --ask:#b8580a;--ask-soft:rgba(184,88,10,.12);--working:#a3730c;--success:#2f7a4c;--fail:#c23a2b;--idle:rgba(42,33,22,.28);--pipe:rgba(42,33,22,.2);
  --shadow:0 1px 2px rgba(42,33,22,.06),0 8px 20px rgba(42,33,22,.06);
  --shadow-lg:0 24px 64px rgba(42,33,22,.26);
  --code:#f4efe3;--overlay:rgba(38,34,27,.45);
}
[data-theme="dark"]{
  color-scheme:dark;
  --bg:#161713;--panel:#1c1e19;--card:#23261f;--raised:#2a2d25;
  --ink:#ecebe2;--muted:#a9a595;--faint:#7d7a6b;
  --line:rgba(255,248,225,.1);--line-strong:rgba(255,248,225,.2);--input:rgba(255,248,225,.26);
  --accent:#57bfa9;--accent-fg:#10201c;--accent-soft:rgba(87,191,169,.14);--ring:#57bfa9;
  --ask:#e39a4a;--ask-soft:rgba(227,154,74,.14);--working:#d9b24a;--success:#6cc48c;--fail:#ee7b6b;--idle:rgba(255,248,225,.3);--pipe:rgba(255,248,225,.18);
  --shadow:0 1px 2px rgba(0,0,0,.4),0 8px 22px rgba(0,0,0,.3);
  --shadow-lg:0 24px 64px rgba(0,0,0,.6);
  --code:#1a1c17;--overlay:rgba(0,0,0,.55);
}
*{box-sizing:border-box;scrollbar-width:thin;scrollbar-color:var(--line-strong) transparent}
html,body{height:100%}
body{margin:0;display:flex;flex-direction:column;overflow:hidden;background:var(--bg);color:var(--ink);font:14px/1.55 var(--font);-webkit-font-smoothing:antialiased}
button,input,textarea,select{font:inherit;color:inherit}
button{cursor:pointer}
button:disabled{cursor:not-allowed;opacity:.45}
[hidden]{display:none!important}
:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.icon{flex:none;vertical-align:-3px}
.mono{font-family:var(--mono)}
.link{padding:0;border:0;background:transparent;color:var(--accent);font:inherit;cursor:pointer}
.link:hover{text-decoration:underline}

/* ---- the bar on top */
.topbar{flex:none;height:52px;display:flex;align-items:center;gap:10px;padding:0 20px;border-bottom:1px solid var(--line);background:var(--bg)}
.mark{flex:none;display:grid;place-items:center;width:26px;height:26px;border-radius:50%;background:var(--accent);color:var(--accent-fg)}
.topbar h1{margin:0 4px 0 0;font-size:15px;font-weight:650;white-space:nowrap}
.topbar .spacer{flex:1;min-width:0}
.pill{display:inline-flex;align-items:center;gap:6px;height:24px;padding:0 10px;border-radius:999px;border:1px solid var(--line);background:var(--card);font-size:12px;font-weight:500;white-space:nowrap;color:var(--muted)}
.pill.ok{color:var(--success);border-color:color-mix(in srgb,var(--success) 34%,transparent)}
.pill.ok::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.pill.warn{color:var(--ask);border-color:color-mix(in srgb,var(--ask) 34%,transparent)}
.pill.demo{color:var(--accent);border-color:color-mix(in srgb,var(--accent) 36%,transparent)}
.icon-button{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;padding:0;border:0;border-radius:50%;background:transparent;color:var(--muted);transition:background .12s,color .12s}
.icon-button:hover{background:var(--raised);color:var(--ink)}
.banner{flex:none;padding:8px 16px;background:var(--ask-soft);color:var(--ask);border-bottom:1px solid color-mix(in srgb,var(--ask) 30%,transparent);font-size:13px}
.banner button{margin-left:12px}

.layout{flex:1;min-height:0;display:grid;grid-template-columns:264px minmax(0,1fr)}
@media (min-width:1181px){body.sheet-open #main{margin-right:600px}}

/* ---- the side: every item, what needs the owner first */
.sidebar{display:flex;flex-direction:column;min-height:0;overflow:hidden auto;padding:6px 10px 16px;background:var(--panel);border-right:1px solid var(--line)}
.side-head{display:flex;align-items:center;gap:8px;padding:12px 8px 6px;font-size:12px;font-weight:650;letter-spacing:.04em;color:var(--faint)}
.side-head .count{min-width:20px;height:20px;padding:0 6px;border-radius:999px;background:var(--ask-soft);color:var(--ask);font-size:12px;font-weight:650;line-height:20px;text-align:center}
.side-empty{margin:4px 8px;font-size:12px;color:var(--faint)}
.side-group h3{margin:10px 8px 2px;font-size:11.5px;font-weight:600;color:var(--faint)}
.side-group h3 b{font-weight:650;color:var(--muted)}
.side-closed{margin:10px 8px 0;font-size:12px;color:var(--muted)}
.side-closed>summary{cursor:pointer;list-style:none}
.side-closed>summary::-webkit-details-marker{display:none}
.irow{display:flex;align-items:center;gap:10px;width:100%;padding:7px 8px;border:0;border-radius:10px;background:transparent;color:var(--ink);text-align:left;transition:background .12s}
.irow:hover{background:var(--raised)}
.irow[aria-current="true"]{background:var(--accent-soft)}
.itext{flex:1;min-width:0;display:flex;flex-direction:column}
.itext .title{font-size:13px;line-height:18px;font-weight:550;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.itext .stage{font-size:12px;line-height:16px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sic{flex:none;width:18px;height:18px;display:grid;place-items:center;border-radius:50%;color:var(--muted);background:var(--raised)}
.sic svg{width:11px;height:11px}
.sic.needs_you{color:var(--ask);background:var(--ask-soft)}
.sic.working{color:var(--working);background:color-mix(in srgb,var(--working) 14%,transparent)}
.sic.done{color:var(--success);background:color-mix(in srgb,var(--success) 14%,transparent)}
.sic.failed{color:var(--fail);background:color-mix(in srgb,var(--fail) 14%,transparent)}
.sic.live svg{animation:spin 1.4s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.avatar{position:relative;flex:none;display:block;width:34px;height:34px;border-radius:12px;background:var(--raised)}
.avatar img{display:block;width:100%;height:100%;border-radius:inherit;object-fit:cover}
.avatar.sm{width:26px;height:26px;border-radius:9px}
.avatar.none{border:1px dashed var(--line-strong)}
.badge{position:absolute;right:-6px;bottom:-6px;min-width:18px;height:18px;padding:0 5px;border-radius:999px;background:var(--ask);color:#fff;font-size:11px;font-weight:700;line-height:18px;text-align:center;box-shadow:0 0 0 2px var(--card)}

/* ---- the flow: who is above whom, and the pipes between them */
.main{display:flex;flex-direction:column;min-height:0;min-width:0}
.flow{flex:1;min-height:0;overflow:hidden auto;padding:22px 28px 40px}
.flow-head{display:flex;align-items:flex-start;gap:16px;max-width:960px;margin:0 auto 20px}
.flow-head h2{margin:0 0 4px;font-size:19px;font-weight:650;letter-spacing:.01em}
.flow-head p{margin:0;max-width:44rem;font-size:13px;line-height:1.65;color:var(--muted)}
.ghost{flex:none;margin-left:auto;display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 13px;border:1px dashed var(--line-strong);border-radius:999px;background:transparent;color:var(--muted);font-size:12.5px;white-space:nowrap}
.ghost:hover{color:var(--accent);border-color:var(--accent)}
.stage{position:relative;display:flex;flex-direction:column;gap:60px;max-width:960px;margin:0 auto;padding:2px 0 20px}
.pipes{position:absolute;left:0;top:0;z-index:0;pointer-events:none;overflow:visible}
.pipe{fill:none;stroke:var(--pipe);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.pipe.live{stroke:color-mix(in srgb,var(--accent) 42%,transparent)}
.pour{fill:none;stroke:var(--accent);stroke-width:2.5;stroke-linecap:round;stroke-dasharray:5 19;animation:pour 1s linear infinite}
@keyframes pour{to{stroke-dashoffset:-48}}
.port{fill:var(--bg);stroke:var(--pipe);stroke-width:2}
.port.live{stroke:var(--accent)}
/* A lane is a column of nodes with its name written down the side, clear of the pipes. */
.lane{position:relative;z-index:1;display:grid;grid-template-columns:22px minmax(0,1fr);gap:12px;align-items:start}
.lane-tag{display:flex;flex-direction:column;align-items:center;gap:8px;padding-top:2px;font:600 11.5px/1.3 var(--mono);color:var(--faint)}
.lane-tag .no{flex:none;display:grid;place-items:center;width:20px;height:20px;border:1px solid var(--line-strong);border-radius:50%;font-size:11px}
.lane-tag .lt{writing-mode:vertical-rl;letter-spacing:.2em}
.nodes{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(190px,1fr))}
.lane-intake .nodes,.lane-judge .nodes{max-width:400px;margin:0 auto;grid-template-columns:minmax(0,1fr)}
.node{position:relative;display:flex;flex-direction:column;gap:8px;min-width:0;padding:14px 14px 12px;border:1px solid var(--line);border-radius:16px;background:var(--card);color:var(--ink);text-align:left;box-shadow:var(--shadow);transition:transform .12s,border-color .12s,box-shadow .12s}
.node:hover{transform:translateY(-2px);border-color:var(--line-strong)}
.node[aria-current="true"]{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft),var(--shadow)}
.node-top{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.node-id{flex:1;min-width:70px;display:flex;flex-direction:column}
.node-name{font-size:15px;font-weight:650;line-height:20px}
.node-role{font-size:11.5px;line-height:16px;color:var(--muted)}
.node-state{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);white-space:nowrap}
.node-state i{width:8px;height:8px;border-radius:50%;background:var(--idle)}
.node.working .node-state{color:var(--working)}
.node.working .node-state i{width:11px;height:11px;background:transparent;border:1.5px solid var(--working);border-right-color:transparent;animation:spin .8s linear infinite}
.node.active .node-state{color:var(--ask)}
.node.active .node-state i{background:var(--ask)}
.node.failed .node-state{color:var(--fail)}
.node.failed .node-state i{background:var(--fail)}
.node-thread{font-size:12.5px;line-height:18px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.node-thumb{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:42px;font-size:13.5px;line-height:21px;color:var(--ink)}
.node-thumb b{font-weight:650}
.node-foot{display:flex;align-items:center;gap:8px;padding-top:8px;border-top:1px dashed var(--line);font-size:11.5px;color:var(--faint)}
.node-foot .mono{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.node-more{margin-left:auto;display:inline-flex;align-items:center;gap:3px;flex:none;color:var(--accent)}
.flow-empty{padding:60px 24px;text-align:center;color:var(--muted)}

/* ---- one bot's words to the other bots */
.sheet{position:fixed;top:0;right:0;bottom:0;z-index:30;width:min(600px,100vw);display:flex;flex-direction:column;background:var(--panel);border-left:1px solid var(--line);box-shadow:-18px 0 48px rgba(0,0,0,.22);transform:translateX(102%);visibility:hidden;transition:transform .22s ease-out,visibility 0s linear .22s}
.sheet.open{transform:none;visibility:visible;transition:transform .22s ease-out}
.sheet-head{flex:none;display:flex;align-items:center;gap:10px;padding:12px 12px 12px 16px;border-bottom:1px solid var(--line);background:var(--bg)}
.sheet-head .who{flex:1;min-width:0;display:flex;align-items:center;gap:10px}
.sheet-head .name{font-size:15px;font-weight:650;line-height:20px}
.sheet-head .sub{font-size:12px;line-height:16px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tag{display:inline-block;margin-left:8px;padding:1px 7px;border:1px solid var(--line-strong);border-radius:999px;font:600 11px/16px var(--mono);color:var(--muted);vertical-align:1px}
.sheet-body{flex:1;min-height:0;overflow:hidden auto;padding:14px 16px 28px}
.auto{margin:0 0 14px;padding:11px 12px;border:1px solid var(--line);border-radius:12px;background:var(--card)}
.auto .aline{font-size:13px;font-weight:650}
.auto .ameta{margin-top:2px;font-size:12px;line-height:1.5;color:var(--muted)}
.auto .arow{display:flex;align-items:center;gap:6px;margin-top:8px;flex-wrap:wrap}
.auto .button{height:26px;padding:0 9px;font-size:12px}
.auto select{height:26px;padding:0 6px;border:1px solid var(--input);border-radius:8px;background:var(--bg);color:var(--ink);font-size:12px}
.thread{margin-bottom:14px;border:1px solid var(--line);border-radius:14px;background:var(--card);overflow:hidden}
.thread-head{display:flex;align-items:center;gap:8px;padding:9px 12px;border-bottom:1px solid var(--line);background:var(--raised)}
.thread-link{flex:1;min-width:0;display:flex;align-items:center;gap:8px;padding:0;border:0;background:transparent;color:var(--ink);text-align:left}
.thread-link:hover .t{color:var(--accent)}
.thread-link .t{font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.thread-link .mono{font-size:12px;color:var(--muted)}
.thread-body{padding:10px 12px 12px}
.say{display:grid;grid-template-columns:26px minmax(0,1fr);gap:10px;padding:7px 0}
.say-body{min-width:0}
.say-head{display:flex;align-items:baseline;gap:8px;margin-bottom:2px;font-size:12px;color:var(--muted)}
.say-head b{font-size:13px;font-weight:650;color:var(--ink)}
.say-head .when{margin-left:auto;font-size:11.5px;color:var(--faint);font-variant-numeric:tabular-nums}
.say-text{font-size:14px;line-height:1.65;color:var(--ink)}
.say-text p{margin:0 0 6px}
.say-text>:last-child{margin-bottom:0}
.say-text h4,.say-text h5{margin:10px 0 4px;font-size:13.5px;font-weight:650}
.say-text ul,.say-text ol{margin:0 0 6px;padding-left:20px}
.say-text li{margin:2px 0}
.say-text code{padding:1px 5px;border:1px solid var(--line);border-radius:5px;background:var(--code);font:12px/1.5 var(--mono)}
.say-text pre{margin:6px 0;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--code);overflow:auto}
.say-text pre code{padding:0;border:0;background:none}
.say-text a{color:var(--accent);text-decoration:none}
.say-text a:hover{text-decoration:underline}
.say-text strong{font-weight:650}
.say.mine .say-text{padding:8px 11px;border:1px solid color-mix(in srgb,var(--accent) 26%,var(--line));border-radius:4px 12px 12px 12px;background:var(--accent-soft)}
.turn{margin:2px 0 4px}
.tline{display:flex;align-items:center;gap:7px;min-height:30px;width:100%;padding:3px 8px 3px 4px;border:0;border-radius:999px;background:transparent;color:var(--muted);font-size:12.5px;text-align:left;font-variant-numeric:tabular-nums}
.tline:hover{background:var(--raised);color:var(--ink)}
.tline .tnow{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.tline .chev{margin-left:auto;color:var(--faint);transition:transform .15s}
.turn.open .tline .chev{transform:rotate(180deg)}
.steps{margin:4px 0 6px 22px;padding:2px 0 4px 12px;border-left:1.5px solid var(--line-strong)}
.step{padding:3px 0;font-size:12px;line-height:18px;color:var(--muted)}
.step .shead{display:flex;align-items:center;gap:8px}
.step .sms{margin-left:auto;font-variant-numeric:tabular-nums;color:var(--faint)}
.step details{margin:2px 0 4px 26px}
.step summary{cursor:pointer;color:var(--faint)}
.step summary:hover{color:var(--ink)}
.step pre{margin:4px 0;max-height:240px;overflow:auto;white-space:pre-wrap;font:13px/1.5 var(--mono);color:var(--ink)}
.terror{display:flex;align-items:center;gap:6px;margin:0 0 6px 22px;font-size:12px;color:var(--fail)}
.notice{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0;padding:8px 11px;border:1px solid color-mix(in srgb,var(--ask) 30%,var(--line));border-radius:10px;background:var(--ask-soft);color:var(--ask);font-size:12.5px;line-height:1.55}
.notice span{flex:1;min-width:160px;color:var(--ink)}
.notice.done{border-color:var(--line);background:var(--raised);color:var(--muted)}
.shots{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.shots img{display:block;width:84px;max-height:120px;object-fit:cover;border-radius:8px;border:1px solid var(--line);cursor:zoom-in}
.empty{padding:44px 16px;text-align:center;color:var(--muted);font-size:13px;line-height:1.6}
.empty h2{margin:0 0 6px;font-size:16px;color:var(--ink);font-weight:650}

/* ---- one item */
.page{flex:1;min-height:0;overflow:hidden auto;padding:24px 28px 56px}
.page .inner{max-width:54rem;margin:0 auto}
.page-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:20px}
.page-head h2{margin:0;font-size:20px;font-weight:650;line-height:28px}
.page-head .num{font:14px var(--mono);color:var(--muted)}
.page-head .acts{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}
.chip{display:inline-flex;align-items:center;gap:5px;height:22px;padding:0 9px;border:1px solid transparent;border-radius:999px;font-size:12px;font-weight:600;line-height:1;white-space:nowrap}
.chip.needs_you{background:var(--ask-soft);color:var(--ask);border-color:color-mix(in srgb,var(--ask) 28%,transparent)}
.chip.working{background:color-mix(in srgb,var(--working) 14%,transparent);color:var(--working);border-color:color-mix(in srgb,var(--working) 28%,transparent)}
.chip.done{background:color-mix(in srgb,var(--success) 14%,transparent);color:var(--success);border-color:color-mix(in srgb,var(--success) 28%,transparent)}
.chip.failed{background:color-mix(in srgb,var(--fail) 14%,transparent);color:var(--fail);border-color:color-mix(in srgb,var(--fail) 28%,transparent)}
.chip.planned,.chip.waiting,.chip.canceled,.chip.closed,.chip.queued{background:var(--raised);color:var(--muted);border-color:var(--line)}
.pv{display:inline-flex;align-items:center;height:20px;padding:0 7px;border:1px solid var(--line);border-radius:6px;font-size:11px;font-weight:650;line-height:1;color:var(--faint);background:var(--bg)}
.pv.running{border-color:color-mix(in srgb,var(--working) 42%,transparent);color:var(--working)}
.pv.done{border-color:color-mix(in srgb,var(--success) 42%,transparent);color:var(--success)}
.pv.failed{border-color:color-mix(in srgb,var(--fail) 42%,transparent);color:var(--fail)}
.button{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 13px;border:1px solid var(--line-strong);border-radius:9px;background:var(--card);color:var(--ink);font-size:13px;font-weight:550;white-space:nowrap;transition:background .12s,border-color .12s}
.button:hover{background:var(--raised)}
.button.primary{background:var(--accent);border-color:var(--accent);color:var(--accent-fg)}
.button.primary:hover{background:color-mix(in srgb,var(--accent) 86%,#fff)}
.button.danger{color:var(--fail);border-color:color-mix(in srgb,var(--fail) 34%,transparent)}
.button.on{background:var(--accent-soft);border-color:color-mix(in srgb,var(--accent) 46%,transparent);color:var(--accent)}
.sec{margin-bottom:14px;padding:14px 16px 16px;border:1px solid var(--line);border-radius:16px;background:var(--card);box-shadow:var(--shadow)}
.sec h2{display:flex;align-items:baseline;gap:8px;margin:0 0 10px;font-size:12px;font-weight:650;letter-spacing:.04em;color:var(--muted)}
.sec h2 .r{margin-left:auto}
.sec-ask{border-color:color-mix(in srgb,var(--ask) 34%,var(--line))}
.sec-ask h2{color:var(--ask)}
.card{border:1px solid var(--line);border-radius:14px;background:var(--card);margin-bottom:10px;overflow:hidden}
.prose{font-size:14px;line-height:1.7;white-space:pre-wrap}
.meta{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:8px;font-size:12px;color:var(--muted)}
.meta b{font-weight:550;color:var(--ink)}
.note{margin:8px 0 0;font-size:12px;color:var(--faint)}
.reports{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px}
.report{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:12px;padding:12px 14px;background:var(--bg)}
.report header{display:flex;align-items:center;gap:8px;margin-bottom:6px}
.report header .n{font-size:13px;font-weight:650}
.report header .s{margin-left:auto}
.report dl{margin:0;font-size:13px;line-height:1.6}
.report dt{margin-top:8px;font-size:11px;font-weight:650;letter-spacing:.03em;color:var(--faint)}
.report dd{margin:2px 0 0}
.report ul{margin:2px 0 0;padding-left:18px}
.report .go{margin-top:auto;padding-top:10px}
.bar{position:relative;height:6px;margin-top:8px;border-radius:3px;background:var(--raised);overflow:hidden}
.bar i{position:absolute;top:0;bottom:0;left:0;width:var(--v);border-radius:3px;background:var(--success)}
.drafts{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}
.draft{border:1px solid var(--line);border-radius:12px;padding:12px 14px;background:var(--bg)}
.draft .dh{display:flex;align-items:center;gap:8px;margin-bottom:8px;font-size:12px;font-weight:650}
.draft pre{margin:0;max-height:280px;overflow:auto;white-space:pre-wrap;font:14px/1.65 var(--font)}
.errors{margin:10px 0 0;padding-left:18px;font-size:13px;color:var(--fail)}
.pushes{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:12px}
.timeline{list-style:none;margin:0;padding:2px 0 0 16px;border-left:2px solid var(--line-strong)}
.timeline li{position:relative;padding:5px 0;font-size:13px;line-height:1.55;color:var(--muted)}
.timeline li::before{content:"";position:absolute;left:-24px;top:11px;width:10px;height:10px;border:2px solid var(--card);border-radius:50%;background:var(--faint)}
.timeline li:last-child::before{background:var(--accent)}
.timeline li b{font-weight:600;color:var(--ink)}
.timeline .when{margin-left:8px;font-size:12px;color:var(--faint);font-variant-numeric:tabular-nums}
.comment{padding:8px 0;font-size:13px;line-height:1.6;border-bottom:1px solid var(--line)}
.comment:last-of-type{border-bottom:0}
.comment b{display:block;margin-bottom:2px;font-size:12px;font-weight:600;color:var(--muted)}
.cform{display:flex;gap:8px;margin-top:10px}
.cform textarea{flex:1;min-height:36px;padding:7px 10px;border:1px solid var(--input);border-radius:10px;background:var(--bg);color:var(--ink);resize:vertical;outline:none}
.cform textarea:focus{border-color:var(--accent)}
.qcard{margin:8px 0 12px;border:1px solid var(--line);border-radius:14px;background:var(--bg);overflow:hidden}
.qtext{padding:14px 16px 10px;font-size:14px;font-weight:500;line-height:1.6}
.qopts{display:flex;flex-direction:column;gap:2px;padding:0 8px 6px}
.qopt{display:flex;align-items:center;gap:10px;width:100%;padding:8px;border:0;border-radius:8px;background:transparent;color:var(--ink);font-size:14px;text-align:left}
.qopt:hover{background:var(--raised)}
.qopt[aria-checked="true"]{background:var(--accent-soft)}
.qopt .mark{flex:none;width:16px;height:16px;border:1.5px solid var(--muted);border-radius:50%}
.qopt[aria-checked="true"] .mark{border:5px solid var(--accent)}
.qopt .rec{flex:none;white-space:nowrap;margin-left:auto;padding:0 8px;border-radius:999px;background:var(--ask-soft);color:var(--ask);font-size:12px;font-weight:600;line-height:20px}
.qother{display:block;width:calc(100% - 16px);margin:2px 8px 8px;padding:8px 10px;border:1px solid var(--input);border-radius:8px;background:var(--card);color:var(--ink);resize:vertical;min-height:60px}
.qfoot{display:flex;align-items:center;justify-content:flex-end;gap:8px;padding:10px 14px 12px;border-top:1px solid var(--line)}
.qnote{margin-right:auto;font-size:12px;color:var(--faint)}
.qdone{margin:8px 0 12px;padding:10px 14px;border-radius:12px;background:var(--raised);font-size:13px;line-height:1.6;color:var(--muted)}
.qdone b{font-weight:600;color:var(--ink)}
.qwho{display:flex;align-items:center;gap:8px;margin:12px 0 0;font-size:13px;color:var(--muted)}
.qwho b{font-weight:600;color:var(--ink)}
.qwho .button{height:26px;margin-left:auto;padding:0 9px;font-size:12px}

/* ---- over everything: a dialog, a picture, a word */
.overlay{position:fixed;inset:0;z-index:40;display:grid;place-items:center;padding:24px;background:var(--overlay)}
.modal{display:flex;flex-direction:column;width:min(580px,100%);max-height:min(80vh,760px);border:1px solid var(--line-strong);border-radius:18px;background:var(--card);box-shadow:var(--shadow-lg);overflow:hidden}
.modal header{display:flex;align-items:center;gap:10px;padding:12px 12px 12px 18px;border-bottom:1px solid var(--line)}
.modal header h2{flex:1;margin:0;font-size:15px;font-weight:650}
.mbody{padding:18px;overflow:hidden auto;font-size:13px;line-height:1.65}
.mbody dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:8px 16px;margin:0 0 14px}
.mbody dt{color:var(--muted)}
.mbody dd{margin:0;overflow-wrap:anywhere}
.mbody pre{margin:0;padding:14px;border:1px solid var(--line);border-radius:10px;background:var(--bg);white-space:pre-wrap;font:14px/1.65 var(--font)}
.mbody p{margin:0 0 10px}
.lightbox{display:flex;flex-direction:column;align-items:center;gap:8px;max-width:100%}
.lightbox img{display:block;max-width:100%;max-height:calc(100vh - 96px);border-radius:10px;background:#000}
.lightbox span{color:#fff;font-size:13px}
.toast{position:fixed;left:50%;bottom:22px;z-index:45;transform:translateX(-50%);max-width:min(560px,92vw);padding:9px 14px;border-radius:999px;background:var(--ink);color:var(--bg);font-size:13px;box-shadow:var(--shadow-lg)}
.toast.error{background:var(--fail);color:#fff}

#side-toggle{display:none}
#scrim{display:none}
@media (max-width:900px){
  .layout{grid-template-columns:minmax(0,1fr)}
  .sidebar{position:fixed;top:53px;left:0;bottom:0;z-index:20;width:min(300px,86vw);box-shadow:12px 0 40px rgba(0,0,0,.25);transform:translateX(-105%);visibility:hidden;transition:transform .2s ease-out,visibility 0s linear .2s}
  .sidebar.open{transform:none;visibility:visible;transition:transform .2s ease-out}
  #side-toggle{display:inline-flex}
  #scrim.show{display:block;position:fixed;top:53px;left:0;right:0;bottom:0;z-index:15;background:var(--overlay)}
  .flow{padding:18px 16px 36px}
  .flow-head{flex-direction:column;gap:10px}
  .ghost{margin-left:0}
  .stage{gap:48px}
  .nodes{gap:10px;grid-template-columns:repeat(auto-fit,minmax(160px,1fr))}
  .node{padding:12px 12px 10px}
  .node-foot .mono{display:none}
  .page{padding:16px 16px 40px}
  .topbar{padding:0 14px}
  .sec{padding:12px 14px 14px}
  .reports,.drafts{grid-template-columns:minmax(0,1fr)}
}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style>
</head>
<body>
<header class="topbar">
  <button id="side-toggle" type="button" class="icon-button" aria-label="事项" aria-expanded="false" aria-controls="sidebar"></button>
  <span class="mark" aria-hidden="true"><svg class="icon" viewBox="0 0 20 20" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M2 6.5c2.6-3 5.2 3 8 0s5.4 3 8 0M2 13.5c2.6-3 5.2 3 8 0s5.4 3 8 0"/></svg></span>
  <h1>HLJ 编排面板</h1>
  <span id="source" class="pill">连接中</span>
  <span id="ready" class="pill" hidden></span>
  <span id="notes" class="pill warn" role="status" hidden></span>
  <span class="spacer"></span>
  <button id="theme" type="button" class="icon-button" aria-label="切换配色"></button>
</header>
<div id="banner" class="banner" role="alert" hidden></div>
<main class="layout">
  <nav id="sidebar" class="sidebar" aria-label="事项">
    <div class="side-head">事项<span id="needs" class="count" hidden></span></div>
    <div id="side-items"></div>
  </nav>
  <section id="main" class="main" aria-label="内容"></section>
</main>
<aside id="sheet" class="sheet" aria-label="bot 之间的对话"></aside>
<div id="scrim"></div>
<div id="overlay" class="overlay" hidden></div>
<div id="toast" class="toast" role="status" aria-live="polite" hidden></div>
<script>
const ICONS={
  check:'<path d="M3.5 8.5l3 3 6-7"/>',x:'<path d="M4 4l8 8M12 4l-8 8"/>',
  alert:'<path d="M8 2.5l6 11H2z"/><path d="M8 6.5v3M8 11.5v.4"/>',
  sun:'<path d="M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6z"/><path d="M8 1.5V3M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M12.6 3.4l-1 1M4.4 11.6l-1 1"/>',
  moon:'<path d="M13 9.5A5.5 5.5 0 1 1 6.5 3a4.5 4.5 0 0 0 6.5 6.5z"/>',
  down:'<path d="M4 6l4 4 4-4"/>',right:'<path d="M6 3.5l4.5 4.5L6 12.5"/>',plus:'<path d="M8 3.5v9M3.5 8h9"/>',
  gear:'<circle cx="8" cy="8" r="2.2"/><path d="M8 1.8v1.7M8 12.5v1.7M1.8 8h1.7M12.5 8h1.7M3.6 3.6l1.2 1.2M11.2 11.2l1.2 1.2M12.4 3.6l-1.2 1.2M4.8 11.2l-1.2 1.2"/>',
  retry:'<path d="M13 8a5 5 0 1 1-1.5-3.6"/><path d="M13 2.5v3h-3"/>',
  menu:'<path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11"/>'
};
const icon=(name,cls)=>'<svg class="icon'+(cls?' '+cls:'')+'" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+(ICONS[name]||'')+'</svg>';
const SIC={
  needs_you:'<circle cx="8" cy="8" r="5" fill="currentColor"/>',
  working:'<path d="M8 1.5A6.5 6.5 0 1 0 14.5 8H8z" fill="currentColor" opacity=".35"/><path d="M8 1.5V8h6.5A6.5 6.5 0 0 0 8 1.5z" fill="currentColor"/>',
  waiting:'<path d="M8 1.5a6.5 6.5 0 0 1 0 13z" fill="currentColor"/>',
  planned:'<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-dasharray="2.6 2.6"/>',
  done:'<path d="M3 8.5l3.2 3L13 4.5" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>',
  canceled:'<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M4.6 11.4l6.8-6.8" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>',
  failed:'<path d="M5 5l6 6M11 5l-6 6" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>'
};
const GROUPS=['needs_you','working','waiting','planned','closed'];
const GROUP_LABEL={needs_you:'需要你',working:'进行中',waiting:'等待中',planned:'已计划',closed:'已关闭'};
const LINK_LABEL={queued:'排队中',running:'进行中',done:'已交报告',failed:'失败',skipped:'未参与'};
const TYPE_LABEL={debug:'排障',consultation:'使用咨询',requirement:'需求分析'};
const ROLE={intake:'采集 · 分发',locator:'定位',judge:'裁定 · 推送'};
const STATE={working:'正在回复',active:'等你回答',idle:'空闲',failed:'上一轮没完成'};
// The lanes of the flow, top to bottom. A bot whose part is not one of these stands in the middle lane.
const LANES=[['intake','1','采集 · 分发'],['locator','2','定位'],['judge','3','裁定 · 推送']];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({"&":'&amp;',"<":'&lt;',">":'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $=(sel,root=document)=>root.querySelector(sel);
const POST={method:'POST',headers:{'Content-Type':'application/json'},body:'{}'};
const api=async(url,options)=>{const r=await fetch(url,Object.assign({cache:'no-store',headers:{'X-HLJ-Panel':'1'}},options||{}));const data=await r.json().catch(()=>({ok:false,error:'面板返回了读不懂的内容'}));if(!r.ok&&data.ok===undefined)data.ok=false;return data;};
function SPAN(s){if(s==null||s<0)return'';s=Math.floor(s);if(s<60)return s+' 秒';if(s<3600){const m=Math.floor(s/60),r=s%60;return m+' 分'+(r?' '+r+' 秒':'');}return Math.floor(s/3600)+' 小时'+Math.floor((s%3600)/60)+' 分';}
const sic=(status,spin)=>'<span class="sic '+esc(status)+(spin?' live':'')+'"><svg viewBox="0 0 16 16" aria-hidden="true">'+(SIC[status]||SIC.planned)+'</svg></span>';
const isDemo=()=>!!(S.source&&S.source.kind==='demo');
// A headline is one line of plain words: the marks a bot writes in its message are not shown in it.
const plain=s=>String(s??'').replace(/\*\*([^*]+)\*\*/g,'$1').replace(/`([^`]+)`/g,'$1').replace(/^#{1,6}\s+/gm,'').replace(/\[([^\]]+)\]\(https?:\/\/[^)\s]+\)/g,'$1').replace(/\s+/g,' ').trim();
// Two letters for a name, or its number when it has one: GLM and GLM 5.4 must not read alike.
const short=name=>{const m=String(name||'').match(/(\d+(?:\.\d+)?)\s*$/);return m?m[1]:String(name||'').slice(0,2);};
const EVERY=m=>m%60===0?(m/60)+' 小时':m+' 分钟';

const S={bots:[],items:[],counts:{},ready:null,source:null,serverNow:null,loading:true,failures:0,pauseUntil:0,busy:false,
  view:'flow',item:null,itemData:null,sheet:null,sheetAuto:null,sheetScroll:0,dialogs:{},dialogAt:{},dialogBusy:{},
  open:new Set(),askSel:{},askText:{},comment:'',sideClosed:false,flowSig:'',itemSig:'',sideSig:'',sheetSig:'',mainKey:''};

function botById(id){return S.bots.find(b=>b.id===id)||null;}
function nameOf(id){const b=botById(id);return b?b.name:(id==='flow'?'流程':String(id||''));}
// A request written before the page showed who was speaking began with the sender's own name.
function words(b){const name=nameOf(b.who),text=String(b.text||'');return b.role==='request'&&name&&text.startsWith(name)?text.slice(name.length).replace(/^[\s，,：:]+/,''):text;}
function avatar(bot,cls,badge){return '<span class="avatar'+(cls?' '+cls:'')+(bot?'':' none')+'">'+(bot?'<img src="'+esc(bot.avatar_src||'')+'" alt="" title="'+esc(bot.name)+'">':'')+(badge?'<span class="badge">'+esc(badge)+'</span>':'')+'</span>';}

// ---- text the bots write
function inline(s){
  s=esc(s);
  s=s.replace(/`([^`]+)`/g,'<code>$1</code>');
  s=s.replace(/\*\*([^*\n]+)\*\*/g,'<strong>$1</strong>');
  s=s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,'<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  s=s.replace(/(^|[\s（(，,。；;：:])#(\d{1,5})(?!\d)/g,'$1<a href="#" data-item="$2">#$2</a>');
  return s;
}
function md(src){
  const lines=String(src||'').split('\n');const out=[];let list=null,code=false,buf=[],para=[];
  const paraEnd=()=>{if(para.length){out.push('<p>'+inline(para.join(' '))+'</p>');para=[];}};
  const listEnd=()=>{if(list){out.push('</'+list+'>');list=null;}};
  for(const raw of lines){
    if(/^\s*```/.test(raw)){paraEnd();listEnd();if(code){out.push('<pre><code>'+esc(buf.join('\n'))+'</code></pre>');buf=[];code=false;}else code=true;continue;}
    if(code){buf.push(raw);continue;}
    const h=/^(#{1,4})\s+(.*)$/.exec(raw);
    if(h){paraEnd();listEnd();const level=h[1].length+1;out.push('<h'+level+'>'+inline(h[2])+'</h'+level+'>');continue;}
    const li=/^\s*([-*+]|\d+[.)])\s+(.*)$/.exec(raw);
    if(li){paraEnd();const tag=/\d/.test(li[1])?'ol':'ul';if(list!==tag){listEnd();list=tag;out.push('<'+tag+'>');}out.push('<li>'+inline(li[2])+'</li>');continue;}
    if(!raw.trim()){paraEnd();listEnd();continue;}
    listEnd();para.push(raw.trim());
  }
  if(code)out.push('<pre><code>'+esc(buf.join('\n'))+'</code></pre>');
  paraEnd();listEnd();return out.join('');
}

// ---- the side: every item, what needs the owner first
function irowHtml(row,current){return '<button type="button" class="irow" data-item="'+esc(row.number)+'" aria-current="'+!!current+'">'+sic(row.status,row.group==='working')+'<span class="itext"><span class="title">'+esc(row.title)+'</span><span class="stage">'+esc(row.stage)+'</span></span></button>';}
function renderSide(force){
  const key=JSON.stringify([S.items.map(r=>[r.number,r.status,r.stage]),S.counts,S.view==='item'?S.item:null,S.loading]);
  if(!force&&key===S.sideSig)return;S.sideSig=key;
  const needs=S.counts.needs_you||0,count=$('#needs');
  count.textContent=needs?String(needs):'';count.hidden=!needs;
  const open=S.items.filter(r=>r.group!=='closed'),closed=S.items.filter(r=>r.group==='closed');
  const group=k=>{const found=open.filter(r=>r.group===k);return found.length?'<div class="side-group"><h3>'+GROUP_LABEL[k]+' <b>'+found.length+'</b></h3>'+found.map(r=>irowHtml(r,S.view==='item'&&S.item===r.number)).join('')+'</div>':'';};
  $('#side-items').innerHTML=(S.loading?'<p class="side-empty">正在读取…</p>':(open.length?['needs_you','working','waiting','planned'].map(group).join(''):'<p class="side-empty">现在没有未结的事项</p>'))+
    (closed.length?'<details class="side-closed"'+(S.sideClosed?' open':'')+'><summary>已关闭 '+closed.length+' 件</summary>'+closed.map(r=>irowHtml(r,S.view==='item'&&S.item===r.number)).join('')+'</details>':'');
}

// ---- the flow
function thumb(b){
  const d=S.dialogs[b.id],th=d&&d.threads&&d.threads[0];
  if(!th)return esc(b.status==='working'?'正在回复…':(b.purpose||'还没有派活'));
  const said=(th.blocks||[]).filter(x=>x.type==='message'),last=said[said.length-1];
  if(!last)return '在 #'+esc(th.item)+' 里干活';
  return '<b>'+esc(nameOf(last.who))+'</b>：'+esc(plain(words(last)));
}
// What a node says about itself: a question waiting for the owner comes first, then work, then a failed round, then nothing.
function nodeState(b){const st=b.needs_you?'active':(b.status==='working'?'working':b.status==='failed'?'failed':'idle');return {cls:st,label:STATE[st]};}
function nodeHtml(b){
  const d=S.dialogs[b.id],th=d&&d.threads&&d.threads[0],state=nodeState(b);
  const where=th?'<span class="mono">#'+esc(th.item)+'</span> '+esc(th.title):(b.place?'<span class="mono">'+esc(b.place)+'</span> 正在回复':esc(b.purpose));
  return '<button type="button" class="node '+state.cls+'" data-bot="'+esc(b.id)+'" aria-current="'+(S.sheet===b.id)+'">'+
    '<span class="node-top">'+avatar(b,'',b.needs_you)+'<span class="node-id"><span class="node-name">'+esc(b.name)+'</span><span class="node-role">'+esc(ROLE[b.role]||b.role)+'</span></span><span class="node-state"><i></i>'+esc(state.label)+'</span></span>'+
    '<span class="node-thread">'+where+'</span><span class="node-thumb">'+thumb(b)+'</span>'+
    '<span class="node-foot"><span class="mono">'+esc(b.model)+'</span><span class="node-more">看对话'+icon('right')+'</span></span></button>';
}
function lanes(){
  const groups={intake:[],locator:[],judge:[]};
  for(const b of S.bots)groups[groups[b.role]?b.role:'locator'].push(b);
  return LANES.map(l=>({role:l[0],no:l[1],label:l[2],bots:groups[l[0]]})).filter(l=>l.bots.length);
}
// A pipe between two bots: straight down the middle of the gap, with a wave in it that dies out at both ends.
function wave(x1,y1,x2,y2){
  const dx=x2-x1,dy=y2-y1,turns=Math.max(1.5,Math.abs(dy)/44),amp=Math.min(9,Math.max(4,Math.abs(dx)*0.05)),N=90;
  let d='M'+x1.toFixed(1)+' '+y1.toFixed(1);
  for(let i=1;i<=N;i++){const t=i/N,e=t*t*(3-2*t);d+=' L'+(x1+dx*e+Math.sin(t*Math.PI*2*turns)*amp*Math.sin(t*Math.PI)).toFixed(1)+' '+(y1+dy*t).toFixed(1);}
  return d;
}
function pipeLive(a,b){const A=botById(a),B=botById(b);return !!((A&&A.status==='working')||(B&&B.status==='working'));}
function drawPipes(){
  const stage=$('#stage'),svg=$('#pipes');if(!stage||!svg)return;
  const box=stage.getBoundingClientRect(),w=stage.offsetWidth,h=stage.offsetHeight;
  svg.setAttribute('width',w);svg.setAttribute('height',h);svg.setAttribute('viewBox','0 0 '+w+' '+h);
  const rows=[...stage.querySelectorAll('.lane')];let out='';
  for(let i=0;i<rows.length-1;i++){
    const from=[...rows[i].querySelectorAll('.node')],to=[...rows[i+1].querySelectorAll('.node')];
    for(const a of from)for(const b of to){
      const ra=a.getBoundingClientRect(),rb=b.getBoundingClientRect();
      const x1=ra.left+ra.width/2-box.left,y1=ra.bottom-box.top,x2=rb.left+rb.width/2-box.left,y2=rb.top-box.top;
      const live=pipeLive(a.dataset.bot,b.dataset.bot),d=wave(x1,y1,x2,y2);
      out+='<path class="pipe'+(live?' live':'')+'" d="'+d+'"/>'+(live?'<path class="pour" d="'+d+'"/>':'')+
        '<circle class="port'+(live?' live':'')+'" cx="'+x1.toFixed(1)+'" cy="'+y1.toFixed(1)+'" r="3.5"/><circle class="port'+(live?' live':'')+'" cx="'+x2.toFixed(1)+'" cy="'+y2.toFixed(1)+'" r="3.5"/>';
    }
  }
  svg.innerHTML=out;
}
function renderFlow(force){
  const flow=$('#flow');if(!flow)return;
  const key=JSON.stringify([S.loading,S.sheet,S.bots.map(b=>[b.id,nodeState(b).cls,b.needs_you,b.place,b.name,b.model,b.purpose]),S.bots.map(b=>thumb(b))]);
  if(!force&&key===S.flowSig)return;S.flowSig=key;
  const ls=lanes();
  flow.innerHTML='<div class="flow-head"><div><h2>流程</h2><p>M4 读反馈群，把问题切成事项往下派；三个定位员各查各的；GLM 5.4 对照三份报告裁定、写稿。点开任何一个 bot，看它和别的 bot 说了什么。</p></div><button type="button" class="ghost" data-act="add-bot">'+icon('plus')+'加一个 bot</button></div>'+
    (ls.length?'<div class="stage" id="stage"><svg class="pipes" id="pipes" aria-hidden="true"></svg>'+ls.map(l=>'<div class="lane lane-'+l.role+'"><div class="lane-tag"><span class="no">'+l.no+'</span><span class="lt">'+l.label+'</span></div><div class="nodes">'+l.bots.map(nodeHtml).join('')+'</div></div>').join('')+'</div>':'<div class="flow-empty">'+(S.loading?'正在读取…':'这支队伍里还没有 bot。')+'</div>');
  drawPipes();
}

// ---- one bot's words to the other bots
function stepHtml(s){
  const st=s.state==='running'?'working':s.state==='failed'?'failed':'done';
  return '<div class="step"><div class="shead">'+sic(st,s.state==='running')+'<span>'+esc(s.label)+'</span>'+(s.ms?'<span class="sms">'+SPAN(Math.round(s.ms/1000))+'</span>':'')+'</div>'+
    (s.detail&&s.detail.trim()?'<details data-key="'+esc(s.label)+'"><summary>结果</summary><pre>'+esc(s.detail)+'</pre></details>':'')+
    (s.images&&s.images.length?'<div class="shots">'+s.images.map(u=>'<img src="'+esc(u)+'" alt="截图" data-zoom>').join('')+'</div>':'')+'</div>';
}
function turnHtml(t){
  const open=S.open.has(t.id),live=t.status==='running',last=t.steps[t.steps.length-1];
  return '<div class="turn'+(open?' open':'')+'"><button type="button" class="tline" aria-expanded="'+open+'" data-turn-toggle="'+esc(t.id)+'">'+avatar(botById(t.who)||null,'sm')+'<span>'+esc(t.label)+'</span>'+
    (live&&t.started_at?'<span data-elapsed="'+esc(t.started_at)+'"></span>':'')+(live&&last?'<span class="tnow">· '+esc(last.label)+'</span>':'')+(t.steps.length?'<span class="chev">'+icon('down')+'</span>':'')+'</button>'+
    (t.status==='failed'||t.status==='interrupted'?'<p class="terror">'+icon('alert')+'没有完成：'+esc(t.error_message||t.error_label||'')+'</p>':'')+
    (t.steps.length?'<div class="steps"'+(open?'':' hidden')+'>'+t.steps.map(stepHtml).join('')+'</div>':'')+'</div>';
}
function sayHtml(b){
  const who=botById(b.who),mine=b.who===S.sheet;
  return '<div class="say'+(mine?' mine':'')+'">'+avatar(who,'sm')+'<div class="say-body"><div class="say-head"><b>'+esc(nameOf(b.who))+'</b><span class="when">'+esc(b.clock||'')+'</span></div><div class="say-text">'+md(words(b))+'</div></div></div>';
}
function blockHtml(b,t){
  if(b.type==='turn')return turnHtml(b);
  if(b.type==='ask'){
    if(b.ask_state==='open')return '<div class="notice">'+icon('alert')+'<span>'+esc(nameOf(b.who))+' 有个问题在等你：'+esc(b.question)+'</span><button type="button" class="link" data-item="'+esc(t.item)+'">去事项里回答</button></div>';
    return '<div class="notice done">'+icon('check')+'<span>'+esc(nameOf(b.who))+' 问过：'+esc(b.question)+'（已经答了）</span></div>';
  }
  if(b.type==='message')return sayHtml(b);
  return '';
}
function threadHtml(t){
  return '<section class="thread"><header class="thread-head"><button type="button" class="thread-link" data-item="'+esc(t.item)+'">'+sic(t.status,t.group==='working')+'<span class="mono">#'+esc(t.item)+'</span><span class="t">'+esc(t.title)+'</span></button><span class="chip '+esc(t.group)+'">'+esc(t.reason||t.label)+'</span></header>'+
    '<div class="thread-body">'+(t.blocks.length?t.blocks.map(b=>blockHtml(b,t)).join(''):'<p class="note" style="margin:0">这一段还没有 bot 说话。</p>')+'</div></section>';
}
function autoHtml(a){
  return '<div class="auto"><div class="aline">'+esc(a.label)+'</div><div class="ameta">每 '+EVERY(a.every_minutes)+' · '+esc(a.active_from)+'–'+esc(a.active_to)+(a.enabled?(a.next_clock?' · 下次 '+esc(a.next_clock):''):' · 已暂停')+(a.last_result?'<br>上次：'+esc(a.last_result):'')+'</div>'+
    '<div class="arow"><button type="button" class="button" data-auto="run" data-id="'+esc(a.id)+'">立即运行</button><button type="button" class="button" data-auto="'+(a.enabled?'pause':'enable')+'" data-id="'+esc(a.id)+'">'+(a.enabled?'暂停':'开启定时')+'</button>'+
    '<select data-auto="every" data-id="'+esc(a.id)+'" aria-label="每隔多久读一轮">'+[60,120,240,360].map(m=>'<option value="'+m+'"'+(m===a.every_minutes?' selected':'')+'>'+EVERY(m)+'</option>').join('')+'</select></div></div>';
}
function renderSheet(force){
  const el=$('#sheet');
  document.body.classList.toggle('sheet-open',!!S.sheet);
  if(!S.sheet){el.classList.remove('open');el.innerHTML='';S.sheetSig='';$('#scrim').classList.remove('show');return;}
  const bot=botById(S.sheet)||{},d=S.dialogs[S.sheet];
  const autos=(S.sheetAuto&&S.sheetAuto.home&&S.sheetAuto.home.automations)||[];
  const key=JSON.stringify([S.sheet,d&&d.threads,autos,[...S.open]]);
  if(!force&&key===S.sheetSig)return;S.sheetSig=key;
  const open=[...el.querySelectorAll('details[open][data-key]')].map(x=>x.dataset.key);
  const threads=d&&d.threads?d.threads:[];
  el.innerHTML='<header class="sheet-head"><button type="button" class="icon-button" data-act="close-sheet" aria-label="关闭">'+icon('x')+'</button><div class="who">'+avatar(bot,'')+'<div style="min-width:0"><div class="name">'+esc(bot.name)+'<span class="tag">'+esc(ROLE[bot.role]||bot.role)+'</span></div><div class="sub">'+esc(bot.model)+' · '+esc(bot.purpose)+'</div></div></div><button type="button" class="icon-button" data-act="settings" aria-label="这个 bot 的设置">'+icon('gear')+'</button></header>'+
    '<div class="sheet-body" id="sheet-body">'+autos.map(autoHtml).join('')+(d?'':'<div class="empty"><p>正在读取…</p></div>')+
    (threads.length?threads.map(threadHtml).join(''):(d?'<div class="empty"><h2>它还没有和别的 bot 说过话</h2><p>等活派下来，这里就有它和别的 bot 的对话。</p></div>':''))+'</div>';
  el.querySelectorAll('details[data-key]').forEach(x=>{if(open.includes(x.dataset.key))x.open=true;});
  const body=$('#sheet-body');if(body)body.scrollTop=S.sheetScroll||0;
  el.classList.add('open');
  if(window.innerWidth<1181)$('#scrim').classList.add('show');else $('#scrim').classList.remove('show');
}
async function refreshDialogue(id,force){
  const now=Date.now();
  if(S.dialogBusy[id])return;
  if(!force&&now-(S.dialogAt[id]||0)<(S.sheet===id?1500:5000))return;
  S.dialogBusy[id]=true;S.dialogAt[id]=now;
  try{const d=await api('/api/bots/'+encodeURIComponent(id)+'/dialogue');if(d&&d.threads){S.dialogs[id]=d;if(S.sheet===id)renderSheet(false);if(S.view==='flow')renderFlow(false);}}
  finally{S.dialogBusy[id]=false;}
}
async function refreshAuto(id){const r=await api('/api/bots/'+encodeURIComponent(id));if(r&&r.bot&&S.sheet===id){S.sheetAuto=r;renderSheet(false);}}
function openSheet(id){if(!botById(id))return;S.sheet=id;S.sheetAuto=null;S.sheetScroll=0;S.sheetSig='';closePanes();renderSheet(true);renderFlow(false);refreshDialogue(id,true);refreshAuto(id);}
function closeSheet(){S.sheet=null;S.sheetAuto=null;S.sheetSig='';renderSheet(true);renderFlow(false);}

// ---- one item
function askHtml(b){
  if(b.ask_state!=='open')return '<div class="qdone">'+esc(b.question)+'<br><b>你的回答：</b>'+esc(b.answer&&b.answer.text||'（跳过）')+'</div>';
  const sel=S.askSel[b.ask],text=S.askText[b.ask]||'';
  return '<div class="qcard"><div class="qtext">'+esc(b.question)+'</div><div class="qopts" role="radiogroup" aria-label="选项">'+
    b.options.map((o,i)=>'<button type="button" class="qopt" role="radio" aria-checked="'+(sel===i)+'" data-choice="'+i+'" data-ask="'+esc(b.ask)+'"><span class="mark"></span>'+esc(o)+(b.recommended===i?'<span class="rec">推荐</span>':'')+'</button>').join('')+
    '<button type="button" class="qopt" role="radio" aria-checked="'+(sel==='other')+'" data-choice="other" data-ask="'+esc(b.ask)+'"><span class="mark"></span>其他…</button></div>'+
    (sel==='other'?'<textarea class="qother" data-ask-text="'+esc(b.ask)+'" placeholder="你的回答…" maxlength="4000">'+esc(text)+'</textarea>':'')+
    '<div class="qfoot">'+(isDemo()?'<span class="qnote">演示模式只用来查看</span>':'<button type="button" class="button" data-skip="'+esc(b.ask)+'">跳过</button><button type="button" class="button primary" data-send="'+esc(b.ask)+'">发送</button>')+'</div></div>';
}
// A redraw must not take the box the owner is typing in away from under the cursor.
function keepTyping(root){
  const el=document.activeElement;
  if(!el||!root.contains(el)||!el.matches('textarea'))return null;
  return {id:el.getAttribute('data-ask-text')||el.id||'',start:el.selectionStart,end:el.selectionEnd};
}
function restoreTyping(root,typing){
  if(!typing)return;
  const el=typing.id?root.querySelector('[data-ask-text="'+CSS.escape(typing.id)+'"],#'+CSS.escape(typing.id)):null;
  if(!el)return;
  el.focus();try{el.setSelectionRange(typing.start,typing.end);}catch(_){ }
}
function reportHtml(r){
  const p=r.report||{},conf=typeof p.confidence==='number'?p.confidence:null;
  return '<div class="report"><header>'+avatar(botById(r.bot)||null,'sm')+'<span class="n">'+esc(r.name)+'</span><span class="s"><span class="chip '+esc(r.state==='done'?'done':r.state==='failed'?'failed':r.state==='running'?'working':'waiting')+'">'+esc(r.reason||LINK_LABEL[r.state]||r.state)+'</span></span></header>'+
    (r.state==='done'?'<dl><dt>类别</dt><dd>'+esc(p.category||'—')+'</dd><dt>根因</dt><dd>'+esc(p.root_cause||'—')+'</dd><dt>位置</dt><dd>'+esc(p.location||'—')+'</dd><dt>证据</dt><dd>'+(p.evidence&&p.evidence.length?'<ul>'+p.evidence.map(esc).map(x=>'<li>'+x+'</li>').join('')+'</ul>':'—')+'</dd>'+(p.gaps&&p.gaps.length?'<dt>没查到的</dt><dd>'+esc(p.gaps.join('；'))+'</dd>':'')+'</dl>'+
      (conf!==null?'<div class="bar" title="置信度 '+conf+'"><i style="--v:'+Math.round(conf*100)+'%"></i></div><p class="note">置信度 '+conf+'</p>':''):'')+
    '<div class="go"><button type="button" class="button" data-bot="'+esc(r.bot)+'">看它的对话</button></div></div>';
}
function renderItem(){
  const page=$('#item-page'),d=S.itemData;if(!page)return;
  if(!d){page.innerHTML='<div class="empty"><p>正在读取这件事…</p></div>';return;}
  const key=JSON.stringify([d.status,d.version,d.reports,d.judge,d.verdict,d.asks,d.pushes,d.timeline,d.comments,d.drafts,S.askSel]);
  if(key===S.itemSig)return;S.itemSig=key;
  const sec=(title,inner,right,cls)=>'<section class="sec'+(cls?' '+cls:'')+'"><h2>'+title+(right?'<span class="r">'+right+'</span>':'')+'</h2>'+inner+'</section>';
  const ask=d.asks.find(a=>a.kind==='push_confirm');
  const judgeChip=d.judge?esc(d.judge.reason||(ask?'等你确认推送':LINK_LABEL[d.judge.state]||d.judge.state)):'';
  const questions=d.asks.filter(a=>a.kind==='question');
  const answers=questions.length?sec('等你回答',questions.map(a=>{const who=botById(a.bot_id)||null;return '<p class="qwho">'+avatar(who,'sm')+'<b>'+esc(nameOf(a.bot_id))+'</b> 问你<button type="button" class="button" data-bot="'+esc(a.bot_id)+'">看它的对话</button></p>'+askHtml({ask:a.id,question:a.question,options:a.options||[],recommended:a.recommended,ask_state:a.status});}).join(''),'','sec-ask'):'';
  const failed=d.reports.some(r=>r.state==='failed')||(d.judge&&d.judge.state==='failed');
  const typing=keepTyping(page);
  const shots=d.screenshots.length?'<div class="shots">'+d.screenshots.map(u=>'<img src="'+esc(u)+'" alt="截图" data-zoom>').join('')+'</div>':'';
  page.innerHTML='<div class="page-head">'+sic(d.status,d.group==='working')+'<span class="num">#'+d.number+'</span><h2>'+esc(d.title)+'</h2><span class="chip '+esc(d.status)+'">'+esc(d.status_label)+'</span>'+(d.task_type?'<span class="chip planned">'+esc(TYPE_LABEL[d.task_type]||d.task_type)+'</span>':'')+
    '<div class="acts">'+(failed&&d.group!=='closed'&&!isDemo()?'<button type="button" class="button primary" data-act="retry-item">'+icon('retry')+'重试失败的环节</button>':'')+(d.group!=='closed'?'<button type="button" class="button" data-act="done">'+icon('check')+'完成</button><button type="button" class="button danger" data-act="cancel">取消事项</button>':'')+'<button type="button" class="button" data-act="back">返回流程</button></div></div>'+
    answers+
    sec('提问', '<p class="prose">'+esc(d.description||'（没有更多描述）')+'</p><div class="meta">'+(d.group_name?'<span>群 <b>'+esc(d.group_name)+'</b></span>':'')+(d.reporter?'<span>提问者 <b>'+esc(d.reporter)+'</b></span>':'')+(d.happened_at?'<span>时间 <b>'+esc(d.happened_at)+'</b></span>':'')+'</div>'+shots+(d.done_means?'<p class="note">完成的标准：'+esc(d.done_means)+'</p>':'')+(d.seen?'<details class="note"><summary class="link">M4 在截图里看到的</summary><p class="prose" style="margin-top:6px">'+esc(d.seen)+'</p></details>':''))+
    sec('三份报告', d.reports.length?'<div class="reports">'+d.reports.map(reportHtml).join('')+'</div>':'<p class="note" style="margin:0">'+(d.status==='planned'?'还没有派发。':'定位 bot 还没有接手。')+'</p>')+
    sec('裁定', d.judge?'<div class="card" style="margin:0"><div style="padding:12px 14px"><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">'+avatar(botById(d.judge.bot)||null,'sm')+'<b>'+esc(d.judge.name)+'</b><span class="chip '+esc(d.judge.state==='done'?'done':d.judge.state==='failed'?'failed':ask?'waiting':'working')+'">'+judgeChip+'</span><span style="flex:1"></span><button type="button" class="button" data-bot="'+esc(d.judge.bot)+'">看它的对话</button></div>'+(d.verdict?'<p class="prose" style="margin-top:10px">'+esc(d.verdict.summary||'')+'</p>'+(d.verdict.chosen&&d.verdict.chosen.length?'<p class="note">采信：'+esc(d.verdict.chosen.map(c=>nameOf(c)).join('、'))+'</p>':'')+(d.verdict.reasoning?'<p class="note">依据：'+esc(d.verdict.reasoning)+'</p>':'')+(typeof d.verdict.confidence==='number'?'<p class="note">置信度 '+esc(d.verdict.confidence)+'</p>':''):'')+'</div></div>':'<p class="note" style="margin:0">'+(d.status==='planned'?'定位报告到齐后才会裁定。':'定位报告到齐后，GLM 5.4 会在这里裁定。')+'</p>')+
    sec('稿子与推送', d.drafts.feedback||d.drafts.report?'<div class="drafts"><div class="draft"><div class="dh">反馈群摘要<span class="chip planned">回给提问的同事</span></div><pre>'+esc(d.drafts.feedback)+'</pre></div><div class="draft"><div class="dh">研发群报告<span class="chip planned">带证据的精简版</span></div><pre>'+esc(d.drafts.report)+'</pre></div></div>'+(d.drafts.errors.length?'<ul class="errors">'+d.drafts.errors.map(e=>'<li>'+esc(e)+'</li>').join('')+'</ul>':'')+
      '<div class="pushes">'+(d.pushes.length?d.pushes.map(p=>'<span class="chip '+(p.status==='sent'?'done':p.status==='failed'?'failed':p.status==='skipped'?'canceled':'waiting')+'">'+esc(p.target==='feedback'?'反馈群摘要':'研发群报告')+'：'+esc({draft:'待确认',approved:'发送中',sent:'已发送',failed:'发送失败',skipped:'没有推送'}[p.status]||p.status)+'</span>').join(''):'')+
      (ask&&!isDemo()?'<button type="button" class="button primary" data-immediate data-choice="0" data-ask="'+esc(ask.id)+'">推送到群</button><button type="button" class="button" data-immediate data-choice="1" data-ask="'+esc(ask.id)+'">不推送</button>':'')+(ask&&isDemo()?'<span class="note" style="margin:0">等你确认后才推送</span>':'')+'</div>':'<p class="note" style="margin:0">'+(d.verdict?'稿子还没有写好。':'裁定之后才写稿。')+'</p>')+
    sec('经过', d.timeline.length?'<ol class="timeline">'+d.timeline.map(e=>'<li><b>'+esc(e.who)+'</b>'+(/^[：:]/.test(e.line.slice(e.who.length).trim())?'':' ')+esc(e.line.startsWith(e.who)?e.line.slice(e.who.length).trim():e.line)+'<span class="when">'+esc(e.clock)+'</span></li>').join('')+'</ol>':'<p class="note" style="margin:0">还没有记录。</p>')+
    sec('评论', d.comments.map(c=>'<div class="comment"><b>'+esc(c.who)+' · '+esc(c.clock)+'</b>'+esc(c.text)+'</div>').join('')+'<div class="cform"><textarea id="comment-text" rows="2" maxlength="2000" placeholder="添加评论…" aria-label="评论">'+esc(S.comment)+'</textarea><button type="button" class="button" data-act="comment">评论</button></div>');
  restoreTyping(page,typing);
}
function renderMain(){
  const main=$('#main'),key=S.view+'|'+(S.view==='item'?S.item:'');
  document.body.dataset.view=S.view;
  if(key!==S.mainKey){
    S.mainKey=key;S.itemSig='';S.flowSig='';
    main.innerHTML=S.view==='item'?'<div class="page"><div class="inner" id="item-page"></div></div>':'<div class="flow" id="flow"></div>';
  }
  if(S.view==='item')renderItem();else renderFlow();
}

// ---- going places
function closePanes(){$('#sidebar').classList.remove('open');if(!S.sheet)$('#scrim').classList.remove('show');$('#side-toggle').setAttribute('aria-expanded','false');}
function togglePane(id,button){const open=!$('#'+id).classList.contains('open');closePanes();if(open){$('#'+id).classList.add('open');$('#scrim').classList.add('show');button.setAttribute('aria-expanded','true');}}
function openItem(n){S.view='item';S.item=n;S.itemData=null;closePanes();if(S.sheet)closeSheet();renderSide(true);renderMain();refreshItem();}
function backToFlow(){S.view='flow';S.item=null;S.itemData=null;renderSide(true);renderMain();}
async function refreshItem(){if(S.view!=='item'||!S.item)return;const d=await api('/api/items/'+S.item);if(d&&d.number){S.itemData=d;renderItem();}else{backToFlow();}}

// ---- talking to the panel
let toastTimer=null;
function status(text,error){const el=$('#toast');if(!el)return;el.textContent=text||'';el.hidden=!text;el.classList.toggle('error',!!error);clearTimeout(toastTimer);if(text)toastTimer=setTimeout(()=>{el.hidden=true;},5000);}
async function answerAsk(id,choice,text){
  if(S.busy)return;S.busy=true;status('');
  try{const out=await api('/api/asks/'+encodeURIComponent(id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({choice,text})});if(!out.ok)throw new Error(out.error||'没有答上');delete S.askSel[id];delete S.askText[id];S.itemSig='';S.sheetSig='';await refreshItem();for(const b of S.bots)refreshDialogue(b.id,true);}
  catch(e){status(e.message||'没有答上',true);}
  finally{S.busy=false;}
}
async function act(fn){
  try{const out=await fn();if(out&&out.ok===false)status(out.error||'操作没有生效',true);else status('');await refreshItem();for(const b of S.bots)refreshDialogue(b.id,true);}
  catch(e){status(e.message||'操作没有生效',true);}
}
async function doAct(name){
  if(name==='settings'){showSettings();return;}
  if(name==='close'){closeOverlay();return;}
  if(name==='add-bot'||name==='edit-bot'){showBotHook(name);return;}
  if(name==='close-sheet'){closeSheet();return;}
  if(name==='back'){backToFlow();return;}
  if(name==='retry'){S.failures=0;$('#banner').hidden=true;tick();return;}
  if(name==='comment'){const text=$('#comment-text').value.trim();if(!text){status('评论不能为空。',true);return;}S.comment='';await act(async()=>{const out=await api('/api/items/'+S.item+'/comment',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text})});if(out&&out.ok){S.itemSig='';}return out;});return;}
  if(name==='done'){await closeItem('done');return;}
  if(name==='cancel'){askCancel();return;}
  if(name==='cancel-yes'){closeOverlay();await closeItem('cancel');return;}
  if(name==='retry-item'){await act(async()=>{const out=await api('/api/items/'+S.item+'/retry',POST);if(out&&out.ok){S.itemSig='';status('已经重新派出去了。');}return out;});return;}
}
function closeOverlay(){$('#overlay').hidden=true;$('#overlay').innerHTML='';}
function askCancel(){
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="cancel-title"><header><h2 id="cancel-title">取消这件事？</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody"><p>正在为它干活的 bot 会停下来，稿子也不会再推送。这件事会记为已取消。</p><div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="button" data-act="close">先不取消</button><button type="button" class="button danger" data-act="cancel-yes">取消这件事</button></div></div></div>';
  $('#overlay').hidden=false;$('[data-act="cancel-yes"]').focus();
}
async function closeItem(name){
  await act(async()=>{const out=await api('/api/items/'+S.item+'/'+name,POST);if(out&&out.ok){S.itemSig='';}return out;});
}
function showSettings(){
  // What the bot is on this machine comes from its own page; its picture from the list.
  const bot=Object.assign({},botById(S.sheet)||{},(S.sheetAuto&&S.sheetAuto.bot)||{});
  if(!bot.id)return;
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="settings-title"><header>'+avatar(bot,'')+'<h2 id="settings-title">'+esc(bot.name)+' 的设置</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody"><dl><dt>职责</dt><dd>'+esc(ROLE[bot.role]||bot.role)+'</dd><dt>模型</dt><dd>'+esc(bot.model)+'（'+esc(bot.provider)+'）</dd><dt>密钥</dt><dd>'+(bot.has_key===false?'还没有配置 '+esc(bot.key_name):'已配置 '+esc(bot.key_name))+'</dd><dt>文件夹</dt><dd class="mono">'+esc(bot.home||'')+'</dd></dl><pre>'+esc(bot.soul||'')+'</pre><div style="display:flex;justify-content:flex-end;margin-top:14px"><button type="button" class="button" data-act="edit-bot">改这个 bot</button></div></div></div>';
  $('#overlay').hidden=false;$('[data-act="close"]').focus();
}
// Where adding, removing and changing a bot will live. Until it is built, the page says where the same thing is done by hand.
function showBotHook(kind){
  const root=S.source&&S.source.home?S.source.home+'/hlj-team/bots':'本机面板的 hlj-team/bots 目录';
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="hook-title"><header><h2 id="hook-title">'+(kind==='add-bot'?'加一个 bot':'改这个 bot')+'</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody"><p>流程图上已经留了位置，但增删改 bot 的界面还没有做。</p><p>现在要改，先去它的文件夹里改 <span class="mono">bot.json</span>（名字、头像、模型），再重启面板；要加一个，就在下面这个目录里新建一个文件夹，放一份 <span class="mono">bot.json</span>，同样重启面板。</p><p class="mono" style="overflow-wrap:anywhere">'+esc(root)+'</p></div></div>';
  $('#overlay').hidden=false;$('[data-act="close"]').focus();
}
function lightbox(src){$('#overlay').innerHTML='<div class="lightbox"><img src="'+esc(src)+'" alt="截图"><span>点击任意处关闭</span></div>';$('#overlay').hidden=false;}

// ---- every second
function updateElapsed(){
  if(!S.serverNow)return;
  const offset=Date.now()-new Date(S.serverNow).getTime();
  document.querySelectorAll('[data-elapsed]').forEach(el=>{
    const started=new Date(el.dataset.elapsed).getTime();
    el.textContent='已进行 '+SPAN((Date.now()-offset-started)/1000);
  });
}
function renderTop(){
  const src=S.source,el=$('#source');
  el.className='pill'+(src&&src.kind==='demo'?' demo':'');
  el.textContent=S.loading?'连接中':src?(src.kind==='demo'?'演示数据':'本机'):'连接中';
  if(src&&src.kind==='demo')el.title='按一天的流程回放的演示数据，不是真实运行';
  const ready=$('#ready'),r=S.ready;
  if(!r){ready.hidden=true;}
  else{ready.hidden=false;ready.className='pill '+(r.ready?'ok':'warn');ready.textContent=r.ready?'队伍就绪':(r.problems[0]||'还没就绪');ready.title=r.problems.concat(r.warnings||[]).join('；');}
  const notes=$('#notes');
  if(r&&r.ready&&r.warnings&&r.warnings.length){notes.hidden=false;notes.textContent=r.warnings.length===1?r.warnings[0]:'另有 '+r.warnings.length+' 项提醒';notes.title=r.warnings.join('；');}
  else{notes.hidden=true;notes.textContent='';notes.title='';}
}
async function tick(){
  if(document.hidden||Date.now()<(S.pauseUntil||0)||S.busy)return;
  try{
    const data=await api('/api/state');
    S.bots=data.bots||[];S.items=data.items||[];S.counts=data.counts||{};S.ready=data.ready;S.source=data.source;S.serverNow=data.now;S.loading=false;
    if(S.failures){S.failures=0;$('#banner').hidden=true;}
    renderTop();renderSide(false);renderMain();
    for(const b of S.bots)refreshDialogue(b.id,false);
    if(S.view==='item')await refreshItem();
  }catch(e){
    S.failures++;S.pauseUntil=Date.now()+[2000,4000,8000][Math.min(S.failures-1,2)];
    const b=$('#banner');b.hidden=false;
    const reason=e&&e.name==='TypeError'?'连不上面板服务':(e&&e.message)||'网络错误';
    b.innerHTML='面板服务没有响应：'+esc(reason)+'。'+(S.failures<=3?'第 '+S.failures+' 次失败，稍后自动重试。':'已连续失败 '+S.failures+' 次。确认面板还在跑：./start.sh')+'<button type="button" class="button" data-act="retry">重试</button>';
  }
}

// ---- wiring
document.addEventListener('click',async e=>{
  const zoom=e.target.closest('[data-zoom]');if(zoom){lightbox(zoom.src);return;}
  if(e.target.id==='overlay'){closeOverlay();return;}
  if(e.target.id==='scrim'){closePanes();closeSheet();return;}
  const link=e.target.closest('a[data-item]');if(link){e.preventDefault();openItem(Number(link.dataset.item));return;}
  const b=e.target.closest('button');if(!b||b.disabled)return;
  if(b.dataset.bot){openSheet(b.dataset.bot);return;}
  if(b.dataset.item){openItem(Number(b.dataset.item));return;}
  if(b.dataset.turnToggle){const id=b.dataset.turnToggle;if(S.open.has(id))S.open.delete(id);else S.open.add(id);renderSheet(true);return;}
  if(b.dataset.choice!==undefined&&b.dataset.ask!==undefined){
    const id=b.dataset.ask,choice=b.dataset.choice;
    // Only the two buttons of a push confirmation answer at once; a question is picked first, then sent.
    if(b.dataset.immediate!==undefined){await answerAsk(id,choice==='other'?null:Number(choice),'');return;}
    S.askSel[id]=choice==='other'?'other':Number(choice);
    S.itemSig='';renderItem();
    const t=document.querySelector('[data-ask-text="'+CSS.escape(id)+'"]');if(t)t.focus();return;
  }
  if(b.dataset.skip!==undefined){await answerAsk(b.dataset.skip,null,'');return;}
  if(b.dataset.send!==undefined){const id=b.dataset.send,sel=S.askSel[id];if(sel===undefined||sel===null)return status('先选一个选项。',true);await answerAsk(id,sel==='other'?null:sel,sel==='other'?(S.askText[id]||'').trim():'');return;}
  if(b.dataset.auto&&b.tagName==='BUTTON'){await act(async()=>{const out=await api('/api/automations/'+encodeURIComponent(b.dataset.id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:b.dataset.auto})});if(out&&out.ok&&S.sheet)await refreshAuto(S.sheet);return out;});return;}
  if(b.dataset.act){await doAct(b.dataset.act);return;}
  if(b.id==='theme'){const root=document.documentElement,next=root.dataset.theme==='dark'?'light':'dark';root.dataset.theme=next;try{localStorage.setItem('hlj-theme',next);}catch(_){ }paintTheme();return;}
  if(b.id==='side-toggle'){togglePane('sidebar',b);return;}
});
document.addEventListener('change',async e=>{
  const sel=e.target.closest('select[data-auto]');if(!sel)return;
  await act(async()=>{const out=await api('/api/automations/'+encodeURIComponent(sel.dataset.id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'every',every_minutes:Number(sel.value)})});if(out&&out.ok&&S.sheet)await refreshAuto(S.sheet);return out;});
});
document.addEventListener('input',e=>{
  if(e.target.hasAttribute('data-ask-text')){S.askText[e.target.getAttribute('data-ask-text')]=e.target.value;}
  if(e.target.id==='comment-text'){S.comment=e.target.value;}
});
document.addEventListener('toggle',e=>{if(e.target.classList&&e.target.classList.contains('side-closed'))S.sideClosed=e.target.open;},true);
document.addEventListener('scroll',e=>{if(e.target.id==='sheet-body')S.sheetScroll=e.target.scrollTop;},true);
$('#overlay').addEventListener('keydown',e=>{if(e.key==='Escape'){closeOverlay();}});
document.addEventListener('keydown',e=>{if(e.key!=='Escape')return;if(!$('#overlay').hidden){closeOverlay();}else if(S.sheet){closeSheet();}else closePanes();});
window.addEventListener('resize',()=>{drawPipes();if(S.sheet){if(window.innerWidth<1181)$('#scrim').classList.add('show');else $('#scrim').classList.remove('show');}});
function paintTheme(){const dark=document.documentElement.dataset.theme==='dark';$('#theme').innerHTML=icon(dark?'sun':'moon');$('#theme').setAttribute('aria-label',dark?'切换到浅色':'切换到深色');}
function init(){
  try{const saved=localStorage.getItem('hlj-theme');if(saved)document.documentElement.dataset.theme=saved;}catch(_){ }
  paintTheme();$('#side-toggle').innerHTML=icon('menu');
  renderTop();renderSide(true);renderMain();tick();setInterval(tick,1000);setInterval(updateElapsed,1000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)tick();});
  const main=$('#main');
  if(window.ResizeObserver&&main)new ResizeObserver(()=>drawPipes()).observe(main);
  if(document.fonts&&document.fonts.ready)document.fonts.ready.then(()=>drawPipes());
}
init();
</script>
</body>
</html>
'''
