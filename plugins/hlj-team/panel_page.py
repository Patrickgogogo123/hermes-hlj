"""The panel's page: one file, no build, nothing loaded from outside.

Its look and its ways of working follow the bot mode of the app the panel
copies. Sizes, colours and wording are that app's own values; every mark on
the page is drawn here as SVG.
"""

PAGE = r'''<!doctype html>
<html lang="zh-CN" data-zcode-design data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>HLJ 编排面板</title>
<style>
:root{
  color-scheme:dark;
  --font:Geist,-apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI","Helvetica Neue","Noto Sans",Arial,sans-serif;
  --mono:"SF Mono",SFMono-Regular,ui-monospace,Menlo,Consolas,monospace;
  --bg:#0a0a0a;--fg:#f0f0f0;--card:#171717;--popover:#171717;--primary:#e5e5e5;--primary-fg:#0a0a0a;
  --muted:#262626;--muted-fg:#acacac;--accent:#262626;--border:#ffffff12;--input:#ffffff26;--ring:#737373;
  --sidebar:#171717;--sidebar-accent:#262626;
  --question:#fe6e00;--question-text:#ffb96d;--working:#fac800;--warning:#eab308;--success:#86efac;--fail:#f87171;--active:#10b981;--idle:#ffffff66;--unread:#54a2ff;
  --radius:10px;--radius-md:8px;--radius-sm:6px;--radius-xl:14px;
  --chat-canvas:color-mix(in srgb,var(--fg) 5%,var(--bg));
  --chat-fg:#d9d9d9;--chat-strong:#f0f0f0;--chat-faint:#8f8f8f;
  --user-surface:color-mix(in srgb,var(--fg) 7%,var(--chat-canvas));--user-border:color-mix(in srgb,var(--fg) 6%,var(--chat-canvas));
  --composer-surface:color-mix(in srgb,var(--fg) 4%,var(--bg));--composer-border:color-mix(in srgb,var(--fg) 9%,var(--bg));
  --code:color-mix(in srgb,var(--fg) 3.5%,var(--bg));--inline-code:color-mix(in srgb,var(--fg) 6%,var(--bg));--inline-code-border:color-mix(in srgb,var(--fg) 8%,var(--bg));
}
[data-theme="light"]{
  color-scheme:light;
  --bg:#ffffff;--fg:#0a0a0a;--card:#ffffff;--popover:#ffffff;--primary:#171717;--primary-fg:#fafafa;
  --muted:#f5f5f5;--muted-fg:#696969;--accent:#f5f5f5;--border:#e5e5e5;--input:#e5e5e5;--ring:#a1a1a1;
  --sidebar:#fafafa;--sidebar-accent:#f5f5f5;
  --question:#f05100;--question-text:#c53c00;--working:#c99700;--warning:#ca8a04;--success:#147638;--fail:#c02626;--active:#059669;--idle:#00000066;--unread:#2563eb;
  --chat-canvas:#ffffff;--chat-fg:#272727;--chat-strong:#0a0a0a;--chat-faint:#8a8a8a;
  --user-surface:color-mix(in srgb,var(--fg) 4%,var(--chat-canvas));--user-border:color-mix(in srgb,var(--fg) 7%,var(--chat-canvas));
  --composer-surface:#ffffff;--composer-border:color-mix(in srgb,var(--fg) 11%,var(--bg));
  --code:color-mix(in srgb,var(--fg) 2%,var(--bg));--inline-code:color-mix(in srgb,var(--fg) 4%,var(--bg));--inline-code-border:color-mix(in srgb,var(--fg) 9%,var(--bg));
}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;display:flex;flex-direction:column;overflow:hidden;background:var(--bg);color:var(--fg);font:14px/1.5 var(--font);-webkit-font-smoothing:antialiased}
button,input,textarea,select{font:inherit;color:inherit}
button{cursor:pointer}
button:disabled{cursor:not-allowed;opacity:.45}
[hidden]{display:none!important}
:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.icon{flex:none;vertical-align:-3px}
.skip{position:absolute;left:-999px;top:8px;z-index:50;padding:8px 12px;border-radius:var(--radius-sm);background:var(--primary);color:var(--primary-fg)}
.skip:focus{left:8px}

.topbar{flex:none;height:48px;display:flex;align-items:center;gap:10px;padding:0 24px;border-bottom:1px solid var(--border)}
.topbar h1{margin:0 2px 0 0;font-size:14px;font-weight:600;white-space:nowrap}
.topbar .spacer{flex:1;min-width:0}
.pill{display:inline-flex;align-items:center;gap:6px;height:24px;padding:0 9px;border-radius:999px;border:1px solid var(--border);font-size:12px;font-weight:500;white-space:nowrap;color:var(--muted-fg)}
.pill.ok{color:var(--success);border-color:color-mix(in srgb,var(--success) 45%,transparent)}
.pill.warn{color:var(--question-text);border-color:color-mix(in srgb,var(--question) 45%,transparent)}
.pill.demo{color:var(--unread);border-color:color-mix(in srgb,var(--unread) 45%,transparent)}
.icon-button{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;padding:0;border:0;border-radius:var(--radius-sm);background:transparent;color:var(--muted-fg)}
.icon-button:hover{background:var(--accent);color:var(--fg)}
.banner{flex:none;padding:8px 16px;background:color-mix(in srgb,var(--fail) 14%,var(--bg));color:var(--fail);border-bottom:1px solid color-mix(in srgb,var(--fail) 40%,transparent);font-size:13px}
.banner button{margin-left:12px}

.layout{flex:1;min-height:0;display:grid;grid-template-columns:264px minmax(0,1fr) 304px}
/* The list of all items has no bot beside it. */
body[data-view="items"] .layout{grid-template-columns:264px minmax(0,1fr)}
body[data-view="items"] #rail{display:none}

/* ---- the side: what needs the owner, then the team */
.sidebar{display:flex;flex-direction:column;gap:2px;min-height:0;overflow:hidden auto;padding:8px 16px;background:var(--sidebar);border-right:1px solid var(--border)}
.side-head{display:flex;align-items:center;gap:8px;padding:10px 8px 4px;font-size:12px;font-weight:500;color:var(--muted-fg)}
.side-head .count{min-width:20px;height:20px;padding:0 6px;border-radius:999px;background:color-mix(in srgb,var(--question) 14%,transparent);color:var(--question-text);font-size:12px;font-weight:600;line-height:18px;text-align:center}
.side-empty{margin:2px 8px;font-size:12px;color:var(--chat-faint)}
.link{padding:0;border:0;background:transparent;color:inherit;font:inherit;cursor:pointer}
.side-head .link{padding:4px 6px;border-radius:var(--radius-sm);font-size:13px}
.side-head .link:hover{background:var(--sidebar-accent)}
.rail summary.link{color:var(--muted-fg);font-size:12px;padding:4px 8px}
.rail summary.link:hover{color:var(--fg)}
.row{display:flex;align-items:center;gap:10px;width:100%;padding:6px 8px;border:0;border-radius:var(--radius);background:transparent;color:var(--fg);text-align:left}
.row:hover,.row[aria-current="true"]{background:var(--sidebar-accent)}
.avatar{position:relative;flex:none;display:block;width:32px;height:32px;border-radius:var(--radius-md);background:var(--muted)}
.avatar img{display:block;width:100%;height:100%;border-radius:inherit;object-fit:cover}
.avatar.sm{width:26px;height:26px;border-radius:7px}
.badge{position:absolute;right:-6px;bottom:-6px;min-width:18px;height:18px;padding:0 5px;border-radius:999px;background:var(--warning);color:#0a0a0a;font-size:12px;font-weight:600;line-height:18px;text-align:center}
.row .text{flex:1;min-width:0;display:flex;flex-direction:column}
.row .name{font-size:13px;line-height:18px;font-weight:600;color:var(--fg);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .line{font-size:12px;line-height:16px;color:var(--muted-fg);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .line b{font-weight:500;color:var(--fg)}
.glyph{flex:none;width:14px;display:grid;place-items:center}
.glyph i{display:block;width:8px;height:8px;border-radius:50%;background:var(--idle)}
.glyph.working i{width:12px;height:12px;background:transparent;border:1.5px solid var(--working);border-right-color:transparent;border-radius:50%;animation:spin .8s linear infinite}
.glyph.active i{background:var(--active)}
.glyph.failed i{width:6px;height:6px;background:var(--fail)}
@keyframes spin{to{transform:rotate(360deg)}}

/* ---- one item, wherever it is listed */
.irow{display:flex;align-items:center;gap:8px;width:100%;padding:6px 8px;border:0;border-radius:var(--radius);background:transparent;color:var(--fg);text-align:left}
.irow:hover,.irow[aria-current="true"]{background:var(--sidebar-accent)}
.irow .itext{flex:1;min-width:0;display:flex;flex-direction:column}
.irow .title{font-size:13px;line-height:18px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.irow .stage{font-size:12px;line-height:16px;color:var(--muted-fg);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sic{flex:none;width:16px;height:16px;display:grid;place-items:center;color:var(--muted-fg)}
.sic svg{width:14px;height:14px}
.sic.needs_you{color:var(--question)}.sic.working{color:var(--working)}.sic.done{color:var(--success)}.sic.failed{color:var(--fail)}
.sic.live svg{animation:spin 1.4s linear infinite}
.pv{display:inline-flex;align-items:center;height:20px;padding:0 6px;border:1px solid var(--border);border-radius:999px;font-size:12px;font-weight:600;line-height:1;color:var(--muted-fg)}
.pv.running{border-color:var(--working);color:var(--working)}
.pv.done{border-color:color-mix(in srgb,var(--success) 55%,transparent);color:var(--success)}
.pv.failed{border-color:var(--fail);color:var(--fail)}
.chip{display:inline-flex;align-items:center;gap:4px;height:22px;padding:0 8px;border-radius:999px;font-size:12px;font-weight:600;line-height:20px;white-space:nowrap}
.chip.needs_you{background:color-mix(in srgb,var(--question) 12%,transparent);color:var(--question-text)}
.chip.working{background:color-mix(in srgb,var(--working) 14%,transparent);color:var(--working)}
.chip.done{background:color-mix(in srgb,var(--success) 14%,transparent);color:var(--success)}
.chip.failed{background:color-mix(in srgb,var(--fail) 14%,transparent);color:var(--fail)}
.chip.planned,.chip.waiting,.chip.canceled,.chip.interrupted,.chip.queued{background:var(--muted);color:var(--muted-fg)}

/* ---- the chat */
.main{display:flex;flex-direction:column;min-height:0;min-width:0;background:var(--chat-canvas)}
.chat-head{flex:none;display:flex;align-items:center;gap:10px;height:52px;padding:0 12px 0 20px;border-bottom:1px solid var(--border)}
.chat-head .who{display:flex;align-items:center;gap:10px;flex:1;min-width:0}
.chat-head .name{font-size:14px;font-weight:600;line-height:18px}
.chat-head .sub{font-size:12px;line-height:16px;color:var(--muted-fg);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.stream{flex:1;min-height:0;overflow:hidden auto;padding:24px 0 20px;overflow-wrap:anywhere}
.content{max-width:46rem;margin:0 auto;padding:0 24px}
.empty{padding:72px 24px;text-align:center;color:var(--muted-fg)}
.empty h2{margin:0 0 6px;font-size:15px;color:var(--fg);font-weight:600}
.empty p{margin:0;font-size:13px;line-height:1.6}
.msg{position:relative;display:grid;grid-template-columns:26px minmax(0,1fr);gap:12px;padding:6px 0}
.msg .who{padding-top:2px}
.msg .body{min-width:0;font-size:14px;line-height:1.65;color:var(--chat-fg)}
.msg .body p{margin:0 0 8px}
.msg .body>:last-child{margin-bottom:0}
.msg .body h4,.msg .body h5{margin:14px 0 6px;font-size:14px;font-weight:600;color:var(--chat-strong)}
.msg .body ul,.msg .body ol{margin:0 0 8px;padding-left:20px}
.msg .body li{margin:2px 0}
.msg .body code{padding:1px 5px;border:1px solid var(--inline-code-border);border-radius:4px;background:var(--inline-code);font:12px/1.5 var(--mono)}
.msg .body pre{margin:8px 0;padding:10px 12px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--code);overflow:auto}
.msg .body pre code{padding:0;border:0;background:none}
.msg .body a{color:var(--unread);text-decoration:none}
.msg .body a:hover{text-decoration:underline}
.msg .body strong{font-weight:600;color:var(--chat-strong)}
.msg.owner{grid-template-columns:minmax(0,1fr) 26px}
.msg.owner .body{justify-self:end;display:flex;flex-direction:column;align-items:flex-end;max-width:80%;padding:10px 14px;border:1px solid var(--user-border);border-radius:14px;background:var(--user-surface);color:var(--chat-strong);white-space:pre-wrap}
.msg .time{position:absolute;top:-4px;font-size:12px;color:var(--chat-faint);opacity:0;transition:opacity .12s;font-variant-numeric:tabular-nums;white-space:nowrap}
.msg.owner .time{right:40px}
.msg:not(.owner) .time{left:38px}
.msg:hover .time,.msg:focus-within .time{opacity:1}
@media (hover:none){.msg .time{opacity:1}}
.shots{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.shots img{display:block;width:84px;max-height:120px;object-fit:cover;border-radius:var(--radius-sm);border:1px solid var(--border);cursor:zoom-in}
.req{display:flex;align-items:flex-start;gap:10px;margin:6px 0;padding:6px 0;color:var(--muted-fg);font-size:13px;line-height:1.6}
.turn{margin:2px 0 6px 38px}
.tline{display:flex;align-items:center;gap:6px;min-height:28px;padding:2px 6px 2px 0;border:0;background:transparent;color:var(--muted-fg);font-size:13px;text-align:left;font-variant-numeric:tabular-nums}
.tline:hover{color:var(--fg)}
.tline .tname{color:var(--fg)}
.tline .tnow{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.tline .chev{margin-left:auto;color:var(--chat-faint);transition:transform .15s}
.turn.open .tline .chev{transform:rotate(180deg)}
.steps{margin:4px 0 8px 30px;padding:2px 0 4px 12px;border-left:1px solid var(--border)}
.step{padding:3px 0;font-size:12px;line-height:18px;color:var(--muted-fg)}
.step .shead{display:flex;align-items:center;gap:8px}
.step .sms{margin-left:auto;font-variant-numeric:tabular-nums;color:var(--chat-faint)}
.step details{margin:2px 0 4px 24px}
.step summary{cursor:pointer;color:var(--chat-faint)}
.step summary:hover{color:var(--fg)}
.step pre{margin:4px 0;max-height:240px;overflow:auto;white-space:pre-wrap;font:14px/1.5 var(--mono);color:var(--chat-fg)}
.terror{display:flex;align-items:center;gap:6px;margin:0 0 8px 30px;font-size:12px;color:var(--fail)}
.icard{display:inline-flex;align-items:center;gap:8px;margin:4px 0 8px 38px;padding:6px 10px;border:1px solid var(--border);border-radius:var(--radius);background:var(--card);color:var(--fg);font-size:13px;font-weight:500;text-decoration:none}
.icard:hover{background:var(--accent)}
.qcard{margin:8px 0 12px 38px;max-width:34rem;border:1px solid var(--border);border-radius:var(--radius);background:var(--card);overflow:hidden}
.qtext{padding:14px 14px 8px;font-size:14px;font-weight:500;line-height:1.5}
.qopts{display:flex;flex-direction:column;gap:2px;padding:4px 10px 6px}
.qopt{display:flex;align-items:center;gap:10px;width:100%;padding:7px 8px;border:0;border-radius:var(--radius-sm);background:transparent;color:var(--fg);font-size:14px;text-align:left}
.qopt:hover{background:var(--accent)}
.qopt .mark{flex:none;width:14px;height:14px;border:1.5px solid var(--muted-fg);border-radius:50%}
.qopt[aria-checked="true"] .mark{border:4px solid var(--fg)}
.qopt .rec{margin-left:auto;padding:0 7px;border-radius:999px;background:color-mix(in srgb,var(--question) 12%,transparent);color:var(--question-text);font-size:12px;font-weight:600;line-height:18px}
.qother{display:block;width:calc(100% - 20px);margin:2px 10px 8px;padding:8px 10px;border:1px solid var(--input);border-radius:var(--radius-sm);background:var(--bg);color:var(--fg);resize:vertical;min-height:60px}
.qfoot{display:flex;align-items:center;justify-content:flex-end;gap:8px;padding:10px 14px 12px;border-top:1px solid var(--border)}
.qnote{margin-right:auto;font-size:12px;color:var(--chat-faint)}
.qdone{margin:8px 0 12px 38px;max-width:34rem;padding:10px 14px;border-radius:var(--radius);background:var(--muted);font-size:13px;line-height:1.6;color:var(--muted-fg)}
.qdone b{font-weight:500;color:var(--fg)}

.button{display:inline-flex;align-items:center;gap:6px;height:30px;padding:0 12px;border:1px solid var(--border);border-radius:var(--radius-sm);background:var(--card);color:var(--fg);font-size:13px;font-weight:500;white-space:nowrap}
.button:hover{background:var(--accent)}
.button.primary{background:var(--primary);border-color:var(--primary);color:var(--primary-fg)}
.button.primary:hover{filter:brightness(1.08)}
.button.danger{color:var(--fail)}
.button.on{background:var(--muted);box-shadow:inset 0 0 0 1px var(--fg)}

.composer{flex:none;padding:0 24px 12px}
.composer .inner{max-width:46rem;margin:0 auto}
.box{border:1px solid var(--composer-border);border-radius:var(--radius);background:var(--composer-surface);padding:6px 6px 5px;box-shadow:0 1px 2px rgba(0,0,0,.08)}
.thumbs{display:flex;flex-wrap:wrap;gap:6px;padding:4px 6px 0}
.thumbs:empty{display:none}
.th{position:relative;width:56px;height:56px;border-radius:var(--radius-sm);overflow:hidden;border:1px solid var(--border)}
.th img{width:100%;height:100%;object-fit:cover;display:block}
.th button{position:absolute;top:2px;right:2px;width:18px;height:18px;padding:0;border:0;border-radius:50%;background:rgba(0,0,0,.65);color:#fff;display:grid;place-items:center}
#composer-text{display:block;width:100%;min-height:32px;max-height:200px;padding:6px 10px;border:0;background:transparent;color:var(--chat-strong);font:14px/1.5 var(--font);resize:none;outline:none}
#composer-text::placeholder,.cform textarea::placeholder,.qother::placeholder{color:var(--chat-faint);opacity:1}
.box .tools{display:flex;align-items:center;gap:6px;padding:0 2px}
.box .hint{flex:1;min-width:0;font-size:12px;color:var(--chat-faint);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.send{display:grid;place-items:center;width:28px;height:28px;padding:0;border:0;border-radius:50%;background:var(--primary);color:var(--primary-fg)}
.send.stop{background:var(--card);border:1px solid var(--border);color:var(--fg)}
.status{margin:6px 2px 0;min-height:18px;font-size:12px;color:var(--muted-fg)}
.status.error{color:var(--fail)}

/* ---- the side panel of one bot */
.rail{display:flex;flex-direction:column;min-height:0;border-left:1px solid var(--border);background:var(--bg)}
.rail-tabs{flex:none;display:flex;gap:2px;padding:8px 16px 0;border-bottom:1px solid var(--border)}
.rail-tabs button{flex:1;height:30px;border:0;border-bottom:1.5px solid transparent;background:transparent;color:var(--muted-fg);font-size:12px;font-weight:500}
.rail-tabs button:hover{color:var(--fg)}
.rail-tabs button[aria-selected="true"]{color:var(--fg);border-bottom-color:var(--fg)}
.rail-body{flex:1;min-height:0;overflow:hidden auto;padding:8px 16px}
.rail h2{display:flex;align-items:center;gap:6px;margin:10px 8px 4px;font-size:12px;font-weight:500;color:var(--muted-fg)}
.rail h2 b{font-weight:600}
.headline{margin:4px 8px 8px}
.headline span{display:inline-flex;align-items:center;gap:6px;height:24px;padding:0 10px;border-radius:999px;background:var(--muted);font-size:12px;font-weight:500}
.headline span.needs{background:color-mix(in srgb,var(--question) 14%,transparent);color:var(--question-text)}
.auto{margin:4px 4px 10px;padding:10px 12px;border:1px solid var(--border);border-radius:var(--radius);background:var(--card)}
.auto .aline{font-size:13px;font-weight:600}
.auto .ameta{margin-top:2px;font-size:12px;line-height:1.5;color:var(--muted-fg)}
.auto .arow{display:flex;align-items:center;gap:6px;margin-top:8px}
.auto .button{height:26px;padding:0 9px;font-size:12px}
.auto select{height:26px;padding:0 6px;border:1px solid var(--input);border-radius:var(--radius-sm);background:var(--bg);color:var(--fg);font-size:12px}
.crow{display:flex;flex-direction:column;gap:1px;width:100%;padding:6px 8px;border:0;border-radius:var(--radius);background:transparent;color:var(--fg);text-align:left}
.crow:hover,.crow[aria-current="true"]{background:var(--sidebar-accent)}
.crow .t{font-size:13px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.crow .s{font-size:12px;color:var(--muted-fg);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.crow .s b{font-weight:500;color:var(--fg)}
.crow .u{float:right;min-width:18px;margin-top:3px;padding:0 5px;border-radius:999px;background:var(--unread);color:#0a0a0a;font-size:12px;font-weight:600;line-height:18px;text-align:center}

/* ---- pages: the list of items, one item */
.page{flex:1;min-height:0;overflow:hidden auto;padding:20px 24px 48px}
.page .inner{max-width:52rem;margin:0 auto}
.page-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:18px}
.page-head h2{margin:0;font-size:18px;font-weight:600;line-height:24px}
.page-head .num{font:14px var(--mono);color:var(--muted-fg)}
.page-head .lead{font-size:13px;color:var(--muted-fg)}
.page-head .acts{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}
.group{margin:0 0 22px}
.group h3{display:flex;align-items:center;gap:8px;margin:0 0 6px;padding:0 2px;font-size:12px;font-weight:500;color:var(--muted-fg)}
.group h3 b{font-weight:600}
.card{border:1px solid var(--border);border-radius:var(--radius-xl);background:var(--card);margin-bottom:10px;overflow:hidden}
.card>summary{display:flex;align-items:center;gap:8px;min-height:44px;padding:0 14px;cursor:pointer;list-style:none;font-size:13px;font-weight:500}
.card>summary::-webkit-details-marker{display:none}
.card>summary .chev{margin-left:auto;color:var(--muted-fg);transition:transform .15s}
.card[open]>summary .chev{transform:rotate(180deg)}
.orow{display:grid;grid-template-columns:16px minmax(0,1fr) auto;gap:12px;align-items:center;width:100%;padding:12px 14px;border:0;border-bottom:1px solid var(--border);background:transparent;color:var(--fg);text-align:left}
.orow:last-child{border-bottom:0}
.orow:hover{background:var(--accent)}
.orow .otext{min-width:0;display:flex;flex-direction:column}
.orow .title{font-size:14px;font-weight:500;line-height:21px}
.orow .stage{font-size:13px;line-height:20px;color:var(--muted-fg)}
.orow .ometa{font-size:12px;line-height:18px;color:var(--chat-faint)}
.orow .oprog{display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end;max-width:200px}
.sec{margin-bottom:20px}
.sec h2{display:flex;align-items:baseline;gap:8px;margin:0 0 8px;font-size:13px;font-weight:600;color:var(--fg)}
.sec h2 .r{margin-left:auto}
.prose{font-size:14px;line-height:1.65;color:var(--chat-fg);white-space:pre-wrap}
.meta{display:flex;flex-wrap:wrap;gap:4px 14px;margin-top:8px;font-size:12px;color:var(--muted-fg)}
.meta b{font-weight:500;color:var(--fg)}
.note{margin:8px 0 0;font-size:12px;color:var(--chat-faint)}
.reports{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px}
.report{display:flex;flex-direction:column;border:1px solid var(--border);border-radius:var(--radius);padding:12px 14px;background:var(--bg)}
.report header{display:flex;align-items:center;gap:8px;margin-bottom:6px}
.report header .n{font-size:13px;font-weight:600}
.report header .s{margin-left:auto}
.report dl{margin:0;font-size:13px;line-height:1.55}
.report dt{margin-top:8px;font-size:12px;font-weight:600;color:var(--muted-fg)}
.report dd{margin:2px 0 0}
.report ul{margin:2px 0 0;padding-left:18px}
.report .go{margin-top:auto;padding-top:10px}
.bar{position:relative;height:4px;margin-top:6px;border-radius:2px;background:var(--muted);overflow:hidden}
.bar i{position:absolute;top:0;bottom:0;left:0;width:var(--v);background:var(--success)}
.drafts{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}
.draft{border:1px solid var(--border);border-radius:var(--radius);padding:12px 14px;background:var(--bg)}
.draft .dh{display:flex;align-items:center;gap:8px;margin-bottom:6px;font-size:12px;font-weight:600}
.draft pre{margin:0;max-height:280px;overflow:auto;white-space:pre-wrap;font:14px/1.6 var(--font);color:var(--chat-fg)}
.errors{margin:10px 0 0;padding-left:18px;font-size:13px;color:var(--fail)}
.pushes{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:12px}
.timeline{list-style:none;margin:0;padding:2px 0 0 12px;border-left:2px solid var(--border)}
.timeline li{position:relative;padding:3px 0;font-size:13px;color:var(--muted-fg)}
.timeline li::before{content:"";position:absolute;left:-17px;top:11px;width:8px;height:8px;border-radius:50%;background:var(--muted-fg)}
.timeline li b{font-weight:500;color:var(--fg)}
.timeline .when{margin-left:8px;font-size:12px;color:var(--chat-faint)}
.comment{padding:6px 0;font-size:13px;line-height:1.6}
.comment b{display:block;font-size:12px;font-weight:600;color:var(--muted-fg)}
.cform{display:flex;gap:8px;margin-top:8px}
.cform textarea{flex:1;min-height:34px;padding:6px 10px;border:1px solid var(--composer-border);border-radius:var(--radius);background:var(--composer-surface);color:var(--chat-strong);resize:vertical;outline:none}

/* ---- over everything: a dialog, a picture */
.overlay{position:fixed;inset:0;z-index:40;display:grid;place-items:center;padding:24px;background:rgba(0,0,0,.55)}
.modal{display:flex;flex-direction:column;width:min(560px,100%);max-height:min(80vh,760px);border:1px solid var(--border);border-radius:var(--radius-xl);background:var(--popover);box-shadow:0 24px 64px rgba(0,0,0,.5);overflow:hidden}
.modal header{display:flex;align-items:center;gap:10px;padding:10px 10px 10px 16px;border-bottom:1px solid var(--border)}
.modal header h2{flex:1;margin:0;font-size:14px;font-weight:600}
.mbody{padding:16px;overflow:hidden auto;font-size:13px;line-height:1.6}
.mbody dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:6px 14px;margin:0 0 14px}
.mbody dt{color:var(--muted-fg)}
.mbody dd{margin:0;overflow-wrap:anywhere}
.mbody pre{margin:0;padding:12px;border:1px solid var(--border);border-radius:var(--radius);background:var(--bg);white-space:pre-wrap;font:14px/1.6 var(--font)}
.lightbox{display:flex;flex-direction:column;align-items:center;gap:8px;max-width:100%}
.lightbox img{display:block;max-width:100%;max-height:calc(100vh - 96px);border-radius:var(--radius);background:#000}
.lightbox span{color:#fff;font-size:13px}

#side-toggle,#rail-toggle{display:none}
#scrim{display:none}
@media (max-width:1180px){
  #scrim.show{display:block;position:fixed;top:49px;right:0;bottom:0;z-index:15;background:rgba(0,0,0,.45)}
}
@media (max-width:1180px){
  .layout{grid-template-columns:240px minmax(0,1fr)}
  .rail{position:fixed;top:49px;right:0;bottom:0;z-index:20;width:min(320px,100vw);box-shadow:-12px 0 40px rgba(0,0,0,.4);transform:translateX(105%);visibility:hidden;transition:transform .2s ease-out,visibility 0s linear .2s}
  .rail.open{transform:none;visibility:visible;transition:transform .2s ease-out}
  #rail-toggle{display:inline-flex}
}
@media (max-width:820px){
  .layout{grid-template-columns:minmax(0,1fr)}
  .sidebar{position:fixed;top:49px;left:0;bottom:0;z-index:20;width:min(300px,86vw);box-shadow:12px 0 40px rgba(0,0,0,.4);padding:8px 24px;transform:translateX(-105%);visibility:hidden;transition:transform .2s ease-out,visibility 0s linear .2s}
  .sidebar.open{transform:none;visibility:visible;transition:transform .2s ease-out}
  #side-toggle{display:inline-flex}
  .content{padding:0 16px}
  .composer{padding:0 16px 12px}
  .page{padding:16px 16px 40px}
  .topbar{padding:0 16px}
  /* A phone has no room for a one-line subtitle: it wraps under the name instead of being cut off. */
  .chat-head{height:auto;min-height:52px;padding:8px 16px}
  .chat-head .sub{white-space:normal;max-width:none;line-height:18px}
  .msg.owner .body{max-width:88%}
  .turn,.qcard,.qdone{margin-left:0}
  .icard{margin-left:0}
  .reports,.drafts{grid-template-columns:minmax(0,1fr)}
}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style>
</head>
<body>
<a class="skip" href="#composer-text">跳到输入框</a>
<header class="topbar">
  <button id="side-toggle" type="button" class="icon-button" aria-label="侧栏" aria-expanded="false" aria-controls="sidebar"></button>
  <h1>HLJ 编排面板</h1>
  <span id="source" class="pill">连接中</span>
  <span id="ready" class="pill" hidden></span>
  <span id="notes" class="pill warn" role="status" hidden></span>
  <span class="spacer"></span>
  <button id="rail-toggle" type="button" class="icon-button" aria-label="侧面板" aria-expanded="false" aria-controls="rail"></button>
  <button id="theme" type="button" class="icon-button" aria-label="切换配色"></button>
</header>
<div id="banner" class="banner" role="alert" hidden></div>
<main class="layout">
  <nav id="sidebar" class="sidebar" aria-label="事项和 bots">
    <div class="side-head"><button type="button" class="link" data-list aria-current="false">事项</button><span id="needs" class="count" hidden></span></div>
    <div id="side-items"></div>
    <div class="side-head">Bots</div>
    <div id="side-bots"></div>
  </nav>
  <section id="main" class="main" aria-label="内容"></section>
  <aside id="rail" class="rail" aria-label="bot 的主页、聊天和事项"></aside>
</main>
<div id="scrim"></div>
<div id="overlay" hidden></div>
<script>
const ICONS={
  check:'<path d="M3.5 8.5l3 3 6-7"/>',x:'<path d="M4 4l8 8M12 4l-8 8"/>',
  alert:'<path d="M8 2.5l6 11H2z"/><path d="M8 6.5v3M8 11.5v.4"/>',
  stop:'<rect x="4" y="4" width="8" height="8" rx="1.5" fill="currentColor" stroke="none"/>',up:'<path d="M8 12.5v-9M4.5 7L8 3.5 11.5 7"/>',
  sun:'<path d="M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6z"/><path d="M8 1.5V3M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M12.6 3.4l-1 1M4.4 11.6l-1 1"/>',
  moon:'<path d="M13 9.5A5.5 5.5 0 1 1 6.5 3a4.5 4.5 0 0 0 6.5 6.5z"/>',
  down:'<path d="M4 6l4 4 4-4"/>',clip:'<path d="M10.5 4.5l-5 5a2 2 0 0 0 2.8 2.8l5.2-5.2a3.2 3.2 0 0 0-4.5-4.5L3.8 7.8"/>',
  panel:'<path d="M2.5 3.5h11v9h-11z"/><path d="M10 3.5v9"/>',
  gear:'<circle cx="8" cy="8" r="2.2"/><path d="M8 1.8v1.7M8 12.5v1.7M1.8 8h1.7M12.5 8h1.7M3.6 3.6l1.2 1.2M11.2 11.2l1.2 1.2M12.4 3.6l-1.2 1.2M4.8 11.2l-1.2 1.2"/>',
  box:'<path d="M2.5 5l5.5-3 5.5 3v6l-5.5 3-5.5-3z"/><path d="M2.5 5L8 8l5.5-3M8 8v6"/>',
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
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $=(sel,root=document)=>root.querySelector(sel);
const POST={method:'POST',headers:{'Content-Type':'application/json'},body:'{}'};
const api=async(url,options)=>{const r=await fetch(url,Object.assign({cache:'no-store',headers:{'X-HLJ-Panel':'1'}},options||{}));const data=await r.json().catch(()=>({ok:false,error:'面板返回了读不懂的内容'}));if(!r.ok&&data.ok===undefined)data.ok=false;return data;};
function SPAN(s){if(s==null||s<0)return'';s=Math.floor(s);if(s<60)return s+' 秒';if(s<3600){const m=Math.floor(s/60),r=s%60;return m+' 分'+(r?' '+r+' 秒':'');}return Math.floor(s/3600)+' 小时'+Math.floor((s%3600)/60)+' 分';}
const sic=(status,spin)=>'<span class="sic '+esc(status)+(spin?' live':'')+'"><svg viewBox="0 0 16 16" aria-hidden="true">'+(SIC[status]||SIC.planned)+'</svg></span>';
const isDemo=()=>!!(S.source&&S.source.kind==='demo');
const EVERY=m=>m%60===0?(m/60)+' 小时':m+' 分钟';

const S={bots:[],items:[],counts:{},ready:null,source:null,serverNow:null,loading:true,failures:0,pauseUntil:0,busy:false,
  view:'chat',bot:null,chat:null,item:null,itemData:null,chatData:null,rail:null,railTab:'home',onlyNeeds:false,
  open:new Set(),scrolled:{},askSel:{},askText:{},attach:[],comment:'',mainKey:'',streamSig:'',itemSig:'',listSig:'',sideSig:'',railSig:''};

function botById(id){return S.bots.find(b=>b.id===id)||null;}
function currentBot(){return botById(S.bot);}
function avatar(bot,cls,badge){return '<span class="avatar'+(cls?' '+cls:'')+'"><img src="'+esc(bot&&bot.avatar_src||'')+'" alt=""'+(bot?' title="'+esc(bot.name)+'"':'')+'>'+(badge?'<span class="badge">'+esc(badge)+'</span>':'')+'</span>';}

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

// ---- the side
function botRow(b){
  const strong=b.status==='working'||b.line==='等待你的回答';
  const line='<b>'+esc(b.line)+'</b>'+(b.place?' · 在 '+esc(b.place)+' 中':'');
  return '<button type="button" class="row" data-bot="'+esc(b.id)+'" aria-current="'+(S.view!=='items'&&S.bot===b.id)+'">'+avatar(b,'',b.needs_you)+
    '<span class="text"><span class="name">'+esc(b.name)+'</span><span class="line'+(b.unread&&!strong?' unread':'')+'">'+(strong?line:esc(b.line))+'</span></span><span class="glyph '+esc(b.status)+'"><i></i></span></button>';
}
function irowHtml(row,current){return '<button type="button" class="irow" data-item="'+esc(row.number)+'" aria-current="'+!!current+'">'+sic(row.status,row.group==='working')+'<span class="itext"><span class="title">'+esc(row.title)+'</span><span class="stage">'+esc(row.stage)+'</span></span></button>';}
function renderSide(force){
  const key=JSON.stringify([S.bots.map(b=>[b.id,b.status,b.line,b.place,b.needs_you,b.unread,S.view!=='items'&&S.bot===b.id]),S.items.filter(r=>r.group==='needs_you').slice(0,4).map(r=>[r.number,r.title,r.stage]),S.view==='items',S.loading]);
  if(!force&&key===S.sideSig)return;S.sideSig=key;
  const needs=S.counts.needs_you||0,count=$('#needs');
  count.textContent=needs?String(needs):'';count.hidden=!needs;
  $('[data-list]').setAttribute('aria-current',String(S.view==='items'));
  $('#side-items').innerHTML=S.items.filter(r=>r.group==='needs_you').slice(0,4).map(r=>irowHtml(r,S.view==='item'&&S.item===r.number)).join('')||(S.loading?'':'<p class="side-empty">没有需要你的事</p>');
  $('#side-bots').innerHTML=S.bots.map(botRow).join('')||(S.loading?'<p class="side-empty">正在读取…</p>':'');
}

// ---- the side panel of one bot
function renderRail(force){
  const rail=$('#rail'),bot=currentBot(),data=S.rail;
  if(S.view==='items'||!bot||!data){if(rail.innerHTML||force)rail.innerHTML='';S.railSig='';return;}
  const key=JSON.stringify([S.railTab,data.home,S.view==='chat'?S.chat:null,S.view==='item'?S.item:null]);
  if(!force&&key===S.railSig)return;S.railSig=key;
  const tabs=[['home','主页'],['chats','聊天'],['items','事项']];
  const sections=(rows,folded)=>GROUPS.map(k=>{const found=rows.filter(r=>r.group===k);return (found.length||k!=='closed')?'<div class="rl"><h2>'+GROUP_LABEL[k]+' <b>'+found.length+'</b></h2>'+(k==='closed'?'<details'+(folded?'':' open')+'><summary class="link">展开</summary>':'')+found.map(r=>irowHtml(r,S.view==='item'&&S.item===r.number)).join('')+(k==='closed'?'</details>':'')+'</div>':'';}).join('');
  const automations=(data.home.automations||[]).map(a=>'<div class="auto"><div class="aline">'+esc(a.label)+'</div><div class="ameta">每 '+EVERY(a.every_minutes)+' · '+esc(a.active_from)+'–'+esc(a.active_to)+(a.enabled?(a.next_clock?' · 下次 '+esc(a.next_clock):''):' · 已暂停')+(a.last_result?'<br>上次：'+esc(a.last_result):'')+'</div><div class="arow"><button type="button" class="button" data-auto="run" data-id="'+esc(a.id)+'" aria-label="立即运行 '+esc(a.label)+'">立即运行</button><button type="button" class="button" data-auto="'+(a.enabled?'pause':'enable')+'" data-id="'+esc(a.id)+'">'+(a.enabled?'暂停':'开启定时')+'</button><select data-auto="every" data-id="'+esc(a.id)+'" aria-label="每隔多久扫一轮">'+[60,120,240,360].map(m=>'<option value="'+m+'"'+(m===a.every_minutes?' selected':'')+'>'+EVERY(m)+'</option>').join('')+'</select></div></div>').join('');
  const chats=data.chats.map(c=>'<button type="button" class="crow" data-chat="'+esc(c.id)+'" aria-current="'+(S.view==='chat'&&S.chat===c.id)+'"><span class="t">'+esc(c.title)+'</span><span class="s">'+(c.last_said?'<b>'+esc(bot.name)+'</b> '+esc(c.last_said):(c.last_asked||'跟 '+esc(bot.name)+' 打个招呼'))+'</span>'+(c.unread?'<span class="u">'+c.unread+'</span>':'')+'</button>').join('');
  const filter='<div class="headline"><button type="button" class="button'+(S.onlyNeeds?' on':'')+'" data-act="only-needs" aria-pressed="'+S.onlyNeeds+'">只看需要你</button></div>';
  const body=S.railTab==='chats'
    ?(chats||'<p class="side-empty">还没有别的聊天</p>')
    :'<div class="headline"><span class="'+(data.home.needs_you?'needs':'')+'">'+esc(data.home.headline)+'</span></div>'+(S.railTab==='home'?automations+filter+'':filter)+sections((S.onlyNeeds?data.home.sections.flatMap(s=>s.items).filter(r=>r.group==='needs_you'):data.home.sections.flatMap(s=>s.items)),S.railTab==='home');
  rail.innerHTML='<div class="rail-tabs" role="tablist" aria-label="'+esc(bot.name)+' 的侧面板">'+tabs.map(t=>'<button type="button" role="tab" aria-selected="'+(S.railTab===t[0])+'" data-tab="'+t[0]+'">'+t[1]+'</button>').join('')+'</div><div class="rail-body">'+body+'</div>';
}

// ---- the chat
function turnHtml(b){
  const open=S.open.has(b.id),live=b.status==='running',me=currentBot()||{},last=b.steps[b.steps.length-1];
  return '<div class="turn'+(open?' open':'')+'" data-turn="'+esc(b.id)+'"><button type="button" class="tline" aria-expanded="'+open+'" data-turn-toggle="'+esc(b.id)+'">'+avatar(me,'sm')+'<span>'+esc(b.label)+'</span>'+
    (live&&b.started_at?'<span data-elapsed="'+esc(b.started_at)+'"></span>':'')+(live&&last?'<span class="tnow">· '+esc(last.label)+'</span>':'')+(b.steps.length?'<span class="chev">'+icon('down')+'</span>':'')+'</button>'+
    (b.status==='failed'||b.status==='interrupted'?'<p class="terror">'+icon('alert')+'没有完成：'+esc(b.error_message||b.error_label||'')+'</p>':'')+
    (b.steps.length?'<div class="steps"'+(open?'':' hidden')+'>'+b.steps.map(stepHtml).join('')+'</div>':'')+'</div>';
}
function stepHtml(s){
  const st=s.state==='running'?'working':s.state==='failed'?'failed':'done';
  return '<div class="step"><div class="shead">'+sic(st,s.state==='running')+'<span>'+esc(s.label)+'</span>'+(s.ms?'<span class="sms">'+SPAN(Math.round(s.ms/1000))+'</span>':'')+'</div>'+
    (s.detail&&s.detail.trim()?'<details data-key="'+esc(s.label)+'"><summary>结果</summary><pre>'+esc(s.detail)+'</pre></details>':'')+
    (s.images&&s.images.length?'<div class="shots">'+s.images.map(u=>'<img src="'+esc(u)+'" alt="截图" data-zoom>').join('')+'</div>':'')+'</div>';
}
function askHtml(b){
  if(b.ask_state!=='open')return '<div class="qdone">'+esc(b.question)+'<br><b>你的回答：</b>'+esc(b.answer&&b.answer.text||'（跳过）')+'</div>';
  const sel=S.askSel[b.ask],text=S.askText[b.ask]||'';
  return '<div class="qcard"><div class="qtext">'+esc(b.question)+'</div><div class="qopts" role="radiogroup" aria-label="选项">'+
    b.options.map((o,i)=>'<button type="button" class="qopt" role="radio" aria-checked="'+(sel===i)+'" data-choice="'+i+'" data-ask="'+esc(b.ask)+'"><span class="mark"></span>'+esc(o)+(b.recommended===i?'<span class="rec">推荐</span>':'')+'</button>').join('')+
    '<button type="button" class="qopt" role="radio" aria-checked="'+(sel==='other')+'" data-choice="other" data-ask="'+esc(b.ask)+'"><span class="mark"></span>其他…</button></div>'+
    (sel==='other'?'<textarea class="qother" data-ask-text="'+esc(b.ask)+'" placeholder="你的回答…" maxlength="4000">'+esc(text)+'</textarea>':'')+
    '<div class="qfoot">'+(isDemo()?'<span class="qnote">演示模式只用来查看</span>':'<button type="button" class="button" data-skip="'+esc(b.ask)+'">跳过</button><button type="button" class="button primary" data-send="'+esc(b.ask)+'">发送</button>')+'</div></div>';
}
function blockHtml(b){
  if(b.type==='turn')return turnHtml(b);
  if(b.type==='card')return b.card==='ask'?askHtml(b):(b.card==='item'?'<a class="icard" href="#" data-item="'+esc(b.item)+'">'+sic(b.status||'planned')+'<span class="mono">#'+esc(b.item)+'</span>'+esc(b.title)+'</a>':'');
  if(b.type!=='message')return '';
  if(b.role==='owner')return '<div class="msg owner"><div class="body">'+esc(b.text)+(b.attachments&&b.attachments.length?'<span class="shots">'+b.attachments.map(a=>'<img src="'+esc(a.url||'')+'" alt="附图" data-zoom>').join('')+'</span>':'')+'</div><span class="time">'+esc(b.clock)+'</span></div>';
  if(b.role==='request'){const sender=b.from&&b.from!=='flow'?botById(b.from):null;return '<div class="req">'+(sender?avatar(sender,'sm'):'')+'<span>'+esc(b.text)+'</span></div>';}
  const who=botById(S.bot);
  return '<div class="msg"><span class="who">'+avatar(who||{},'sm')+'</span><div class="body">'+md(b.text)+'</div><span class="time">'+esc(b.clock)+'</span></div>';
}
function composerState(){
  const me=(S.chatData&&S.chatData.bot)||currentBot(),d=S.chatData,text=$('#composer-text'),send=$('#send'),demo=isDemo();
  const live=!!(d&&d.live_turn);
  text.disabled=demo||S.view!=='chat';
  send.className='send'+(live?' stop':'');
  send.innerHTML=icon(live?'stop':'up');
  send.setAttribute('aria-label',live?'停止':'发送');
  send.disabled=!live&&(demo||(!text.value.trim()&&!S.attach.length));
  $('#attach').disabled=text.disabled;
  $('#composer-hint').textContent=demo?'演示模式只用来查看；去掉 --demo 启动面板，才能真的对话。':live?'它正在回复，发送键变成了停止。':(me&&me.has_key===false?'这个 bot 还没有配置密钥（'+me.key_name+'），发出去只会得到一句说明。':'Enter 发送，Shift+Enter 换行');
}
function renderChat(force){
  const main=$('#main'),me=currentBot(),d=S.chatData;if(!main)return;
  if(main.lastElementChild!==composerEl)main.appendChild(composerEl);
  const head=$('#chat-head');
  const h=me?'<div class="who">'+avatar(me,'')+'<div style="min-width:0"><div class="name">'+esc(me.name)+'</div><div class="sub">'+esc(me.model)+' · '+esc(me.purpose)+'</div></div></div><button type="button" class="icon-button" data-act="settings" aria-label="Bot 设置">'+icon('gear')+'</button>':'';
  if(head.innerHTML!==h)head.innerHTML=h;
  composerState();
  const stream=$('#stream');
  const sig=JSON.stringify([S.chat,d&&d.blocks,d&&d.live_turn,S.askSel,S.askText,[...S.open]]);
  if(!force&&sig===S.streamSig){updateElapsed();return;}
  S.streamSig=sig;
  if(!d){stream.innerHTML='<div class="empty"><p>'+(S.loading?'正在读取…':'正在读取这段聊天…')+'</p></div>';return;}
  const stick=!S.scrolled[S.chat]||stream.scrollHeight-stream.scrollTop-stream.clientHeight<48;
  const open=[...stream.querySelectorAll('details[open][data-key]')].map(x=>x.dataset.key);
  stream.innerHTML='<div class="content">'+(d.blocks.length?d.blocks.map(blockHtml).join(''):'<div class="empty"><h2>跟 '+esc(me?me.name:'它')+' 打个招呼</h2><p>'+esc(me?me.purpose:'')+'</p></div>')+'</div>';
  stream.querySelectorAll('details[data-key]').forEach(x=>{if(open.includes(x.dataset.key))x.open=true;});
  if(stick)stream.scrollTop=stream.scrollHeight;
  updateElapsed();
}

// ---- pages
function orowHtml(r){return '<button type="button" class="orow" data-item="'+esc(r.number)+'">'+sic(r.status,r.group==='working')+'<span class="otext"><span class="title">'+esc(r.title)+'</span><span class="stage">'+esc(r.stage)+'</span><span class="ometa">'+[r.group_name,r.reporter,r.created_clock].filter(Boolean).map(esc).join(' · ')+'</span></span><span class="oprog">'+(r.progress||[]).map(p=>'<span class="pv '+esc(p.state)+'" title="'+esc(p.name)+'：'+esc(p.label)+(p.reason?'，'+esc(p.reason):'')+'">'+esc(p.name.slice(0,2))+'</span>').join('')+'</span></button>';}
function renderItems(){
  const page=$('#items-page');if(!page)return;
  const key=JSON.stringify([S.items.map(r=>[r.number,r.status,r.stage,r.progress.map(p=>p.state).join(',')]),S.onlyNeeds,S.counts]);
  if(key===S.listSig)return;S.listSig=key;
  const rows=S.onlyNeeds?S.items.filter(r=>r.group==='needs_you'):S.items;
  const open=(S.counts.working||0)+(S.counts.waiting||0)+(S.counts.planned||0)+(S.counts.needs_you||0);
  page.innerHTML='<div class="page-head">'+icon('box')+'<h2>事项</h2><span class="lead">'+open+' 件未结，'+(S.counts.needs_you||0)+' 件需要你</span><div class="acts"><button type="button" class="button'+(S.onlyNeeds?' on':'')+'" data-act="only-needs" aria-pressed="'+S.onlyNeeds+'">只看需要你</button></div></div>'+
    GROUPS.map(k=>{const found=rows.filter(r=>r.group===k);if(!found.length&&k!=='closed')return '';return '<section class="group">'+(k==='closed'?'<details class="card"><summary>'+sic('done')+'已关闭 '+found.length+' 件<span class="chev">'+icon('down')+'</span></summary>':'<h3>'+GROUP_LABEL[k]+' <b>'+found.length+'</b></h3><div class="card">')+found.map(orowHtml).join('')+(k==='closed'?'</details>':'</div>')+'</section>';}).join('');
}
function reportHtml(d,r){
  const p=r.report||{},conf=typeof p.confidence==='number'?p.confidence:null;
  return '<div class="report"><header>'+avatar(botById(r.bot)||{},'sm')+'<span class="n">'+esc(r.name)+'</span><span class="s"><span class="chip '+esc(r.state==='done'?'done':r.state==='failed'?'failed':r.state==='running'?'working':'waiting')+'">'+esc(r.reason||LINK_LABEL[r.state]||r.state)+'</span></span></header>'+
    (r.state==='done'?'<dl><dt>类别</dt><dd>'+esc(p.category||'—')+'</dd><dt>根因</dt><dd>'+esc(p.root_cause||'—')+'</dd><dt>位置</dt><dd>'+esc(p.location||'—')+'</dd><dt>证据</dt><dd>'+(p.evidence&&p.evidence.length?'<ul>'+p.evidence.map(esc).map(x=>'<li>'+x+'</li>').join('')+'</ul>':'—')+'</dd>'+(p.gaps&&p.gaps.length?'<dt>没查到的</dt><dd>'+esc(p.gaps.join('；'))+'</dd>':'')+'</dl>'+
      (conf!==null?'<div class="bar" title="置信度 '+conf+'"><i style="--v:'+Math.round(conf*100)+'%"></i></div><p class="note">置信度 '+conf+'</p>':''):'')+
    (r.chat_id?'<div class="go"><button type="button" class="button" data-chat="'+esc(r.chat_id)+'" data-bot="'+esc(r.bot)+'">在聊天里看</button></div>':'')+'</div>';
}
function renderItem(){
  const page=$('#item-page'),d=S.itemData;if(!page)return;
  if(!d){page.innerHTML='<div class="empty"><p>正在读取这件事…</p></div>';return;}
  const key=JSON.stringify([d.status,d.version,d.reports,d.judge,d.verdict,d.asks,d.pushes,d.timeline,d.comments,d.drafts]);
  if(key===S.itemSig)return;S.itemSig=key;
  const sec=(title,inner,right)=>'<section class="sec"><h2>'+title+(right?'<span class="r">'+right+'</span>':'')+'</h2>'+inner+'</section>';
  const ask=d.asks.find(a=>a.kind==='push_confirm');
  const shots=d.screenshots.length?'<div class="shots">'+d.screenshots.map(u=>'<img src="'+esc(u)+'" alt="截图" data-zoom>').join('')+'</div>':'';
  page.innerHTML='<div class="page-head">'+sic(d.status,d.group==='working')+'<span class="num">#'+d.number+'</span><h2>'+esc(d.title)+'</h2><span class="chip '+esc(d.status)+'">'+esc(d.status_label)+'</span>'+(d.task_type?'<span class="chip planned">'+esc(TYPE_LABEL[d.task_type]||d.task_type)+'</span>':'')+
    '<div class="acts">'+(d.group!=='closed'?'<button type="button" class="button" data-act="done">'+icon('check')+'完成</button><button type="button" class="button danger" data-act="cancel">取消事项</button>':'')+'<button type="button" class="button" data-act="back">返回聊天</button></div></div>'+
    sec('提问', '<p class="prose">'+esc(d.description||'（没有更多描述）')+'</p><div class="meta">'+(d.group_name?'<span>群 <b>'+esc(d.group_name)+'</b></span>':'')+(d.reporter?'<span>提问者 <b>'+esc(d.reporter)+'</b></span>':'')+(d.happened_at?'<span>时间 <b>'+esc(d.happened_at)+'</b></span>':'')+'</div>'+shots+(d.done_means?'<p class="note">完成的标准：'+esc(d.done_means)+'</p>':'')+(d.seen?'<details class="note"><summary class="link">M4 在截图里看到的</summary><p class="prose" style="margin-top:6px">'+esc(d.seen)+'</p></details>':''))+
    sec('三份报告', d.reports.length?'<div class="reports">'+d.reports.map(r=>reportHtml(d,r)).join('')+'</div>':'<p class="note" style="margin:0">'+(d.status==='planned'?'还没有派发。':'定位 bot 还没有接手。')+'</p>')+
    sec('裁定', d.judge?'<div class="card" style="margin:0"><div class="cbody" style="padding:12px 14px"><div style="display:flex;align-items:center;gap:8px">'+avatar(botById(d.judge.bot)||{},'sm')+'<b>'+esc(d.judge.name)+'</b><span class="chip '+esc(d.judge.state==='done'?'done':d.judge.state==='failed'?'failed':'working')+'">'+esc(d.judge.reason||LINK_LABEL[d.judge.state]||d.judge.state)+'</span><span style="flex:1"></span>'+(d.judge.chat_id?'<button type="button" class="button" data-chat="'+esc(d.judge.chat_id)+'" data-bot="'+esc(d.judge.bot)+'">在聊天里看</button>':'')+'</div>'+(d.verdict?'<p class="prose" style="margin-top:10px">'+esc(d.verdict.summary||'')+'</p>'+(d.verdict.chosen&&d.verdict.chosen.length?'<p class="note">采信：'+esc(d.verdict.chosen.map(c=>(botById(c)||{}).name||c).join('、'))+'</p>':'')+(d.verdict.reasoning?'<p class="note">依据：'+esc(d.verdict.reasoning)+'</p>':'')+(typeof d.verdict.confidence==='number'?'<p class="note">置信度 '+esc(d.verdict.confidence)+'</p>':''):'')+'</div></div>':'<p class="note" style="margin:0">'+(d.status==='planned'?'定位报告到齐后才会裁定。':'定位报告到齐后，GLM 5.4 会在这里裁定。')+'</p>')+
    sec('稿子与推送', d.drafts.feedback||d.drafts.report?'<div class="drafts"><div class="draft"><div class="dh">反馈群摘要<span class="chip planned">回给提问的同事</span></div><pre>'+esc(d.drafts.feedback)+'</pre></div><div class="draft"><div class="dh">研发群报告<span class="chip planned">带证据的精简版</span></div><pre>'+esc(d.drafts.report)+'</pre></div></div>'+(d.drafts.errors.length?'<ul class="errors">'+d.drafts.errors.map(e=>'<li>'+esc(e)+'</li>').join('')+'</ul>':'')+
      '<div class="pushes">'+(d.pushes.length?d.pushes.map(p=>'<span class="chip '+(p.status==='sent'?'done':p.status==='failed'?'failed':p.status==='skipped'?'canceled':'waiting')+'">'+esc(p.target==='feedback'?'反馈群摘要':'研发群报告')+'：'+esc({draft:'待确认',approved:'发送中',sent:'已发送',failed:'发送失败',skipped:'没有推送'}[p.status]||p.status)+'</span>').join(''):'')+
      (ask&&!isDemo()?'<button type="button" class="button primary" data-choice="0" data-ask="'+esc(ask.id)+'">推送到群</button><button type="button" class="button" data-choice="1" data-ask="'+esc(ask.id)+'">不推送</button>':'')+(ask&&isDemo()?'<span class="note" style="margin:0">等你确认后才推送</span>':'')+'</div>':'<p class="note" style="margin:0">'+(d.verdict?'稿子还没有写好。':'裁定之后才写稿。')+'</p>')+
    sec('经过', d.timeline.length?'<ol class="timeline">'+d.timeline.map(e=>'<li><b>'+esc(e.who)+'</b> '+esc(e.line.replace(e.who,''))+'<span class="when">'+esc(e.clock)+'</span></li>').join('')+'</ol>':'<p class="note" style="margin:0">还没有记录。</p>')+
    sec('评论', d.comments.map(c=>'<div class="comment"><b>'+esc(c.who)+' · '+esc(c.clock)+'</b>'+esc(c.text)+'</div>').join('')+'<div class="cform"><textarea id="comment-text" rows="2" maxlength="2000" placeholder="添加评论…" aria-label="评论">'+esc(S.comment)+'</textarea><button type="button" class="button" data-act="comment">评论</button></div>');
}
function renderMain(){
  const main=$('#main'),key=[S.view,S.bot,S.chat,S.item].join('|');
  document.body.dataset.view=S.view;
  if(key!==S.mainKey){
    S.mainKey=key;S.streamSig='';S.itemSig='';S.listSig='';
    if(composerEl.parentNode)composerEl.parentNode.removeChild(composerEl);
    main.innerHTML=S.view==='chat'?'<header class="chat-head" id="chat-head"></header><div class="stream" id="stream" role="log" aria-label="聊天内容"></div>':'<div class="page"><div class="inner" id="'+(S.view==='item'?'item-page':'items-page')+'"></div></div>';
  }
  if(S.view==='chat')renderChat();else if(S.view==='item')renderItem();else renderItems();
}

// ---- going places
function closePanes(){for(const id of ['sidebar','rail'])$('#'+id).classList.remove('open');$('#scrim').classList.remove('show');$('#side-toggle').setAttribute('aria-expanded','false');$('#rail-toggle').setAttribute('aria-expanded','false');}
function togglePane(id,button){const open=!$('#'+id).classList.contains('open');closePanes();if(open){$('#'+id).classList.add('open');$('#scrim').classList.add('show');button.setAttribute('aria-expanded','true');}}
function openBot(id){const b=botById(id);if(!b)return;S.view='chat';S.bot=id;S.chat=b.chat_id;S.item=null;S.itemData=null;S.chatData=null;closePanes();renderSide(true);renderMain();refreshChat();refreshRail();}
function openChat(id,botId){const c=(S.rail&&S.rail.chats||[]).find(x=>x.id===id);const owner=botId||(c&&c.bot_id);if(owner&&owner!==S.bot){S.bot=owner;S.rail=null;S.railSig='';}S.view='chat';S.chat=id;S.item=null;S.itemData=null;S.chatData=null;closePanes();renderSide(true);renderMain();refreshChat();refreshRail();}
function openItem(n){S.view='item';S.item=n;S.itemData=null;closePanes();renderSide(true);renderMain();refreshItem();}
async function refreshChat(){if(S.view!=='chat'||!S.chat)return;const c=await api('/api/chats/'+encodeURIComponent(S.chat));if(c&&c.blocks){S.chatData=c;renderChat();if(c.chat.unread&&!document.hidden&&!isDemo())api('/api/chats/'+encodeURIComponent(S.chat)+'/read',POST).catch(()=>{});}else if(c&&c.error){S.chatData=null;S.streamSig='';renderChat();status(c.error,true);}}
async function refreshRail(){if(S.view==='items'||!S.bot)return;const r=await api('/api/bots/'+encodeURIComponent(S.bot));if(r&&r.bot){S.rail=r;renderRail();}}
async function refreshItem(){if(S.view!=='item'||!S.item)return;const d=await api('/api/items/'+S.item);if(d&&d.number){S.itemData=d;renderItem();}else{openBot(S.bot);}}

// ---- talking to the panel
function status(text,error){const el=$('#composer-status');if(!el)return;el.classList.toggle('error',!!error);el.textContent=text||'';}
function renderThumbs(){$('#thumbs').innerHTML=S.attach.map((f,i)=>'<span class="th"><img src="'+URL.createObjectURL(f)+'" alt=""><button type="button" data-unattach="'+i+'" aria-label="移除这张图">'+icon('x')+'</button></span>').join('');composerState();}
function autoGrow(el){el.style.height='auto';el.style.height=Math.min(el.scrollHeight,200)+'px';}
async function send(){
  const d=S.chatData,me=currentBot();if(!d||!me||S.busy)return;
  if(d.live_turn){await act(async()=>api('/api/turns/'+encodeURIComponent(d.live_turn)+'/stop',POST));return;}
  const text=$('#composer-text').value.trim();if(!text&&!S.attach.length)return;
  S.busy=true;status('正在发送…');composerState();
  try{
    const paths=[];
    if(S.attach.length){const form=new FormData();S.attach.forEach(f=>form.append('files',f));const up=await api('/api/attachments',{method:'POST',body:form});if(!up.ok)throw new Error(up.error||'附图上传失败');(up.files||[]).forEach(f=>paths.push(f.path));}
    const out=await api('/api/chats',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({bot_id:me.id,chat_id:S.chat,text,paths})});
    if(!out.ok)throw new Error(out.error||'没有发出去');
    $('#composer-text').value='';S.attach=[];renderThumbs();autoGrow($('#composer-text'));
    S.chatData.live_turn=out.turn_id;status('');await refreshChat();
  }catch(e){status(e.message||'发送失败，输入还在。',true);}
  finally{S.busy=false;composerState();}
}
async function answerAsk(id,choice,text){
  if(S.busy)return;S.busy=true;status('');
  try{const out=await api('/api/asks/'+encodeURIComponent(id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({choice,text})});if(!out.ok)throw new Error(out.error||'没有答上');delete S.askSel[id];delete S.askText[id];if(out.chat_id&&S.view==='chat')S.chat=out.chat_id;S.streamSig='';S.itemSig='';await refreshChat();await refreshRail();if(S.view==='item')await refreshItem();}
  catch(e){status(e.message||'没有答上',true);}
  finally{S.busy=false;}
}
async function act(fn){try{const out=await fn();if(out&&out.ok===false)status(out.error||'操作没有生效',true);else status('');await refreshChat();await refreshRail();if(S.view==='item')await refreshItem();}catch(e){status(e.message||'操作没有生效',true);}}
async function doAct(name){
  if(name==='settings'){showSettings();return;}
  if(name==='close'){$('#overlay').hidden=true;$('#overlay').innerHTML='';return;}
  if(name==='back'){openBot(S.bot);return;}
  if(name==='retry'){S.failures=0;$('#banner').hidden=true;tick();return;}
  if(name==='only-needs'){S.onlyNeeds=!S.onlyNeeds;renderRail(true);if(S.view==='items')renderItems();return;}
  if(name==='comment'){const text=$('#comment-text').value.trim();if(!text){status('评论不能为空。',true);return;}S.comment='';await act(async()=>{const out=await api('/api/items/'+S.item+'/comment',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text})});if(out&&out.ok){S.itemSig='';}return out;});return;}
  if(name==='done'||name==='cancel'){
    if(name==='cancel'&&!window.confirm('取消这件事？正在为它干活的 bot 会停下来。'))return;
    await act(async()=>{const out=await api('/api/items/'+S.item+'/'+name,POST);if(out&&out.ok){S.itemSig='';S.streamSig='';}return out;});return;
  }
}
function showSettings(){
  // What the bot is on this machine comes from its side panel; its picture from the list.
  const bot=Object.assign({},currentBot(),(S.rail&&S.rail.bot)||(S.chatData&&S.chatData.bot)||{});
  if(!bot.id)return;
  const ROLE={intake:'采集与分发',locator:'定位',judge:'裁定与推送'};
  $('#overlay').innerHTML='<div class="modal" role="dialog" aria-modal="true" aria-labelledby="settings-title"><header>'+avatar(bot,'')+'<h2 id="settings-title">'+esc(bot.name)+' 的设置</h2><button type="button" class="icon-button" data-act="close" aria-label="关闭">'+icon('x')+'</button></header><div class="mbody"><dl><dt>职责</dt><dd>'+esc(ROLE[bot.role]||bot.role)+'</dd><dt>模型</dt><dd>'+esc(bot.model)+'（'+esc(bot.provider)+'）</dd><dt>密钥</dt><dd>'+(bot.has_key===false?'还没有配置 '+esc(bot.key_name):'已配置 '+esc(bot.key_name))+'</dd><dt>文件夹</dt><dd class="mono">'+esc(bot.home)+'</dd></dl><p class="note" style="margin:0 0 8px">名字、头像和模型可以在文件夹里的 bot.json 改。</p><pre>'+esc(bot.soul)+'</pre></div></div>';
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
    if(!botById(S.bot)&&S.bots.length){S.bot=S.bots[0].id;S.chat=S.bots[0].chat_id;S.chatData=null;S.mainKey='';}
    if(S.failures){S.failures=0;$('#banner').hidden=true;}
    renderTop();renderSide(false);renderMain();
    if(S.view==='chat')await refreshChat();
    await refreshRail();
    if(S.view==='item')await refreshItem();
  }catch(e){
    S.failures++;S.pauseUntil=Date.now()+[2000,4000,8000][Math.min(S.failures-1,2)];
    const b=$('#banner');b.hidden=false;
    const reason=e&&e.name==='TypeError'?'连不上面板服务':(e&&e.message)||'网络错误';
    b.innerHTML='面板服务没有响应：'+esc(reason)+'。'+(S.failures<=3?'第 '+S.failures+' 次失败，稍后自动重试。':'已连续失败 '+S.failures+' 次。确认面板还在跑：./start.sh')+'<button type="button" class="button" data-act="retry">重试</button>';
  }
}

// ---- wiring
const composerEl=document.createElement('div');
composerEl.className='composer';composerEl.innerHTML='<div class="inner"><div class="box"><div class="thumbs" id="thumbs"></div><textarea id="composer-text" rows="1" placeholder="有问题尽管问" aria-label="消息" maxlength="4000"></textarea><div class="tools"><button type="button" class="icon-button" id="attach" aria-label="添加图片" title="添加图片">'+icon('clip')+'</button><input type="file" id="file" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp" multiple hidden><span class="hint" id="composer-hint"></span><button type="button" class="send" id="send" aria-label="发送" disabled></button></div></div><p class="status" id="composer-status" role="status" aria-live="polite"></p></div>';
document.addEventListener('click',async e=>{
  const zoom=e.target.closest('[data-zoom]');if(zoom){lightbox(zoom.src);return;}
  if(e.target.closest('.overlay')){$('#overlay').hidden=true;$('#overlay').innerHTML='';return;}
  if(e.target.id==='scrim'){closePanes();return;}
  if(e.target.closest('[data-item]')&&e.target.closest('a')){e.preventDefault();openItem(Number(e.target.closest('[data-item]').dataset.item));return;}
  const b=e.target.closest('button');if(!b||b.disabled)return;
  if(b.dataset.unattach!==undefined){S.attach.splice(Number(b.dataset.unattach),1);renderThumbs();return;}
  if(b.hasAttribute('data-list')){S.view='items';S.item=null;S.mainKey='';S.listSig='';closePanes();renderSide(true);renderMain();renderRail(true);return;}
  // A link into a chat carries its bot too: the chat wins, or the bot's home chat would open instead.
  if(b.dataset.chat){openChat(b.dataset.chat,b.dataset.bot);return;}
  if(b.dataset.bot){openBot(b.dataset.bot);return;}
  if(b.dataset.item){openItem(Number(b.dataset.item));return;}
  if(b.dataset.tab){S.railTab=b.dataset.tab;renderRail(true);return;}
  if(b.dataset.turnToggle){const id=b.dataset.turnToggle;if(S.open.has(id))S.open.delete(id);else S.open.add(id);renderChat(true);return;}
  if(b.dataset.choice!==undefined&&b.dataset.ask!==undefined){
    const id=b.dataset.ask,choice=b.dataset.choice;
    if(S.view==='item'){await answerAsk(id,choice==='other'?null:Number(choice),'');return;}
    S.askSel[id]=choice==='other'?'other':Number(choice);renderChat(true);const t=document.querySelector('[data-ask-text="'+CSS.escape(id)+'"]');if(t)t.focus();return;
  }
  if(b.dataset.skip!==undefined){await answerAsk(b.dataset.skip,null,'');return;}
  if(b.dataset.send!==undefined){const id=b.dataset.send,sel=S.askSel[id];if(sel===undefined||sel===null)return status('先选一个选项。',true);await answerAsk(id,sel==='other'?null:sel,sel==='other'?(S.askText[id]||'').trim():'');return;}
  if(b.dataset.auto){await act(async()=>{const out=await api('/api/automations/'+encodeURIComponent(b.dataset.id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b.dataset.auto==='every'?{action:'every',every_minutes:Number(b.value)}:{action:b.dataset.auto})});if(out&&out.ok)S.railSig='';return out;});return;}
  if(b.dataset.act){await doAct(b.dataset.act);return;}
  if(b.id==='attach'){$('#file').click();return;}
  if(b.id==='send'){send();return;}
  if(b.id==='theme'){const root=document.documentElement,next=root.dataset.theme==='dark'?'light':'dark';root.dataset.theme=next;try{localStorage.setItem('hlj-theme',next);}catch(_){ }paintTheme();return;}
  if(b.id==='side-toggle'){togglePane('sidebar',b);return;}
  if(b.id==='rail-toggle'){togglePane('rail',b);return;}
});
$('#overlay').addEventListener('keydown',e=>{if(e.key==='Escape'){$('#overlay').hidden=true;$('#overlay').innerHTML='';}});
document.addEventListener('keydown',e=>{if(e.key!=='Escape')return;if(!$('#overlay').hidden){$('#overlay').hidden=true;$('#overlay').innerHTML='';}else closePanes();});
composerEl.addEventListener('input',e=>{
  if(e.target.id==='composer-text'){autoGrow(e.target);composerState();}
  if(e.target.id==='file'){S.attach=S.attach.concat(Array.from(e.target.files||[]).slice(0,6-S.attach.length)).slice(0,6);e.target.value='';renderThumbs();}
  if(e.target.hasAttribute('data-ask-text')){S.askText[e.target.getAttribute('data-ask-text')]=e.target.value;}
  if(e.target.id==='comment-text'){S.comment=e.target.value;}
});
composerEl.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&e.target.id==='composer-text'){e.preventDefault();send();}});
document.addEventListener('scroll',e=>{if(e.target.id==='stream')S.scrolled[S.chat]=e.target.scrollHeight-e.target.scrollTop-e.target.clientHeight>=48;},true);
function paintTheme(){const dark=document.documentElement.dataset.theme==='dark';$('#theme').innerHTML=icon(dark?'sun':'moon');$('#theme').setAttribute('aria-label',dark?'切换到浅色':'切换到深色');}
function init(){
  try{const saved=localStorage.getItem('hlj-theme');if(saved)document.documentElement.dataset.theme=saved;}catch(_){ }
  paintTheme();$('#side-toggle').innerHTML=icon('menu');$('#rail-toggle').innerHTML=icon('panel');
  renderTop();renderSide(true);renderMain();tick();setInterval(tick,1000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)tick();});
}
init();
</script>
</body>
</html>'''
