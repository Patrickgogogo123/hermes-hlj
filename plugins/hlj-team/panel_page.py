"""The panel's page: one file, no build, nothing loaded from outside.

The page opens on the main chat: one column where the owner talks to the panel's
own assistant, whose record the panel keeps. The flow of work is a tab away: the
intake bot on top, the locators in the middle, the judge at the bottom, joined by
pipes that run downwards. Opening a bot shows what it said to the other bots;
nothing on the page is a conversation with a person. Every mark is drawn here as
SVG.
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
  --bg:#f5f2ea;--panel:#efebdf;--card:#ffffff;--raised:#f7f4ec;--sunken:#ebe6d9;
  --ink:#221f19;--muted:#6a6253;--faint:#9a917d;
  --line:rgba(52,42,26,.10);--line-strong:rgba(52,42,26,.18);--input:rgba(52,42,26,.24);
  --accent:#0f766e;--accent-fg:#ffffff;--accent-soft:rgba(15,118,110,.10);--accent-hi:#12897f;--ring:#0f766e;
  --ask:#b4530a;--ask-soft:rgba(180,83,10,.11);--working:#9a6b08;--success:#2c7a4b;--fail:#c0392b;--idle:rgba(52,42,26,.26);--pipe:rgba(52,42,26,.22);
  --shadow-xs:0 1px 1px rgba(40,30,15,.04);
  --shadow:0 1px 2px rgba(40,30,15,.05),0 8px 20px rgba(40,30,15,.06);
  --shadow-md:0 2px 6px rgba(40,30,15,.07),0 14px 32px rgba(40,30,15,.10);
  --shadow-lg:0 26px 70px rgba(30,22,10,.28);
  --code:#f6f2e8;--overlay:rgba(34,30,22,.42);
  --r-xs:7px;--r-sm:10px;--r:13px;--r-md:16px;--r-lg:20px;--r-xl:24px;
  --chat:50%;
}
[data-theme="dark"]{
  color-scheme:dark;
  --bg:#151613;--panel:#1b1d19;--card:#222520;--raised:#2a2d26;--sunken:#111310;
  --ink:#eeede5;--muted:#a8a496;--faint:#7e7b6c;
  --line:rgba(255,248,225,.10);--line-strong:rgba(255,248,225,.18);--input:rgba(255,248,225,.26);
  --accent:#4fd1b5;--accent-fg:#07231e;--accent-soft:rgba(79,209,181,.14);--accent-hi:#63dcc2;--ring:#4fd1b5;
  --ask:#e79a4c;--ask-soft:rgba(231,154,76,.14);--working:#dcb44c;--success:#6cc48c;--fail:#f08272;--idle:rgba(255,248,225,.3);--pipe:rgba(255,248,225,.2);
  --shadow-xs:0 1px 1px rgba(0,0,0,.3);
  --shadow:0 1px 2px rgba(0,0,0,.4),0 10px 24px rgba(0,0,0,.32);
  --shadow-md:0 2px 6px rgba(0,0,0,.45),0 16px 36px rgba(0,0,0,.42);
  --shadow-lg:0 26px 70px rgba(0,0,0,.65);
  --code:#1a1c17;--overlay:rgba(0,0,0,.58);
}
*{box-sizing:border-box;scrollbar-width:thin;scrollbar-color:var(--line-strong) transparent}
html,body{height:100%}
body{margin:0;display:flex;flex-direction:column;overflow:hidden;color:var(--ink);font:14px/1.6 var(--font);-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;
  background:radial-gradient(1100px 620px at 12% -12%,color-mix(in srgb,var(--card) 70%,transparent) 0%,transparent 62%),var(--bg)}
button,input,textarea,select{font:inherit;color:inherit}
button{cursor:pointer}
button:disabled{cursor:not-allowed;opacity:.45}
[hidden]{display:none!important}
:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.icon{flex:none;vertical-align:-3px}
.mono{font-family:var(--mono);font-variant-numeric:tabular-nums}
.link{padding:0;border:0;background:transparent;color:var(--accent);font:inherit;cursor:pointer}
.link:hover{text-decoration:underline}

.topbar{flex:none;height:56px;display:flex;align-items:center;gap:10px;padding:0 20px;border-bottom:1px solid var(--line);
  background:color-mix(in srgb,var(--bg) 84%,transparent);backdrop-filter:saturate(1.3) blur(14px);-webkit-backdrop-filter:saturate(1.3) blur(14px)}
.mark{flex:none;display:grid;place-items:center;width:28px;height:28px;border-radius:10px;color:var(--accent-fg);
  background:linear-gradient(160deg,var(--accent-hi),var(--accent));box-shadow:0 2px 8px color-mix(in srgb,var(--accent) 34%,transparent)}
.topbar h1{margin:0 6px 0 0;font-size:15px;font-weight:650;letter-spacing:.01em;white-space:nowrap}
.topbar .spacer{flex:1;min-width:0}
.pill{display:inline-flex;align-items:center;gap:6px;height:26px;padding:0 11px;border-radius:999px;border:1px solid var(--line);background:var(--card);font-size:12px;font-weight:550;white-space:nowrap;color:var(--muted);box-shadow:var(--shadow-xs)}
.pill.ok{color:var(--success);border-color:color-mix(in srgb,var(--success) 32%,transparent)}
.pill.ok::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor;box-shadow:0 0 0 3px color-mix(in srgb,var(--success) 18%,transparent)}
.pill.warn{color:var(--ask);border-color:color-mix(in srgb,var(--ask) 32%,transparent)}
.pill.demo{color:var(--accent);border-color:color-mix(in srgb,var(--accent) 34%,transparent)}
.icon-button{display:inline-flex;align-items:center;justify-content:center;width:34px;height:34px;padding:0;border:0;border-radius:11px;background:transparent;color:var(--muted);transition:background .12s,color .12s}
.icon-button:hover{background:var(--raised);color:var(--ink)}
.banner{flex:none;padding:9px 18px;background:var(--ask-soft);color:var(--ask);border-bottom:1px solid color-mix(in srgb,var(--ask) 28%,transparent);font-size:13px}
.banner button{margin-left:12px}
.viewtabs{flex:none;display:inline-flex;gap:2px;padding:3px;border:1px solid var(--line);border-radius:999px;background:var(--card);box-shadow:var(--shadow-xs)}
.viewtabs .on{display:inline-flex;align-items:center;height:28px;padding:0 13px;border-radius:999px;background:var(--accent);color:var(--accent-fg);font-size:12.5px;font-weight:600;white-space:nowrap;box-shadow:0 1px 2px color-mix(in srgb,var(--accent) 40%,transparent)}

.layout{flex:1;min-height:0;display:grid;grid-template-columns:272px minmax(0,1fr)}
@media (min-width:1181px){body.sheet-open #main{margin-right:600px}}

.sidebar{display:flex;flex-direction:column;min-height:0;overflow:hidden auto;padding:8px 12px 18px;background:var(--panel);border-right:1px solid var(--line)}
.side-head{display:flex;align-items:center;gap:8px;padding:12px 10px 8px;font-size:12px;font-weight:650;letter-spacing:.06em;color:var(--faint)}
.side-head .count{min-width:20px;height:20px;padding:0 6px;border-radius:999px;background:var(--ask-soft);color:var(--ask);font-size:12px;font-weight:650;line-height:20px;text-align:center}
.side-empty{margin:6px 10px;font-size:12px;color:var(--faint)}
.side-group h3{margin:12px 10px 3px;font-size:11.5px;font-weight:600;color:var(--faint)}
.side-group h3 b{font-weight:650;color:var(--muted)}
.side-closed{margin:12px 10px 0;font-size:12px;color:var(--muted)}
.side-closed>summary{cursor:pointer;list-style:none}
.side-closed>summary::-webkit-details-marker{display:none}
.irow{display:flex;align-items:center;gap:10px;width:100%;padding:8px 9px;border:0;border-radius:12px;background:transparent;color:var(--ink);text-align:left;transition:background .12s}
.irow:hover{background:var(--raised)}
.irow[aria-current="true"]{background:var(--card);box-shadow:var(--shadow-xs),inset 0 0 0 1px var(--line)}
.itext{flex:1;min-width:0;display:flex;flex-direction:column}
.itext .title{font-size:13px;line-height:19px;font-weight:550;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.itext .stage{font-size:12px;line-height:17px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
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
.vlogo{display:inline-block;flex:none;width:22px;height:22px;border-radius:8px;background:#fff}
.vlogo.lg{width:34px;height:34px;border-radius:12px}
.pick{margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}
.pick-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px;margin:0 0 8px;font-size:12.5px;font-weight:650;color:var(--ink)}
.pick-head span{font-weight:400;color:var(--muted)}
.vendors{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 8px}
.vendors button{position:relative;display:flex;align-items:center;gap:6px;height:36px;padding:0 11px 0 6px;border:1px solid var(--line);border-radius:12px;background:var(--bg);font-size:12.5px;color:var(--ink);transition:border-color .12s,background .12s}
.vendors button:hover{border-color:var(--line-strong)}
.vendors button.on{border-color:var(--accent);background:var(--accent-soft)}
.vendors button i{position:absolute;top:-3px;right:-3px;width:9px;height:9px;border-radius:50%;background:var(--fail);border:2px solid var(--card)}
.presets{display:grid;gap:6px}
.presets button{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:0 10px;padding:9px 12px;border:1px solid var(--line);border-radius:12px;background:var(--bg);text-align:left;transition:border-color .12s,background .12s}
.presets button:hover{border-color:var(--line-strong)}
.presets button.on{border-color:var(--accent);background:var(--accent-soft)}
.presets b{font-size:13.5px;color:var(--ink)}
.presets code{align-self:center;font:12px var(--mono);color:var(--muted)}
.presets span{grid-column:1/-1;font-size:12px;color:var(--muted)}

.main{display:flex;flex-direction:column;min-height:0;min-width:0}
.split{flex:1;min-height:0;min-width:0;display:grid;grid-template-columns:minmax(0,var(--chat,50%)) 12px minmax(0,1fr)}
.pane{min-width:0;min-height:0;display:flex;flex-direction:column;overflow:hidden}
.right{flex:1;min-height:0;min-width:0;display:flex;flex-direction:column}
.divider{position:relative;cursor:col-resize;touch-action:none;outline:none}
.divider::before{content:"";position:absolute;top:0;bottom:0;left:5px;width:1px;background:var(--line-strong);transition:background .12s,left .12s,width .12s}
.divider::after{content:"";position:absolute;left:50%;top:50%;width:4px;height:34px;margin:-17px 0 0 -2px;border-radius:2px;background:var(--line-strong);transition:background .12s}
.divider:hover::before,.divider:focus-visible::before,.divider.drag::before{background:var(--accent)}
.divider:hover::after,.divider.drag::after{background:var(--accent)}

.flow{flex:1;min-height:0;overflow:auto;padding:22px 26px 40px;
  background-image:radial-gradient(var(--line-strong) 1px,transparent 1.3px);background-size:22px 22px;background-position:-1px -1px}
.flow-head{display:flex;align-items:flex-start;gap:16px;max-width:960px;margin:0 auto 20px}
.flow-head h2{margin:0 0 4px;font-size:19px;font-weight:650;letter-spacing:.01em}
.flow-head p{margin:0;max-width:44rem;font-size:13px;line-height:1.65;color:var(--muted)}
.flow-head.stay{position:sticky;top:-22px;z-index:6;align-items:center;margin-top:-22px;padding:22px 0 12px}
.flow-head.stay::before{content:'';position:absolute;inset:0 -26px;z-index:-1;background:linear-gradient(var(--bg) 76%,color-mix(in srgb,var(--bg) 0%,transparent))}
.flow-help{margin:0 auto 20px;max-width:44rem;font-size:13px;line-height:1.65;color:var(--muted)}
.flow-tools{flex:none;display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:flex-end}
.flow-tools .ghost{margin-left:0}
.selinfo{max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:12.5px;color:var(--muted)}
.ghost{flex:none;margin-left:auto;display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 13px;border:1px dashed var(--line-strong);border-radius:999px;background:transparent;color:var(--muted);font-size:12.5px;white-space:nowrap;transition:color .12s,border-color .12s,background .12s}
.ghost:hover{color:var(--accent);border-color:var(--accent);background:var(--accent-soft)}
.canvas-wrap{position:relative;margin:0 auto}
.canvas{position:relative;z-index:0;transform-origin:0 0}
.pipes{position:absolute;left:0;top:0;z-index:0;pointer-events:none;overflow:visible}
.pipe{fill:none;stroke:var(--pipe);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.pipe.live{stroke:color-mix(in srgb,var(--accent) 44%,transparent)}
.pipe.sel{stroke:var(--fail);stroke-width:3}
.pipe.new{stroke:var(--accent);stroke-dasharray:6 6}
.pipe.hit{stroke:transparent;stroke-width:18}
.editing .pipe.hit{pointer-events:stroke;cursor:pointer}
.pour{fill:none;stroke:var(--accent);stroke-width:2.5;stroke-linecap:round;stroke-dasharray:5 19;animation:pour 1s linear infinite}
@keyframes pour{to{stroke-dashoffset:-48}}
.port{fill:var(--bg);stroke:var(--pipe);stroke-width:2}
.port.live{stroke:var(--accent)}
.lane-band{position:absolute;left:0;right:0;z-index:0;border-radius:22px;background:color-mix(in srgb,var(--card) 46%,transparent);box-shadow:inset 0 0 0 1px var(--line)}
.lane-tag{position:absolute;left:16px;z-index:1;display:inline-flex;align-items:center;gap:7px;height:24px;padding:0 11px 0 3px;border:1px solid var(--line);border-radius:999px;background:var(--card);font:600 11.5px/1 var(--mono);color:var(--muted);white-space:nowrap;box-shadow:var(--shadow-xs)}
.lane-tag .no{display:grid;place-items:center;width:17px;height:17px;border-radius:50%;background:var(--accent-soft);color:var(--accent);font-size:10px}
.node{position:absolute;z-index:1;display:flex;flex-direction:column;width:236px;height:184px;box-sizing:border-box;padding:0;border:1px solid var(--line);border-radius:18px;background:var(--card);color:var(--ink);text-align:left;box-shadow:var(--shadow);cursor:pointer;user-select:none;transition:border-color .14s,box-shadow .14s}
.node:hover{border-color:var(--line-strong);box-shadow:var(--shadow-md)}
.node-body{display:flex;flex:1;flex-direction:column;gap:6px;min-height:0;overflow:hidden;padding:13px 13px 11px;border-radius:inherit}
.node[aria-current="true"],.node.sel{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft),var(--shadow-md)}
.node.dragging{z-index:5;box-shadow:0 18px 42px rgba(0,0,0,.3)}
.node.can-take{border-color:var(--success);box-shadow:0 0 0 3px color-mix(in srgb,var(--success) 24%,transparent)}
.node.outlet{border-style:dashed}
.node.outlet .node-foot .mono{flex:none}
.node.outlet .node-more{flex:0 1 auto;min-width:0}
.node-more .more-text{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.avatar.omark{display:flex;align-items:center;justify-content:center;background:var(--accent-soft);color:var(--accent)}
.libshelf .icon{margin-right:5px;vertical-align:-3px}
.mbody fieldset{margin:12px 0 0;padding:0;border:0}
.mbody legend{padding:0;margin-bottom:6px;font-size:12.5px;color:var(--muted)}
.tabbar{display:flex;gap:6px;margin:0 0 14px}
.tabbar .button{height:30px;padding:0 16px}
.tabbar .button.on{border-color:var(--accent);color:var(--accent);background:var(--accent-soft)}
.mbody .typechip{display:inline-flex;align-items:center;gap:6px;margin:0 6px 6px 0;padding:6px 12px;border:1px solid var(--line);border-radius:999px;background:var(--bg);cursor:pointer;font-size:13px;color:var(--ink)}
.mbody .typechip.on{border-color:var(--accent);background:var(--accent-soft)}
.mbody .typechip input{margin:0;accent-color:var(--accent)}
.mbody textarea.soul{display:block;width:100%;min-height:220px;margin-top:8px;padding:10px 12px;border:1px solid var(--input);border-radius:12px;background:var(--bg);color:var(--ink);font:12.5px/1.6 var(--mono);outline:none;resize:vertical}
.chip.type-pick{display:inline-flex;align-items:center;gap:6px;cursor:pointer}
.chip.type-pick select{border:0;background:transparent;color:inherit;font:inherit;font-weight:650;cursor:pointer;outline:none}
.outlet-link a{color:var(--accent);font-weight:650}
.node.no-take{border-color:var(--fail);box-shadow:0 0 0 3px color-mix(in srgb,var(--fail) 20%,transparent)}
@keyframes blink{0%,100%{opacity:.35}50%{opacity:1}}
.patrol{display:inline-flex;align-items:center;gap:5px;vertical-align:middle}
.patrol.on{color:var(--accent);font-weight:650}
.patrol.on i{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--accent);animation:blink 1.1s ease-in-out infinite}
.patrol.bad{color:var(--fail)}
.pipe.feed{stroke-dasharray:3 6}
.pipe.feed.live{stroke:color-mix(in srgb,var(--accent) 64%,transparent)}
.term{border:1px solid var(--line);border-radius:12px;overflow:hidden;background:#0e1312;--t-fg:#d9e7e2;--t-dim:#84978f;--t-accent:#4fd1b5;--t-fail:#f28b82}
.term-bar{display:flex;align-items:center;gap:6px;height:30px;padding:0 12px;border-bottom:1px solid rgba(255,255,255,.08);color:var(--t-dim);font-size:11.5px}
.term-bar i{width:10px;height:10px;border-radius:50%;background:rgba(255,255,255,.14)}
.term-bar .term-name{margin-left:6px}
.term-bar .term-model{margin-left:auto}
.term-body{height:264px;padding:10px 12px;overflow:auto;font:12px/1.6 var(--mono);color:var(--t-fg);white-space:pre-wrap;overflow-wrap:anywhere}
.term-body .tstage{color:var(--t-accent);font-weight:650}
.term-body .tthink{color:var(--t-dim)}
.term-body .tdone{color:var(--t-accent);font-weight:650;margin-top:4px}
.term-body .tfail{color:var(--t-fail)}
.term-body.busy::after{content:'▍';color:var(--t-accent);animation:blink 1.1s ease-in-out infinite}
ul.monitor-hist{list-style:none;margin:0;padding:0;font-size:12px;color:var(--muted)}
ul.monitor-hist li{padding:3px 0;border-bottom:1px dashed var(--input)}
.node-top{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.node-id{flex:1;min-width:70px;display:flex;flex-direction:column}
.node-name{font-size:15px;font-weight:650;line-height:20px}
.node-role{font-size:11.5px;line-height:16px;color:var(--muted)}
.node-state{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);white-space:nowrap}
.node-state i{width:8px;height:8px;border-radius:50%;background:var(--idle)}
.node.working .node-state{color:var(--working)}
.node.working .node-state i{width:11px;height:11px;background:transparent;border:1.5px solid var(--working);border-right-color:transparent;animation:spin .8s linear infinite}
.node.waiting .node-state{color:var(--accent)}
.node.waiting .node-state i{background:var(--accent)}
.node.ruled .node-state{color:var(--success)}
.node.ruled .node-state i{background:var(--success)}
.node.failed .node-state{color:var(--fail)}
.node.failed .node-state i{background:var(--fail)}
.node-thread{min-height:18px;font-size:12.5px;line-height:18px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.node-thumb{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:42px;font-size:13.5px;line-height:21px;color:var(--ink)}
.node-thumb b{font-weight:650}
.node-foot{display:flex;align-items:center;gap:8px;padding-top:8px;border-top:1px dashed var(--line);font-size:11.5px;color:var(--faint)}
.node-foot .mono{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.node-more{margin-left:auto;display:inline-flex;align-items:center;gap:3px;flex:none;color:var(--accent)}
.node.nokey{border-style:dashed;border-color:color-mix(in srgb,var(--ask) 46%,transparent)}
.node.nokey .node-state,.node.nokey .node-more{color:var(--ask)}
.node.nokey .node-state i{background:var(--ask)}
.nport{position:absolute;left:50%;z-index:2;display:none;width:16px;height:16px;box-sizing:border-box;margin-left:-8px;border-radius:50%;border:2px solid var(--pipe);background:var(--bg);cursor:crosshair}
.nport.out{bottom:-9px}
.nport.in{top:-9px}
.nport.hot{border-color:var(--accent);background:var(--accent-soft)}
.editing .nport{display:block}
.editing .node{cursor:grab;touch-action:none}
.editing .node.dragging{cursor:grabbing}
.editing .node-more{visibility:hidden}
.editing .node-foot{padding-top:6px}
.flow-empty{padding:60px 24px;text-align:center;color:var(--muted)}
.libshelf{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 14px}
.libshelf .button{height:30px;font-size:12.5px}
.libshelf .avatar{width:20px;height:20px;border-radius:7px}

.sheet{position:fixed;top:0;right:0;bottom:0;z-index:30;width:min(600px,100vw);display:flex;flex-direction:column;background:var(--panel);border-left:1px solid var(--line);box-shadow:-18px 0 48px rgba(0,0,0,.22);transform:translateX(102%);visibility:hidden;transition:transform .22s ease-out,visibility 0s linear .22s}
.sheet.open{transform:none;visibility:visible;transition:transform .22s ease-out}
.sheet-head{flex:none;display:flex;align-items:center;gap:10px;padding:12px 12px 12px 16px;border-bottom:1px solid var(--line);background:var(--bg)}
.sheet-head .who{flex:1;min-width:0;display:flex;align-items:center;gap:10px}
.sheet-head .name{font-size:15px;font-weight:650;line-height:20px}
.sheet-head .sub{font-size:12px;line-height:16px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tag{display:inline-block;margin-left:8px;padding:1px 8px;border:1px solid var(--line-strong);border-radius:999px;font:600 11px/16px var(--mono);color:var(--muted);vertical-align:1px}
.tag.warn{border-color:color-mix(in srgb,var(--ask) 40%,transparent);color:var(--ask)}
.sheet-body{flex:1;min-height:0;overflow:hidden auto;padding:14px 16px 28px}
.chat{flex:1;min-height:0;display:flex;flex-direction:column;background:color-mix(in srgb,var(--bg) 70%,var(--card))}
.chat-head{flex:none;display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:14px 20px 12px;border-bottom:1px solid var(--line)}
.chat-head h2{margin:0;font-size:15px;font-weight:650}
.chat-head .spacer{flex:1;min-width:0}
.chat-head .button{height:30px;padding:0 12px;font-size:12.5px}
.chat-log{flex:1;min-height:0;overflow:hidden auto;padding:20px 22px 12px;display:flex;flex-direction:column;gap:12px}
.chat-line{max-width:min(78%,42rem);padding:10px 14px;border-radius:18px;font-size:14px;line-height:1.62;white-space:pre-wrap;overflow-wrap:anywhere}
.chat-line.me{align-self:flex-end;color:var(--accent-fg);background:linear-gradient(170deg,var(--accent-hi),var(--accent));border-bottom-right-radius:6px;box-shadow:0 6px 18px color-mix(in srgb,var(--accent) 26%,transparent)}
.chat-line.bot{align-self:flex-start;background:var(--card);border:1px solid var(--line);border-bottom-left-radius:6px;box-shadow:var(--shadow-xs)}
.chat-line.bot.err{border-color:color-mix(in srgb,var(--fail) 55%,transparent);color:var(--fail)}
.chat-line .chat-acts{margin-top:8px;padding-top:8px;border-top:1px dashed var(--line);display:flex;flex-direction:column;gap:3px;white-space:normal}
.chat-line .chat-acts span{font-size:12px;color:var(--success)}
.chat-line .chat-acts span::before{content:'· ';font-weight:700}
.chat-hint{align-self:center;margin:auto 0;padding:10px 16px;border:1px dashed var(--line-strong);border-radius:999px;font-size:12.5px;color:var(--muted)}
.chat-input{flex:none;display:flex;gap:8px;align-items:flex-end;margin:0 18px 18px;padding:8px 8px 8px 10px;border:1px solid var(--line-strong);border-radius:22px;background:var(--card);box-shadow:var(--shadow);transition:border-color .14s,box-shadow .14s}
.chat-input:focus-within{border-color:var(--accent);box-shadow:0 0 0 4px var(--accent-soft),var(--shadow)}
.chat-input textarea{flex:1;min-width:0;min-height:40px;max-height:140px;resize:none;padding:9px 8px;border:0;border-radius:12px;background:transparent;color:var(--ink);font:14px/1.55 inherit;outline:none}
.chat-input .button{height:38px;padding:0 18px;border-radius:14px}
.chat-demo{flex:none;margin:0 18px 18px;padding:14px 20px;border:1px dashed var(--line-strong);border-radius:18px;background:var(--card);color:var(--muted);font-size:13px;text-align:center}
.pull{margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}
.pull-head{display:flex;align-items:baseline;justify-content:space-between;gap:10px;font-size:12.5px;color:var(--muted)}
.pull-head b{color:var(--ink);font-weight:650}
.pull-meta{margin-top:6px;font-size:12px;color:var(--muted);overflow-wrap:anywhere}
.pull-counts{display:flex;flex-wrap:wrap;gap:4px 12px;margin-top:8px;font-size:12px;color:var(--muted)}
.pull-counts b{color:var(--ink);font-variant-numeric:tabular-nums}
.auto{margin:0 0 14px;padding:12px 13px;border:1px solid var(--line);border-radius:14px;background:var(--card)}
.auto .aline{font-size:13px;font-weight:650}
.auto .ameta{margin-top:2px;font-size:12px;line-height:1.5;color:var(--muted)}
.auto .arow{display:flex;align-items:center;gap:6px;margin-top:8px;flex-wrap:wrap}
.auto .button{height:26px;padding:0 9px;font-size:12px}
.auto select{height:26px;padding:0 6px;border:1px solid var(--input);border-radius:8px;background:var(--bg);color:var(--ink);font-size:12px}
.thread{margin-bottom:14px;border:1px solid var(--line);border-radius:16px;background:var(--card);overflow:hidden;box-shadow:var(--shadow-xs)}
.thread-head{display:flex;align-items:center;gap:8px;padding:9px 12px;border-bottom:1px solid var(--line);background:var(--raised)}
.thread-link{flex:1;min-width:0;display:flex;align-items:center;gap:8px;padding:0;border:0;background:transparent;color:var(--ink);text-align:left}
.thread-link:hover .t{color:var(--accent)}
.thread-link .t{font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.thread-link .mono{font-size:12px;color:var(--muted)}
.thread-body{padding:10px 12px 12px}
.tindex{margin:0 0 12px;border:1px solid var(--line);border-radius:16px;background:var(--card);overflow:hidden;box-shadow:var(--shadow-xs)}
.tihead{display:flex;align-items:center;gap:8px;width:100%;padding:9px 12px;border:0;background:var(--raised);color:var(--ink);font:inherit;font-size:13px;font-weight:650;text-align:left;cursor:pointer}
.tihead .tikey{font-weight:500;color:var(--muted)}
.tihead .chev{margin-left:auto;color:var(--faint);transition:transform .15s}
.tihead[aria-expanded="true"] .chev{transform:rotate(180deg)}
.trows{display:flex;flex-direction:column}
.trow{display:flex;align-items:center;gap:8px;min-height:36px;padding:6px 12px;border:0;border-top:1px solid var(--line);background:transparent;color:var(--ink);font:inherit;text-align:left;cursor:pointer}
.trow:hover{background:var(--raised)}
.trow.on{background:var(--raised);box-shadow:inset 3px 0 0 var(--accent)}
.trow .t{flex:1;min-width:0;font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.trow .mono{font-size:12px;color:var(--muted)}
.trow.on .mono{color:var(--accent)}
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
.say-text pre{margin:6px 0;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--code);overflow:auto}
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
.notice{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0;padding:8px 11px;border:1px solid color-mix(in srgb,var(--ask) 30%,var(--line));border-radius:12px;background:var(--ask-soft);color:var(--ask);font-size:12.5px;line-height:1.55}
.notice span{flex:1;min-width:160px;color:var(--ink)}
.notice.done{border-color:var(--line);background:var(--raised);color:var(--muted)}
.shots{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.shots img{display:block;width:84px;max-height:120px;object-fit:cover;border-radius:9px;border:1px solid var(--line);cursor:zoom-in}
.empty{padding:44px 16px;text-align:center;color:var(--muted);font-size:13px;line-height:1.6}
.empty h2{margin:0 0 6px;font-size:16px;color:var(--ink);font-weight:650}
.composer{flex:none;display:flex;align-items:flex-end;gap:8px;padding:10px 12px;border-top:1px solid var(--line);background:var(--bg)}
.composer textarea{flex:1;min-width:0;min-height:36px;max-height:160px;padding:8px 11px;border:1px solid var(--input);border-radius:12px;background:var(--card);color:var(--ink);resize:none;outline:none;transition:border-color .12s,box-shadow .12s}
.composer textarea:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.composer .button{flex:none}

.page{flex:1;min-height:0;overflow:hidden auto;padding:24px 26px 56px;background:color-mix(in srgb,var(--bg) 70%,var(--card))}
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
.button{display:inline-flex;align-items:center;gap:6px;height:34px;padding:0 14px;border:1px solid var(--line-strong);border-radius:10px;background:var(--card);color:var(--ink);font-size:13px;font-weight:550;white-space:nowrap;box-shadow:var(--shadow-xs);transition:background .12s,border-color .12s,box-shadow .12s,transform .08s}
.button:hover{background:var(--raised)}
.button:active{transform:translateY(.5px)}
.button.primary{background:linear-gradient(170deg,var(--accent-hi),var(--accent));border-color:transparent;color:var(--accent-fg);box-shadow:0 1px 2px color-mix(in srgb,var(--accent) 34%,transparent),0 6px 14px color-mix(in srgb,var(--accent) 20%,transparent)}
.button.primary:hover{background:linear-gradient(170deg,var(--accent-hi),var(--accent));filter:brightness(1.06)}
.button.danger{color:var(--fail);border-color:color-mix(in srgb,var(--fail) 34%,transparent)}
.button.on{background:var(--accent-soft);border-color:color-mix(in srgb,var(--accent) 46%,transparent);color:var(--accent)}
.sec{margin-bottom:14px;padding:15px 17px 17px;border:1px solid var(--line);border-radius:18px;background:var(--card);box-shadow:var(--shadow-xs)}
.sec h2{display:flex;align-items:baseline;gap:8px;margin:0 0 10px;font-size:12px;font-weight:650;letter-spacing:.05em;color:var(--muted)}
.sec h2 .r{margin-left:auto}
.card{border:1px solid var(--line);border-radius:14px;background:var(--card);margin-bottom:10px;overflow:hidden}
.prose{font-size:14px;line-height:1.7;white-space:pre-wrap}
.meta{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:8px;font-size:12px;color:var(--muted)}
.meta b{font-weight:550;color:var(--ink)}
.note{margin:8px 0 0;font-size:12px;color:var(--faint)}
.reports{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px}
.report{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:14px;padding:12px 14px;background:var(--bg)}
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
.draft{border:1px solid var(--line);border-radius:14px;padding:12px 14px;background:var(--bg)}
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
.cform textarea{flex:1;min-height:36px;padding:8px 11px;border:1px solid var(--input);border-radius:12px;background:var(--bg);color:var(--ink);resize:vertical;outline:none;transition:border-color .12s,box-shadow .12s}
.cform textarea:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}

.overlay{position:fixed;inset:0;z-index:40;display:grid;place-items:center;padding:24px;background:var(--overlay);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px)}
.modal{display:flex;flex-direction:column;width:min(580px,100%);max-height:min(80vh,760px);border:1px solid var(--line-strong);border-radius:22px;background:var(--card);box-shadow:var(--shadow-lg);overflow:hidden}
.modal header{display:flex;align-items:center;gap:10px;padding:13px 12px 13px 20px;border-bottom:1px solid var(--line)}
.modal header h2{flex:1;margin:0;font-size:15px;font-weight:650}
.mbody{padding:18px 20px 20px;overflow:hidden auto;font-size:13px;line-height:1.65}
.mbody dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:8px 16px;margin:0 0 14px}
.mbody dt{color:var(--muted)}
.mbody dd{margin:0;overflow-wrap:anywhere}
.mbody pre{margin:0;padding:14px;border:1px solid var(--line);border-radius:12px;background:var(--bg);white-space:pre-wrap;font:14px/1.65 var(--font)}
.mbody p{margin:0 0 10px}
.mbody .text{width:100%;padding:9px 11px;border:1px solid var(--input);border-radius:11px;background:var(--bg);color:var(--ink);outline:none;transition:border-color .12s,box-shadow .12s}
.mbody .text:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.mbody .kresult{margin:8px 0 0;font-size:12.5px;color:var(--muted)}
.mbody .kresult.with-logo{display:flex;align-items:center;gap:8px}
.mbody .kresult.good{color:var(--success)}
.mbody .kresult.bad{color:var(--fail)}
.mbody .macts{display:flex;gap:8px;justify-content:flex-end;margin-top:16px}
.mbody .field{display:block;margin-top:12px;font-size:12.5px;color:var(--muted)}
.mbody .field .text{display:block;margin-top:4px;font-size:13.5px;color:var(--ink)}
.mbody .field .fieldrow{display:flex;gap:8px;margin-top:4px}
.mbody .field .fieldrow .text{flex:1;min-width:0;margin-top:0}
.mbody .field .fieldrow .button{flex:none;height:38px}
.dirpath{margin:0 0 8px;padding:8px 10px;border:1px solid var(--line);border-radius:10px;background:var(--bg);font-size:12.5px;overflow-wrap:anywhere}
.dirs{display:flex;flex-direction:column;gap:2px;max-height:300px;overflow:auto;margin:0 0 4px}
.dirrow{display:flex;align-items:center;gap:8px;width:100%;padding:8px 10px;border:0;border-radius:10px;background:transparent;color:var(--ink);text-align:left}
.dirrow:hover{background:var(--raised)}
.dirrow .icon{margin-left:auto;color:var(--faint)}
.mbody select.text{height:38px}
.mbody .roles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin-top:12px}
.mbody .role{display:flex;flex-direction:column;gap:2px;padding:10px 12px;border:1px solid var(--line);border-radius:14px;background:var(--bg);cursor:pointer;transition:border-color .12s,background .12s}
.mbody .role.on{border-color:var(--accent);background:var(--accent-soft)}
.mbody .role input{margin:0 0 4px;accent-color:var(--accent)}
.mbody .role b{font-size:13.5px;color:var(--ink)}
.mbody .role span{font-size:12px;line-height:1.5;color:var(--muted)}
.lightbox{display:flex;flex-direction:column;align-items:center;gap:8px;max-width:100%}
.lightbox img{display:block;max-width:100%;max-height:calc(100vh - 96px);border-radius:12px;background:#000}
.lightbox span{color:#fff;font-size:13px}
.toast{position:fixed;left:50%;bottom:96px;z-index:45;transform:translateX(-50%);max-width:min(560px,92vw);padding:10px 16px;border-radius:999px;background:var(--ink);color:var(--bg);font-size:13px;box-shadow:var(--shadow-lg)}
.toast.error{background:var(--fail);color:#fff}
.tour-scrim{position:fixed;inset:0;z-index:50}
.tour-spot{position:fixed;z-index:50;pointer-events:none;border-radius:16px;box-shadow:0 0 0 200vmax rgba(10,12,16,.62);border:1px solid var(--accent);transition:all .22s ease-out}
.tour-card{position:fixed;z-index:51;width:min(380px,86vw);padding:16px 18px;border:1px solid var(--line-strong);border-radius:18px;background:var(--card);box-shadow:var(--shadow-lg);font-size:13px;line-height:1.6}
.tour-card h3{margin:0 0 6px;font-size:14px;font-weight:650}
.tour-card .tstep{font:600 11px var(--mono);color:var(--accent)}
.tour-card p{margin:0 0 10px;color:var(--muted)}
.tour-card .macts{margin:0;justify-content:flex-end}

#side-toggle{display:none}
#scrim{display:none}
@media (max-width:900px){
  .layout{grid-template-columns:minmax(0,1fr)}
  .sidebar{position:fixed;top:57px;left:0;bottom:0;z-index:20;width:min(300px,86vw);box-shadow:12px 0 40px rgba(0,0,0,.25);transform:translateX(-105%);visibility:hidden;transition:transform .2s ease-out,visibility 0s linear .2s}
  .sidebar.open{transform:none;visibility:visible;transition:transform .2s ease-out}
  #side-toggle{display:inline-flex}
  #scrim.show{display:block;position:fixed;top:57px;left:0;right:0;bottom:0;z-index:15;background:var(--overlay)}
  .flow{padding:18px 16px 36px}
  .flow-head{flex-direction:column;gap:10px}
  .flow-head.stay{top:-18px;margin-top:-18px;padding-top:18px}
  .flow-head.stay::before{left:-16px;right:-16px}
  .ghost{margin-left:0}
  .flow-tools{justify-content:flex-start}
  .node-foot .mono{display:none}
  .page{padding:16px 16px 40px}
  .topbar{padding:0 14px}
  .sec{padding:13px 14px 15px}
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
  <div class="viewtabs" aria-label="主聊天和流程图并排"><span id="view-both" class="on">并排</span></div>
  <span id="source" class="pill">连接中</span>
  <span id="ready" class="pill" hidden></span>
  <span id="notes" class="pill warn" role="status" hidden></span>
  <span class="spacer"></span>
  <button id="home" type="button" class="icon-button" data-act="home" aria-label="回到流程首页" title="回到流程首页（Home 键）"><svg class="icon" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 7.8L8 2.5l5.5 5.3"/><path d="M4 7v6.2h8V7"/><path d="M6.6 13.2V9.6h2.8v3.6"/></svg></button>
  <button id="tour" type="button" class="ghost" data-act="tour" title="新手引导：遮罩带你把每一块都认一遍">初次使用</button>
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
  send:'<path d="M1.8 8.1L14.2 2.2l-3.4 11.6-3.2-4.3z"/><path d="M7.6 9.5l6.6-7.3"/>',
  git:'<path d="M5 5v6.2"/><path d="M5 9.5c4 0 4.5-1.2 6-1.2"/><circle cx="5" cy="3.2" r="1.7"/><circle cx="5" cy="12.8" r="1.7"/><circle cx="13" cy="10.6" r="1.7"/>',
  file:'<path d="M4 1.8h5.2L13 5.6v8.6H4z"/><path d="M9 1.8v4h4"/>',
  check:'<path d="M3.5 8.5l3 3 6-7"/>',x:'<path d="M4 4l8 8M12 4l-8 8"/>',
  alert:'<path d="M8 2.5l6 11H2z"/><path d="M8 6.5v3M8 11.5v.4"/>',
  sun:'<path d="M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6z"/><path d="M8 1.5V3M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M12.6 3.4l-1 1M4.4 11.6l-1 1"/>',
  moon:'<path d="M13 9.5A5.5 5.5 0 1 1 6.5 3a4.5 4.5 0 0 0 6.5 6.5z"/>',
  auto:'<circle cx="8" cy="8" r="5.5"/><path d="M8 2.5a5.5 5.5 0 0 1 0 11z" fill="currentColor"/>',
  down:'<path d="M4 6l4 4 4-4"/>',right:'<path d="M6 3.5l4.5 4.5L6 12.5"/>',plus:'<path d="M8 3.5v9M3.5 8h9"/>',
  gear:'<circle cx="8" cy="8" r="2.2"/><path d="M8 1.8v1.7M8 12.5v1.7M1.8 8h1.7M12.5 8h1.7M3.6 3.6l1.2 1.2M11.2 11.2l1.2 1.2M12.4 3.6l-1.2 1.2M4.8 11.2l-1.2 1.2"/>',
  retry:'<path d="M13 8a5 5 0 1 1-1.5-3.6"/><path d="M13 2.5v3h-3"/>',
  menu:'<path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11"/>',
  home:'<path d="M2.5 7.8L8 2.5l5.5 5.3"/><path d="M4 7v6.2h8V7"/><path d="M6.6 13.2V9.6h2.8v3.6"/>',
  eye:'<path d="M1.5 8s2.4-4.2 6.5-4.2S14.5 8 14.5 8s-2.4 4.2-6.5 4.2S1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/>'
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
const TYPE_LABEL={debug:'排障',consultation:'使用咨询',requirement:'需求'};
const ROLE={intake:'采集 · 分发',locator:'定位',judge:'裁定',fixer:'修复',outlet:'出口'};
const PUSH_NAME={feedback:'反馈群摘要',report:'研发群报告',webhook:'群消息',gitlab:'GitLab MR',spec:'spec.md'};
const OUTLET={webhook:{name:'群消息',icon:'send',text:'把给同事的回复推到群里'},gitlab:{name:'GitLab MR',icon:'git',text:'把修复提交成一个合并请求'},spec:{name:'spec.md',icon:'file',text:'把需求说明写成本机的一个文件'}};
const STATE={working:'正在回复',waiting:'等裁定',ruled:'已裁定',idle:'空闲',failed:'上一轮没完成'};
const LANES=[['intake','采集 · 分发'],['locator','定位'],['judge','裁定'],['fixer','修复'],['outlet','出口']];
const RANK={intake:0,locator:1,judge:2,fixer:3,outlet:4};
const CARD_W=236,CARD_H=184,GAP_X=28,GAP_Y=58,LANE_TOP=18,LANE_PAD=14,PAD_X=16,PAD_B=24;
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({"&":'&amp;',"<":'&lt;',">":'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $=(sel,root=document)=>root.querySelector(sel);
const POST={method:'POST',headers:{'Content-Type':'application/json'},body:'{}'};
const api=async(url,options)=>{const o=options||{};const r=await fetch(url,Object.assign({cache:'no-store'},o,{headers:Object.assign({'X-HLJ-Panel':'1'},o.headers||{})}));const data=await r.json().catch(()=>({ok:false,error:'面板返回了读不懂的内容'}));if(!r.ok&&data.ok===undefined)data.ok=false;return data;};
function SPAN(s){if(s==null||s<0)return'';s=Math.floor(s);if(s<60)return s+' 秒';if(s<3600){const m=Math.floor(s/60),r=s%60;return m+' 分'+(r?' '+r+' 秒':'');}return Math.floor(s/3600)+' 小时'+Math.floor((s%3600)/60)+' 分';}
const sic=(status,spin)=>'<span class="sic '+esc(status)+(spin?' live':'')+'"><svg viewBox="0 0 16 16" aria-hidden="true">'+(SIC[status]||SIC.planned)+'</svg></span>';
const isDemo=()=>!!(S.source&&S.source.kind==='demo');
const plain=s=>String(s??'').replace(/\*\*([^*]+)\*\*/g,'$1').replace(/`([^`]+)`/g,'$1').replace(/^#{1,6}\s+/gm,'').replace(/\[([^\]]+)\]\(https?:\/\/[^)\s]+\)/g,'$1').replace(/\s+/g,' ').trim();
const short=name=>{const m=String(name||'').match(/(\d+(?:\.\d+)?)\s*$/);return m?m[1]:String(name||'').slice(0,2);};
const EVERY=m=>m%60===0?(m/60)+' 小时':m+' 分钟';

const S={bots:[],pick:null,items:[],counts:{},ready:null,source:null,serverNow:null,loading:true,failures:0,pauseUntil:0,busy:false,monitor:null,
  view:'flow',split:50,mainBuilt:false,item:null,itemData:null,sheet:null,sheetAuto:null,sheetScroll:0,dialogs:{},dialogAt:{},dialogBusy:{},
  open:new Set(),comment:'',drafts:{},keyBot:null,settings:null,add:null,sideClosed:false,flowSig:'',itemSig:'',sideSig:'',sheetSig:'',mainKey:'',
  thread:{},threadIndex:{},
  flow:{version:0,nodes:[],edges:[]},flowLib:[],editing:false,sel:null,gesture:null,suppressClick:false,flowSaving:0};

function botById(id){return S.bots.find(b=>b.id===id)||null;}
function nameOf(id){const b=botById(id);if(b)return b.name;const o=outletOf(id);return o?'出口「'+(OUTLET[o.outlet]||{name:id}).name+'」':(id==='flow'?'流程':String(id||''));}
function sane(text){const s=String(text||'');return /^<｜/.test(s.trim()) ? '（这条输出没有按约定的格式来，原始内容已略去。）' : s;}
function words(b){const name=nameOf(b.who),text=sane(String(b.text||''));return b.role==='request'&&name&&text.startsWith(name)?text.slice(name.length).replace(/^[\s，,：:]+/,''):text;}
function avatar(bot,cls){return '<span class="avatar'+(cls?' '+cls:'')+(bot?'':' none')+'">'+(bot?'<img src="'+esc(bot.avatar_src||'')+'" alt="" title="'+esc(bot.name)+'">':'')+'</span>';}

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

function outletOf(id){const n=flowNode(id);return n&&n.role==='outlet'?n:null;}
function outletCard(id){
  const n=outletOf(id),meta=OUTLET[n.outlet]||{name:id,text:'',icon:'file'},info=((S.flowOutlets||[]).find(o=>o.id===id))||{};
  return {id,role:'outlet',outlet:n.outlet,name:meta.name,text:meta.text,icon:meta.icon,types:n.types||info.types||[],configured:info.configured,detail:info.detail||'',has_key:null,status:'idle',model:'',purpose:''};
}
function cardOf(id){return botById(id)||(outletOf(id)?outletCard(id):null);}
function thumb(b){
  const d=S.dialogs[b.id],th=d&&d.threads&&d.threads[0];
  if(!th)return esc(b.status==='working'?'正在回复…':(b.purpose||'还没有派活'));
  const said=(th.blocks||[]).filter(x=>x.type==='message'),last=said[said.length-1];
  if(!last)return '在 #'+esc(th.item)+' 里干活';
  return '<b>'+esc(nameOf(last.who))+'</b>：'+esc(plain(words(last)));
}
function nodeState(b){const st=STATE[b.status]?b.status:'idle';if(st==='idle'&&b.has_key===false)return {cls:'nokey',label:'缺密钥'};return {cls:st,label:STATE[st]};}
function takesOf(b){const n=flowNode(b.id),said=(n&&Array.isArray(n.types)&&n.types)||(Array.isArray(b.types)&&b.types)||[];return said.length&&said.length<Object.keys(TYPE_LABEL).length?said:[];}
function nodeHtml(b,pos){
  if(b.role==='outlet')return outletHtml(b,pos);
  const takes=takesOf(b);
  const d=S.dialogs[b.id],th=d&&d.threads&&d.threads[0],state=nodeState(b),nokey=b.has_key===false,id=esc(b.id);
  const where=th?'<span class="mono">#'+esc(th.item)+'</span> '+esc(th.title):(b.place?'<span class="mono">'+esc(b.place)+'</span> 正在回复':'');
  return '<button type="button" class="node '+state.cls+(S.sel==='node:'+b.id?' sel':'')+'" data-bot="'+id+'" style="left:'+pos.x+'px;top:'+pos.y+'px" aria-current="'+(S.sheet===b.id)+'"'+(nokey&&!S.editing?' title="点一下，配置密钥"':'')+'>'+
    '<span class="node-body"><span class="node-top">'+avatar(b,'')+'<span class="node-id"><span class="node-name">'+esc(b.name)+'</span><span class="node-role">'+esc(ROLE[b.role]||b.role)+(takes.length?' · 只接'+esc(takes.map(t=>TYPE_LABEL[t]||t).join('、')):'')+'</span></span><span class="node-state"><i></i>'+esc(state.label)+'</span></span>'+
    '<span class="node-thread">'+where+'</span><span class="node-thumb">'+thumb(b)+'</span>'+
    '<span class="node-foot"><span class="mono">'+esc(b.model)+'</span><span class="node-more">'+(nokey?'配置密钥':'看对话')+icon('right')+'</span></span></span>'+
    '<span class="nport in" data-port="in" data-bot="'+id+'" aria-hidden="true" title="线从这里进来"></span><span class="nport out" data-port="out" data-bot="'+id+'" aria-hidden="true" title="按住拖到另一张卡片，连一条线"></span></button>';
}
function outletHtml(b,pos){
  const id=esc(b.id),missing=b.configured===false,state=missing?{cls:'nokey',label:'没配置'}:{cls:'done',label:'已配置'},needs=esc(b.detail||'配置');
  return '<button type="button" class="node outlet '+state.cls+(S.sel==='node:'+b.id?' sel':'')+'" data-bot="'+id+'" data-outlet="'+esc(b.outlet)+'" style="left:'+pos.x+'px;top:'+pos.y+'px" aria-current="false" title="'+(missing?'还缺'+needs+'。':'')+'点一下，改这个出口的设置">'+
    '<span class="node-body"><span class="node-top"><span class="avatar omark">'+icon(b.icon)+'</span><span class="node-id"><span class="node-name">'+esc(b.name)+'</span><span class="node-role">出口</span></span><span class="node-state"><i></i>'+esc(state.label)+'</span></span>'+
    '<span class="node-thread"></span><span class="node-thumb">'+esc(b.text)+'</span>'+
    '<span class="node-foot"><span class="mono">接：'+esc((b.types||[]).map(t=>TYPE_LABEL[t]||t).join('、')||'全部')+'</span><span class="node-more"><span class="more-text">'+(missing?needs:'设置')+'</span>'+icon('right')+'</span></span></span>'+
    '<span class="nport in" data-port="in" data-bot="'+id+'" aria-hidden="true" title="线从这里进来"></span><span class="nport out" data-port="out" data-bot="'+id+'" aria-hidden="true"></span></button>';
}
function watchHtml(pos){
  if(!pos)return '';
  const m=S.monitor||{},last=m.last||{},groups=m.groups||[],fresh=(last.new||[]).length,made=(last.made||[]).length,pace=(m.rhythm||{}).every||m.interval||20;
  const state=m.running?{cls:'working',label:'巡检中'}:m.paused?{cls:'idle',label:'已暂停'}:last.error?{cls:'failed',label:'上一轮失败'}:groups.length?{cls:'idle',label:'盯着 '+groups.length+' 个群'}:{cls:'nokey',label:'没配群'};
  const line=m.running
    ?'<span class="patrol on"><i></i>巡检中… '+esc(String(m.stage||''))+'</span>'
    :last.error?'<span class="patrol bad">上一轮巡检失败：'+esc(String(last.error))+'</span>'
    :last.at?'上次巡检 '+esc(String(last.at))+' · 新消息 '+fresh+' · 交给采集 '+made+' 条'
    :(groups.length?'每 '+esc(String(pace))+' 分钟看一遍聊天列表':'巡检停用：没配监控的群');
  const names=groups.length?'<b>盯着</b>：'+esc(groups.join('、')):'还没有配置要盯的群。';
  return '<button type="button" class="node watch '+state.cls+'" data-act="monitor" data-watch="monitor" style="left:'+pos.x+'px;top:'+pos.y+'px" aria-current="false" title="巡检：定时读反馈群的聊天列表，新消息交给采集'+(m.next?'；下一轮 '+esc(String(m.next)):'')+'">'+
    '<span class="node-body"><span class="node-top"><span class="avatar omark">'+icon('eye')+'</span><span class="node-id"><span class="node-name">巡检</span><span class="node-role">盯反馈群</span></span><span class="node-state"><i></i>'+esc(state.label)+'</span></span>'+
    '<span class="node-thread">'+line+'</span><span class="node-thumb">'+names+'</span>'+
    '<span class="node-foot"><span class="mono">'+(m.paused?'定时已暂停':'每 '+esc(String(pace))+' 分钟')+'</span><span class="node-more">打开监控'+icon('right')+'</span></span></span></button>';
}
function layout(flow,room){
  const nodes=flow.nodes.filter(n=>cardOf(n.id));
  const up={},down={};nodes.forEach(n=>{up[n.id]=[];down[n.id]=[];});
  flow.edges.forEach(e=>{if(up[e.from]&&down[e.to]){down[e.from].push(e.to);up[e.to].push(e.from);}});
  const depth={},open={};
  const level=id=>{if(depth[id]!=null)return depth[id];if(open[id])return 0;open[id]=1;depth[id]=up[id].reduce((m,p)=>Math.max(m,level(p)+1),0);open[id]=0;return depth[id];};
  nodes.forEach(n=>level(n.id));
  const bandOf={};LANES.forEach(l=>bandOf[l[0]]={role:l[0],label:l[1],rows:{},ids:[]});
  const part=n=>bandOf[(cardOf(n.id)||{}).role||n.role]||bandOf.locator;
  nodes.forEach(n=>part(n).ids.push(n.id));
  LANES.forEach(l=>{const band=bandOf[l[0]];band.floor=Math.min(...band.ids.filter(id=>up[id].length||down[id].length).map(id=>depth[id]),...band.ids.map(()=>Infinity));});
  nodes.forEach(n=>{const band=part(n),d=band.ids.some(id=>up[id].length||down[id].length)?Math.max(depth[n.id],band.floor):depth[n.id];(band.rows[d]=band.rows[d]||[]).push(n.id);});
  const bands=LANES.map(l=>bandOf[l[0]]).filter(b=>b.ids.length||b===bandOf.intake);
  bands.forEach((b,i)=>b.no=String(i+1));
  const cols=Math.max(1,...bands.map(b=>Math.max(0,...Object.keys(b.rows).map(k=>b.rows[k].length))));
  const span=PAD_X*2+cols*CARD_W+(cols-1)*GAP_X;
  const left=Math.max(PAD_X,Math.round((Math.max(room,span)-span)/2)+PAD_X);
  const pos={},rects=[];
  const free=(x,y)=>!rects.some(r=>x<r.x+CARD_W+GAP_X/2&&x+CARD_W+GAP_X/2>r.x&&y<r.y+CARD_H+GAP_Y/2&&y+CARD_H+GAP_Y/2>r.y);
  nodes.slice().sort((a,b)=>(b.y!=null)-(a.y!=null)).forEach(n=>{if(n.x!=null&&n.y!=null){pos[n.id]={x:n.x,y:n.y,placed:true};rects.push({x:n.x,y:n.y});}});
  let y=LANE_TOP;
  bands.forEach(band=>{
    const top=y,rows=Object.keys(band.rows).map(Number).sort((a,b)=>a-b);
    band.top=top;const n=Math.max(rows.length,band===bandOf.intake?1:0);band.height=LANE_PAD*2+n*CARD_H+(n-1)*GAP_Y;y+=band.height+GAP_Y;
    rows.forEach((d,i)=>band.rows[d].forEach((id,c)=>{
      if(pos[id])return;
      let x=Math.round(left+(cols-band.rows[d].length)*(CARD_W+GAP_X)/2+c*(CARD_W+GAP_X)),yy=top+LANE_PAD+i*(CARD_H+GAP_Y);
      for(let guard=0;guard<400&&!free(x,yy);guard++){if(free(x+CARD_W+GAP_X,yy))x+=CARD_W+GAP_X;else if(free(x,yy+CARD_H+GAP_Y))yy+=CARD_H+GAP_Y;else x+=CARD_W+GAP_X;}
      pos[id]={x,y:yy};rects.push({x,y:yy});
    }));
  });
  const first=bandOf.intake.ids.length?Math.min(...Object.keys(bandOf.intake.rows).map(Number)):0;
  const row=(bandOf.intake.rows[first]||[]).slice().sort((a,b)=>pos[a].x-pos[b].x);
  let px=row.length?pos[row[0]].x-CARD_W-GAP_X:left,py=row.length?pos[row[0]].y:bandOf.intake.top+LANE_PAD;
  if(px<PAD_X||!free(px,py))px=row.length?pos[row[row.length-1]].x+CARD_W+GAP_X:left+CARD_W+GAP_X;
  for(let guard=0;guard<400&&!free(px,py);guard++){if(free(px+CARD_W+GAP_X,py))px+=CARD_W+GAP_X;else if(free(px,py+CARD_H+GAP_Y))py+=CARD_H+GAP_Y;else px+=CARD_W+GAP_X;}
  pos.monitor={x:px,y:py};rects.push({x:px,y:py});
  const w=Math.ceil(Math.max(room,span,...rects.map(r=>r.x+CARD_W+PAD_X))),h=Math.ceil(Math.max(y-GAP_Y,...rects.map(r=>r.y+CARD_H))+PAD_B);
  return {pos,bands,w,h,feed:(row.length&&px>=pos[row[row.length-1]].x+CARD_W?row[row.length-1]:row[0])||''};
}
function selTools(){
  if(!S.sel)return '';
  const kind=S.sel.slice(0,S.sel.indexOf(':')),id=S.sel.slice(kind.length+1);
  if(kind==='node'){
    const b=cardOf(id);
    return '<span class="selinfo">已选：'+esc(b?b.name:id)+'</span><button type="button" class="button" data-act="edit-settings">设置</button><button type="button" class="button danger" data-act="edit-drop">从流程里拿掉</button>';
  }
  const ends=id.split('>'),from=cardOf(ends[0]),to=cardOf(ends[1]);
  return '<span class="selinfo">已选：'+esc(from?from.name:nameOf(ends[0]))+' → '+esc(to?to.name:nameOf(ends[1]))+'</span><button type="button" class="button danger" data-act="edit-cut">删除这条线</button>';
}
function wave(x1,y1,x2,y2){
  const dx=x2-x1,dy=y2-y1,turns=Math.max(1.5,Math.abs(dy)/44),amp=Math.min(9,Math.max(4,Math.abs(dx)*0.05)),N=90;
  let d='M'+x1.toFixed(1)+' '+y1.toFixed(1);
  for(let i=1;i<=N;i++){const t=i/N,e=t*t*(3-2*t);d+=' L'+(x1+dx*e+Math.sin(t*Math.PI*2*turns)*amp*Math.sin(t*Math.PI)).toFixed(1)+' '+(y1+dy*t).toFixed(1);}
  return d;
}
function pipeLive(a,b){const A=botById(a),B=botById(b);return !!((A&&A.status==='working')||(B&&B.status==='working'));}
function cardRects(){
  const c=$('#canvas'),out={};if(!c)return out;
  c.querySelectorAll('.node').forEach(el=>{out[el.dataset.bot||el.dataset.watch]={x:el.offsetLeft,y:el.offsetTop,w:el.offsetWidth,h:el.offsetHeight};});
  return out;
}
function flowScale(){const c=$('#canvas');return c?(Number(c.dataset.scale)||1):1;}
function pipePath(r,a,b){
  const p={x:r[a].x+r[a].w/2,y:r[a].y+r[a].h},q={x:r[b].x+r[b].w/2,y:r[b].y};
  if(q.y-p.y>=CARD_H/3)return {d:wave(p.x,p.y,q.x,q.y),p,q};
  const k=Math.max(40,Math.abs(q.x-p.x)*0.45);
  return {d:'M'+p.x.toFixed(1)+' '+p.y.toFixed(1)+' C'+p.x.toFixed(1)+' '+(p.y+k).toFixed(1)+' '+q.x.toFixed(1)+' '+(q.y-k).toFixed(1)+' '+q.x.toFixed(1)+' '+q.y.toFixed(1),p,q};
}
function drawPipes(){
  const stage=$('#canvas'),svg=$('#pipes');if(!stage||!svg)return;
  const w=stage.offsetWidth,h=stage.offsetHeight,r=cardRects();
  svg.setAttribute('width',w);svg.setAttribute('height',h);svg.setAttribute('viewBox','0 0 '+w+' '+h);
  let out='';
  for(const e of S.flow.edges){
    if(!r[e.from]||!r[e.to])continue;
    const line=pipePath(r,e.from,e.to),live=pipeLive(e.from,e.to),sel=S.editing&&S.sel==='edge:'+e.from+'>'+e.to;
    const ports=S.editing?'':'<circle class="port'+(live?' live':'')+'" cx="'+line.p.x.toFixed(1)+'" cy="'+line.p.y.toFixed(1)+'" r="3.5"/><circle class="port'+(live?' live':'')+'" cx="'+line.q.x.toFixed(1)+'" cy="'+line.q.y.toFixed(1)+'" r="3.5"/>';
    out+='<path class="pipe'+(live?' live':'')+(sel?' sel':'')+'" d="'+line.d+'"/>'+ports;
    if(S.editing)out+='<path class="pipe hit" data-edge="'+esc(e.from+'>'+e.to)+'" d="'+line.d+'"/>';
    else if(live)out+='<path class="pour" d="'+line.d+'"/>';
  }
  const fed=S.flowFeed,on=S.monitor&&S.monitor.running;
  if(!S.editing&&fed&&r.monitor&&r[fed]){
    const a=r.monitor,b=r[fed];let d='',tip=null;
    if(b.x>=a.x+a.w){const y=a.y+a.h/2,k=b.x-a.x-a.w;d='M'+(a.x+a.w).toFixed(1)+' '+y.toFixed(1)+' C'+(a.x+a.w+k/2).toFixed(1)+' '+y.toFixed(1)+' '+(b.x-k/2).toFixed(1)+' '+y.toFixed(1)+' '+b.x.toFixed(1)+' '+y.toFixed(1);tip={x:b.x,y};}
    else if(b.x+b.w<=a.x){const y=a.y+a.h/2,k=a.x-b.x-b.w;d='M'+a.x.toFixed(1)+' '+y.toFixed(1)+' C'+(a.x-k/2).toFixed(1)+' '+y.toFixed(1)+' '+(b.x+b.w+k/2).toFixed(1)+' '+y.toFixed(1)+' '+(b.x+b.w).toFixed(1)+' '+y.toFixed(1);tip={x:b.x+b.w,y};}
    else{const line=pipePath(r,'monitor',fed);d=line.d;tip=line.q;}
    out+='<path class="pipe feed'+(on?' live':'')+'" d="'+d+'"/><circle class="port'+(on?' live':'')+'" cx="'+tip.x.toFixed(1)+'" cy="'+tip.y.toFixed(1)+'" r="3.5"/>'+(on?'<path class="pour" d="'+d+'"/>':'');
  }
  const g=S.gesture;
  if(g&&g.kind==='wire'&&r[g.from]){
    const p={x:r[g.from].x+r[g.from].w/2,y:r[g.from].y+r[g.from].h},k=Math.max(30,Math.abs(g.x-p.x)*0.45);
    out+='<path class="pipe new" d="M'+p.x.toFixed(1)+' '+p.y.toFixed(1)+' C'+p.x.toFixed(1)+' '+(p.y+k).toFixed(1)+' '+g.x.toFixed(1)+' '+(g.y-k).toFixed(1)+' '+g.x.toFixed(1)+' '+g.y.toFixed(1)+'"/><circle class="port live" cx="'+g.x.toFixed(1)+'" cy="'+g.y.toFixed(1)+'" r="4"/>';
  }
  svg.innerHTML=out;
}
function watchKey(){const m=S.monitor||{},last=m.last||{};return [m.running?1:0,m.paused?1:0,m.stage||'',m.interval||0,(m.groups||[]).join(','),last.at||'',last.error||'',(last.new||[]).length,(last.made||[]).length,m.next||'',(m.rhythm||{}).every||0,(m.rhythm||{}).rule||''];}
function renderFlow(force){
  const flow=$('#flow');if(!flow)return;
  if(S.gesture&&!force)return;
  const key=JSON.stringify([S.loading,S.editing,S.sel,S.sheet,S.flow,S.bots.map(b=>[b.id,b.status,b.place,b.name,b.model,b.purpose,b.has_key]),S.bots.map(b=>thumb(b)),watchKey()]);
  if(!force&&key===S.flowSig)return;S.flowSig=key;
  const style=getComputedStyle(flow),room=Math.max(0,flow.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight));
  const plan=layout(S.flow,room),cards=S.flow.nodes.filter(n=>cardOf(n.id));
  const head=S.editing
    ?'<div class="flow-head stay"><div><h2>编辑流程</h2></div><div class="flow-tools">'+selTools()+'<button type="button" class="ghost" data-act="add-bot">'+icon('plus')+'加节点</button><button type="button" class="button primary" data-act="edit-done">完成</button></div></div>'
    :'<div class="flow-head"><div><h2>流程</h2></div><div class="flow-tools">'+(isDemo()?'':'<button type="button" class="ghost" data-act="edit-start">编辑流程</button>')+'<button type="button" class="ghost" data-act="add-bot">'+icon('plus')+'加一个 bot</button></div></div>';
  S.flowFeed=plan.feed||'';
  const scale=cards.length?Math.max(0.5,Math.min(1,room/plan.w)):1;
  const canvas=cards.length
    ?'<div class="canvas-wrap" style="width:'+Math.round(plan.w*scale)+'px;height:'+Math.round(plan.h*scale)+'px"><div class="canvas'+(S.editing?' editing':'')+'" id="canvas" data-scale="'+scale.toFixed(4)+'" style="width:'+plan.w+'px;height:'+plan.h+'px;transform:scale('+scale.toFixed(4)+')"><svg class="pipes" id="pipes" aria-hidden="true"></svg>'+
      plan.bands.map(b=>'<div class="lane-band" data-lane="'+b.label+'" style="top:'+b.top+'px;height:'+b.height+'px"></div><div class="lane-tag" data-lane="'+b.label+'" style="top:'+(b.top-11)+'px"><span class="no">'+b.no+'</span>'+b.label+'</div>').join('')+
      cards.map(n=>nodeHtml(cardOf(n.id),plan.pos[n.id])).join('')+watchHtml(cards.length?plan.pos.monitor:null)+'</div></div>'
    :'';
  flow.innerHTML=head+(canvas||'<div class="flow-empty">'+(S.loading?'正在读取…':'流程图上还没有 bot。点「加一个 bot」放一个上去。')+'</div>');
  drawPipes();
}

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
    if(b.ask_state==='open')return '';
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
function threadPick(threads,kept){
  if(kept!=null&&threads.some(t=>String(t.item)===String(kept)))return kept;
  const cur=threads.find(t=>t.group==='working')||threads.find(t=>t.group==='needs_you')||threads[0];
  return cur?cur.item:null;
}
function threadRowHtml(t,on){
  return '<button type="button" class="trow'+(on?' on':'')+'" role="tab" aria-selected="'+on+'" data-thread="'+esc(t.item)+'">'+sic(t.status,t.group==='working')+'<span class="mono">#'+esc(t.item)+'</span><span class="t">'+esc(t.title)+'</span><span class="chip '+esc(t.group)+'">'+esc(t.reason||t.label)+'</span></button>';
}
function threadIndexHtml(threads,picked,open){
  const chosen=threads.find(t=>String(t.item)===String(picked))||threads[0];
  return '<div class="tindex"><button type="button" class="tihead" data-thread-index="1" aria-expanded="'+open+'"><span>对话</span><span class="mono tikey">'+threads.length+' 个事项，各占一段</span><span class="chev">'+icon('down')+'</span></button>'+
    (open?'<div class="trows">'+threads.map(t=>threadRowHtml(t,String(t.item)===String(picked))).join('')+'</div>':'<div class="tinow">'+threadRowHtml(chosen,true)+'</div>')+'</div>';
}
function renderSheet(force){
  const el=$('#sheet');
  document.body.classList.toggle('sheet-open',!!S.sheet);
  if(!S.sheet){el.classList.remove('open');el.innerHTML='';S.sheetSig='';$('#scrim').classList.remove('show');return;}
  const bot=botById(S.sheet)||{},d=S.dialogs[S.sheet];
  const autos=(S.sheetAuto&&S.sheetAuto.home&&S.sheetAuto.home.automations)||[];
  const threads=d&&d.threads?d.threads:[];
  const picked=threadPick(threads,S.thread[S.sheet]);S.thread[S.sheet]=picked;
  const listed=threads.length>1,wide=S.threadIndex[S.sheet]!==false;
  const shown=listed?threads.filter(t=>String(t.item)===String(picked)):threads;
  const key=JSON.stringify([S.sheet,d&&d.threads,autos,[...S.open],bot.model,bot.name,bot.purpose,picked,wide]);
  if(!force&&key===S.sheetSig)return;S.sheetSig=key;
  const open=[...el.querySelectorAll('details[open][data-key]')].map(x=>x.dataset.key);
  const typing=keepTyping(el);
  el.innerHTML='<header class="sheet-head"><button type="button" class="icon-button" data-act="close-sheet" aria-label="关闭">'+icon('x')+'</button><div class="who">'+avatar(bot,'')+'<div style="min-width:0"><div class="name">'+esc(bot.name)+'<span class="tag">'+esc(ROLE[bot.role]||bot.role)+'</span></div><div class="sub">'+esc(bot.model)+' · '+esc(bot.purpose)+'</div></div></div><button type="button" class="icon-button" data-act="settings" aria-label="这个 bot 的设置">'+icon('gear')+'</button></header>'+
    '<div class="sheet-body" id="sheet-body">'+autos.map(autoHtml).join('')+(d?'':'<div class="empty"><p>正在读取…</p></div>')+
    (listed?threadIndexHtml(threads,picked,wide):'')+
    (shown.length?shown.map(threadHtml).join(''):(d?'<div class="empty"><h2>它还没有和别的 bot 说过话</h2></div>':''))+'</div>'+
    '<div class="composer"><textarea id="say-text" rows="1" maxlength="4000" aria-label="跟 '+esc(bot.name)+' 说的话">'+esc(S.drafts[S.sheet]||'')+'</textarea><button type="button" class="button primary" data-act="say">发送</button></div>';
  el.querySelectorAll('details[data-key]').forEach(x=>{if(open.includes(x.dataset.key))x.open=true;});
  const body=$('#sheet-body');if(body)body.scrollTop=S.sheetScroll||0;
  restoreTyping(el,typing);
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
function openSheet(id){if(!botById(id))return;S.sheet=id;S.sheetAuto=null;S.sheetScroll=0;S.sheetSig='';S.threadIndex[id]=true;closePanes();renderSheet(true);renderFlow(false);refreshDialogue(id,true);refreshAuto(id);}
function closeSheet(){S.sheet=null;S.sheetAuto=null;S.sheetSig='';renderSheet(true);renderFlow(false);}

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
const missingHtml=ms=>'<ul>'+(ms||[]).map(m=>'<li><b>'+esc(m.kind||'其他')+'</b>：'+esc(m.what||'')+(m.how?'（'+esc(m.how)+'）':'')+'</li>').join('')+'</ul>';
function reportHtml(r){
  const p=r.report||{},conf=typeof p.confidence==='number'?p.confidence:null;
  return '<div class="report"><header>'+avatar(botById(r.bot)||null,'sm')+'<span class="n">'+esc(r.name)+'</span><span class="s"><span class="chip '+esc(r.state==='done'?'done':r.state==='failed'?'failed':r.state==='running'?'working':'waiting')+'">'+esc(r.reason||LINK_LABEL[r.state]||r.state)+'</span></span></header>'+
    (r.state==='done'?'<dl><dt>类别</dt><dd>'+esc(p.category||'—')+'</dd><dt>根因</dt><dd>'+esc(p.root_cause||'—')+'</dd><dt>位置</dt><dd>'+esc(p.location||'—')+'</dd><dt>证据</dt><dd>'+(p.evidence&&p.evidence.length?'<ul>'+p.evidence.map(esc).map(x=>'<li>'+x+'</li>').join('')+'</ul>':'—')+'</dd>'+(p.gaps&&p.gaps.length?'<dt>没查到的</dt><dd>'+esc(p.gaps.join('；'))+'</dd>':'')+(p.missing&&p.missing.length?'<dt>缺口</dt><dd>'+missingHtml(p.missing)+'</dd>':'')+'</dl>'+
      (conf!==null?'<div class="bar" title="置信度 '+conf+'"><i style="--v:'+Math.round(conf*100)+'%"></i></div><p class="note">置信度 '+conf+'</p>':''):'')+
    '<div class="go"><button type="button" class="button" data-bot="'+esc(r.bot)+'">看它的对话</button></div></div>';
}
function renderItem(){
  const page=$('#item-page'),d=S.itemData;if(!page)return;
  if(!d){page.innerHTML='<div class="empty"><p>正在读取这件事…</p></div>';return;}
  const key=JSON.stringify([d.status,d.version,d.task_type,d.reports,d.judge,d.verdict,d.fixer,d.fix,d.outlets,d.asks,d.pushes,d.timeline,d.comments,d.drafts]);
  if(key===S.itemSig)return;S.itemSig=key;
  const sec=(title,inner,right,cls)=>'<section class="sec'+(cls?' '+cls:'')+'"><h2>'+title+(right?'<span class="r">'+right+'</span>':'')+'</h2>'+inner+'</section>';
  const ask=d.asks.find(a=>a.kind==='push_confirm');
  const judgeChip=d.judge?esc(d.judge.reason||(ask?'已裁定':LINK_LABEL[d.judge.state]||d.judge.state)):'';
  const failed=d.reports.some(r=>r.state==='failed')||(d.judge&&d.judge.state==='failed');
  const typing=keepTyping(page);
  const typeChip=d.delivered||d.group==='closed'||isDemo()?'<span class="chip planned" title="'+(d.delivered?'已经有东西送出去了，类型不能再改。':'')+'">'+esc(d.task_label||TYPE_LABEL[d.task_type]||d.task_type||'排障')+'</span>':'<label class="chip planned type-pick" title="改了类型，流程按新的类型接着走">类型 <select id="item-type" aria-label="事项类型">'+Object.keys(TYPE_LABEL).map(t=>'<option value="'+t+'"'+(t===d.task_type?' selected':'')+'>'+TYPE_LABEL[t]+'</option>').join('')+'</select></label>';
  const shots=d.screenshots.length?'<div class="shots">'+d.screenshots.map(u=>'<img src="'+esc(u)+'" alt="截图" data-zoom>').join('')+'</div>':'';
  page.innerHTML='<div class="page-head">'+sic(d.status,d.group==='working')+'<span class="num">#'+d.number+'</span><h2>'+esc(d.title)+'</h2><span class="chip '+esc(d.status)+'">'+esc(d.status_label)+'</span>'+typeChip+
    '<div class="acts">'+(failed&&d.group!=='closed'&&!isDemo()?'<button type="button" class="button primary" data-act="retry-item">'+icon('retry')+'重试失败的环节</button>':'')+(d.group!=='closed'?'<button type="button" class="button" data-act="done">'+icon('check')+'完成</button><button type="button" class="button danger" data-act="cancel">取消事项</button>':'')+'<button type="button" class="button" data-act="back">返回流程</button></div></div>'+
    sec('提问', '<p class="prose">'+esc(d.description||'（没有更多描述）')+'</p><div class="meta">'+(d.group_name?'<span>群 <b>'+esc(d.group_name)+'</b></span>':'')+(d.reporter?'<span>提问者 <b>'+esc(d.reporter)+'</b></span>':'')+(d.happened_at?'<span>时间 <b>'+esc(d.happened_at)+'</b></span>':'')+'</div>'+shots+(d.done_means?'<p class="note">完成的标准：'+esc(d.done_means)+'</p>':'')+(d.seen?'<details class="note"><summary class="link">'+esc(nameOf(d.owner_bot_id)||'采集')+' 在截图里看到的</summary><p class="prose" style="margin-top:6px">'+esc(d.seen)+'</p></details>':''))+
    sec('定位报告', d.reports.length?'<div class="reports">'+d.reports.map(reportHtml).join('')+'</div>':'<p class="note" style="margin:0">'+(d.status==='planned'?'还没有派发。':'定位 bot 还没有接手。')+'</p>')+
    sec('裁定', d.judge?'<div class="card" style="margin:0"><div style="padding:12px 14px"><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">'+avatar(botById(d.judge.bot)||null,'sm')+'<b>'+esc(d.judge.name)+'</b><span class="chip '+esc(d.judge.state==='done'?'done':d.judge.state==='failed'?'failed':ask?'waiting':'working')+'">'+judgeChip+'</span><span style="flex:1"></span><button type="button" class="button" data-bot="'+esc(d.judge.bot)+'">看它的对话</button></div>'+(d.verdict?'<p class="prose" style="margin-top:10px">'+esc(d.verdict.summary||'')+'</p>'+(d.verdict.insufficient?'<p class="note"><b>资料不足</b>：还缺下面这些</p>'+missingHtml(d.verdict.missing):'')+(d.verdict.chosen&&d.verdict.chosen.length?'<p class="note">采信：'+esc(d.verdict.chosen.map(c=>nameOf(c)).join('、'))+'</p>':'')+(d.verdict.reasoning?'<p class="note">依据：'+esc(d.verdict.reasoning)+'</p>':'')+(typeof d.verdict.confidence==='number'?'<p class="note">置信度 '+esc(d.verdict.confidence)+'</p>':''):'')+'</div></div>':'')+
    (d.fixer?sec('修复',fixHtml(d)):'')+
    sec('稿子与推送', d.drafts.feedback||d.drafts.report?'<div class="drafts"><div class="draft"><div class="dh">反馈群摘要<span class="chip planned">回给提问的同事</span></div><pre>'+esc(d.drafts.feedback)+'</pre></div><div class="draft"><div class="dh">研发群报告<span class="chip planned">带证据的精简版</span></div><pre>'+esc(d.drafts.report)+'</pre></div></div>'+(d.drafts.errors.length?'<ul class="errors">'+d.drafts.errors.map(e=>'<li>'+esc(e)+'</li>').join('')+'</ul>':'')+
      '<div class="pushes">'+(d.pushes.length?d.pushes.map(p=>'<span class="chip '+(p.status==='sent'?'done':p.status==='failed'?'failed':p.status==='skipped'?'canceled':'waiting')+'">'+esc(PUSH_NAME[p.target]||p.target)+'：'+esc({draft:'待确认',approved:'发送中',sent:'已发送',failed:'发送失败',skipped:'没有推送'}[p.status]||p.status)+'</span>').join(''):'')+
      (ask&&!isDemo()?'<button type="button" class="button primary" data-immediate data-choice="0" data-ask="'+esc(ask.id)+'">'+esc((ask.options||[])[0]||'推送')+'</button><button type="button" class="button" data-immediate data-choice="1" data-ask="'+esc(ask.id)+'">'+esc((ask.options||[])[1]||'不推送')+'</button>':'')+'</div>':(d.verdict?'<p class="note" style="margin:0">稿子还没有写好。</p>':''))+
    (d.outlets&&d.outlets.length?sec('出口',outletRows(d)):'')+
    sec('经过', d.timeline.length?'<ol class="timeline">'+d.timeline.map(e=>'<li><b>'+esc(e.who)+'</b>'+(/^[：:]/.test(e.line.slice(e.who.length).trim())?'':' ')+esc(e.line.startsWith(e.who)?e.line.slice(e.who.length).trim():e.line)+'<span class="when">'+esc(e.clock)+'</span></li>').join('')+'</ol>':'<p class="note" style="margin:0">还没有记录。</p>')+
    sec('评论', d.comments.map(c=>'<div class="comment"><b>'+esc(c.who)+' · '+esc(c.clock)+'</b>'+esc(c.text)+'</div>').join('')+'<div class="cform"><textarea id="comment-text" rows="2" maxlength="2000" aria-label="评论">'+esc(S.comment)+'</textarea><button type="button" class="button" data-act="comment">评论</button></div>');
  restoreTyping(page,typing);
}
function renderMain(){
  const main=$('#main'),key=S.view==='item'?'item:'+S.item:'flow';
  document.body.dataset.view=S.view;
  if(!S.mainBuilt){
    S.mainBuilt=true;
    main.innerHTML='<div class="split" id="split"><section class="pane pane-chat" id="pane-chat" aria-label="主聊天"><div class="chat" id="chat">'+chatHtml()+'</div></section>'+
      '<div class="divider" id="divider" role="separator" aria-orientation="vertical" tabindex="0" aria-label="拖动调整主聊天和流程图的宽度"></div>'+
      '<section class="pane pane-flow" id="pane-flow" aria-label="流程图"><div class="right" id="right"></div></section></div>';
    chat.sig='';loadChat();
  }
  if(key!==S.mainKey){
    S.mainKey=key;S.itemSig='';S.flowSig='';
    $('#right').innerHTML=S.view==='item'?'<div class="page"><div class="inner" id="item-page"></div></div>':'<div class="flow" id="flow"></div>';
  }
  if(S.view==='item')renderItem();else renderFlow();
  renderChat();
}

function closePanes(){$('#sidebar').classList.remove('open');if(!S.sheet)$('#scrim').classList.remove('show');$('#side-toggle').setAttribute('aria-expanded','false');}
function togglePane(id,button){const open=!$('#'+id).classList.contains('open');closePanes();if(open){$('#'+id).classList.add('open');$('#scrim').classList.add('show');button.setAttribute('aria-expanded','true');}}
function openItem(n){S.view='item';S.item=n;S.itemData=null;closePanes();if(S.sheet)closeSheet();renderSide(true);renderMain();refreshItem();}
function backToFlow(){S.view='flow';S.item=null;S.itemData=null;renderSide(true);renderMain();}
async function refreshItem(){if(S.view!=='item'||!S.item)return;const d=await api('/api/items/'+S.item);if(d&&d.number){S.itemData=d;renderItem();}else{backToFlow();}}

let toastTimer=null;
function status(text,error){const el=$('#toast');if(!el)return;el.textContent=text||'';el.hidden=!text;el.classList.toggle('error',!!error);clearTimeout(toastTimer);if(text)toastTimer=setTimeout(()=>{el.hidden=true;},5000);}
async function answerAsk(id,choice,text){
  if(S.busy)return;S.busy=true;status('');
  try{const out=await api('/api/asks/'+encodeURIComponent(id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({choice,text})});if(!out.ok)throw new Error(out.error||'没有答上');S.itemSig='';S.sheetSig='';await refreshItem();for(const b of S.bots)refreshDialogue(b.id,true);}
  catch(e){status(e.message||'没有答上',true);}
  finally{S.busy=false;}
}
async function act(fn){
  try{const out=await fn();if(out&&out.ok===false)status(out.error||'操作没有生效',true);else status('');await refreshItem();for(const b of S.bots)refreshDialogue(b.id,true);}
  catch(e){status(e.message||'操作没有生效',true);}
}
async function doAct(name,el){
  if(name==='edit-start'){S.editing=true;S.sel=null;if(S.sheet)closeSheet();S.flowSig='';renderFlow();return;}
  if(name==='edit-done'){S.editing=false;S.sel=null;S.flowSig='';renderFlow();return;}
  if(name==='edit-settings'){if(S.sel&&S.sel.startsWith('node:'))showSettings(S.sel.slice(5));return;}
  if(name==='edit-cut'){cutSelection();return;}
  if(name==='edit-drop'){askDropNode();return;}
  if(name==='edit-drop-yes'){closeOverlay();await dropSelection();return;}
  if(name==='settings'||name==='edit-bot'){showSettings();return;}
  if(name==='monitor'){showMonitor();return;}
  if(name==='monitor-add'){await monitorAdd();return;}
  if(name==='monitor-del'){await monitorDel((el&&el.dataset.group)||'');return;}
  if(name==='monitor-pause'){await monitorPause(!(S.monitor&&S.monitor.paused));return;}
  if(name==='monitor-round'){await monitorRoundNow();return;}
  if(name==='say'){await sendSay();return;}
  if(name==='key-check'){await keyCheck();return;}
  if(name==='key-save'){await keySave();return;}
  if(name==='key-open'){if(S.settings)showKey(S.settings.id);return;}
  if(name==='settings-save'){await saveSettings();return;}
  if(name==='home'){goHome();return;}
  if(name==='chat-send'){await chatSend();return;}
  if(name==='chat-clear'){await chatClear();return;}
  if(name==='gitlab'){await showGitlab();return;}
  if(name==='gitlab-verify'){await gitlabVerify();return;}
  if(name==='gitlab-save'){await gitlabSave();return;}
  if(name==='gitlab-pull'){await gitlabPull();return;}
  if(name==='gitlab-browse'){await gitlabBrowse();return;}
  if(name==='gitlab-browse-back'){await showGitlab();return;}
  if(name==='gitlab-dir-here'){if(gitlab.draft&&gitlab.here)gitlab.draft.root=gitlab.here;await showGitlab();return;}
  if(name==='tour'){tourStart();return;}
  if(name==='tour-skip'){tourEnd('跳过了。随时点右上角「初次使用」再看。');return;}
  if(name==='tour-prev'){tourShow(tour.i-1);return;}
  if(name==='tour-next'){if(tour.i+1<TOUR.length)tourShow(tour.i+1);else tourEnd('完成了。开始接第一件事吧。');return;}
  if(name==='params-reset'){
    const d=(S.settings&&S.settings.defaults)||{},box=$('#set-extra');
    document.querySelectorAll('input[name="set-effort"]').forEach(r2=>{r2.checked=r2.value===String(d.reasoning_effort||'');if(r2.closest('.typechip'))r2.closest('.typechip').classList.toggle('on',r2.checked);});
    const think=$('#set-think');if(think)think.value=d.enable_thinking===true?'on':d.enable_thinking===false?'off':'';
    const mt=$('#set-maxtok');if(mt)mt.value=d.max_tokens!=null?String(d.max_tokens):'';
    const rest={};Object.keys(d).sort().forEach(k=>{if(k!=='reasoning_effort'&&k!=='enable_thinking'&&k!=='max_tokens')rest[k]=d[k];});
    if(box)box.value=JSON.stringify(rest,null,2);
    status('已按它这个角色的出厂参数填好，点保存才生效。');return;
  }
  if(name==='add-save'){await addBot();return;}
  if(name==='outlet-save'){await saveOutlet();return;}
  if(name==='outlet-check'){await outletKey(false);return;}
  if(name==='outlet-secret-save'){await outletKey(true);return;}
  if(name==='soul-save'){await saveSoul(false);return;}
  if(name==='soul-reset'){await saveSoul(true);return;}
  if(name==='close'){closeOverlay();return;}
  if(name==='add-bot'){showAddBot();return;}
  if(name==='close-sheet'){closeSheet();return;}
  if(name==='back'){backToFlow();return;}
  if(name==='retry'){S.failures=0;$('#banner').hidden=true;tick();return;}
  if(name==='comment'){const text=$('#comment-text').value.trim();if(!text){status('评论不能为空。',true);return;}S.comment='';await act(async()=>{const out=await api('/api/items/'+S.item+'/comment',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text})});if(out&&out.ok){S.itemSig='';}return out;});return;}
  if(name==='done'){await closeItem('done');return;}
  if(name==='cancel'){askCancel();return;}
  if(name==='cancel-yes'){closeOverlay();await closeItem('cancel');return;}
  if(name==='retry-item'){await act(async()=>{const out=await api('/api/items/'+S.item+'/retry',POST);if(out&&out.ok){S.itemSig='';status('已经重新派出去了。');}return out;});return;}
}
const chat={busy:false,hist:[],model:'',hasKey:null,sig:''};
function chatHtml(){
  return '<div class="chat-head"><h2>主聊天</h2><span id="chat-model" class="tag" hidden></span><span class="spacer"></span>' +
    '<button type="button" class="button" id="chat-clear" data-act="chat-clear">清空对话</button>' +
    '<button type="button" class="button" data-act="gitlab">GitLab 账号</button></div>' +
    '<div class="chat-log" id="chat-log" aria-live="polite"></div>' +
    '<div class="chat-input" id="chat-input"><textarea id="chat-text" rows="2" aria-label="对主聊天说"></textarea><button id="chat-send" type="button" class="button primary" data-act="chat-send">发送</button></div>' +
    '<div class="chat-demo" id="chat-demo" hidden>演示模式只用来查看</div>';
}
function chatLine(entry){
  const e=entry||{};
  if(e.role==='user')return '<div class="chat-line me">'+esc(e.text||'')+'</div>';
  const acts=Array.isArray(e.actions)&&e.actions.length?'<div class="chat-acts">'+e.actions.map(a=>'<span>'+esc(a)+'</span>').join('')+'</div>':'';
  return '<div class="chat-line bot'+(e.err?' err':'')+'">'+esc(e.text||'')+acts+'</div>';
}
function renderChat(){
  const log=$('#chat-log');if(!log)return;
  const demo=isDemo();
  const key=JSON.stringify([chat.hist,chat.busy,demo]);
  if(key!==chat.sig){
    chat.sig=key;
    log.innerHTML=chat.hist.length?chat.hist.map(chatLine).join(''):(demo?'<div class="chat-hint">演示模式只用来查看</div>':'');
    log.scrollTop=log.scrollHeight;
    const input=$('#chat-input');if(input)input.hidden=demo;
    const note=$('#chat-demo');if(note)note.hidden=!demo;
    const send=$('#chat-send');if(send)send.disabled=chat.busy||demo;
    const clear=$('#chat-clear');if(clear)clear.disabled=chat.busy||demo;
  }
  const tag=$('#chat-model');
  if(tag){
    const model=String(chat.model||''),missing=chat.hasKey===false;
    tag.hidden=!model&&!missing;
    tag.textContent=missing?(model?model+' · 缺密钥':'缺密钥'):model;
    tag.classList.toggle('warn',missing);
  }
}
async function loadChat(){
  try{
    const [info,hist]=await Promise.all([api('/api/assist'),api('/api/assist/history')]);
    chat.model=info&&info.ok?String(info.model||''):'';
    chat.hasKey=info&&info.ok?info.has_key!==false:null;
    chat.hist=hist&&hist.ok&&Array.isArray(hist.history)?hist.history:[];
  }catch(e){
    chat.hist=[{role:'assistant',text:(e&&e.message)||'连不上面板。',err:true}];
  }
  chat.sig='';renderChat();
}
async function chatSend(){
  const box=$('#chat-text'),text=String((box&&box.value)||'').trim();
  if(!text||chat.busy)return;
  if(isDemo()){status('演示模式只用来查看',true);return;}
  status('');if(box)box.value='';
  chat.hist.push({role:'user',text});
  chat.busy=true;renderChat();
  try{
    const out=await api('/api/assist',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text})});
    if(out&&out.ok){
      const reply=String(out.reply||'').trim();
      chat.hist.push({role:'assistant',text:reply||'（它没说话，但可能动了手。）',actions:Array.isArray(out.actions)?out.actions:[]});
    }else{
      chat.hist.push({role:'assistant',text:String((out&&out.error)||'主聊天没能答上来。'),err:true});
    }
  }catch(e){
    chat.hist.push({role:'assistant',text:(e&&e.message)||'连不上面板。',err:true});
  }finally{
    chat.busy=false;renderChat();
    await tick();
  }
}
async function chatClear(){
  if(chat.busy)return;
  if(isDemo()){status('演示模式只用来查看',true);return;}
  chat.busy=true;renderChat();
  try{
    const out=await api('/api/assist/clear',POST);
    if(!out||!out.ok)throw new Error((out&&out.error)||'没有清空');
    status('对话清空了。');
    await loadChat();
  }catch(e){status((e&&e.message)||'没有清空',true);}
  finally{chat.busy=false;renderChat();}
}
function setSplit(pct,save){
  const v=Math.max(28,Math.min(72,Number(pct)||50));
  S.split=v;document.documentElement.style.setProperty('--chat',v.toFixed(2)+'%');
  if(save===false)return;
  try{localStorage.setItem('hlj-split',String(Math.round(v)));}catch(_){ }
}
const gitlab={timer:null,busy:false,status:null,draft:null,here:''};
function gitlabRedact(text,token){
  const s=String(text||'');
  return token?s.split(token).join('（令牌已隐去）'):s;
}
function gitlabStatusHtml(st){
  const s=st||{};
  const token=s.has_token?'已配置'+(s.from_shell?'（也来自启动面板的终端）':''):'未配置';
  return '<dl><dt>地址</dt><dd class="mono">'+esc(s.host||s.default_host||'git.hunliji.com')+'</dd>'+
    '<dt>令牌</dt><dd id="gitlab-token-state">'+esc(token)+'</dd>'+
    '<dt>账号</dt><dd>'+esc(s.account||'（还没验证过）')+'</dd>'+
    '<dt>本地保存位置</dt><dd class="mono" id="gitlab-root-state">'+esc(s.repo_root||'')+'</dd>'+
    '<dt>已克隆仓库</dt><dd id="gitlab-repos">'+esc(String(s.repos==null?0:s.repos))+' 个</dd></dl>';
}
function gitlabResult(text,kind){const el=$('#gitlab-result');if(!el)return;el.className='kresult'+(kind?' '+kind:'');el.textContent=text;}
function stopPullPoll(){if(gitlab.timer){clearTimeout(gitlab.timer);gitlab.timer=null;}}
async function showGitlab(){
  stopPullPoll();
  if(isDemo()){
    $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="gitlab-title"><header><h2 id="gitlab-title">GitLab 账号</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody"><p style="margin:0">演示模式只用来查看</p></div></div>';
    $('#overlay').hidden=false;return;
  }
  const [st,pull]=await Promise.all([api('/api/gitlab/account'),api('/api/gitlab/pull')]);
  if(!st||!st.ok){status((st&&st.error)||'没有读到 GitLab 账号。',true);return;}
  gitlab.status=st;
  const defaultHost=st.default_host||'git.hunliji.com',shownHost=st.host||defaultHost;
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="gitlab-title"><header><h2 id="gitlab-title">GitLab 账号</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody">'+
    '<div id="gitlab-status">'+gitlabStatusHtml(st)+'</div>'+
    '<label class="field">令牌<input class="text" id="gitlab-token" type="password" autocomplete="off" spellcheck="false" maxlength="512"></label>'+
    '<div class="field">本地保存位置<div class="fieldrow"><input class="text mono" id="gitlab-root" type="text" autocomplete="off" spellcheck="false" maxlength="500" value="'+esc(st.repo_root||'')+'"><button type="button" class="button" data-act="gitlab-browse">浏览…</button></div></div>'+
    '<p class="kresult" id="gitlab-result" role="status" aria-live="polite"></p>'+
    '<div class="macts"><button type="button" class="button" data-act="gitlab-verify">验证</button><button type="button" class="button primary" data-act="gitlab-save">保存</button><button type="button" class="button" data-act="gitlab-pull">拉取全部仓库</button></div>'+
    '<div class="pull" id="gitlab-pull" hidden></div>'+
    '</div></div>';
  $('#overlay').hidden=false;
  if(gitlab.draft){const t=$('#gitlab-token'),r=$('#gitlab-root');if(t)t.value=gitlab.draft.token||'';if(r&&gitlab.draft.root)r.value=gitlab.draft.root;gitlab.draft=null;}
  const box=$('#gitlab-token');if(box)box.focus();
  if(pull&&pull.ok&&pull.running){pullHtml(pull);gitlab.timer=setTimeout(pollPull,2000);}
}
function gitlabForm(){
  const tokenBox=$('#gitlab-token'),rootBox=$('#gitlab-root');
  const token=String((tokenBox&&tokenBox.value)||'').trim();
  const root=String((rootBox&&rootBox.value)||'').trim();
  const saved=String((gitlab.status&&gitlab.status.repo_root)||'').trim();
  const body={};
  if(token)body.token=token;
  if(root&&root!==saved)body.root=root;
  return {body,token,root,tokenBox,rootBox};
}
async function gitlabVerify(){
  if(gitlab.busy)return;
  const form=gitlabForm();
  if(!form.token&&!(gitlab.status&&gitlab.status.has_token)){gitlabResult('先粘贴令牌，再验证。','bad');return;}
  gitlab.busy=true;gitlabResult('正在验证…','');
  try{
    const asked={verify_only:true};if(form.token)asked.token=form.token;
    const out=await api('/api/gitlab/account',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(asked)});
    if(out&&out.ok){
      const who=String(out.username||'').trim();
      gitlabResult(gitlabRedact('可用'+(who?'：'+who:'')+(out.message?'。'+out.message:'')+'。',form.token),'good');
    }else{
      gitlabResult(gitlabRedact('不能用：'+String((out&&(out.error||out.message))||'没有验证成')+'。',form.token),'bad');
    }
  }catch(e){gitlabResult(gitlabRedact('没能验证：'+((e&&e.message)||'')+'。',form.token),'bad');}
  finally{gitlab.busy=false;if(form.tokenBox)form.tokenBox.value='';}
}
async function gitlabSave(){
  if(gitlab.busy)return;
  const form=gitlabForm();
  if(!form.token&&!form.body.root){gitlabResult('填了令牌或改了本地保存位置，才能保存。','bad');return;}
  gitlab.busy=true;gitlabResult('正在保存…','');
  try{
    const out=await api('/api/gitlab/account',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.assign({},form.body))});
    if(!out||!out.ok)throw new Error(String((out&&(out.error||out.message))||'没有保存成功'));
    gitlab.status=out;
    const statusBox=$('#gitlab-status'),rootBox=$('#gitlab-root');
    if(statusBox)statusBox.innerHTML=gitlabStatusHtml(out);
    if(rootBox)rootBox.value=String(out.repo_root||'');
    gitlabResult(gitlabRedact(String(out.message||'已保存。'),form.token),'good');
  }catch(e){gitlabResult(gitlabRedact((e&&e.message)||'没有保存成功',form.token),'bad');}
  finally{gitlab.busy=false;if(form.tokenBox)form.tokenBox.value='';}
}
async function gitlabPull(){
  if(gitlab.busy)return;
  gitlab.busy=true;
  try{
    const out=await api('/api/gitlab/pull',POST);
    if(!out||!out.ok)throw new Error(String((out&&out.error)||'没有开始拉取'));
    gitlabResult('开始拉取全部仓库…','');
    await pollPull();
  }catch(e){gitlabResult((e&&e.message)||'没有开始拉取','bad');}
  finally{gitlab.busy=false;}
}
function pullHtml(st){
  const box=$('#gitlab-pull');if(!box)return;
  const s=st||{},total=Number(s.total)||0,done=Number(s.done)||0;
  const pct=total?Math.max(0,Math.min(100,Math.round(done/total*100))):0;
  const title=s.running?'正在拉取':(s.error?'拉取出错':(s.ended_at?'上次拉取':'还没有拉取'));
  const counts=[['已克隆',s.cloned],['已更新',s.updated],['已是最新',s.current_count],['跳过',s.skipped],['失败',s.failed]];
  box.hidden=false;
  box.innerHTML='<div class="pull-head"><b>'+esc(title)+'</b><span>'+esc(String(done))+' / '+esc(String(total))+'</span></div>'+
    '<div class="bar"><i style="--v:'+pct+'%"></i></div>'+
    (s.current?'<div class="pull-meta">当前仓库：<span class="mono">'+esc(s.current)+'</span></div>':'')+
    '<div class="pull-counts">'+counts.map(c=>'<span>'+esc(c[0])+' <b>'+esc(String(Number(c[1])||0))+'</b></span>').join('')+'</div>'+
    (s.error?'<p class="kresult bad">'+esc(s.error)+'</p>':'')+
    ((Array.isArray(s.problems)&&s.problems.length)?'<ul class="errors">'+s.problems.map(p=>'<li>'+esc(p)+'</li>').join('')+'</ul>':'');
}
async function pollPull(){
  stopPullPoll();
  let st=null;
  try{st=await api('/api/gitlab/pull');}catch(_){st=null;}
  if(!$('#gitlab-pull'))return;
  if(st&&st.ok){
    pullHtml(st);
    if(st.running)gitlab.timer=setTimeout(pollPull,2000);
  }
}
async function dirsOpen(path){
  let out=null;
  try{out=await api('/api/gitlab/dirs'+(path?('?path='+encodeURIComponent(path)):''));}catch(_){out=null;}
  if(!out||!out.ok){status((out&&out.error)||'读不了这个文件夹。',true);return;}
  const rows=(out.dirs||[]).map(d=>'<button type="button" class="dirrow" data-dir="'+esc(d.path)+'"><span class="mono">'+esc(d.name)+'</span>'+icon('right')+'</button>').join('');
  gitlab.here=out.path;
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="dirs-title"><header><h2 id="dirs-title">选一个文件夹</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody">'+
    '<div class="dirpath mono" id="dirs-path">'+esc(out.path)+'</div>'+
    '<div class="dirs" id="dirs-list">'+rows+'</div>'+
    '<div class="macts"><button type="button" class="button" data-act="gitlab-browse-back">返回</button>'+(out.parent?'<button type="button" class="button" data-dir="'+esc(out.parent)+'">上一级</button>':'')+'<button type="button" class="button primary" data-act="gitlab-dir-here">用这个文件夹</button></div></div></div>';
  $('#overlay').hidden=false;
}
async function gitlabBrowse(){
  const form=gitlabForm();
  gitlab.draft={token:form.token,root:form.root};
  await dirsOpen(form.root||String((gitlab.status&&gitlab.status.repo_root)||''));
}
function closeOverlay(){stopPullPoll();if(S.monitorPoll)clearTimeout(S.monitorPoll);gitlab.draft=null;gitlab.here='';$('#overlay').hidden=true;$('#overlay').innerHTML='';S.keyBot=null;S.settings=null;S.add=null;S.pick=null;S.outlet=null;}
function askCancel(){
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="cancel-title"><header><h2 id="cancel-title">取消这件事？</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody"><p>正在为它干活的 bot 会停下来，稿子也不会再推送。这件事会记为已取消。</p><div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="button" data-act="close">先不取消</button><button type="button" class="button danger" data-act="cancel-yes">取消这件事</button></div></div></div>';
  $('#overlay').hidden=false;$('[data-act="cancel-yes"]').focus();
}
async function closeItem(name){
  await act(async()=>{const out=await api('/api/items/'+S.item+'/'+name,POST);if(out&&out.ok){S.itemSig='';}return out;});
}
async function sendSay(){
  if(S.busy||!S.sheet)return;
  const box=$('#say-text'),text=String((box&&box.value)||'').trim();
  if(!text)return;
  status('');S.busy=true;
  try{
    const out=await api('/api/chats',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({bot_id:S.sheet,text})});
    if(!out.ok||(out.started===false&&out.error))throw new Error(out.error||'没有发出去');
    S.drafts[S.sheet]='';S.sheetSig='';await refreshDialogue(S.sheet,true);
  }catch(e){status(e.message||'没有发出去',true);}
  finally{S.busy=false;}
}
async function showKey(id){
  const bot=botById(id);if(!bot)return;
  const info=await api('/api/bots/'+encodeURIComponent(id)+'/key');
  if(!info||!info.ok){status((info&&info.error)||('没能读到 '+bot.name+' 的密钥状态。'),true);return;}
  const shared=info.shared_with||[];
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="key-title"><header>'+avatar(bot,'')+'<h2 id="key-title">给 '+esc(bot.name)+' 配置密钥</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody">'+
    '<dl><dt>服务商</dt><dd>'+esc(bot.provider)+'</dd><dt>存到</dt><dd class="mono">'+esc(info.key_name)+'</dd><dt>现在</dt><dd>'+(info.has_key?'已经有一把，可以换掉':'还没有')+'</dd>'+(shared.length?'<dt>同时用于</dt><dd>'+esc(shared.join('、'))+'</dd>':'')+'</dl>'+
    '<input class="text" type="password" id="key-value" autocomplete="off" spellcheck="false" maxlength="512" aria-label="密钥">'+
    '<p class="kresult" id="key-result" role="status" aria-live="polite"></p>'+
    '<div class="macts"><button type="button" class="button" data-act="key-check">验证</button><button type="button" class="button primary" data-act="key-save">保存</button></div>'+
    '</div></div>';
  S.keyBot=id;
  $('#overlay').hidden=false;const box=$('#key-value');if(box)box.focus();
}
function keyResult(text,kind){const el=$('#key-result');if(!el)return;el.className='kresult'+(kind?' '+kind:'');el.textContent=text;}
async function keyCheck(){
  const box=$('#key-value');if(!box||S.busy||!S.keyBot)return;
  const value=box.value.trim();if(!value){keyResult('先粘贴密钥，再验证。','bad');return;}
  S.busy=true;keyResult('正在验证：向服务商发一个最小的请求…','');
  try{
    const r=await api('/api/bots/'+encodeURIComponent(S.keyBot)+'/key/check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({value})});
    if(r&&r.ok)keyResult('可用：这把密钥能打开 '+nameOf(S.keyBot)+' 的模型。','good');
    else keyResult('不能用：'+((r&&(r.label||r.error))||'没有验证成')+'。','bad');
  }catch(e){keyResult('没能验证：'+(e.message||'')+'。','bad');}
  finally{S.busy=false;}
}
async function keySave(){
  const box=$('#key-value');if(!box||S.busy||!S.keyBot)return;
  const value=box.value.trim();if(!value){keyResult('先粘贴密钥，再保存。','bad');return;}
  const id=S.keyBot;
  S.busy=true;keyResult('正在保存…','');
  try{
    const r=await api('/api/bots/'+encodeURIComponent(id)+'/key',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({value})});
    if(!r||!r.ok)throw new Error((r&&r.error)||'没有保存成功');
    const shared=(r.shared_with||[]).join('、');
    closeOverlay();
    status('已保存。'+nameOf(id)+' 可以干活了。'+(shared?' '+shared+' 也用上了这把密钥。':''));
    S.flowSig='';if(S.sheet===id){S.sheetSig='';refreshAuto(id);}
  }catch(e){keyResult((e.message||'没有保存成功')+'。','bad');}
  finally{S.busy=false;tick();}
}
async function providers(){
  const r=await api('/api/providers');
  return r&&r.ok?(r.providers||[]):[];
}
const optionsHtml=(list,current)=>list.map(p=>'<option value="'+esc(p.alias)+'"'+(p.alias===current?' selected':'')+'>'+esc(p.name?p.name+' · '+p.alias:p.alias)+(p.has_key?'':'（还没有密钥）')+'</option>').join('');
let previewTimer=null;
function previewName(prefix){
  const model=$('#'+prefix+'-model'),custom=$('#'+prefix+'-name'),out=$('#'+prefix+'-preview');if(!model||!out)return;
  clearTimeout(previewTimer);
  const mine=custom&&custom.value.trim();
  if(mine){out.className='kresult';out.textContent='名字是你起的：'+mine;return;}
  const id=model.value.trim();
  if(!id){out.className='kresult';out.textContent='名字跟着模型走：填了模型 ID 就能看到。';return;}
  previewTimer=setTimeout(async()=>{
    const who=prefix==='set'&&S.settings?'&bot='+encodeURIComponent(S.settings.id):'';
    const r=await api('/api/model-name?model='+encodeURIComponent(id)+who);
    if(!document.body.contains(out))return;
    if(r&&r.ok&&r.valid){
      out.className='kresult'+(r.logo?' with-logo':'');out.innerHTML=(r.logo?'<img class="vlogo" src="'+esc(r.logo)+'" alt="">':'')+'名字跟着模型走：'+esc(r.name);
      followVendor(prefix,r.vendor);
    }
    else{out.className='kresult bad';out.textContent='模型 ID 只能用字母、数字和 . - _ : @。';}
  },200);
}
function pickOpen(prefix,list,current,editable,maker){
  const vendors=list&&list.ok&&Array.isArray(list.vendors)?list.vendors:[];
  const found=vendors.find(v=>v.models.some(m=>m.model===current));
  const vendor=found||vendors.find(v=>v.id===maker)||vendors[0]||{id:''};
  return {prefix,vendors,vendor:vendor.id,model:found?current:'',params:null,editable:!!editable};
}
const vendorLogo=(src,cls)=>src?'<img class="vlogo'+(cls?' '+cls:'')+'" src="'+esc(src)+'" alt="">':'';
function pickHtml(){
  const pick=S.pick;if(!pick||!pick.vendors.length)return '';
  const v=pick.vendors.find(x=>x.id===pick.vendor)||{models:[]};
  const note=v.ready?(v.has_key===false?'还没有 '+v.key_name+'：选好保存后，点卡片配置。':(v.key_name?'密钥 '+v.key_name+' 已经配好。':'')):'这台面板上没有 '+v.name+' 的服务商，选了也调不到。';
  return '<div class="pick"><p class="pick-head">热门模型</p>'+
    '<div class="vendors">'+pick.vendors.map(x=>'<button type="button" class="vchip'+(x.id===pick.vendor?' on':'')+'" data-vendor="'+esc(x.id)+'" aria-pressed="'+(x.id===pick.vendor)+'" title="'+esc(x.name)+(x.ready?'':'：这台面板上没有它的服务商')+'"'+(pick.editable?'':' disabled')+'>'+vendorLogo(x.logo)+esc(x.name)+(x.ready&&x.has_key===false?'<i title="还没有密钥"></i>':'')+'</button>').join('')+'</div>'+
    '<div class="presets">'+v.models.map(m=>'<button type="button" class="preset'+(pick.model===m.model?' on':'')+'" data-model="'+esc(m.model)+'" aria-pressed="'+(pick.model===m.model)+'"'+(pick.editable?'':' disabled')+'><b>'+esc(m.name)+'</b><code>'+esc(m.model)+'</code><span>'+esc(m.note)+'</span></button>').join('')+'</div>'+
    '<p class="kresult">'+esc(note)+'</p></div>';
}
function renderPick(){
  const pick=S.pick,box=pick&&$('#'+pick.prefix+'-pick');if(!box)return;
  box.innerHTML=pickHtml();
}
function pickRole(prefix){
  if(prefix==='set'){const bot=S.settings&&botById(S.settings.id);return (bot&&bot.role)||'locator';}
  const picked=document.querySelector('input[name="add-role"]:checked');return (picked&&picked.value)||'locator';
}
function pickPreset(model){
  const pick=S.pick;if(!pick||!pick.editable)return;
  const v=pick.vendors.find(x=>x.id===pick.vendor),m=v&&v.models.find(x=>x.model===model);if(!m)return;
  pick.model=model;pick.params=Object.assign({},(m.params||{})[pickRole(pick.prefix)]||{});
  const select=$('#'+pick.prefix+'-provider');if(select&&v.provider)select.value=v.provider;
  const box=$('#'+pick.prefix+'-model');if(box)box.value=model;
  renderPick();previewName(pick.prefix);addKeyNote();
}
function pickTyped(prefix){
  const pick=S.pick;if(!pick||!pick.editable)return;
  const box=$('#'+prefix+'-model');if(!box||box.value.trim()===pick.model)return;
  pick.model='';pick.params=null;renderPick();
}
function followVendor(prefix,vendor){
  const pick=S.pick;if(!pick||!pick.editable||pick.params||!vendor||vendor===pick.vendor||!pick.vendors.some(v=>v.id===vendor))return;
  pick.vendor=vendor;renderPick();
}
async function showMonitor(){
  const d=await api('/api/monitor');
  if(!d||!d.ok){status((d&&d.error)||'没有读到监控配置。',true);return;}
  S.monitor=d;
  const rows=(d.groups||[]).map(g=>'<span class="chip on" style="display:inline-flex;align-items:center;gap:6px">'+esc(g)+'<button type="button" class="icon-button" data-act="monitor-del" data-group="'+esc(g)+'" aria-label="删掉 '+esc(g)+'" style="width:18px;height:18px">'+icon('x')+'</button></span>').join(' ');
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="monitor-title"><header><h2 id="monitor-title">巡检</h2><button type="button" class="button" data-act="monitor-pause">'+(d.paused?'恢复定时巡检':'暂停定时巡检')+'</button><button type="button" class="button" data-act="monitor-round">立即巡检</button><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody">'+
    '<div id="monitor-live" style="margin:0 0 12px"></div>'+
    '<div style="display:flex;flex-wrap:wrap;gap:8px;margin:0 0 12px">'+(rows||'<span class="note">还没有配置群。</span>')+'</div>'+
    '<div style="display:flex;gap:8px;margin:0 0 12px"><input class="text" id="monitor-name" style="flex:1" maxlength="60" aria-label="群名"><button type="button" class="button primary" data-act="monitor-add">加一个群</button></div>'+
    '<label style="display:flex;align-items:center;gap:8px;margin:0 0 12px;cursor:pointer"><input type="checkbox" id="monitor-deep"'+(d.deep===false?'':' checked')+'><span>点进会话读全文、点开图片（读过的会话在云手机上会变成已读；点的时候云电脑窗口会被提到前面）</span></label>'+
    (d.deep!==false&&d.grant===false?'<p class="note" style="margin:0 0 12px">还没有控制权限：巡检只读列表里的预览，点不进会话。在「系统设置 → 隐私与安全 → 设备控制和数据访问」里把「HLJ Computer Use」打开（系统弹框时点「打开系统设置」）。</p>':'')+
    '<div id="monitor-history"></div>'+
    '</div></div>';
  renderMonitorLive(d);
  S.monitorPoll=setTimeout(monitorPoll,MONITOR_POLL_MS);
  $('#overlay').hidden=false;const box=$('#monitor-name');if(box)box.focus();
}
const MONITOR_POLL_MS=30000,MONITOR_LIVE_MS=2000;
const TERM_MARK={stage:'▸',line:'·',think:'…',say:'›',done:'■',fail:'×'};
const clockText=m=>String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');
function termText(e){const kind=String(e.kind||'line');return (e.t?String(e.t)+' ':'')+(TERM_MARK[kind]||'·')+' '+String(e.text||'');}
function monitorLiveHtml(d){
  const pace=(d.rhythm||{}).every||d.interval||20,rule=(d.rhythm||{}).rule||'',testing=rule==='测试环境';
  const live=d.running
    ?'<p class="note" style="color:var(--accent);font-weight:650"><span class="patrol on"><i></i></span>巡检中… '+esc(String(d.stage||''))+'</p>'
    :d.paused?'<p class="note">定时巡检已暂停：不会自动跑；点「立即巡检」仍然可以跑一轮。</p>'
    :'<p class="note">巡检空闲'+(d.next?'，下一轮 '+esc(String(d.next)):'')+'，每 '+esc(String(pace))+' 分钟自动跑一轮'+(rule?'（'+esc(rule)+'）':'')+'。</p>';
  const waiting=(d.pending||[]).map(w=>esc(String(w.group||''))).join('、');
  const wait=waiting?'<p class="note" style="margin:0 0 6px">等客户端点进去读全文：'+waiting+'</p>':'';
  const mc=d.mcode||{};
  const mcode=mc.state==='running'
    ?'<p class="note" style="margin:0 0 6px">mcode 会话：已起'+(mc.mine?'（面板自己开的）':'（复用已有的）')+' <span class="mono">'+esc(String(mc.tty||''))+'</span>'+(mc.window?' · '+esc(String(mc.window)):'')+'</p>'
    :'<p class="note" style="margin:0 0 6px">mcode 会话：还没起，下一轮会弹一个 Terminal 窗口。</p>';
  const hist=(d.history||[]).map(h=>'<li>'+(h.ok?'':'<span style="color:var(--fail)">失败</span> ')+'<span class="mono">'+esc(String(h.at||''))+'</span> · 新消息 '+esc(String(h.new||0))+' · 交给采集 '+esc(String(h.made||0))+' 条'+(h.seconds?' · '+esc(String(h.seconds))+' 秒':'')+(h.error?' · '+esc(String(h.error)):'')+'</li>').join('');
  const bands=!testing&&d.schedule?d.schedule.map(b=>'<li'+(b.name===rule?' style="color:var(--accent);font-weight:650"':'')+'><span class="mono">'+esc(String(b.days||''))+(b.from?' '+clockText(b.from)+'–'+clockText(b.to):'')+'</span> · 每 '+esc(String(b.every))+' 分钟'+(b.name&&b.name!==rule?' · '+esc(String(b.name)):'')+'</li>').join(''):'';
  return live+wait+mcode+'<div class="term"><div class="term-bar"><i></i><i></i><i></i><span class="mono term-name">monitor</span><span class="mono term-model">'+esc(String(d.model||''))+'</span></div><div class="term-body'+(d.running?' busy':'')+'" id="monitor-term-body"></div></div>'+
    '<p class="note" style="margin:12px 0 6px">最近几轮</p><ul class="monitor-hist">'+(hist||'<li class="note">还没有记录。</li>')+'</ul>'+
    (bands?'<p class="note" style="margin:12px 0 6px">节奏</p><ul class="monitor-hist">'+bands+'</ul>':'');
}
function renderMonitorLive(d){
  const box=$('#monitor-live');if(!box)return;
  const sig=JSON.stringify([d.running,d.paused,d.stage,d.interval,d.model,d.history,d.next,d.rhythm,d.schedule,d.pending,d.mcode]);
  const fresh=sig!==S.monitorSig||!$('#monitor-term-body');
  if(fresh){box.innerHTML=monitorLiveHtml(d);S.monitorSig=sig;}
  fillTerm($('#monitor-term-body'),d.log||[],fresh,!!d.running);
}
function fillTerm(term,log,fresh,running){
  if(!term)return;
  const rows=log.length?log:[{kind:'line',t:'',text:'还没有跑过一轮。'}],have=Array.from(term.children);
  rows.forEach((e,i)=>{const kind='trow t'+String(e.kind||'line'),text=termText(e);let el=have[i];
    if(!el){el=document.createElement('div');term.appendChild(el);}
    if(el.className!==kind)el.className=kind;
    if(el.dataset.v!==text){el.textContent=text;el.dataset.v=text;}});
  have.slice(rows.length).forEach(el=>el.remove());
  term.classList.toggle('busy',!!running);
  if(fresh||term.scrollHeight-term.scrollTop-term.clientHeight<48)term.scrollTop=term.scrollHeight;
}
async function monitorPoll(){
  if($('#overlay').hidden||!$('#monitor-live'))return;
  let running=false;
  try{
    const d=await api('/api/monitor');
    running=!!(d&&d.ok&&d.running);
    if(d&&d.ok&&$('#monitor-live')){renderMonitorLive(d);S.monitor=d;}
  }catch(_){ }
  if(!$('#overlay').hidden&&$('#monitor-live'))S.monitorPoll=setTimeout(monitorPoll,running?MONITOR_LIVE_MS:MONITOR_POLL_MS);
}
async function monitorRoundNow(){
  status('巡检跑起来了…');
  try{
    const d=await api('/api/monitor/round',{method:'POST'});
    status(d&&d.ok?('本轮结束：新消息 '+((d.new||[]).length)+' 条，交给采集 '+((d.made||[]).length)+' 条'):(d&&d.error||'巡检失败'),!(d&&d.ok));
  }catch(e){status('巡检失败：'+(e&&e.message||e),true);}
  if(!$('#overlay').hidden&&$('#monitor-live')){clearTimeout(S.monitorPoll);await monitorPoll();}
}
async function monitorAdd(){
  const box=$('#monitor-name'),name=String((box&&box.value)||'').trim();
  if(!name){status('先填群名。',true);return;}
  if(S.busy)return;S.busy=true;
  try{
    const r=await api('/api/monitor',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'add',group:name})});
    if(!r||!r.ok)throw new Error((r&&r.error)||'没有加上');
    status('监控群「'+name+'」加上了。');
    await showMonitor();
  }catch(e){status((e.message||'没有加上')+'。',true);}
  finally{S.busy=false;}
}
async function monitorDeep(on){
  if(S.busy)return;S.busy=true;
  try{
    const r=await api('/api/monitor',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({deep:!!on})});
    if(!r||!r.ok)throw new Error((r&&r.error)||'没有存下');
    status(on?'巡检会点进有新消息的会话读全文。':'巡检只读列表里的预览，不点进会话。');
    S.monitor=r;
  }catch(e){status((e.message||'没有存下')+'。',true);await showMonitor();}
  finally{S.busy=false;}
}
async function monitorPause(on){
  if(S.busy)return;S.busy=true;
  try{
    const r=await api('/api/monitor',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({paused:on})});
    if(!r||!r.ok)throw new Error((r&&r.error)||'没有存下');
    status(on?'定时巡检已暂停：不会再自动跑，点「立即巡检」仍然可以跑一轮。':'定时巡检恢复了。');
    await showMonitor();
  }catch(e){status((e.message||'没有存下')+'。',true);}
  finally{S.busy=false;}
}
async function monitorDel(group){
  if(!group||S.busy)return;S.busy=true;
  try{
    const r=await api('/api/monitor',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'remove',group})});
    if(!r||!r.ok)throw new Error((r&&r.error)||'没有删掉');
    status('监控群「'+group+'」删掉了。');
    await showMonitor();
  }catch(e){status((e.message||'没有删掉')+'。',true);}
  finally{S.busy=false;}
}
async function showSettings(id){
  const botId=id||S.sheet,bot=botById(botId);
  if(!bot&&outletOf(botId)){showOutlet(botId);return;}
  if(!bot)return;
  const [info,cfg,list,choice,words]=await Promise.all([api('/api/bots/'+encodeURIComponent(botId)+'/key'),api('/api/bots/'+encodeURIComponent(botId)+'/settings'),providers(),api('/api/models'),api('/api/bots/'+encodeURIComponent(botId)+'/soul')]);
  const soul=words&&words.ok?words:{level:bot.soul||'',own:'',overridden:false};
  const key=info&&info.ok?info:{},editable=!!(cfg&&cfg.ok&&list.length>0&&!isDemo()),locked=editable?'':' disabled';
  S.settings={id:botId,name:bot.name,role:bot.role,defaults:(cfg&&cfg.ok&&cfg.defaults)||{},node:JSON.stringify(flowNode(botId)||null)};S.pick=pickOpen('set',choice,cfg&&cfg.ok?cfg.model:'',editable,cfg&&cfg.vendor);
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="settings-title"><header>'+avatar(bot,'')+'<h2 id="settings-title">'+esc(bot.name)+' 的设置</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody">'+
    '<div class="tabbar" role="tablist"><button type="button" class="button on" data-tab="basic" role="tab" aria-selected="true">基本</button><button type="button" class="button" data-tab="adv" role="tab" aria-selected="false">高级</button></div>'+
    '<div data-pane="basic">'+
    '<dl><dt>角色</dt><dd id="set-role-now">'+esc(ROLE[bot.role]||bot.role)+'</dd><dt>密钥</dt><dd>'+(key.key_name?(key.has_key?'已配置 ':'还没有配置 ')+'<span class="mono">'+esc(key.key_name)+'</span>':'')+(key.key_name&&!isDemo()?' <button type="button" class="link" data-act="key-open">'+(key.has_key?'换一把':'配置密钥')+'</button>':'')+'</dd></dl>'+
    (editable&&bot.role!=='intake'?'<fieldset><legend>演哪个角色</legend><div class="roles">'+['locator','judge','fixer'].map(r=>'<label class="role'+(r===bot.role?' on':'')+'"><input type="radio" name="set-role" value="'+r+'"'+(r===bot.role?' checked':'')+'><b>'+ROLE[r]+'</b></label>').join('')+'</div></fieldset>':'')+
    '<div id="set-pick">'+pickHtml()+'</div>'+
    '<label class="field">服务商<select class="text" id="set-provider"'+locked+'>'+optionsHtml(list,cfg.provider)+'</select></label>'+
    '<label class="field">模型 ID<input class="text" id="set-model" value="'+esc(cfg.model)+'" maxlength="120" spellcheck="false"'+locked+'></label>'+
    '<p class="kresult" id="set-preview"></p>'+
    '<label class="field">名字<input class="text" id="set-name" value="'+esc(cfg.name)+'" maxlength="80"'+locked+'></label>'+
    typeChecks('set-type',takesOf(bot),locked,'接哪几类事项')+
    '<details class="note" id="soul-box"><summary class="link">它的提示词</summary>'+
      '<details class="note"><summary class="link">第一层 · 这一级的定位词</summary><pre class="soul" style="white-space:pre-wrap;color:var(--muted)" aria-label="层级提示词">'+esc(soul.level||'')+'</pre></details>'+
      '<textarea class="soul" id="set-soul" rows="10" spellcheck="false" aria-label="自己的提示词"'+locked+'>'+esc(soul.own||'')+'</textarea>'+
      (editable?'<div class="macts"><button type="button" class="button" data-act="soul-reset">清掉自己的守则</button><button type="button" class="button primary" data-act="soul-save">保存提示词</button></div>':'')+
    '</details>'+
    '</div>'+
    '<div data-pane="adv" hidden>'+paramsFields(cfg&&cfg.ok?cfg:null,locked)+'</div>'+
    '<div class="macts">'+(editable?'<button type="button" class="button primary" data-act="settings-save">保存</button>':'')+'<button type="button" class="button" data-act="close">关闭</button></div>'+
    (editable?'':'<p class="note">'+(isDemo()?'演示模式只用来查看。':'没能读到服务商列表。')+'</p>')+
    '</div></div>';
  $('#overlay').hidden=false;previewName('set');
}
function showSettingsTab(name){
  document.querySelectorAll('.tabbar [data-tab]').forEach(b=>{const on=b.dataset.tab===name;b.classList.toggle('on',on);b.setAttribute('aria-selected',on?'true':'false');});
  document.querySelectorAll('#overlay [data-pane]').forEach(p=>{p.hidden=p.dataset.pane!==name;});
}
function paramsFields(cfg,locked){
  const params=(cfg&&cfg.params)||{},defaults=(cfg&&cfg.defaults)||{};
  const effort=String(params.reasoning_effort||''),think=params.enable_thinking===true?'on':params.enable_thinking===false?'off':'';
  const maxtok=params.max_tokens!=null?String(params.max_tokens):'';
  const rest={};Object.keys(params).sort().forEach(k=>{if(k!=='reasoning_effort'&&k!=='enable_thinking'&&k!=='max_tokens')rest[k]=params[k];});
  return '<fieldset><legend>推理力度</legend><div class="libshelf">'+[['','跟随模型默认'],['low','low'],['medium','medium'],['high','high']].map(pair=>'<label class="typechip'+(effort===pair[0]?' on':'')+'"><input type="radio" name="set-effort" value="'+pair[0]+'"'+(effort===pair[0]?' checked':'')+locked+'>'+pair[1]+'</label>').join('')+'</div></fieldset>'+
    '<label class="field">思考模式<select class="text" id="set-think"'+locked+'><option value=""'+(think===''?' selected':'')+'>跟随模型默认</option><option value="on"'+(think==='on'?' selected':'')+'>开启</option><option value="off"'+(think==='off'?' selected':'')+'>关闭</option></select></label>'+
    '<label class="field">最大输出 tokens<input class="text" type="number" id="set-maxtok" min="256" step="256" value="'+esc(maxtok)+'"'+locked+'></label>'+
    '<details class="note"><summary class="link">其它参数</summary><textarea class="soul" id="set-extra" rows="5" spellcheck="false" aria-label="其它参数"'+locked+'>'+esc(JSON.stringify(rest,null,2))+'</textarea></details>'+
    (locked?'':'<div class="macts"><button type="button" class="button" data-act="params-reset">恢复该角色的默认参数</button></div>');
}
async function saveSoul(reset){
  if(S.busy||!S.settings)return;
  const id=S.settings.id,box=$('#set-soul'),text=reset?'':String((box||{}).value||'');
  S.busy=true;
  try{
    const r=await api('/api/bots/'+encodeURIComponent(id)+'/soul',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({soul:text})});
    if(!r||!r.ok)throw new Error((r&&r.error)||'没有保存成功');
    if(box)box.value=r.own||'';
    const summary=$('#soul-box summary');if(summary)summary.textContent='它的提示词';
    status(r.overridden?'提示词已保存，它的下一轮就用新的。':'已清掉自己的守则，只用层级定位词。');
    S.flowSig='';if(S.sheet===id){S.sheetSig='';refreshAuto(id);}
  }catch(e){status((e.message||'没有保存成功')+'。',true);}
  finally{S.busy=false;}
}
async function saveSettings(){
  if(S.busy||!S.settings)return;
  const id=S.settings.id,was=S.settings.name,model=String(($('#set-model')||{}).value||'').trim(),provider=String(($('#set-provider')||{}).value||''),name=String(($('#set-name')||{}).value||'').trim();
  if(!model){const out=$('#set-preview');if(out){out.className='kresult bad';out.textContent='先填模型 ID。';}return;}
  S.busy=true;
  try{
    const node=flowNode(id);
    if(node){
      const kinds=Array.from(document.querySelectorAll('input[name="set-type"]:checked')).map(box=>box.value).sort();
      if(kinds.length===Object.keys(TYPE_LABEL).length)delete node.types;else if(kinds.length)node.types=kinds;
      if(JSON.stringify(node)!==JSON.stringify(S.settings.node)){if(!(await saveFlow()))return;}
    }
    let params=null;
    if($('#set-effort')){
      const effort=String((document.querySelector('input[name="set-effort"]:checked')||{value:''}).value||'');
      const think=String(($('#set-think')||{}).value||'');
      const maxtok=String(($('#set-maxtok')||{}).value||'').trim();
      let extra={};
      const raw=String(($('#set-extra')||{}).value||'').trim();
      const out=$('#set-preview');
      if(raw&&raw!=='{}'){
        try{extra=JSON.parse(raw);}catch(e){if(out){out.className='kresult bad';out.textContent='其它参数不是合法的 JSON：'+(e.message||'');}return;}
        if(!extra||typeof extra!=='object'||Array.isArray(extra)){if(out){out.className='kresult bad';out.textContent='其它参数必须是一个 JSON 对象。';}return;}
      }
      params={...extra};
      if(effort)params.reasoning_effort=effort;
      if(think==='on')params.enable_thinking=true;else if(think==='off')params.enable_thinking=false;
      if(maxtok)params.max_tokens=Math.max(256,parseInt(maxtok,10)||0);
      if(S.pick&&S.pick.params)params={...params,...S.pick.params};
    }
    const roleBox=document.querySelector('input[name="set-role"]:checked'),role=roleBox?roleBox.value:'';
    const r=await api('/api/bots/'+encodeURIComponent(id)+'/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model,provider,name,...(role?{role}:{}),...(params?{params}:{})})});
    if(!r||!r.ok)throw new Error((r&&r.error)||'没有保存成功');
    const shown=r.bot&&r.bot.name,moved=role&&role!==S.settings.role;
    closeOverlay();status('已保存。'+(moved?'它改演'+ROLE[role]+'，卡片挪到了那条带上。':'')+(r.dropped&&r.dropped.length?'连不上的线拆掉了：'+r.dropped.join('、')+'。':'')+(shown&&shown!==was?'它现在叫 '+shown+'。':''));
    S.flowSig='';if(S.sheet===id){S.sheetSig='';refreshAuto(id);}
  }catch(e){const out=$('#set-preview');if(out){out.className='kresult bad';out.textContent=(e.message||'没有保存成功')+'。';}else status(e.message||'没有保存成功',true);}
  finally{S.busy=false;tick();}
}
const ROLE_ORDER=['intake','locator','judge','fixer'];
function typeChecks(name,taken,locked,legend){
  const all=Object.keys(TYPE_LABEL);
  return '<fieldset><legend>'+esc(legend)+'</legend>'+all.map(t=>'<label class="typechip'+(!taken.length||taken.includes(t)?' on':'')+'"><input type="checkbox" name="'+name+'" value="'+t+'"'+(!taken.length||taken.includes(t)?' checked':'')+locked+'>'+TYPE_LABEL[t]+'</label>').join('')+'</fieldset>';
}
async function showAddBot(){
  const w=await api('/api/workflow');if(w&&w.ok)takeFlow(w);
  const [list,choice]=await Promise.all([providers(),api('/api/models')]);
  if(!list.length){status(isDemo()?'演示模式只用来查看。':'没能读到服务商列表。',true);return;}
  const shelf=(S.flowLib||[]).filter(b=>!flowNode(b.id)),ways=(S.flowWays||[]);
  S.add={list};S.pick=pickOpen('add',choice,'',true);
  const first=S.pick.vendors.find(v=>v.provider===list[0].alias);if(first)S.pick.vendor=first.id;
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="add-title"><header>'+icon('plus')+'<h2 id="add-title">'+(S.editing?'加节点':'加一个 bot')+'</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody">'+
    (ways.length?'<div class="libshelf">'+ways.map(o=>'<button type="button" class="button" data-outlet-add="'+esc(o.way)+'" title="接 '+esc((o.types||[]).map(t=>TYPE_LABEL[t]||t).join('、'))+'">'+icon((OUTLET[o.way]||{}).icon||'file')+esc(o.name)+(o.configured===false?'（还没配置）':'')+'</button>').join('')+'</div>':'')+
    (shelf.length?'<div class="libshelf">'+shelf.map(b=>'<button type="button" class="button" data-lib="'+esc(b.id)+'" title="'+esc(b.model)+'">'+avatar(b,'sm')+esc(b.name)+' · '+esc(ROLE[b.role]||b.role)+'</button>').join('')+'</div>':'')+
    '<div class="roles">'+ROLE_ORDER.map(r=>'<label class="role'+(r==='locator'?' on':'')+'"><input type="radio" name="add-role" value="'+r+'"'+(r==='locator'?' checked':'')+'><b>'+ROLE[r]+'</b></label>').join('')+'</div>'+
    '<div id="add-pick">'+pickHtml()+'</div>'+
    '<label class="field">服务商<select class="text" id="add-provider">'+optionsHtml(list,list[0].alias)+'</select></label>'+
    '<label class="field">模型 ID<input class="text" id="add-model" maxlength="120" spellcheck="false"></label>'+
    '<p class="kresult" id="add-preview"></p>'+
    '<label class="field">名字<input class="text" id="add-name" maxlength="80"></label>'+
    '<p class="note" id="add-key"></p>'+
    '<div class="macts"><button type="button" class="button" data-act="close">先不加</button><button type="button" class="button primary" data-act="add-save">加上</button></div></div></div>';
  S.add={list};$('#overlay').hidden=false;$('#add-model').focus({preventScroll:true});addKeyNote();
}
function addKeyNote(){
  const out=$('#add-key'),box=$('#add-provider');if(!out||!box)return;
  const found=((S.add&&S.add.list)||[]).find(p=>p.alias===box.value);
  if(!found||found.has_key){out.textContent=found&&found.key_name?'这个服务商的密钥（'+found.key_name+'）已经配好。':'';return;}
  out.textContent='这个服务商还没有密钥。加上以后点它的卡片，就能配置。';
}
async function addBot(){
  if(S.busy||!S.add)return;
  const picked=document.querySelector('input[name="add-role"]:checked'),model=String(($('#add-model')||{}).value||'').trim(),provider=String(($('#add-provider')||{}).value||''),name=String(($('#add-name')||{}).value||'').trim();
  if(!picked)return;
  if(!model){const out=$('#add-preview');if(out){out.className='kresult bad';out.textContent='先填模型 ID。';}return;}
  S.busy=true;
  try{
    const r=await api('/api/bots',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({role:picked.value,model,provider,name,...(S.pick&&S.pick.params?{params:S.pick.params}:{})})});
    if(!r||!r.ok)throw new Error((r&&r.error)||'没能加上');
    const shown=r.bot&&r.bot.name,nokey=!!(r.bot&&r.bot.has_key===false);
    const placed=r.placed!==false;
    closeOverlay();status('加上了 '+shown+'。'+(!placed&&r.warning?r.warning:placed?'它已经在流程图上，还没连线。':'')+(nokey?'它还没有密钥，点它的卡片配置。':''));
    S.flowSig='';
  }catch(e){const out=$('#add-preview');if(out){out.className='kresult bad';out.textContent=(e.message||'没能加上')+'。';}else status(e.message||'没能加上',true);}
  finally{S.busy=false;tick();}
}
function nextOutletId(way){
  let id=way,n=1;
  while(flowNode(id)){n++;id=way+'-'+n;}
  return id;
}
async function addOutlet(way){
  const kind=((S.flowWays||[]).find(x=>x.way===way));if(!kind||S.busy)return;
  const id=nextOutletId(way);
  S.flow.nodes.push({id,role:'outlet',outlet:way,types:(kind.types||[]).slice(),x:null,y:null});
  const ok=await saveFlow();
  closeOverlay();
  if(ok){S.editing=true;status('把出口 '+kind.name+' 放到了流程图上，还没连线：从裁定或修复下面的圆点拖一条线过来。');tick();}
  S.sel=null;S.flowSig='';renderFlow(true);
}
function outletSecretHtml(way,locked){
  const label=way==='gitlab'?'GITLAB_TOKEN':'群机器人地址',kind=way==='gitlab'?'password':'text';
  if(way!=='gitlab'&&way!=='webhook')return '';
  return '<label class="field" style="margin-top:12px">'+label+'<input class="text" type="'+kind+'" id="outlet-secret" autocomplete="off" spellcheck="false" maxlength="512" aria-label="'+label+'"'+locked+'></label>'+
    '<p class="kresult" id="outlet-secret-note" role="status" aria-live="polite"></p>'+
    '<div class="macts">'+(locked?'':'<button type="button" class="button" data-act="outlet-check">验证</button><button type="button" class="button primary" data-act="outlet-secret-save">保存</button>')+'</div>';
}
async function showOutlet(id){
  const n=flowNode(id),card=cardOf(id);if(!n||!card)return;
  const editable=!isDemo(),locked=editable?'':' disabled',settings=n.settings||{},env=settings.env||'HLJ_FEEDBACK_WEBHOOK_URL';
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="outlet-title"><header><span class="avatar omark">'+icon(card.icon)+'</span><h2 id="outlet-title">出口：'+esc(card.name)+'</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody">'+
    '<dl><dt>配置</dt><dd id="outlet-ready">'+(card.configured==null?'':(card.configured?'已配置 ':'还没有配置 ')+'<span class="mono">'+esc(card.detail||'')+'</span>')+'</dd></dl>'+
    outletSecretHtml(n.outlet,locked)+
    typeChecks('outlet-type',(card.types||[]).length?card.types:[],locked,'接哪几类事项')+
    (n.outlet==='gitlab'?'<label class="field">目标分支<input class="text" id="outlet-branch" value="'+esc(settings.branch||'master')+'" maxlength="80" spellcheck="false"'+locked+'></label>':'')+
    (n.outlet==='webhook'?'<label class="field">用哪个群的机器人地址<select class="text" id="outlet-env"'+locked+'><option value="HLJ_FEEDBACK_WEBHOOK_URL"'+(env==='HLJ_FEEDBACK_WEBHOOK_URL'?' selected':'')+'>反馈群（HLJ_FEEDBACK_WEBHOOK_URL）</option><option value="HLJ_DEEP_WEBHOOK_URL"'+(env==='HLJ_DEEP_WEBHOOK_URL'?' selected':'')+'>研发群（HLJ_DEEP_WEBHOOK_URL）</option></select></label>':'')+
    '<div class="macts">'+(editable?'<button type="button" class="button primary" data-act="outlet-save">保存</button>':'')+'<button type="button" class="button" data-act="close">关闭</button></div></div></div>';
  S.outlet=id;$('#overlay').hidden=false;
}
async function saveOutlet(){
  if(S.busy||!S.outlet)return;
  const id=S.outlet,n=flowNode(id);if(!n){closeOverlay();return;}
  const types=Array.from(document.querySelectorAll('input[name="outlet-type"]:checked')).map(box=>box.value);
  if(!types.length){status('出口至少要接一类事项。',true);return;}
  n.types=types.slice();
  if(n.outlet==='gitlab'){const branch=String(($('#outlet-branch')||{}).value||'').trim();n.settings=branch&&branch!=='master'?{branch}:{};}
  if(n.outlet==='webhook'){const env=String(($('#outlet-env')||{}).value||'');n.settings=env&&env!=='HLJ_FEEDBACK_WEBHOOK_URL'?{env}:{};}
  S.busy=true;
  try{
    if(await saveFlow()){closeOverlay();status(nameOf(id)+'的设置已保存。');tick();}
  }finally{S.busy=false;}
  S.flowSig='';renderFlow();
}
function outletSecretNote(text,kind){const el=$('#outlet-secret-note');if(!el)return;el.className='kresult'+(kind?' '+kind:'');el.textContent=text;}
async function outletKey(save){
  const box=$('#outlet-secret');if(!box||S.busy||!S.outlet)return;
  const n=flowNode(S.outlet),way=n&&n.outlet;if(way!=='gitlab'&&way!=='webhook')return;
  const value=box.value.trim();if(!value){outletSecretNote(save?'先粘贴，再保存。':'先粘贴，再验证。','bad');return;}
  const env=way==='webhook'?String(($('#outlet-env')||{}).value||''):'';
  S.busy=true;outletSecretNote(save?'正在保存…':'正在验证…','');
  try{
    const r=await api('/api/outlets/'+way+'/key'+(save?'':'/check'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({value,env})});
    if(!r||!r.ok)throw new Error((r&&((save?r.error:(r.label||r.error)))||'没有'+(save?'保存':'验证')+'成'));
    if(save){
      const ready=$('#outlet-ready');if(ready)ready.innerHTML='已配置 <span class="mono">'+esc(r.name)+'</span>';
      outletSecretNote('已保存，写进了本机的 .env。'+(r.from_shell?'注意：终端里也设了这个变量，重启后以终端里的为准。':''),'good');
      box.value='';tick();
    }else outletSecretNote(r.message||'可以。','good');
  }catch(e){outletSecretNote((e.message||'').replace(/。+$/,'')+'。','bad');}
  finally{S.busy=false;}
}
function fixHtml(d){
  const f=d.fixer,x=d.fix||{},state=f&&(f.state==='done'?'done':f.state==='failed'?'failed':'working');
  const head=f?'<div class="card" style="margin:0"><div style="padding:12px 14px"><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">'+avatar(botById(f.bot)||null,'sm')+'<b>'+esc(f.name)+'</b><span class="chip '+state+'">'+esc(f.reason||(f.state==='done'?'已交修复':f.note||(LINK_LABEL[f.state]||f.state)))+'</span><span style="flex:1"></span><button type="button" class="button" data-bot="'+esc(f.bot)+'">看它的对话</button></div>':'';
  const files=(x.files||[]).map(file=>'<li><span class="mono">'+esc(file.path)+'</span> · '+esc({added:'新增',modified:'修改',deleted:'删除'}[file.status]||file.status)+'</li>').join('');
  return head+(x.summary?'<p class="prose" style="margin-top:10px">'+esc(x.summary)+'</p>'+(x.tests?'<p class="note">验证：'+esc(x.tests)+'</p>':'')+(files?'<p class="note" style="margin-bottom:2px">改动的文件</p><ul class="note">'+files+'</ul>':''):'')+
    (d.work&&d.work.repo?'<p class="note">仓库 '+esc(d.work.repo)+(d.work.branch?' · 分支 '+esc(d.work.branch):'')+'</p>':'')+'</div></div>';
}
function outletRows(d){
  return d.outlets.map(o=>{
    const r=o.result||{},state=o.state==='done'?'done':o.state==='failed'?'failed':o.state==='skipped'?'canceled':'waiting';
    let body='';
    if(o.state==='done'){
      if(o.way==='gitlab'&&r.url)body='<p class="outlet-link"><a href="'+esc(r.url)+'" target="_blank" rel="noopener noreferrer">打开合并请求'+(r.iid!=null?' !'+esc(String(r.iid)):'')+'</a>（'+esc(r.branch||'')+' → '+(d.verdict&&d.verdict.repo?esc(d.verdict.repo):'仓库')+'）</p>';
      else if(o.way==='spec')body='<p>已写入 <span class="mono">'+esc(String(r.path||'spec.md'))+'</span></p><pre>'+esc((d.verdict&&d.verdict.spec)||'')+'</pre>';
      else body='<p>'+esc(r.note||'已发送到群')+'</p>';
    }
    return '<div class="card" style="margin:0 0 8px"><div style="padding:12px 14px"><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="avatar omark sm">'+icon((OUTLET[o.way]||{}).icon||'file')+'</span><b>'+esc(o.name)+'</b><span class="chip '+state+'">'+esc(o.label)+'</span></div>'+
      (o.state==='failed'?'<p class="note" style="color:var(--fail)">'+esc(r.note||'没有走通')+'</p>':o.state==='skipped'?'<p class="note">'+esc(r.note||'没有参与')+'</p>':body)+'</div></div>';
  }).join('');
}
function flowNode(id){return S.flow.nodes.find(n=>n.id===id)||null;}
function takeFlow(w){
  if(w&&Array.isArray(w.nodes))S.flow={version:Number(w.version)||0,nodes:w.nodes,edges:Array.isArray(w.edges)?w.edges:[]};
  if(w&&Array.isArray(w.library))S.flowLib=w.library;
  if(w&&Array.isArray(w.outlets))S.flowOutlets=w.outlets;
  if(w&&Array.isArray(w.waykinds))S.flowWays=w.waykinds;
}
function reaches(from,to){
  const stack=[from],seen=new Set();
  while(stack.length){const id=stack.pop();if(id===to)return true;if(seen.has(id))continue;seen.add(id);S.flow.edges.forEach(e=>{if(e.from===id)stack.push(e.to);});}
  return false;
}
function canLink(a,b){
  if(a===b)return '一张卡片连不到自己。';
  if(!flowNode(a)||!flowNode(b))return '';
  if(S.flow.edges.some(e=>e.from===a&&e.to===b))return '这两个已经连上了。';
  const ra=RANK[(cardOf(a)||{}).role],rb=RANK[(cardOf(b)||{}).role];
  if(ra===undefined||rb===undefined)return '';
  if(rb===RANK.outlet&&ra<RANK.judge)return '只有裁定和修复能连到出口。';
  if(ra===RANK.outlet)return '出口是流程的终点，后面不能再接。';
  if(ra>rb||(ra===rb&&((cardOf(a)||{}).role==='intake'||(cardOf(a)||{}).role==='outlet')))return '线只能往下走：采集 → 定位 → 裁定 → 修复 → 出口；定位可以再接定位，裁定可以再接裁定。';
  if(reaches(b,a))return '这样会绕成一个圈。';
  return '';
}
async function saveFlow(){
  const before=JSON.stringify(S.flow);S.flowSaving++;
  try{
    const out=await api('/api/workflow',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(S.flow)});
    if(!out||!out.ok){S.flow=JSON.parse(before);status((out&&out.error)||'没有保存成功，已经改回去。',true);return false;}
    takeFlow(out);return true;
  }catch(e){S.flow=JSON.parse(before);status(e.message||'没有保存成功，已经改回去。',true);return false;}
  finally{S.flowSaving--;}
}
async function linkBots(a,b){
  const why=canLink(a,b);if(why){status(why,true);return;}
  S.flow.edges.push({from:a,to:b});S.sel='edge:'+a+'>'+b;
  const ok=await saveFlow();
  if(ok){status(nameOf(a)+' → '+nameOf(b)+' 连上了。');tick();}
  S.flowSig='';renderFlow();
}
function cutSelection(){
  if(!S.sel||!S.sel.startsWith('edge:'))return;
  const ends=S.sel.slice(5).split('>'),from=ends[0],to=ends[1];
  S.flow.edges=S.flow.edges.filter(e=>!(e.from===from&&e.to===to));S.sel=null;
  saveFlow().then(ok=>{if(ok)status(nameOf(from)+' → '+nameOf(to)+' 的线删掉了。');S.flowSig='';renderFlow();});
}
function askDropNode(){
  if(!S.sel||!S.sel.startsWith('node:'))return;
  const id=S.sel.slice(5),b=cardOf(id),lines=S.flow.edges.filter(e=>e.from===id||e.to===id).length;
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="drop-title"><header><h2 id="drop-title">从流程里拿掉 '+esc(b?b.name:id)+'？</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody"><p>'+(b&&b.role==='outlet'?'随时能从「加节点」里放回来。':'它还留在库里，对话和事项都在，随时能从「加节点」里放回来。')+(lines?'连着它的 '+lines+' 条线也会一起去掉。':'')+'</p><div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="button" data-act="close">先不拿掉</button><button type="button" class="button danger" data-act="edit-drop-yes">拿掉</button></div></div></div>';
  $('#overlay').hidden=false;$('[data-act="edit-drop-yes"]').focus();
}
async function dropSelection(){
  if(!S.sel||!S.sel.startsWith('node:'))return;
  const id=S.sel.slice(5),b=cardOf(id);
  S.flow.nodes=S.flow.nodes.filter(n=>n.id!==id);S.flow.edges=S.flow.edges.filter(e=>e.from!==id&&e.to!==id);S.sel=null;
  if(S.sheet===id)closeSheet();
  const ok=await saveFlow();
  if(ok){status('把 '+(b?b.name:id)+(b&&b.role==='outlet'?' 从流程里拿掉了，随时能从「加节点」里放回来。':' 从流程里拿掉了，它还在库里。'));tick();}
  S.flowSig='';renderFlow();
}
async function addLibraryNode(id){
  if(flowNode(id)||S.busy)return;
  const b=(S.flowLib||[]).find(x=>x.id===id);
  S.flow.nodes.push({id,x:null,y:null});
  const ok=await saveFlow();
  closeOverlay();
  if(ok){S.editing=true;status('把 '+(b?b.name:id)+' 放到了流程图上，还没连线。');tick();}
  S.sel=null;S.flowSig='';renderFlow(true);
}
function moveWire(e){
  const g=S.gesture,c=$('#canvas');if(!g||g.kind!=='wire'||!c)return;
  const box=c.getBoundingClientRect(),k=flowScale();g.x=(e.clientX-box.left)/k;g.y=(e.clientY-box.top)/k;
  const under=document.elementFromPoint(e.clientX,e.clientY),card=under&&under.closest?under.closest('#canvas .node'):null;
  const other=card&&card.dataset.bot!==g.from?card.dataset.bot:null;
  const why=other?canLink(g.from,other):'',want=other&&!why?other:null;
  if(want!==g.to||why!==g.why){
    g.to=want;g.why=why;
    c.querySelectorAll('.node').forEach(n=>{n.classList.toggle('can-take',n.dataset.bot===want);n.classList.toggle('no-take',n.dataset.bot===other&&!!why);});
  }
  drawPipes();
}
document.addEventListener('pointerdown',e=>{
  if(!S.editing||S.gesture||e.button!==0)return;
  const card=e.target.closest('#canvas .node');if(!card||card.dataset.watch)return;
  const canvas=$('#canvas');if(!canvas)return;
  const box=canvas.getBoundingClientRect(),k=flowScale();
  if(e.target.closest('.nport')){
    S.gesture={kind:'wire',from:card.dataset.bot,to:null,x:0,y:0};
    e.target.classList.add('hot');e.target.setPointerCapture(e.pointerId);moveWire(e);e.preventDefault();return;
  }
  const r=card.getBoundingClientRect();
  S.gesture={kind:'drag',id:card.dataset.bot,dx:(e.clientX-r.left)/k,dy:(e.clientY-r.top)/k,x:Math.round((r.left-box.left)/k),y:Math.round((r.top-box.top)/k),moved:false};
  card.setPointerCapture(e.pointerId);card.classList.add('dragging');e.preventDefault();
});
document.addEventListener('pointermove',e=>{
  const g=S.gesture;if(!g)return;
  if(g.kind==='wire'){moveWire(e);return;}
  const card=$('#canvas .node[data-bot="'+g.id+'"]'),box=$('#canvas').getBoundingClientRect();if(!card)return;
  const k=flowScale(),x=Math.max(0,Math.round((e.clientX-box.left)/k-g.dx)),y=Math.max(0,Math.round((e.clientY-box.top)/k-g.dy));
  if(x!==g.x||y!==g.y)g.moved=true;
  g.x=x;g.y=y;card.style.left=x+'px';card.style.top=y+'px';drawPipes();
});
async function endGesture(e){
  const g=S.gesture;if(!g)return;S.gesture=null;
  S.suppressClick=true;setTimeout(()=>{S.suppressClick=false;},0);
  const canvas=$('#canvas');
  if(g.kind==='wire'){
    if(canvas)canvas.querySelectorAll('.node').forEach(n=>n.classList.remove('can-take','no-take'));
    document.querySelectorAll('.nport.hot').forEach(n=>n.classList.remove('hot'));
    moveWire(e);
    if(g.to)await linkBots(g.from,g.to);else{if(g.why)status(g.why,true);drawPipes();}
    return;
  }
  const card=canvas&&canvas.querySelector('.node[data-bot="'+g.id+'"]');if(card)card.classList.remove('dragging');
  if(!g.moved){S.sel=S.sel==='node:'+g.id?null:'node:'+g.id;S.flowSig='';renderFlow();return;}
  const node=flowNode(g.id);if(!node)return;
  const was={x:node.x,y:node.y};node.x=g.x;node.y=g.y;
  const ok=await saveFlow();
  if(!ok){node.x=was.x;node.y=was.y;}
  S.flowSig='';renderFlow();
}
document.addEventListener('pointerup',endGesture);
document.addEventListener('pointercancel',endGesture);
document.addEventListener('lostpointercapture',endGesture);
function lightbox(src){$('#overlay').innerHTML='<div class="lightbox"><img src="'+esc(src)+'" alt="截图"><span>点击任意处关闭</span></div>';$('#overlay').hidden=false;}

let splitDrag=null;
document.addEventListener('pointerdown',e=>{const d=e.target.closest&&e.target.closest('#divider');if(!d)return;splitDrag={x:e.clientX,start:S.split};d.classList.add('drag');try{d.setPointerCapture(e.pointerId);}catch(_){ }e.preventDefault();});
document.addEventListener('pointermove',e=>{if(!splitDrag)return;const main=$('#main');if(!main||!main.clientWidth)return;setSplit(splitDrag.start+(e.clientX-splitDrag.x)/main.clientWidth*100,false);relayout();});
const endSplit=()=>{if(!splitDrag)return;splitDrag=null;const d=document.getElementById('divider');if(d)d.classList.remove('drag');setSplit(S.split);relayout();};
document.addEventListener('pointerup',endSplit);
document.addEventListener('pointercancel',endSplit);
document.addEventListener('keydown',e=>{if(!e.target||e.target.id!=='divider')return;if(e.key!=='ArrowLeft'&&e.key!=='ArrowRight')return;e.preventDefault();setSplit(S.split+(e.key==='ArrowLeft'?-2:2));relayout();});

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
    S.bots=data.bots||[];S.items=data.items||[];S.counts=data.counts||{};S.ready=data.ready;S.source=data.source;S.serverNow=data.now;S.loading=false;S.monitor=data.monitor||null;
    if(!S.flowSaving&&data.workflow)takeFlow(data.workflow);
    if(S.failures){S.failures=0;$('#banner').hidden=true;}
    renderTop();renderSide(false);renderMain();
    {const open=$('#overlay')&&!$('#overlay').hidden&&$('#monitor-live');if(open&&S.monitor)renderMonitorLive(S.monitor);}
    if(!localStorage.getItem('hlj-tour'))tourStart();
    for(const b of S.bots)refreshDialogue(b.id,false);
    if(S.view==='item')await refreshItem();
  }catch(e){
    S.failures++;S.pauseUntil=Date.now()+[2000,4000,8000][Math.min(S.failures-1,2)];
    const b=$('#banner');b.hidden=false;
    const reason=e&&e.name==='TypeError'?'连不上面板服务':(e&&e.message)||'网络错误';
    b.innerHTML='面板服务没有响应：'+esc(reason)+'。'+(S.failures<=3?'第 '+S.failures+' 次失败，稍后自动重试。':'已连续失败 '+S.failures+' 次。确认面板还在跑：./start.sh')+'<button type="button" class="button" data-act="retry">重试</button>';
  }
}

const LANE_TEXT={
  intake:'这一带是入口：左边的「巡检」定时读反馈群的聊天列表，有新消息就交给右边的采集；采集把它切成事项派给下游。你自己也可以直接在采集的聊天里贴。',
  locator:'这一带是定位员：各自独立查日志、查数仓、读代码，互不通气地交自己的报告。',
  judge:'这一带是裁定：对照上面的报告定结论，按事项的类型把事情交给出口，并写好给同事和研发的稿子。',
  fixer:'这一带是修复：在为事项开好的工作副本里改代码，交出修复；建 MR 时会带上这些改动。',
  outlet:'这一带是出口：排障建 GitLab MR、使用咨询推企业微信群、需求写 spec.md。点出口的卡片能改接哪几类、贴 GitLab 令牌和群机器人地址。'
};
let TOUR=[];
function tourSteps(){
  const present={};S.flow.nodes.forEach(n=>{const c=cardOf(n.id);if(c)present[c.role]=true;});
  const steps=[
    {sel:'.topbar',title:'这一排是仪表',text:'面板跑在你这台电脑上。绿色「队伍就绪」是体检：缺密钥、缺配置，它都会提醒；右边的房子是 home 键，任何时候点它（或按键盘 Home 键）就回到这张流程总览。'},
    {sel:'#sidebar',title:'事项从这里进来',text:'把群里同事的反馈贴给入口 bot，它就切成一件件事项派出去。谁在查、哪里需要你拍板，都按状态排在左边；最要紧的会标成「需要你」。'}
  ];
  LANES.forEach(l=>{if(present[l[0]])steps.push({sel:'.lane-band[data-lane="'+l[1]+'"]',title:l[1],text:LANE_TEXT[l[0]]});});
  steps.push(
    {sel:'[data-act="add-bot"]',title:'怎么创建新的 bot',text:'点「加一个 bot」：先选它演的角色（采集/定位/裁定/修复），再从厂商预设里挑型号，或直接填模型 ID——bot 的名字默认跟着模型走，改模型名字就变，随时能在设置里改。'},
    {sel:'#sidebar',title:'输出都在事项详情里',text:'点开左边任何一件事项：每位定位员的报告、裁定结论和采信理由、出口送出去的结果、GitLab MR 的链接，全都在详情页里——这就是整个流程的输出。看完点顶栏的小房子回总览。'},
    {sel:'[data-act="edit-start"]',title:'流程图可以自己画',text:'编辑流程里能拖卡片、连线、加节点、换角色。五条带是固定的，带上的 bot 随便换、随便加。'},
    {sel:null,title:'就绪',text:'配好密钥就能接第一件事了。哪里不确定，随时点右上角「初次使用」再看一遍。'}
  );
  return steps;
}
const tour={on:false,i:0};
function tourCardHtml(step,i){
  return '<div class="tour-card" id="tour-card"><span class="tstep">'+(i+1)+' / '+TOUR.length+'</span><h3>'+esc(step.title)+'</h3><p>'+esc(step.text)+'</p><div class="macts"><button type="button" class="button" data-act="tour-skip">跳过</button>'+(i>0?'<button type="button" class="button" data-act="tour-prev">上一步</button>':'')+'<button type="button" class="button primary" data-act="tour-next">'+(i+1<TOUR.length?'下一步':'完成')+'</button></div></div>';
}
function tourPlace(){
  const step=TOUR[tour.i],spot=document.getElementById('tour-spot'),card=document.getElementById('tour-card');if(!spot||!card)return;
  const el=step.sel&&document.querySelector(step.sel),pad=8;
  if(el&&el.scrollIntoView){
    try{el.scrollIntoView({block:'center',inline:'center'});}catch(_){el.scrollIntoView();}
  }
  let r=el?el.getBoundingClientRect():{left:innerWidth/2-190,top:innerHeight/2-90,width:380,height:200};
  r={left:Math.max(6,r.left-pad),top:Math.max(6,r.top-pad),width:r.width+pad*2,height:r.height+pad*2};
  if(r.top+r.height>innerHeight-6)r.height=Math.max(40,innerHeight-6-r.top);
  if(r.left+r.width>innerWidth-6)r.width=Math.max(40,innerWidth-6-r.left);
  spot.style.left=r.left+'px';spot.style.top=r.top+'px';spot.style.width=r.width+'px';spot.style.height=r.height+'px';
  const cw=Math.min(380,innerWidth*.86);let cx=r.left,cy=r.bottom+12;
  if(cx+cw>innerWidth-10)cx=innerWidth-10-cw;
  if(cy+card.offsetHeight>innerHeight-10)cy=Math.max(10,r.top-card.offsetHeight-12);
  card.style.left=Math.max(10,cx)+'px';card.style.top=cy+'px';
}
function tourShow(i){
  tour.i=Math.max(0,Math.min(i,TOUR.length-1));
  if(!document.getElementById('tour-scrim')){
    const scrim=document.createElement('div');scrim.id='tour-scrim';scrim.className='tour-scrim';document.body.appendChild(scrim);
    const spot=document.createElement('div');spot.id='tour-spot';spot.className='tour-spot';document.body.appendChild(spot);
  }
  let card=document.getElementById('tour-card');
  if(!card){card=document.createElement('div');card.id='tour-card';card.className='tour-card';document.body.appendChild(card);}
  card.outerHTML=tourCardHtml(TOUR[tour.i],tour.i);
  tourPlace();
  requestAnimationFrame(()=>{if(tour.on)tourPlace();});
}
function tourStart(){
  closeOverlay();closePanes();if(S.sheet)closeSheet();
  S.editing=false;S.sel=null;S.view='flow';S.item=null;S.itemData=null;S.flowSig='';S.mainKey='';
  renderSide(true);renderMain();window.scrollTo(0,0);
  const f=document.getElementById('flow');if(f)f.scrollTop=0;
  TOUR=tourSteps();
  tour.on=true;localStorage.setItem('hlj-tour','seen');tourShow(0);
  requestAnimationFrame(()=>{requestAnimationFrame(()=>{if(tour.on)tourPlace();});});
  window.addEventListener('resize',tourPlace);document.addEventListener('scroll',tourPlace,true);
}
function tourEnd(note){
  tour.on=false;
  ['tour-scrim','tour-spot','tour-card'].forEach(id=>{const e=document.getElementById(id);if(e)e.remove();});
  window.removeEventListener('resize',tourPlace);document.removeEventListener('scroll',tourPlace,true);
  if(note)status(note);
}

function goHome(){
  if(tour.on)tourEnd('跳过了。随时点右上角「初次使用」再看。');
  closeOverlay();closePanes();if(S.sheet)closeSheet();
  S.editing=false;S.sel=null;S.view='flow';S.item=null;S.itemData=null;S.flowSig='';
  renderSide(true);renderMain();window.scrollTo(0,0);
  const f=document.getElementById('flow');if(f)f.scrollTop=0;
}
document.addEventListener('click',async e=>{
  const zoom=e.target.closest('[data-zoom]');if(zoom){lightbox(zoom.src);return;}
  if(e.target.id==='overlay'){closeOverlay();return;}
  if(e.target.id==='scrim'){closePanes();closeSheet();return;}
  const link=e.target.closest('a[data-item]');if(link){e.preventDefault();openItem(Number(link.dataset.item));return;}
  if(S.editing){
    const line=e.target.closest?e.target.closest('.pipe.hit'):null;
    if(line){S.sel='edge:'+line.dataset.edge;S.flowSig='';renderFlow();return;}
    if(e.target.id==='canvas'&&S.sel){S.sel=null;S.flowSig='';renderFlow();return;}
  }
  const b=e.target.closest('button');if(!b||b.disabled)return;
  if(b.dataset.tab){showSettingsTab(b.dataset.tab);return;}
  if(S.pick&&b.dataset.vendor!==undefined){S.pick.vendor=b.dataset.vendor;renderPick();return;}
  if(S.pick&&b.dataset.model!==undefined){pickPreset(b.dataset.model);return;}
  if(b.dataset.lib){addLibraryNode(b.dataset.lib);return;}
  if(b.dataset.dir!==undefined){dirsOpen(b.dataset.dir);return;}
  if(b.dataset.outletAdd){addOutlet(b.dataset.outletAdd);return;}
  if(b.dataset.bot){const bot=botById(b.dataset.bot);if(b.classList.contains('node')&&(S.editing||S.suppressClick))return;if(b.classList.contains('node')&&outletOf(b.dataset.bot))showOutlet(b.dataset.bot);else if(b.classList.contains('node')&&bot&&bot.has_key===false&&!isDemo())showKey(bot.id);else openSheet(b.dataset.bot);return;}
  if(b.dataset.item){openItem(Number(b.dataset.item));return;}
  if(b.dataset.turnToggle){const id=b.dataset.turnToggle;if(S.open.has(id))S.open.delete(id);else S.open.add(id);renderSheet(true);return;}
  if(b.hasAttribute('data-thread-index')&&S.sheet){S.threadIndex[S.sheet]=b.getAttribute('aria-expanded')!=='true';S.sheetSig='';renderSheet(true);return;}
  if(b.dataset.thread&&S.sheet){S.thread[S.sheet]=b.dataset.thread;S.threadIndex[S.sheet]=false;S.sheetScroll=0;S.sheetSig='';renderSheet(true);return;}
  if(b.dataset.immediate!==undefined&&b.dataset.ask!==undefined){await answerAsk(b.dataset.ask,Number(b.dataset.choice),'');return;}
  if(b.dataset.auto&&b.tagName==='BUTTON'){await act(async()=>{const out=await api('/api/automations/'+encodeURIComponent(b.dataset.id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:b.dataset.auto})});if(out&&out.ok&&S.sheet)await refreshAuto(S.sheet);return out;});return;}
  if(b.dataset.act){await doAct(b.dataset.act,b);return;}
  if(b.id==='theme'){const order=['system','light','dark'];theme.mode=order[(order.indexOf(theme.mode)+1)%order.length];try{localStorage.setItem('hlj-theme',theme.mode);}catch(_){ }applyTheme();return;}
  if(b.id==='side-toggle'){togglePane('sidebar',b);return;}
});
document.addEventListener('change',async e=>{
  const sel=e.target.closest('select[data-auto]');
  if(e.target.id==='monitor-deep'){await monitorDeep(!!e.target.checked);return;}
  if(e.target.id==='item-type'){const want=e.target.value;await act(async()=>{const out=await api('/api/items/'+S.item+'/type',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task_type:want})});if(out&&out.ok){S.itemSig='';S.flowSig='';renderFlow();status('类型改了，流程按新的类型接着走。');}return out;});return;}
  if(!sel)return;
  await act(async()=>{const out=await api('/api/automations/'+encodeURIComponent(sel.dataset.id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'every',every_minutes:Number(sel.value)})});if(out&&out.ok&&S.sheet)await refreshAuto(S.sheet);return out;});
});
document.addEventListener('input',e=>{
  if(e.target.id==='comment-text'){S.comment=e.target.value;}
  if(e.target.id==='say-text'){S.drafts[S.sheet]=e.target.value;}
  if(e.target.id==='set-model'||e.target.id==='set-name'){pickTyped('set');previewName('set');}
  if(e.target.id==='add-model'||e.target.id==='add-name'){pickTyped('add');previewName('add');}
});
document.addEventListener('change',e=>{
  if(e.target.name==='add-role'||e.target.name==='set-role'){
    document.querySelectorAll('.mbody .role').forEach(label=>label.classList.toggle('on',!!(label.querySelector('input')&&label.querySelector('input').checked)));
    if(e.target.name==='add-role'&&S.pick&&S.pick.model)pickPreset(S.pick.model);
  }
  if(e.target.id==='add-provider')addKeyNote();
  if(e.target.name==='outlet-type'&&e.target.closest('.typechip'))e.target.closest('.typechip').classList.toggle('on',!!e.target.checked);
  if(e.target.name==='set-type'&&e.target.closest('.typechip'))e.target.closest('.typechip').classList.toggle('on',!!e.target.checked);
  if(S.pick&&(e.target.id==='add-provider'||e.target.id==='set-provider')){const v=S.pick.vendors.find(x=>x.provider===e.target.value);if(v){S.pick.vendor=v.id;renderPick();}}
});
document.addEventListener('toggle',e=>{if(e.target.classList&&e.target.classList.contains('side-closed'))S.sideClosed=e.target.open;},true);
document.addEventListener('scroll',e=>{if(e.target.id==='sheet-body')S.sheetScroll=e.target.scrollTop;},true);
$('#overlay').addEventListener('keydown',e=>{if(e.key==='Escape'){closeOverlay();}});
document.addEventListener('keydown',e=>{if(e.key!=='Enter'||e.shiftKey||e.isComposing)return;if(e.target.id==='say-text'){e.preventDefault();sendSay();}else if(e.target.id==='key-value'){e.preventDefault();keySave();}else if(e.target.id==='outlet-secret'){e.preventDefault();outletKey(true);}else if(e.target.id==='chat-text'){e.preventDefault();chatSend();}});
document.addEventListener('keydown',e=>{
  if(e.key==='Home'&&!e.shiftKey&&!e.altKey&&!e.ctrlKey&&!e.metaKey&&!/INPUT|TEXTAREA|SELECT/.test((e.target.tagName||''))){e.preventDefault();goHome();return;}
  if(e.key!=='Escape')return;if(tour.on){tourEnd('跳过了。随时点右上角「初次使用」再看。');}else if(!$('#overlay').hidden){closeOverlay();}else if(S.sheet){closeSheet();}else if(S.editing&&S.sel){S.sel=null;S.flowSig='';renderFlow();}else closePanes();});
document.addEventListener('keydown',e=>{
  if(!S.editing||S.gesture||!S.sel||(e.key!=='Delete'&&e.key!=='Backspace'))return;
  if(/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)||!$('#overlay').hidden)return;
  e.preventDefault();
  if(S.sel.startsWith('edge:'))cutSelection();else askDropNode();
});
let relayoutTimer=null;
function relayout(){clearTimeout(relayoutTimer);relayoutTimer=setTimeout(()=>{if(S.gesture)return;if(S.view==='flow')renderFlow(true);else drawPipes();},120);}
window.addEventListener('resize',()=>{relayout();if(S.sheet){if(window.innerWidth<1181)$('#scrim').classList.add('show');else $('#scrim').classList.remove('show');}});
const theme={mode:'system'};
const THEME_LABEL={system:'配色：跟随系统',light:'配色：浅色',dark:'配色：深色'};
function systemDark(){return !!(window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches);}
function applyTheme(){
  const mode=theme.mode,dark=mode==='dark'||(mode==='system'&&systemDark());
  document.documentElement.dataset.theme=dark?'dark':'light';
  const btn=$('#theme');
  if(btn){btn.innerHTML=icon(mode==='system'?'auto':dark?'sun':'moon');btn.setAttribute('aria-label',THEME_LABEL[mode]);btn.title=THEME_LABEL[mode]+'（点一下换一档）';}
}
function init(){
  try{const saved=localStorage.getItem('hlj-theme');if(saved==='light'||saved==='dark'||saved==='system')theme.mode=saved;}catch(_){ }
  try{const sp=Number(localStorage.getItem('hlj-split'));if(sp>=28&&sp<=72)S.split=sp;}catch(_){ }
  document.documentElement.style.setProperty('--chat',S.split+'%');
  if(window.matchMedia){const mq=window.matchMedia('(prefers-color-scheme: dark)'),on=()=>{if(theme.mode==='system')applyTheme();};if(mq.addEventListener)mq.addEventListener('change',on);else if(mq.addListener)mq.addListener(on);}
  applyTheme();$('#side-toggle').innerHTML=icon('menu');
  renderTop();renderSide(true);renderMain();tick();setInterval(tick,1000);setInterval(updateElapsed,1000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)tick();});
  const main=$('#main');
  if(window.ResizeObserver&&main)new ResizeObserver(relayout).observe(main);
  if(document.fonts&&document.fonts.ready)document.fonts.ready.then(()=>drawPipes());
}
init();
</script>
</body>
</html>
'''
