#!/usr/bin/env python3
"""Live team board in the browser: kanban, epic → story → task tree, search, agent status, team chat.

  python .sdlc/bin/board_server.py [--port 8765] [--host 127.0.0.1] [--db PATH]

Reads the same board the agents write (board.py). The page polls every 1.5 s, so moves, QA verdicts,
merges and agent activity show up live. You can message any agent (or the whole team) from the page;
agents read it with `board.py inbox`. Binds to localhost by default — the page has no login.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import threading
import time
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from board import Board  # noqa: E402
from review import Review  # noqa: E402
from review_page import REVIEW_PAGE  # noqa: E402
from sdlc_core import (GATES, PHASE_KEYS, auto_gates, git, load_config, phase_models, read_controls, read_settings,  # noqa: E402
                       update_settings, write_controls, yolo)
import sandbox as SB  # noqa: E402

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Team Board</title>
<style>
:root{
  --bg:#0a0c10;--panel:#10131a;--panel2:#151922;--raise:#1a1f2a;--line:#212633;--line2:#2b3141;
  --text:#e8ebf1;--muted:#97a0b2;--faint:#5f6879;
  --blue:#6ea8fe;--green:#4ade80;--amber:#fbbf24;--red:#f87171;--violet:#a78bfa;--pink:#f472b6;--teal:#2dd4bf;
  --on:#0a0c10;--shadow:0 12px 32px rgba(0,0,0,.45);--r:12px;
}
@media (prefers-color-scheme: light){:root:not([data-theme="dark"]){
  --bg:#f4f5f8;--panel:#ffffff;--panel2:#f7f8fa;--raise:#eef0f4;--line:#e3e6ec;--line2:#d4d9e2;
  --text:#141821;--muted:#5a6273;--faint:#8b93a3;
  --blue:#1f6feb;--green:#16a34a;--amber:#b7791f;--red:#dc2626;--violet:#6d4fd8;--pink:#d6337f;--teal:#0f8a7a;
  --on:#ffffff;--shadow:0 12px 32px rgba(20,30,50,.14);}}
:root[data-theme="light"]{
  --bg:#f4f5f8;--panel:#ffffff;--panel2:#f7f8fa;--raise:#eef0f4;--line:#e3e6ec;--line2:#d4d9e2;
  --text:#141821;--muted:#5a6273;--faint:#8b93a3;
  --blue:#1f6feb;--green:#16a34a;--amber:#b7791f;--red:#dc2626;--violet:#6d4fd8;--pink:#d6337f;--teal:#0f8a7a;
  --on:#ffffff;--shadow:0 12px 32px rgba(20,30,50,.14);}
*{box-sizing:border-box}
[hidden]{display:none!important}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--text);font:13.5px/1.45 Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  -webkit-font-smoothing:antialiased;display:flex;flex-direction:column;overflow:hidden}
button,input,select,textarea{font:inherit;color:inherit}
a{color:var(--blue);text-decoration:none} a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--blue);outline-offset:2px;border-radius:6px}
.mono{font-family:ui-monospace,"JetBrains Mono","SF Mono",Menlo,Consolas,monospace;font-size:.93em}
.sub{color:var(--muted);font-size:12px}
.grow{flex:1}
::-webkit-scrollbar{width:10px;height:10px} ::-webkit-scrollbar-thumb{background:var(--line2);border-radius:99px;border:3px solid transparent;background-clip:padding-box}
::-webkit-scrollbar-track{background:transparent}
.scroll{overflow:auto;scrollbar-width:thin;scrollbar-color:var(--line2) transparent}

/* ---------- header ---------- */
header{flex:none;display:flex;align-items:center;gap:14px;padding:12px 18px;border-bottom:1px solid var(--line);background:var(--panel)}
.brand{display:flex;align-items:center;gap:11px;min-width:180px;flex:0 1 300px}
.brand .sub{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pills .pill.opt{display:none}
@media (min-width:1700px){.pills .pill.opt{display:inline-flex}}
.logo{width:32px;height:32px;border-radius:9px;flex:none;display:grid;place-items:center;color:#fff;font-weight:800;
  background:linear-gradient(140deg,var(--blue),var(--violet));box-shadow:inset 0 0 0 1px rgba(255,255,255,.12)}
h1{margin:0;font-size:15px;font-weight:700;letter-spacing:-.01em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pills{display:flex;gap:6px;flex-wrap:wrap}
.pill{display:inline-flex;align-items:center;gap:6px;height:26px;padding:0 10px;border-radius:99px;border:1px solid var(--line);
  font-size:12px;color:var(--muted);background:var(--panel2);white-space:nowrap}
.pill b{color:var(--text);font-weight:600}
.pill.alert{color:var(--pink);border-color:color-mix(in srgb,var(--pink) 45%,var(--line));background:color-mix(in srgb,var(--pink) 10%,var(--panel2));cursor:pointer}
.dot{width:8px;height:8px;border-radius:50%;background:var(--faint);flex:none}
.tabs{display:flex;gap:2px;padding:2px;border-radius:10px;border:1px solid var(--line);background:var(--panel2);flex:none}
.tab{display:inline-flex;align-items:center;gap:7px;height:28px;padding:0 13px;border:0;border-radius:8px;background:none;color:var(--muted);
  font:600 12.5px/1 inherit;cursor:pointer}
.tab:hover{color:var(--text)} .tab[aria-selected="true"]{background:var(--panel);color:var(--text);box-shadow:0 1px 2px rgba(0,0,0,.25),inset 0 0 0 1px var(--line)}
.tab .cnt{min-width:18px;height:18px;padding:0 5px;border-radius:99px;background:var(--pink);color:#fff;font-size:10.5px;font-weight:800;
  display:inline-grid;place-items:center}
#reviewView{flex:1;min-height:0;width:100%;border:0;display:block;background:var(--bg)}
#reviewView[hidden]{display:none}
.runsel{height:30px;max-width:260px;border-radius:9px;border:1px solid var(--line);background:var(--panel2);color:var(--text);font:600 12px/1 inherit;padding:0 8px}
.yolo{display:inline-flex;align-items:center;gap:8px;height:32px;padding:0 10px 0 12px;border-radius:10px;border:1px solid var(--line);background:var(--panel2);
  color:var(--muted);font:700 12px/1 inherit;cursor:pointer;flex:none;letter-spacing:.04em}
.yolobar{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin:0 16px 10px;padding:9px 14px;border-radius:12px;border:1px solid var(--amber);background:color-mix(in srgb,var(--amber) 10%,var(--panel2));font-size:13px;line-height:1.45}
.yolobar b{color:var(--amber)} .yolobar .grow{flex:1;min-width:220px} .yolobar[hidden]{display:none} body.hist .yolobar{display:none}
.yolo i{width:30px;height:18px;border-radius:99px;background:var(--line2);position:relative;transition:background .15s}
.yolo i:after{content:"";position:absolute;left:2px;top:2px;width:14px;height:14px;border-radius:50%;background:#fff;transition:left .15s}
.yolo[aria-checked="true"]{color:var(--amber);border-color:var(--amber);background:color-mix(in srgb,var(--amber) 10%,var(--panel2))}
.yolo[aria-checked="true"] i{background:var(--amber)} .yolo[aria-checked="true"] i:after{left:14px}
.stages{display:flex;align-items:center;gap:0;padding:10px 24px;border-bottom:1px solid var(--line);overflow-x:auto;background:var(--panel)}
.stages:empty{display:none}
.stg{display:flex;align-items:center;gap:8px;flex:none;font-size:12.5px;color:var(--muted);padding:5px 10px;border-radius:9px;border:1px solid transparent;background:none}
.stg .ic{width:18px;height:18px;border-radius:50%;display:grid;place-items:center;font-size:11px;font-weight:800;border:1.5px solid var(--line2);flex:none}
.stg small{color:var(--faint);font-size:11px}
.stg.done{color:var(--text)} .stg.done .ic{background:var(--green);border-color:var(--green);color:#04210f}
.stg.active{color:var(--text);font-weight:700} .stg.active .ic{border-color:var(--blue);box-shadow:0 0 0 3px color-mix(in srgb,var(--blue) 25%,transparent)}
.stg.active .ic:after{content:"";width:7px;height:7px;border-radius:50%;background:var(--blue);animation:pulse 1.4s infinite}
.stg.waiting{color:var(--amber);font-weight:700;border-color:color-mix(in srgb,var(--amber) 45%,transparent);background:color-mix(in srgb,var(--amber) 9%,transparent);cursor:pointer}
.stg.waiting .ic{border-color:var(--amber);background:var(--amber);color:#2a1a00}
.stg.skipped{opacity:.45} .stg.skipped .ic{border-style:dashed}
.sep{width:22px;height:1.5px;background:var(--line2);flex:none} .sep.done{background:var(--green)}
@keyframes pulse{50%{opacity:.35}}
.pre{grid-column:1/-1;align-self:start;max-width:620px;margin:40px auto;padding:26px 28px;border:1px solid var(--line);border-radius:16px;background:var(--panel);text-align:left}
.pre h3{margin:0 0 6px;font-size:18px} .pre p{color:var(--muted);margin:0 0 14px;font-size:13.5px;line-height:1.5}
.pre ul{list-style:none;padding:0;margin:0 0 16px;display:grid;gap:8px} .pre li{display:flex;gap:10px;font-size:13px;align-items:center}
.pre li b{min-width:110px} .pre li span{color:var(--muted)}
body.hist .compose,body.hist #banner,body.hist .yolo{display:none}
.histnote{margin:12px 24px 0;padding:10px 14px;border-radius:12px;border:1px dashed var(--line2);color:var(--muted);font-size:13px}
.histnote:empty{display:none}
.mtable{width:100%;border-collapse:collapse;font-size:13px} .mtable td{padding:9px 6px;border-bottom:1px solid var(--line)}
.mtable select{height:32px;border-radius:8px;border:1px solid var(--line);background:var(--panel2);color:var(--text);padding:0 8px;min-width:150px}
.mtable .def{color:var(--faint);font-size:12px}
.allrow{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:4px 0 14px}
.toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:var(--panel);border:1px solid var(--line2);border-radius:12px;padding:10px 16px;
  font-size:13px;box-shadow:var(--shadow);z-index:50;max-width:min(560px,92vw)} .toast:empty{display:none}
body.rv #banner,body.rv #now,body.rv .shell,body.rv .search{display:none}
body.rp #banner,body.rp #now,body.rp .shell,body.rp .search,body.rp #reviewView{display:none}
#reportView{flex:1;min-height:0;overflow-y:auto;padding:18px 22px 40px}
#reportView[hidden]{display:none}
.rp-wrap{max-width:1180px;margin:0 auto;display:flex;flex-direction:column;gap:16px}
.rp-head{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap} .rp-head h2{margin:0;font-size:20px} .rp-head .sub{font-size:13px}
.kpis{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px}
.kpi{border:1px solid var(--line);border-radius:12px;background:var(--panel);padding:12px 14px;min-width:0}
.kpi .v{font-weight:800;font-size:26px;line-height:1.1;letter-spacing:-.02em;font-variant-numeric:tabular-nums} .kpi .l{color:var(--muted);font-size:12px;margin-top:4px}
.kpi .v small{font-size:13px;color:var(--muted);font-weight:700}
.kpi.good .v{color:var(--green)} .kpi.warn .v{color:var(--amber)} .kpi.bad .v{color:var(--red)}
.rp-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:16px;align-items:start}
.card2{border:1px solid var(--line);border-radius:12px;background:var(--panel);padding:14px 16px;min-width:0}
.card2 h3{margin:0 0 10px;font-size:14px} .card2 h3 small{color:var(--muted);font-weight:500}
.hbar{display:grid;grid-template-columns:96px minmax(0,1fr) 64px;gap:10px;align-items:center;font-size:12.5px;padding:4px 0}
.hbar .bar{height:10px} .hbar .bar i{display:block;height:100%;border-radius:99px;background:var(--blue)} .hbar .n{text-align:right;font-variant-numeric:tabular-nums;font-weight:700}
.rtab{width:100%;border-collapse:collapse;font-size:12.5px} .rtab th{text-align:left;color:var(--muted);font-weight:600;padding:6px 8px;border-bottom:1px solid var(--line)}
.rtab td{padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top} .rtab td.num{text-align:right;font-variant-numeric:tabular-nums}
.prob{display:grid;grid-template-columns:44px minmax(0,1fr);gap:12px;padding:10px 0;border-top:1px solid var(--line)} .prob:first-of-type{border-top:0}
.prob .c{font-weight:800;font-size:20px;line-height:1;color:var(--amber);text-align:center;padding-top:2px} .prob b{font-size:13.5px} .prob p{margin:3px 0 4px;color:var(--muted);font-size:12.5px;line-height:1.45}
.prob code{font-size:11.5px;color:var(--muted);display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@media (max-width:1100px){.kpis{grid-template-columns:repeat(3,minmax(0,1fr))}.rp-grid{grid-template-columns:1fr}}
.dot.running,.dot.working{background:var(--green);animation:pulse 1.4s infinite}
.dot.helping{background:var(--violet);animation:pulse 1.4s infinite}
.dot.designing{background:var(--pink);animation:pulse 1.4s infinite}
.dot.done{background:var(--blue)} .dot.needs-human{background:var(--red)}
@keyframes pulse{0%{box-shadow:0 0 0 0 color-mix(in srgb,currentColor 0%,transparent)}50%{opacity:.5}}
.prog{display:flex;align-items:center;gap:10px;min-width:210px}
.prog .bar{flex:1}
.bar{height:6px;border-radius:99px;background:var(--raise);overflow:hidden}
.bar>i{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,var(--teal),var(--green));transition:width .5s}
.prog b{font-size:12.5px;font-variant-numeric:tabular-nums}
.search{display:flex;align-items:center;gap:8px;background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:0 10px;width:240px;height:34px;color:var(--muted);flex:0 1 240px;min-width:120px}
.search:focus-within{border-color:color-mix(in srgb,var(--blue) 60%,var(--line))}
.search input{border:0;background:transparent;outline:none;width:100%;color:var(--text)}
.search kbd{font:11px ui-monospace,monospace;border:1px solid var(--line);border-radius:5px;padding:1px 5px;color:var(--faint)}
.icon-btn{width:34px;height:34px;border-radius:10px;border:1px solid var(--line);background:var(--panel2);cursor:pointer;color:var(--muted);display:grid;place-items:center;flex:none}
.icon-btn:hover{color:var(--text)}

/* ---------- banner ---------- */
#banner:empty{display:none}
.now{flex:none;display:flex;align-items:center;gap:10px;margin:10px 18px 0;padding:9px 14px;border-radius:10px;
  background:var(--panel);border:1px solid var(--line);font-size:13px;min-height:40px;overflow:hidden}
.now:empty{display:none}
.now .lbl{font-size:10.5px;font-weight:800;letter-spacing:.08em;color:var(--faint);text-transform:uppercase;flex:none}
.now .msg{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.now .t{color:var(--faint);font-size:11.5px;flex:none;margin-left:auto}
.now.flash{animation:nowflash 1.2s ease-out}
@keyframes nowflash{0%{border-color:var(--green);box-shadow:0 0 0 3px color-mix(in srgb,var(--green) 25%,transparent)}100%{}}
.banner{flex:none;margin:12px 18px 0;padding:12px 14px;border-radius:var(--r);display:flex;gap:14px;align-items:center;
  border:1px solid color-mix(in srgb,var(--pink) 40%,var(--line));background:linear-gradient(90deg,color-mix(in srgb,var(--pink) 12%,var(--panel)),var(--panel))}
.banner .ic{width:36px;height:36px;border-radius:10px;display:grid;place-items:center;background:color-mix(in srgb,var(--pink) 20%,transparent);font-size:18px;flex:none}
.banner b{font-size:13.5px}
.banner .sub{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.btn{border:0;border-radius:9px;height:32px;padding:0 13px;font-weight:650;cursor:pointer;background:var(--blue);color:var(--on);white-space:nowrap;display:inline-flex;align-items:center;gap:6px}
.btn.ok{background:var(--green)} .btn.warn{background:var(--amber)}
.btn.ghost{background:transparent;color:var(--text);border:1px solid var(--line2)}
.btn:hover{filter:brightness(1.07)}

/* ---------- shell ---------- */
.shell{flex:1;min-height:0;display:grid;grid-template-columns:286px minmax(0,1fr) 400px;grid-template-rows:minmax(0,1fr)}
.pane{min-height:0;display:flex;flex-direction:column;border-right:1px solid var(--line)}
.pane:last-child{border-right:0;border-left:1px solid var(--line)}
.center{border-right:0}
.ph{flex:none;display:flex;align-items:center;gap:8px;padding:12px 14px 10px;font-size:11px;font-weight:700;letter-spacing:.07em;text-transform:uppercase;color:var(--faint)}
.ph .n{margin-left:auto;font-weight:600;letter-spacing:0;text-transform:none}

/* ---------- sidebar: epics & stories ---------- */
.side{background:var(--panel)}
.nav{flex:1;min-height:0;padding:0 10px 14px}
.navall{display:flex;align-items:center;gap:9px;padding:8px 10px;border-radius:9px;cursor:pointer;color:var(--muted);margin-bottom:6px}
.navall:hover,.srow:hover{background:var(--panel2)}
.navall.on,.srow.on{background:color-mix(in srgb,var(--blue) 12%,var(--panel2));color:var(--text);box-shadow:inset 2px 0 0 var(--blue)}
.epic{border:1px solid var(--line);border-radius:var(--r);background:var(--panel2);margin-bottom:10px;overflow:hidden}
.ehd{display:flex;gap:10px;align-items:center;padding:11px 12px;cursor:pointer}
.ring{--p:0;width:34px;height:34px;border-radius:50%;flex:none;display:grid;place-items:center;
  background:conic-gradient(var(--green) calc(var(--p)*1%),var(--raise) 0)}
.ring span{width:26px;height:26px;border-radius:50%;background:var(--panel2);display:grid;place-items:center;font-size:9.5px;font-weight:700;color:var(--muted)}
.ehd .t{font-weight:650;line-height:1.3;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.chev{color:var(--faint);transition:transform .15s;flex:none}
.epic.closed .chev{transform:rotate(-90deg)}
.epic.closed .stories{display:none}
.stories{border-top:1px solid var(--line);padding:6px}
.srow{display:grid;grid-template-columns:8px 1fr auto;grid-template-rows:auto auto;column-gap:9px;row-gap:5px;align-items:center;padding:8px 9px;border-radius:9px;cursor:pointer}
.srow .sd{width:8px;height:8px;border-radius:3px}
.srow .st{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:13px}
.srow .sc{font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.srow .bar{grid-column:2 / 4;height:4px}
.srow.design .st{color:var(--pink)}

/* ---------- center ---------- */
.toolbar{flex:none;display:flex;align-items:center;gap:8px;padding:12px 16px;border-bottom:1px solid var(--line)}
.seg{display:inline-flex;background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:3px}
.seg button{border:0;background:transparent;color:var(--muted);height:28px;padding:0 12px;border-radius:7px;cursor:pointer;font-weight:600;display:inline-flex;gap:6px;align-items:center}
.seg button[aria-selected="true"]{background:var(--raise);color:var(--text);box-shadow:0 1px 0 rgba(0,0,0,.2)}
.crumb{font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.crumb .sub{font-weight:500}
select{background:var(--panel2);border:1px solid var(--line);border-radius:9px;height:32px;padding:0 9px;max-width:180px}
.clear{border:0;background:transparent;color:var(--blue);cursor:pointer;font-weight:600;padding:0 4px}
.views{flex:1;min-height:0;position:relative}
.kanban{position:absolute;inset:0;display:grid;grid-template-columns:repeat(5,minmax(156px,1fr));grid-template-rows:minmax(0,1fr);gap:10px;padding:14px 16px;overflow-x:auto}
.col{min-height:0;display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--line);border-radius:var(--r);overflow:hidden}
.colh{flex:none;display:flex;align-items:center;gap:8px;padding:10px 12px;border-bottom:1px solid var(--line);font-weight:650;font-size:12.5px;
  box-shadow:inset 0 2px 0 var(--c)}
.colh .sw{width:8px;height:8px;border-radius:50%;background:var(--c)}
.colh .n{margin-left:auto;color:var(--muted);background:var(--raise);border-radius:99px;padding:0 8px;font-size:11.5px;font-weight:600;font-variant-numeric:tabular-nums}
.cards{flex:1;min-height:0;padding:9px;display:flex;flex-direction:column;gap:8px}
.card{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:10px 11px 10px 13px;cursor:pointer;position:relative;
  transition:border-color .15s,transform .15s,box-shadow .15s}
.card::before{content:"";position:absolute;left:0;top:9px;bottom:9px;width:3px;border-radius:0 3px 3px 0;background:var(--sc,var(--line2))}
.card:hover{border-color:var(--line2);transform:translateY(-1px);box-shadow:0 6px 16px rgba(0,0,0,.18)}
.card.live{border-color:color-mix(in srgb,var(--green) 55%,var(--line))}
.card.design{border-style:dashed;border-color:color-mix(in srgb,var(--pink) 50%,var(--line));--sc:var(--pink)}
.card .top{display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--faint)}
.card .top .grow{min-width:0} .card .top .mono{white-space:nowrap}
.card .ttl{margin:5px 0 9px;font-weight:600;line-height:1.35;color:var(--text)}
.card .foot{display:flex;align-items:center;gap:5px;flex-wrap:wrap}
.livebar.wait{color:var(--muted)}
.livebar{margin-top:8px;padding-top:7px;border-top:1px dashed var(--line);font-size:11.5px;color:var(--green);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;word-break:break-word}
.livebar.pink{color:var(--pink)}
.prog-card{margin-top:8px}.prog-card .bar{height:5px}
.prog-meta{display:flex;gap:8px;font-size:11px;color:var(--muted);margin-top:5px;font-variant-numeric:tabular-nums}
.prog-meta .ok{color:var(--green)}
.tag{font-size:11px;height:20px;display:inline-flex;align-items:center;padding:0 7px;border-radius:6px;white-space:nowrap;max-width:140px;overflow:hidden;text-overflow:ellipsis;
  background:color-mix(in srgb,var(--sc) 14%,transparent);color:var(--sc);border:1px solid color-mix(in srgb,var(--sc) 30%,transparent)}
.costbox{display:flex;flex-direction:column;align-items:flex-end;line-height:1.1;padding:0 6px;cursor:help}
.costbox b{font-size:15px;font-variant-numeric:tabular-nums}
.costbox span{font-size:10.5px;color:var(--faint);text-transform:uppercase;letter-spacing:.04em}
.chip.cost{font-variant-numeric:tabular-nums;color:var(--text)}
.chip{font-size:11px;height:20px;display:inline-flex;align-items:center;gap:3px;padding:0 6px;border-radius:6px;color:var(--muted);border:1px solid var(--line);white-space:nowrap}
.chip.red{color:var(--red);border-color:color-mix(in srgb,var(--red) 40%,var(--line))}
.chip.amber{color:var(--amber);border-color:color-mix(in srgb,var(--amber) 40%,var(--line))}
.chip.pink{color:var(--pink);border-color:color-mix(in srgb,var(--pink) 40%,var(--line))}
.av{width:30px;height:30px;border-radius:9px;display:grid;place-items:center;font-weight:800;font-size:11px;color:#0a0c10;flex:none}
.av.developer{background:var(--blue)} .av.qa{background:var(--green)} .av.planner,.av.helper{background:var(--violet)}
.av.human,.av.lead{background:var(--amber)} .av.designer{background:var(--pink)} .av.architect,.av.planner{background:var(--violet)} .av.sync{background:var(--teal)}
.av.mini{width:20px;height:20px;border-radius:6px;font-size:9px}
.empty{color:var(--faint);font-size:12px;text-align:center;padding:22px 8px}
.empty.big{padding:60px 20px;font-size:13px}

/* list view */
.list{position:absolute;inset:0;padding:14px 16px}
.grp{background:var(--panel);border:1px solid var(--line);border-radius:var(--r);margin-bottom:12px;overflow:hidden}
.gh{position:sticky;top:0;z-index:1;display:flex;align-items:center;gap:10px;padding:10px 14px;background:var(--panel);border-bottom:1px solid var(--line);cursor:pointer}
.gh .t{font-weight:650}
.gh .bar{width:110px}
.grp.closed .rows{display:none} .grp.closed .chev{transform:rotate(-90deg)} .grp.closed .gh{border-bottom:0}
.row{display:grid;grid-template-columns:58px minmax(0,1fr) 118px 64px 64px 110px;gap:12px;align-items:center;padding:9px 14px;border-bottom:1px solid var(--line);cursor:pointer}
.row:last-child{border-bottom:0}
.row:hover{background:var(--panel2)} .row>.badge{justify-self:start}
.row .ti{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:550}
.rowh{cursor:default;color:var(--faint);font-size:11px;text-transform:uppercase;letter-spacing:.06em;font-weight:700;background:var(--panel2)}
.rowh:hover{background:var(--panel2)}
.badge{display:inline-flex;align-items:center;gap:6px;height:22px;padding:0 9px;border-radius:99px;font-size:11.5px;font-weight:600;white-space:nowrap;
  color:var(--c);background:color-mix(in srgb,var(--c) 12%,transparent)}
.badge::before{content:"";width:6px;height:6px;border-radius:50%;background:var(--c)}
.s-todo{--c:var(--muted)} .s-in_progress{--c:var(--blue)} .s-blocked{--c:var(--red)} .s-in_qa{--c:var(--amber)} .s-done{--c:var(--green)} .s-review{--c:var(--pink)}

/* ---------- right: team + activity ---------- */
.right{background:var(--panel)}
.agents{flex:none;max-height:38%;padding:0 10px 8px}
.ag{display:flex;gap:10px;align-items:center;padding:8px;border-radius:10px}
.ag:hover{background:var(--panel2)}
.ag .nm{display:flex;align-items:center;gap:6px;font-weight:650}
.ag .nm .sub{font-weight:500}
.ag .act{color:var(--muted);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ag .cost{margin-left:auto;text-align:right;font-size:11.5px;color:var(--faint);white-space:nowrap;font-variant-numeric:tabular-nums}
.divider{height:1px;background:var(--line);flex:none}
.feedh{display:flex;align-items:center}
.feedh label{margin-left:auto;display:flex;gap:6px;align-items:center;text-transform:none;letter-spacing:0;font-weight:500;color:var(--muted);cursor:pointer}
.feed{flex:1;min-height:0;padding:2px 6px 8px}
.ev{display:flex;gap:9px;padding:7px 8px;font-size:12.5px;border-radius:9px}
.ev .av{width:24px;height:24px;border-radius:7px;font-size:9px}
.ev .who{font-weight:650}
.ev .when{color:var(--faint);font-size:11px;margin-left:5px}
.ev .txt{color:var(--muted);word-break:break-word;display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}
.ev.msg .txt{color:var(--text);background:var(--panel2);border:1px solid var(--line);border-radius:4px 10px 10px 10px;padding:7px 9px;margin-top:3px;-webkit-line-clamp:8}
.ev.qa-pass .txt{color:var(--green)} .ev.qa-fail .txt{color:var(--red)} .ev.merge .txt{color:var(--teal)}
.compose{flex:none;display:flex;gap:6px;padding:10px;border-top:1px solid var(--line)}
.compose select{max-width:110px}
.compose input{flex:1;min-width:0;background:var(--panel2);border:1px solid var(--line);border-radius:9px;height:32px;padding:0 10px;outline:none}
.compose input:focus{border-color:color-mix(in srgb,var(--blue) 60%,var(--line))}

/* ---------- left rail: team cards ---------- */
.lseg{flex:none;display:flex;gap:2px;margin:12px 12px 4px;padding:3px;border-radius:10px;border:1px solid var(--line);background:var(--panel2)}
.lseg button{flex:1;height:30px;border:0;border-radius:7px;background:none;color:var(--muted);font-weight:650;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px}
.lseg button[aria-selected="true"]{background:var(--raise);color:var(--text)}
.lseg .n{font-size:11px;font-weight:600;color:var(--faint)}
.side .agents{flex:1;min-height:0;max-height:none;padding:8px 12px 14px;display:flex;flex-direction:column;gap:8px}
.acard{display:block;width:100%;text-align:left;padding:11px 12px;border-radius:11px;border:1px solid var(--line);background:var(--panel2);cursor:pointer;color:inherit;font:inherit;position:relative}
.acard:hover{border-color:var(--line2)}
.acard.sel{border-color:var(--blue);background:color-mix(in srgb,var(--blue) 8%,var(--panel2))}
.acard.needs{border-color:var(--amber);box-shadow:inset 3px 0 0 var(--amber)}
.acard .r1{display:flex;align-items:center;gap:10px}
.acard .nm{font-weight:650;display:flex;gap:6px;align-items:baseline;min-width:0}
.acard .role{color:var(--muted);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.acard .t{margin-left:auto;color:var(--faint);font-size:11.5px;font-variant-numeric:tabular-nums;white-space:nowrap}
.acard .r2{display:flex;align-items:center;gap:6px;margin-top:9px;flex-wrap:wrap}
.acard .note{margin-top:7px;font-size:12px;line-height:1.4;color:var(--muted);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;word-break:break-word}
.acard.needs .note{color:var(--amber)}
.acard .key{font:11px ui-monospace,monospace;color:var(--muted);border:1px solid var(--line2);border-radius:5px;padding:1px 6px}
.acard .kbd{position:absolute;right:10px;bottom:9px;font:10px ui-monospace,monospace;color:var(--faint)}
.st{display:inline-flex;align-items:center;gap:6px;height:21px;padding:0 9px;border-radius:99px;font-size:11px;font-weight:700;white-space:nowrap}
.st::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.st.working{color:var(--blue);background:color-mix(in srgb,var(--blue) 14%,transparent)}
.st.working::before{animation:pulse 1.4s infinite}
.st.needs{color:var(--amber);background:color-mix(in srgb,var(--amber) 16%,transparent)}
.st.idle{color:var(--muted);background:color-mix(in srgb,var(--muted) 14%,transparent)}
.st.done{color:var(--green);background:color-mix(in srgb,var(--green) 14%,transparent)}
.av.lead{background:var(--violet)}

/* ---------- right: agent panel ---------- */
.aph{flex:none;display:flex;align-items:center;gap:12px;padding:14px 14px 12px;border-bottom:1px solid var(--line)}
.aph .av{width:38px;height:38px;border-radius:10px;font-size:12px}
.aph .nm{font-weight:700;font-size:14.5px;display:flex;gap:8px;align-items:center}
.aph .x{margin-left:auto}
.atabs{flex:none;display:flex;gap:2px;padding:8px 10px;border-bottom:1px solid var(--line)}
.atabs button{height:30px;padding:0 11px;border:0;border-radius:7px;background:none;color:var(--muted);font-weight:600;cursor:pointer;font-size:12.5px}
.atabs button[aria-selected="true"]{background:var(--raise);color:var(--text)}
.atabs button[disabled]{opacity:.4;cursor:default}
.abody{flex:1;min-height:0;padding:12px 14px}
.term{background:#070a0e;border:1px solid #1c232d;border-radius:10px;padding:12px 13px;font:12.2px/1.6 ui-monospace,"JetBrains Mono",Menlo,Consolas,monospace;color:#c9d1db;min-height:100%}
.term .l{white-space:pre-wrap;word-break:break-word}
.term .l .ts{color:#5f6879;margin-right:8px}
.term .cmd{color:#e6eaf0} .term .edit{color:#56d364} .term .think{color:#c6a0ff} .term .msg{color:#f5b547} .term .browser{color:#7fb4ff} .term .read{color:#8b95a3}
.term .cursor{display:inline-block;width:7px;height:13px;background:#7fb4ff;vertical-align:-2px;animation:pulse 1s infinite}
.kv2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin:12px 0}
.kv2 div{padding:9px 10px;border-radius:9px;background:var(--panel2);border:1px solid var(--line)}
.kv2 span{display:block;font-size:11px;color:var(--faint)} .kv2 b{font-size:13px;font-variant-numeric:tabular-nums}
.bub{display:flex;flex-direction:column;align-items:flex-start;margin-bottom:10px}
.bub.me{align-items:flex-end}
.bub .quote{font-size:11.5px;color:var(--muted);border-left:2px solid var(--line2);padding:1px 0 1px 7px;margin:0 0 4px;max-width:88%}
.chip.reply{color:var(--blue);border-color:color-mix(in srgb,var(--blue) 40%,var(--line));font-weight:700}
.bub .w{font-size:11px;color:var(--faint);margin-bottom:3px}
.bub .b{max-width:88%;padding:8px 11px;border-radius:10px;background:var(--panel2);border:1px solid var(--line);line-height:1.45;white-space:pre-wrap;word-break:break-word}
.bub.me .b{background:color-mix(in srgb,var(--blue) 14%,var(--panel2));border-color:color-mix(in srgb,var(--blue) 35%,var(--line))}
.feedwrap{flex:1;min-height:0;display:flex;flex-direction:column}
.feedh2{flex:none;display:flex;justify-content:flex-end;padding:8px 14px 0}
.feedh2 label{display:flex;gap:6px;align-items:center;color:var(--muted);font-size:12px;cursor:pointer}

/* ---------- needs-you inbox ---------- */
.needsbtn{display:inline-flex;align-items:center;gap:8px;height:34px;padding:0 12px;border-radius:10px;border:1px solid var(--amber);cursor:pointer;flex:none;
  background:color-mix(in srgb,var(--amber) 12%,var(--panel2));color:var(--amber);font-weight:700;font-size:12.5px}
.needsbtn .cnt{min-width:20px;height:20px;padding:0 6px;border-radius:99px;background:var(--amber);color:#1c1300;display:inline-grid;place-items:center;font-size:11.5px}
.needsbtn.pulse{animation:needsflash 1.6s ease-out}
@keyframes needsflash{0%{box-shadow:0 0 0 0 color-mix(in srgb,var(--amber) 55%,transparent)}100%{box-shadow:0 0 0 12px transparent}}
.inbox{position:fixed;top:64px;right:18px;z-index:40;width:min(460px,calc(100vw - 36px));max-height:calc(100vh - 90px);overflow:auto;
  background:var(--panel);border:1px solid var(--line2);border-radius:14px;box-shadow:var(--shadow)}
.inbox .ih{position:sticky;top:0;background:var(--panel);display:flex;align-items:center;gap:10px;padding:13px 15px;border-bottom:1px solid var(--line)}
.inbox .it{padding:13px 15px;border-bottom:1px solid var(--line)}
.inbox .it:last-child{border-bottom:0}
.inbox .r{display:flex;gap:10px;align-items:flex-start}
.inbox .kind{flex:none;font-size:10px;font-weight:800;letter-spacing:.06em;text-transform:uppercase;padding:3px 7px;border-radius:5px}
.inbox .kind.gate{color:var(--blue);background:color-mix(in srgb,var(--blue) 15%,transparent)}
.inbox .kind.question{color:var(--amber);background:color-mix(in srgb,var(--amber) 16%,transparent)}
.inbox .kind.escalated{color:var(--red);background:color-mix(in srgb,var(--red) 15%,transparent)}
.inbox .kind.design{color:var(--pink);background:color-mix(in srgb,var(--pink) 15%,transparent)}
.inbox .kind.network{color:var(--amber);background:color-mix(in srgb,var(--amber) 16%,transparent)}
.vm{font:600 9.5px/1 var(--mono,monospace);letter-spacing:.04em;padding:4px 6px;border-radius:5px;align-self:center;color:var(--muted);border:1px solid var(--line2);vertical-align:1px}
.inbox .acts{display:flex;gap:8px;justify-content:flex-end;margin-top:10px;flex-wrap:wrap}
.inbox .empty{padding:28px 16px}

/* ---------- setup (first open, and the ⚙ button) ---------- */
.box{border:1px solid var(--line);border-radius:12px;background:var(--panel);overflow:hidden}
.crow{display:flex;gap:14px;align-items:flex-start;padding:13px 16px;border-top:1px solid var(--line)}
.crow:first-child{border-top:0}
.crow .ic{width:24px;height:24px;border-radius:50%;flex:none;display:grid;place-items:center;font-weight:800;font-size:13px}
.ic.ok{color:var(--green);background:color-mix(in srgb,var(--green) 15%,transparent)}
.ic.warn{color:var(--amber);background:color-mix(in srgb,var(--amber) 15%,transparent)}
.ic.fail{color:var(--red);background:color-mix(in srgb,var(--red) 15%,transparent)}
.fixline{display:flex;gap:8px;align-items:center;margin-top:8px;flex-wrap:wrap}
.fixline code{font:12.3px ui-monospace,monospace;padding:6px 10px;border-radius:7px;background:var(--panel2);border:1px solid var(--line);max-width:100%;overflow-x:auto;white-space:nowrap}
.modes{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;padding:12px 16px 16px}
.mode{display:flex;flex-direction:column;gap:6px;padding:14px;border-radius:11px;border:1px solid var(--line2);background:var(--panel2);text-align:left;cursor:pointer;color:inherit}
.mode[aria-pressed="true"]{border-color:var(--blue);background:color-mix(in srgb,var(--blue) 9%,var(--panel2))}
.mode[disabled]{opacity:.55;cursor:not-allowed}
.mode b{font-size:15px;display:flex;justify-content:space-between;align-items:center;gap:8px}
.mode .tg{font-size:11px;font-weight:700;padding:2px 8px;border-radius:99px}
.mode span{color:var(--muted);font-size:13px;line-height:1.45}
.rrow{display:flex;align-items:center;gap:14px;padding:12px 16px;border-top:1px solid var(--line);flex-wrap:wrap}
.rrow .who{flex:1 1 220px;min-width:0} .rrow .who b{display:block} .rrow .who small{color:var(--muted);font-size:12px}
.segm{display:inline-flex;padding:3px;border-radius:9px;border:1px solid var(--line2);background:var(--panel2)}
.segm button{height:28px;padding:0 12px;border:0;border-radius:6px;background:none;color:var(--muted);font-weight:650;font-size:12px;cursor:pointer}
.segm button[aria-pressed="true"]{background:var(--raise);color:var(--text)}
.segm button[disabled]{opacity:.45;cursor:not-allowed}
.stepper{display:inline-flex;align-items:center;border:1px solid var(--line2);border-radius:9px;overflow:hidden}
.stepper button{width:32px;height:32px;border:0;background:var(--panel2);color:var(--text);font-size:16px;cursor:pointer}
.stepper b{min-width:34px;text-align:center;font-variant-numeric:tabular-nums}
.suinput{width:100%;height:36px;padding:0 10px;border-radius:8px;border:1px solid var(--line2);background:var(--panel2);color:var(--text);font:12.5px ui-monospace,monospace}
.suarea{width:100%;min-height:130px;padding:12px;border-radius:10px;border:1px solid var(--line2);background:var(--panel2);color:var(--text);font:14px/1.5 inherit;resize:vertical}
.chiprow{display:flex;gap:8px;flex-wrap:wrap}
.wm{position:fixed;inset:0;z-index:60;display:grid;place-items:center;padding:16px;background:color-mix(in srgb,#0b0f19 55%,transparent)}
.wm[hidden]{display:none}
.wmp{width:min(760px,100%);max-height:calc(100dvh - 32px);display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--line2);border-radius:16px;box-shadow:0 24px 70px rgba(0,0,0,.35);overflow:hidden}
.wmp.sm{width:min(600px,100%)}
.wmh{display:flex;gap:12px;align-items:flex-start;padding:18px 20px 14px;border-bottom:1px solid var(--line)}
.wmh h2{margin:0;font-size:20px;letter-spacing:-.01em} .wmh p{margin:4px 0 0;color:var(--muted);font-size:13.5px;line-height:1.45}
.wmb{flex:1;min-height:0;overflow-y:auto;padding:6px 20px 16px;display:flex;flex-direction:column;gap:14px}
.wmf{display:flex;align-items:center;gap:12px;padding:12px 20px;border-top:1px solid var(--line);background:var(--panel2)}
.wmf .note{flex:1;color:var(--muted);font-size:12.5px}
.wsec h3{margin:12px 0 2px;font-size:14px} .wsec>p{margin:0 0 8px;color:var(--muted);font-size:12.5px}
.box{border:1px solid var(--line);border-radius:12px;background:var(--panel);overflow:hidden}
.box .rrow:first-child,.box .crow:first-child{border-top:0}
.msel{height:32px;padding:0 8px;border-radius:8px;border:1px solid var(--line2);background:var(--panel2);color:var(--text);font-weight:600;font-size:12.5px}
.chooser{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.chooser .mode{padding:11px 12px;gap:4px} .chooser .mode b{font-size:13.5px} .chooser .mode span{font-size:12px}
.modes.two{grid-template-columns:repeat(2,minmax(0,1fr));padding:0}
details.more{border:1px solid var(--line);border-radius:12px}
details.more>summary{cursor:pointer;padding:11px 14px;font-weight:650;font-size:13.5px;list-style:none;display:flex;gap:8px;align-items:center}
details.more>summary::before{content:"▸";color:var(--muted);transition:transform .15s} details.more[open]>summary::before{transform:rotate(90deg)}
details.more>summary small{color:var(--muted);font-weight:500}
details.more .inner{padding:0 14px 14px;display:flex;flex-direction:column;gap:12px}
.setpill{white-space:nowrap;flex:none;display:inline-flex;align-items:center;gap:6px;height:30px;padding:0 11px;border-radius:99px;border:1px solid color-mix(in srgb,var(--red) 45%,var(--line));background:color-mix(in srgb,var(--red) 10%,transparent);color:var(--red);font-weight:700;font-size:12.5px;cursor:pointer}
@media (max-width:760px){.chooser,.modes.two{grid-template-columns:1fr}}


/* ---------- dialog ---------- */
dialog{border:1px solid var(--line2);background:var(--panel);color:var(--text);border-radius:16px;padding:0;width:min(780px,94vw);max-height:88vh;box-shadow:var(--shadow)}
dialog::backdrop{background:rgba(5,7,10,.62);backdrop-filter:blur(2px)}
.dh{padding:16px 18px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;gap:12px;align-items:flex-start}
.db{padding:16px 18px;overflow-y:auto;max-height:calc(88vh - 82px)}
.kv{display:grid;grid-template-columns:120px 1fr;gap:8px 14px;font-size:13px;margin:0 0 6px}
.kv dt{color:var(--muted)} .kv dd{margin:0}
.sec{font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:var(--faint);font-weight:700;margin:18px 0 8px}
ul.ac{margin:0;padding-left:18px} ul.ac li{margin:3px 0}
pre.desc{white-space:pre-wrap;margin:0;font:inherit;color:var(--muted)}
.kid{display:flex;gap:10px;align-items:center;padding:7px 0;border-bottom:1px solid var(--line);cursor:pointer}

/* ---------- responsive ---------- */
@media (max-width:1500px){.shell{grid-template-columns:256px minmax(0,1fr) 350px}.prog{min-width:110px}body:not(.searching) .search{display:none}.runsel{max-width:210px}}
@media (max-width:1060px){
  body{overflow:auto;height:auto} html{height:auto}
  .shell{display:flex;flex-direction:column}
  .pane{border:0;border-bottom:1px solid var(--line)} .pane:last-child{border-left:0}
  .nav{max-height:280px} .views{height:auto}
  .kanban{position:static;grid-template-rows:auto;grid-template-columns:repeat(5,minmax(240px,1fr))} .col{max-height:70vh}
  .list{position:static} .agents{max-height:none} .feed{max-height:60vh}
  header{flex-wrap:wrap} .search{width:100%;order:9} .prog{min-width:160px}
}
@media (max-width:640px){
  header,.toolbar,.kanban,.list{padding-left:16px;padding-right:16px}
  .banner{margin:12px 16px 0;flex-wrap:wrap} .banner .grow{flex-basis:calc(100% - 52px)} .banner .btn{flex:1;justify-content:center}
  .row{grid-template-columns:52px minmax(0,1fr) 104px}.row .hide-s{display:none}
  .pills .pill:not(:first-child){display:none}
}
</style>
</head>
<body>
<header>
  <div class="brand"><div class="logo" aria-hidden="true">
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12.5 9.5 18 20 6.5"/></svg></div>
    <div style="min-width:0"><h1 id="title">Team Board</h1><div class="sub" id="subtitle">loading…</div></div></div>
  <nav class="tabs" role="tablist" aria-label="Board or review">
    <button class="tab" role="tab" data-tab="board" aria-selected="true">Board</button>
    <button class="tab" role="tab" data-tab="review" aria-selected="false">Review <span class="cnt" id="rvcount" hidden></span></button>
    <button class="tab" role="tab" data-tab="report" aria-selected="false">Report</button></nav>
  <select id="runSel" class="runsel" aria-label="Which run" title="Runs: the live one and earlier ones"></select>
  <div class="pills">
    <span class="pill"><span class="dot" id="rundot"></span><b id="runstate">—</b></span>
    <span class="pill opt">tracker <b id="tracker">internal</b></span>
    <span class="pill opt">branch <b class="mono" id="branch">—</b></span>
  </div>
  <div class="grow"></div>
  <button class="setpill" id="setupPill" hidden title="Something the team needs is missing on this machine"></button>
  <button class="btn ok" id="newRun" title="Tell the team what to build">▶ Start team</button>
  <button class="btn warn" id="stopRun" hidden title="Stop the run the board started">■ Stop run</button>
  <div class="costbox" id="costTotal" hidden></div>
  <div class="prog" title="Tasks done"><div class="bar"><i id="progbar" style="width:0"></i></div><b id="progtxt">0/0</b></div>
  <button class="needsbtn" id="inboxBtn" aria-haspopup="dialog" aria-expanded="false" hidden title="Everything waiting on you">
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 21V4"/><path d="M4 4h12l-2 4 2 4H4"/></svg>
    Needs you <span class="cnt" id="inboxN">0</span></button>
  <label class="search"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
    <input id="q" placeholder="Search tasks, stories, agents…" aria-label="Search"><kbd>/</kbd></label>
  <button class="yolo" id="yolo" role="switch" aria-checked="false" title="YOLO: no approvals are asked. Pushes to main and production deploys still need you.">YOLO <i></i></button>
  <button class="icon-btn" id="settings" title="Team and settings" aria-label="Team and settings">
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg></button>
  <button class="icon-btn" id="theme" title="Toggle light / dark" aria-label="Toggle light or dark theme">
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg></button>
</header>
<div class="inbox" id="inbox" role="dialog" aria-label="Needs you" hidden></div>
<div class="stages" id="stages" aria-label="Where the run is"></div>
<div class="yolobar" id="yolobar" role="status" hidden></div>
<div class="histnote" id="histnote"></div>
<div id="banner"></div>
<div id="now" class="now" aria-live="polite"></div>
<iframe id="reviewView" title="Review room" hidden></iframe>
<main id="reportView" hidden aria-label="Run report"></main>
<div class="shell">
  <aside class="pane side" aria-label="Team and stories">
    <div class="lseg" role="tablist" aria-label="Team or stories">
      <button role="tab" data-left="team" aria-selected="true">Team <span class="n" id="teamcount"></span></button>
      <button role="tab" data-left="stories" aria-selected="false">Stories <span class="n" id="sidecount"></span></button></div>
    <div class="agents scroll" id="team"></div>
    <nav class="nav scroll" id="nav" hidden></nav>
  </aside>
  <section class="pane center" aria-label="Work">
    <div class="toolbar">
      <div class="seg" role="tablist">
        <button role="tab" data-view="board" aria-selected="true">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="10" y="4" width="5" height="11" rx="1.5"/><rect x="17" y="4" width="4" height="7" rx="1.5"/></svg>Board</button>
        <button role="tab" data-view="list" aria-selected="false">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></svg>List</button>
      </div>
      <div class="crumb" id="crumb"></div>
      <div class="grow"></div>
      <select id="fwho" aria-label="Filter by agent"><option value="">Everyone</option></select>
    </div>
    <div class="views">
      <div id="board" class="kanban"></div>
      <div id="list" class="list scroll" hidden></div>
    </div>
  </section>
  <aside class="pane right" aria-label="Agent detail">
    <div class="aph" id="aph"></div>
    <div class="atabs" role="tablist" id="atabs" aria-label="Agent views">
      <button role="tab" data-atab="live" aria-selected="false">Live</button>
      <button role="tab" data-atab="task" aria-selected="false">Task</button>
      <button role="tab" data-atab="msgs" aria-selected="false">Messages</button>
      <button role="tab" data-atab="feed" aria-selected="true">Team feed</button></div>
    <div class="abody scroll" id="alive" hidden></div>
    <div class="abody scroll" id="atask" hidden></div>
    <div class="abody scroll" id="amsgs" hidden></div>
    <div class="feedwrap" id="feedwrap">
      <div class="feedh2"><label><input type="checkbox" id="onlymsg"> messages only</label></div>
      <div class="feed scroll" id="feed" aria-live="polite"></div></div>
    <form class="compose" id="compose">
      <select id="to" aria-label="Recipient"><option value="all">@all</option></select>
      <input id="msg" placeholder="Message the team…" autocomplete="off" aria-label="Message">
      <button class="btn" type="submit">Send</button>
    </form>
  </aside>
</div>
<dialog id="setdlg"><div class="dh"><div><div class="sub">Run settings</div><h2 style="margin:4px 0 0;font-size:18px">Models per phase</h2></div>
  <button class="icon-btn" id="setclose" aria-label="Close">✕</button></div>
  <div class="db"><p class="sub" style="margin:0 0 12px">Every agent the kit starts for a phase uses this model, from its next run on. "Config" keeps
  <span class="mono">.sdlc/config.json</span>. In <span class="mono">/sdlc:loop</span> the intent, spec and plan are written by your own Claude Code session: switch that with <span class="mono">/model</span>.</p>
  <div class="allrow"><b style="font-size:13px">All phases:</b><span id="allbtns"></span></div>
  <table class="mtable" id="mtable"></table>
  <div class="allrow" style="margin-top:16px"><button class="btn ok" id="msave">Save</button><span class="sub" id="mnote"></span></div></div></dialog>
<div class="wm" id="setup" role="dialog" aria-modal="true" aria-labelledby="suTitle" hidden><div class="wmp">
  <div class="wmh"><div class="grow"><h2 id="suTitle">Welcome</h2><p id="suSub"></p></div>
    <button class="icon-btn" id="suClose" aria-label="Close">✕</button></div>
  <div class="wmb" id="suBody"></div>
  <div class="wmf"><span class="note">Saved to <span class="mono">sdlc.yaml</span>. Agents don't start until you press <b>Start team</b>.</span>
    <button class="btn" id="suSave">Create team</button></div></div></div>
<div class="wm" id="checks" role="dialog" aria-modal="true" aria-labelledby="ckTitle" hidden><div class="wmp">
  <div class="wmh"><div class="grow"><h2 id="ckTitle">Get this machine ready</h2><p id="ckSub"></p></div>
    <button class="icon-btn" data-close="checks" aria-label="Close">✕</button></div>
  <div class="wmb"><div class="box" id="ckList" style="margin-top:12px"></div></div>
  <div class="wmf"><span class="note">Run the command in a terminal, then check again.</span>
    <button class="btn ghost" id="ckAgain">Check again</button><button class="btn" id="ckDone">Done</button></div></div></div>
<div class="wm" id="startDlg" role="dialog" aria-modal="true" aria-labelledby="stTitle" hidden><div class="wmp sm">
  <div class="wmh"><div class="grow"><h2 id="stTitle">What should the team build?</h2>
    <p>Describe it like you would to a colleague. The lead turns it into a spec and a plan, then hands out tasks.</p></div>
    <button class="icon-btn" data-close="startDlg" aria-label="Close">✕</button></div>
  <div class="wmb"><textarea class="suarea" id="stIdea" style="margin-top:12px" placeholder="e.g. Let people edit an expense: PUT /api/expenses/{id} with the same validation as POST, and an Edit button in the list"></textarea>
    <label style="display:flex;gap:8px;align-items:center;font-size:13px"><input type="checkbox" id="stTeam" checked> Team: stories, tasks and several agents <span class="sub">(off: one agent works through the plan)</span></label>
    <div class="chiprow" id="stSummary"></div></div>
  <div class="wmf"><span class="note" id="stNote"></span><button class="btn ghost" id="stEdit">Team settings</button><button class="btn ok" id="stGo">Start team</button></div></div></div>
<div class="toast" id="toast" role="status"></div>
<dialog id="dlg"><div class="dh"><div style="min-width:0"><div class="sub mono" id="dkey"></div><h2 id="dtitle" style="margin:4px 0 0;font-size:18px;letter-spacing:-.01em"></h2></div>
  <button class="icon-btn" id="dclose" aria-label="Close">✕</button></div><div class="db" id="dbody"></div></dialog>
<script>
const COLS=[["todo","To Do","var(--muted)"],["in_progress","In Progress","var(--blue)"],["blocked","Blocked","var(--red)"],["in_qa","Review & QA","var(--amber)"],["done","Done","var(--green)"]];
const LABEL=Object.assign(Object.fromEntries(COLS.map(c=>[c[0],c[1]])),{in_qa:"In QA",review:"Needs approval"});
const COLOF=st=>st==="review"?"in_qa":st;
const STORY_COLORS=["var(--violet)","var(--teal)","var(--amber)","var(--blue)","var(--pink)","var(--green)","var(--red)"];
let S={review:{},stages:{},controls:{},runs:[],items:[],agents:[],events:[],messages:[],meta:{},progress:{},live:{},cost:{},attention:{},now:0},since=0,view="board",openKey=null,fstory="",lastSig="";
let sel=null,atab="feed",left="team",inboxOpen=false,lastInbox=0;
const closedEpics=new Set(),closedGroups=new Set();
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const ini=n=>{n=n||"?";const m=n.match(/^([a-z])[a-z]*-(\d+)$/i);return m?(m[1]+m[2]).toUpperCase():n.replace(/[^a-z0-9]/gi,"").slice(0,2).toUpperCase()||"?"};
const roleOf=n=>{const a=S.agents.find(x=>x.name===n);return a?a.role:(n==="human"?"human":n==="sync"?"sync":n==="lead"?"lead":"developer")};
const ago=ts=>{if(!ts)return"";const s=Math.max(0,(Date.now()-Date.parse(ts))/1000);return s<60?Math.floor(s)+"s":s<3600?Math.floor(s/60)+"m":s<86400?Math.floor(s/3600)+"h":Math.floor(s/86400)+"d"};
const store={get(k){try{return localStorage.getItem(k)}catch(e){return null}},set(k,v){try{localStorage.setItem(k,v)}catch(e){}}};
const badge=st=>`<span class="badge s-${esc(st)}">${esc(LABEL[st]||st)}</span>`;
const items=t=>S.items.filter(i=>i.type===t);
function storyColor(k){const i=items("story").findIndex(s=>s.key===k);return STORY_COLORS[(i<0?0:i)%STORY_COLORS.length]}
function pct(list){const d=list.filter(t=>t.status==="done").length;return list.length?Math.round(100*d/list.length):0}
function match(t,q){if(!q)return true;const story=S.items.find(i=>i.key===t.parent_key)||{};
  return [t.key,t.title,t.description,t.assignee,t.qa_by,LABEL[t.status],story.title,story.key,(t.files||[]).join(" ")].join(" ").toLowerCase().includes(q)}
function work(){const q=$("q").value.trim().toLowerCase(),fw=$("fwho").value;
  return S.items.filter(i=>(i.type==="task"||i.type==="design")&&match(i,q)
    &&(!fstory||(fstory==="design"?i.type==="design":i.parent_key===fstory))
    &&(!fw||i.assignee===fw||(i.qa_by||"").endsWith(fw)))}
const BUSY=["working","helping","designing"];
function curKey(a){const j=((S.meta.tl||{}).jobs||{})[a.name];if(!j||!(j.keys||[]).length)return a.item_key;
  if(j.kind!=="developer")return j.keys[0];
  return j.keys.find(k=>(S.items.find(i=>i.key===k)||{}).status==="in_progress")||j.keys[j.keys.length-1]}
function agentCost(a){const lc=(S.cost||{}).agents||{};const v=lc[a.name]!=null?lc[a.name]:a.cost;
  return v?`${a.runs?a.runs+" runs<br>":""}$${v.toFixed(2)}`:""}
function cardCost(t){const v=((S.cost||{}).tasks||{})[t.key];return v>=0.005?`<span class="chip cost" title="API-equivalent cost of the work on this card so far">$${v.toFixed(2)}</span>`:""}
function liveOn(t){const key=t.key,jobs=(S.meta.tl||{}).jobs;
  if(jobs){for(const [name,j] of Object.entries(jobs)){if(!(j.keys||[]).includes(key))continue;
      const a=S.agents.find(x=>x.name===name)||{name,status:"working",activity:""};
      if(j.kind==="developer"){if(t.status!=="in_progress")continue;  // handed in: the developer is on its next task
        const cur=j.keys.find(k=>(S.items.find(i=>i.key===k)||{}).status==="in_progress");if(cur===key)return a}
      else return a}
    return null}
  return S.agents.find(a=>a.item_key===key&&BUSY.includes(a.status)&&!(t.status==="in_qa"&&roleOf(a.name)==="developer"))}
const dur=sec=>sec==null?"":sec<60?`${Math.floor(sec)}s`:sec<3600?`${Math.floor(sec/60)}m`:`${Math.floor(sec/3600)}h ${Math.floor(sec%3600/60)}m`;
function jobOf(name){return ((S.meta.tl||{}).jobs||{})[name]}
function lastSaid(name){const e=[...S.events].reverse().find(x=>x.actor===name&&(x.kind==="comment"||x.kind==="message"));
  return e?{text:e.text.slice(0,120),age:S.now-Date.parse(e.ts)/1000}:null}
function liveText(a,key){let c;const j=jobOf(a.name);const p=key?(S.progress||{})[key]:null;const bits=[];
  const lv=(S.live||{})[a.name];const lvAge=lv?S.now-Date.parse(lv.ts)/1000:null;
  if(lv&&lvAge<900)bits.push(`${lv.text} (${dur(lvAge)} ago)`);
  else if((c=lastSaid(a.name))&&c.age<900)bits.push(`💬 ${c.text} (${dur(c.age)} ago)`);
  else if(p&&p.last_file)bits.push(`editing ${p.last_file.split("/").slice(-2).join("/")} (${dur(S.now-p.last_change)} ago)`);
  else if(a.activity&&!/^assigned:/.test(a.activity))bits.push(a.activity);
  if(j&&j.started)bits.push(`${dur(S.now-j.started)} on it`);
  return bits.join(" · ")||a.activity||a.status}
function keepScroll(fn){const ids=["nav","list","team","feed","atask","amsgs"];const pos={};
  ids.forEach(id=>{const e=$(id);if(e)pos[id]=e.scrollTop});
  const cols={};document.querySelectorAll(".cards[data-col]").forEach(c=>cols[c.dataset.col]=c.scrollTop);
  const bx=$("board").scrollLeft;const db=document.querySelector(".db");const dbs=db?db.scrollTop:0;
  fn();
  ids.forEach(id=>{if(id!=="feed"&&$(id))$(id).scrollTop=pos[id]||0});
  document.querySelectorAll(".cards[data-col]").forEach(c=>c.scrollTop=cols[c.dataset.col]||0);
  $("board").scrollLeft=bx;const db2=document.querySelector(".db");if(db2)db2.scrollTop=dbs}

/* header + banner */
function renderHeader(){const m=S.meta,ts=items("task"),d=ts.filter(t=>t.status==="done").length;
  $("title").textContent=m.project?`${m.project} · team board`:"Team Board";
  const lc=S.cost||{},cost=lc.total||S.agents.reduce((s,a)=>s+(a.cost||0),0);
  $("subtitle").textContent=(m.change||"no change loaded")+(cost?` · $${cost.toFixed(2)} API-equivalent`:"");
  $("subtitle").title=cost?`What this run would cost on the Claude API (on a subscription you pay the plan).\n`+
    Object.entries(lc.agents||{}).sort((a,b)=>b[1]-a[1]).map(([k,v])=>`${k}: $${v.toFixed(2)}`).join("\n")+
    (lc.calls?`\n${lc.calls} model calls · ${Math.round(100*(lc.cache_share||0))}% from cache`:""):"";
  const ct=$("costTotal");if(ct){ct.hidden=!cost;ct.innerHTML=`<b>$${(cost||0).toFixed(2)}</b><span>total cost</span>`;ct.title=$("subtitle").title}
  $("runstate").textContent=m.status||"idle";$("rundot").className="dot "+(m.status||"");
  $("tracker").textContent=m.tracker||"internal";$("branch").textContent=m.integration_branch||"—";
  $("progtxt").textContent=`${d}/${ts.length}`;$("progbar").style.width=(ts.length?100*d/ts.length:0)+"%";
  const esc_=(m.escalated||[]).length,rev=S.items.filter(i=>i.type==="design"&&i.status==="review").length,n=S.review.count??(esc_+rev);
  $("rvcount").hidden=!n;$("rvcount").textContent=n;
  const ni=inboxItems().length;document.title=(ni?`(${ni}) `:"")+(m.project?`${m.project} · board`:"Team Board");
  renderStages();renderControls();renderRuns()}
const STICON={done:"✓",waiting:"!",skipped:"–",pending:"",active:""};
function renderStages(){const st=(S.stages||{}).stages||[];
  $("stages").innerHTML=st.map((x,i)=>`${i?`<span class="sep ${st[i-1].state==="done"?"done":""}"></span>`:""}<button class="stg ${x.state}" ${x.state==="waiting"?`data-stage="${esc(x.key)}"`:""}
    title="${esc(x.label)}: ${esc(x.state)}${x.note?" · "+esc(x.note):""}"><span class="ic">${STICON[x.state]||""}</span>${esc(x.label)}${x.note?` <small>${esc(x.note)}</small>`:""}</button>`).join("");
  $("histnote").textContent=S.view?`You are looking at an earlier run (${S.view}). It is read-only — pick the live run above to act.`:""}
function renderControls(){const c=S.controls||{};$("yolo").setAttribute("aria-checked",!!c.yolo);
  const ya=c.auto_approved||[],yb=$("yolobar");yb.hidden=!c.yolo&&!ya.length;
  if(!yb.hidden)yb.innerHTML=`<span class="grow">${c.yolo?"<b>YOLO is on.</b> Approvals pass by themselves; nothing waits for you.":"<b>YOLO is off</b> now, but earlier approvals passed by themselves."} ${ya.length?`Approved for you in this run: ${ya.map(x=>esc(x.what)).join(", ")}.`:"Nothing has been approved for you in this run yet."}</span><button class="btn ghost" data-tab="review">Read them in Review</button>${c.yolo?`<button class="btn ghost" id="yoloOff">Turn YOLO off</button>`:""}`;
  const r=S.run||{};$("stopRun").hidden=!r.alive||!!S.view;$("newRun").hidden=!!r.alive||!!S.view;
  if(r.alive)$("stopRun").title=`Started from the board ${dur(S.now-r.started)} ago: ${r.idea}`}
function renderRuns(){const sel=$("runSel"),rs=S.runs||[],sig=JSON.stringify(rs)+(S.view||"");if(sel.dataset.sig===sig)return;sel.dataset.sig=sig;
  sel.innerHTML=(rs.length?"":`<option value="">no runs yet</option>`)+rs.map(r=>`<option value="${r.live?"":esc(r.change)}" ${(r.live&&!S.view)||S.view===r.change?"selected":""}>${r.live?"● live · ":""}${esc(r.change)} — ${esc(r.stage)}</option>`).join("")}
function renderBanner(){const d=S.items.find(i=>i.type==="design"&&i.status==="review"&&!String(i.qa_by||"").startsWith("approved"));
  const fa=S.review.first||"";
  if(!d&&fa==="file:sdlc/ARCHITECTURE.md"){$("banner").innerHTML=`<div class="banner" role="region" aria-label="Architecture approval"><div class="ic" aria-hidden="true">🏛</div>
   <div class="grow" style="min-width:0"><b>The architecture is waiting for your approval</b><div class="sub">Nothing is planned until you approve it. Read it and ask the architect in Review.</div></div>
   <button class="btn ok" data-review="${esc(fa)}">Open in Review</button></div>`;return}
  if(!d){$("banner").innerHTML="";return}
  const last=[...S.events].reverse().find(e=>e.item_key===d.key&&e.actor==="designer"&&e.kind==="status");
  $("banner").innerHTML=`<div class="banner" role="region" aria-label="Design approval"><div class="ic" aria-hidden="true">🎨</div>
   <div class="grow" style="min-width:0"><b>Design ${esc(d.key)} is ready for your review</b><div class="sub">${esc(last?last.text.split(": ").slice(1).join(": "):d.title)}</div></div>
   <a class="btn ghost" href="design/${esc(d.key)}" target="_blank" rel="noopener">Open mockup ↗</a>
   <button class="btn ghost" data-review="design:${esc(d.key)}">Review &amp; ask</button>
   <button class="btn ok" data-design="approve" data-dkey="${esc(d.key)}">Approve</button>
   <button class="btn warn" data-design="changes" data-dkey="${esc(d.key)}">Request changes</button></div>`}

/* sidebar */
function renderNav(){const epics=items("epic"),stories=items("story"),tasks=items("task");
  $("sidecount").textContent=stories.length||"";
  if(!epics.length){$("nav").innerHTML=`<div class="empty">${solo()?"Single-agent run:<br>no epics or stories.<br>Use --team to get them.":"No epics yet.<br>They appear once the plan is made."}</div>`;return}
  let h=`<div class="navall${fstory?"":" on"}" data-story="" role="button" tabindex="0">
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>
    <span class="grow">All work</span><span class="sub">${tasks.length} tasks</span></div>`;
  for(const e of epics){const ss=stories.filter(s=>s.parent_key===e.key);const all=tasks.filter(t=>ss.some(s=>s.key===t.parent_key));const p=pct(all);
    const ds=S.items.filter(i=>i.type==="design"&&i.parent_key===e.key);
    h+=`<div class="epic${closedEpics.has(e.key)?" closed":""}"><div class="ehd" data-epic="${esc(e.key)}" role="button" tabindex="0" aria-expanded="${!closedEpics.has(e.key)}">
      <div class="ring" style="--p:${p}"><span>${p}%</span></div>
      <div style="min-width:0;flex:1"><div class="t">${esc(e.title)}</div><div class="sub"><span class="mono">${esc(e.key)}</span> · ${ss.length} stories · ${all.length} tasks${e.ext_url?` · <a href="${esc(e.ext_url)}" target="_blank" rel="noopener">${esc(S.meta.tracker)} ↗</a>`:""}</div></div>
      <svg class="chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></div>
      <div class="stories">
      ${ds.map(d=>`<div class="srow design${fstory==="design"?" on":""}" data-story="design" role="button" tabindex="0">
        <span class="sd" style="background:var(--pink)"></span><span class="st">🎨 ${esc(d.key)} · Design</span><span class="sc">${esc(LABEL[d.status]||d.status)}</span></div>`).join("")}
      ${ss.map(s=>{const st=tasks.filter(t=>t.parent_key===s.key),dn=st.filter(t=>t.status==="done").length;
        return `<div class="srow${fstory===s.key?" on":""}" data-story="${esc(s.key)}" role="button" tabindex="0" title="${esc(s.title)}">
        <span class="sd" style="background:${storyColor(s.key)}"></span><span class="st">${esc(s.title)}</span><span class="sc">${dn}/${st.length}</span>
        <span class="bar"><i style="width:${pct(st)}%"></i></span></div>`}).join("")}
      </div></div>`}
  $("nav").innerHTML=h}

/* crumb */
function renderCrumb(){if(!fstory){$("crumb").innerHTML=`All work <span class="sub">· ${(n=>n+(n===1?" item":" items"))(work().length)}</span>`;return}
  const s=fstory==="design"?{key:"Design",title:"UI design"}:S.items.find(i=>i.key===fstory)||{};
  $("crumb").innerHTML=`<span class="tag" style="--sc:${fstory==="design"?"var(--pink)":storyColor(fstory)}">${esc(s.key)}</span> ${esc(s.title||"")} <span class="sub">· ${(n=>n+(n===1?" item":" items"))(work().length)}</span> <button class="clear" data-story="">Clear</button>`}

/* board */
function card(t){const live=liveOn(t);
  if(t.type==="design"){const dm=(S.meta.design||{});
    return `<div class="card design${live?" live":""}" data-key="${esc(t.key)}" tabindex="0" role="button" aria-label="${esc(t.key+" "+t.title)}">
     <div class="top"><span class="mono">🎨 ${esc(t.key)}</span><span class="grow"></span><span class="chip pink">${esc(dm.mode||"design")}</span></div>
     <div class="ttl">${esc(t.title)}</div>
     <div class="foot"><span class="av mini designer" title="designer">DS</span>
      ${t.status==="review"&&!String(t.qa_by||"").startsWith("approved")?`<span class="chip pink" role="button" data-review="design:${esc(t.key)}" title="Open in Review">Needs your approval</span>`:""}
      ${t.qa_rounds?`<span class="chip amber">changes ×${t.qa_rounds}</span>`:""}
      ${t.status!=="todo"?`<a class="chip" href="design/${esc(t.key)}" target="_blank" rel="noopener">mockup ↗</a>`:""}</div>
     ${live?`<div class="livebar pink">● designer · ${esc(live.activity||"designing")}</div>`:""}</div>`}
  const story=S.items.find(i=>i.key===t.parent_key)||{};
  const waiting=(t.depends_on||[]).filter(d=>(S.items.find(i=>i.key===d)||{}).status!=="done");
  const qa=t.qa_by||"",qaName=qa.includes(":")?qa.split(":")[1]:qa,escd=(S.meta.escalated||[]).includes(t.key);
  return `<div class="card${live?" live":""}" style="--sc:${storyColor(t.parent_key)}" data-key="${esc(t.key)}" tabindex="0" role="button" aria-label="${esc(t.key+" "+t.title)}">
   <div class="top"><span class="mono">${esc(t.key)}</span><span class="grow"></span>
     ${t.ext_url?`<a href="${esc(t.ext_url)}" target="_blank" rel="noopener">${esc(t.ext_key||S.meta.tracker||"link")} ↗</a>`:""}</div>
   <div class="ttl">${esc(t.title)}</div>
   <div class="foot">
     <span class="tag" style="--sc:${storyColor(t.parent_key)}" title="${esc(story.title)}">${esc(story.key)}</span>
     ${t.assignee?`<span class="av mini ${roleOf(t.assignee)}" title="developer ${esc(t.assignee)}">${ini(t.assignee)}</span>`:""}
     ${qaName&&t.status!=="todo"&&!qaName.startsWith("approved")?`<span class="av mini qa" title="QA ${esc(qaName)}">${ini(qaName)}</span>`:""}
     ${t.qa_rounds?`<span class="chip red" title="sent back by QA">↺ ${t.qa_rounds}</span>`:""}
     ${escd?`<span class="chip red" role="button" data-review="escalated:${esc(t.key)}" title="escalated to you: open in Review">⚑ needs you</span>`:""}
     ${cardCost(t)}
     ${waiting.length&&t.status==="todo"?`<span class="chip amber" title="waiting on">🔒 ${esc(waiting.join(", "))}</span>`:""}
   </div>
   ${progressBlock(t)}
   ${live?`<div class="livebar">● ${esc(live.name)} · ${esc(liveText(live,t.key))}</div>`:
     t.status==="in_qa"&&!(t.qa_by||"").startsWith("pass:")?`<div class="livebar wait">⏳ ${t.qa_by?"QA "+esc(t.qa_by.replace(/^fail:/,"")):"waiting for QA"}</div>`:
     t.status==="in_qa"?`<div class="livebar wait">✓ passed QA · merges with the rest of its story</div>`:""}
  </div>`}
function progressBlock(t){const p=(S.progress||{})[t.key];if(!p||t.status!=="in_progress")return"";
  const tot=Math.max(p.files_total,1),pc=Math.round(100*Math.min(p.files_done,tot)/tot)*(p.committed?1:0.9);
  const age=p.last_change?Math.max(0,S.now-p.last_change):null;
  const ago=age===null?"no changes yet":age<60?`${Math.floor(age)}s ago`:age<3600?`${Math.floor(age/60)}m ago`:`${Math.floor(age/3600)}h ago`;
  return `<div class="prog-card"><div class="bar"><i style="width:${p.committed?100:Math.max(4,pc)}%"></i></div>
    <div class="prog-meta"><span>${p.files_total?`${p.files_done}/${p.files_total} files`:`${p.changed} files changed`}</span>
    ${p.committed?`<span class="ok">✓ committed</span>`:""}<span class="grow"></span><span title="last change in the worktree">${esc(ago)}</span></div></div>`}
// the plan is done but no cards exist: the run is single-agent (cards come only from a team breakdown)
function planning(){return (S.agents||[]).some(a=>a.name==="planner"&&a.status==="working")}
function solo(){const p=((S.stages||{}).stages||[]).find(x=>x.key==="plan");return !!p&&p.state==="done"&&!(S.items||[]).length&&!planning()&&!((S.run||{}).team)}
function preRun(){const st=(S.stages||{}).stages||[],cur=st.find(x=>x.state==="waiting")||st.find(x=>x.state==="active")||st.find(x=>x.state==="pending");
  const w=st.filter(x=>x.state==="waiting").length;
  return `<div class="pre"><h3>${!cur?"Nothing running yet":cur.state==="waiting"?`Now: ${esc(cur.label)} — waiting for you`:cur.state==="active"?`Now: ${esc(cur.label)}`:`Next: ${esc(cur.label)}`}</h3>
    <p>${S.view?"This run has no saved task board. Its documents are in the Review tab.":planning()?"The planner is breaking the approved plan into stories and tasks. Cards appear here in a minute or two; screens that need a design get a Design card first, and the designer's mockup comes to you for approval.":solo()?"This run is in single-agent mode: one agent builds the plan step by step, so there are no story or task cards. The stages above show where it is, and the Review tab has every document. For stories, tasks and a team, start the loop with --team.":"Tasks appear here once the plan is approved. Until then, the stages above show where the run is, and the Review tab has every document the team wrote so far."}</p>
    <ul>${st.map(x=>`<li><span class="stg ${x.state}" style="padding:0"><span class="ic">${STICON[x.state]||""}</span></span><b>${esc(x.label)}</b><span>${esc(x.note||x.state)}</span></li>`).join("")}</ul>
    <button class="btn ${w?"ok":"ghost"}" data-tab="review">${w?`Review &amp; approve (${w})`:"Open Review"}</button></div>`}
function renderBoard(){const ts=work();
  if(!S.items.length){$("board").innerHTML=preRun();return}
  $("board").innerHTML=COLS.map(([k,l,c])=>{const cs=ts.filter(t=>COLOF(t.status)===k);
    return `<section class="col" style="--c:${c}" aria-label="${l}"><div class="colh"><span class="sw"></span>${l}<span class="n">${cs.length}</span></div>
      <div class="cards scroll" data-col="${k}">${cs.map(card).join("")||`<div class="empty">Nothing here</div>`}</div></section>`}).join("")}

/* list */
function row(t){const qa=t.qa_by||"",qaName=qa.includes(":")?qa.split(":")[1]:"";
  const waiting=(t.depends_on||[]).filter(d=>(S.items.find(i=>i.key===d)||{}).status!=="done");
  return `<div class="row" data-key="${esc(t.key)}" tabindex="0" role="button"><span class="mono sub">${t.type==="design"?"🎨 ":""}${esc(t.key)}</span>
   <span class="ti">${esc(t.title)}</span>${badge(t.status)}
   <span class="hide-s">${t.assignee?`<span class="av mini ${roleOf(t.assignee)}" title="${esc(t.assignee)}">${ini(t.assignee)}</span>`:`<span class="sub">—</span>`}</span>
   <span class="hide-s">${qaName&&!qa.startsWith("approved")?`<span class="av mini qa" title="${esc(qaName)}">${ini(qaName)}</span>`:`<span class="sub">—</span>`}</span>
   <span class="hide-s sub">${t.qa_rounds?`<span class="chip red">↺ ${t.qa_rounds}</span> `:""}${waiting.length&&t.status==="todo"?`🔒 ${esc(waiting.join(", "))}`:""}</span></div>`}
function renderList(){const ts=work();const groups=[];
  const ds=ts.filter(t=>t.type==="design");if(ds.length)groups.push({key:"design",title:"UI design",color:"var(--pink)",rows:ds,all:items("design")});
  for(const s of items("story")){const r=ts.filter(t=>t.parent_key===s.key);if(r.length)groups.push({key:s.key,title:s.title,color:storyColor(s.key),rows:r,all:items("task").filter(t=>t.parent_key===s.key),s})}
  if(!groups.length){$("list").innerHTML=`<div class="empty big">No matching work</div>`;return}
  $("list").innerHTML=groups.map(g=>`<div class="grp${closedGroups.has(g.key)?" closed":""}"><div class="gh" data-group="${esc(g.key)}" role="button" tabindex="0" aria-expanded="${!closedGroups.has(g.key)}">
     <svg class="chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
     <span class="tag" style="--sc:${g.color}">${esc(g.key==="design"?"Design":g.key)}</span><span class="t grow">${esc(g.title)}</span>
     ${g.s?badge(g.s.status):""}<span class="sub">${g.all.filter(t=>t.status==="done").length}/${g.all.length}</span><span class="bar"><i style="width:${pct(g.all)}%"></i></span></div>
     <div class="rows"><div class="row rowh"><span>Key</span><span>Title</span><span>Status</span><span class="hide-s">Dev</span><span class="hide-s">QA</span><span class="hide-s">Notes</span></div>${g.rows.map(row).join("")}</div></div>`).join("")}

/* team: agent cards (the lead first), state from the board and the lead's hooks */
function agentList(){const out=[],att=(S.attention||{}).lead,lv=(S.live||{}).lead;
  if(att||lv){let st=att?att.state:"idle";
    const busyTeam=(S.agents||[]).filter(a=>BUSY.includes(a.status)&&a.role!=="planner"&&a.role!=="architect");
    const teamNote=st==="idle"&&busyTeam.length?`Running the team: ${busyTeam.map(a=>a.name+(a.item_key?" on "+a.item_key:"")).join(", ")}. It merges finished work and hands out the next tasks.`:"";
    if(teamNote)st="working";
    out.push({name:"lead",label:"Lead",role:"your Claude Code session",state:st==="needs"?"needs":st==="working"?"working":"idle",
      note:teamNote||(att?att.note:(lv?lv.text:"")),since:teamNote?null:(att&&att.since?att.since:null),key:null,lead:true})}
  const esc_=S.meta.escalated||[];
  for(const a of S.agents){if(a.role==="planner"&&!BUSY.includes(a.status))continue;
    const ck=curKey(a),j=jobOf(a.name),busy=BUSY.includes(a.status);
    const needs=["blocked","needs-human"].includes(a.status)||(ck&&esc_.includes(ck)&&busy===false);
    out.push({name:a.name,label:a.name,role:a.role,state:needs?"needs":busy?"working":"idle",
      note:busy||needs?liveText(a,ck):(a.activity||""),since:j&&j.started?j.started:null,key:ck,a})}
  const rank={needs:0,working:1,idle:2};
  return out.sort((x,y)=>(y.lead?1:0)-(x.lead?1:0)||rank[x.state]-rank[y.state]||x.name.localeCompare(y.name))}
const STL={working:"Working",needs:"Needs you",idle:"Idle",done:"Done"};
function renderTeam(){const ag=agentList(),busy=ag.filter(a=>a.state==="working").length;
  $("teamcount").textContent=ag.length?`${busy}/${ag.length}`:"";
  $("team").innerHTML=ag.map((x,i)=>`<button type="button" class="acard ${x.state==="needs"?"needs":""} ${sel===x.name?"sel":""}" data-agent="${esc(x.name)}" aria-pressed="${sel===x.name}">
     <div class="r1"><span class="av ${x.lead?"lead":esc(x.role)}">${x.lead?"LD":ini(x.name)}</span>
       <div style="min-width:0"><div class="nm">${esc(x.label)}</div><div class="role">${esc(x.role)}</div></div>
       <span class="t">${x.since?dur(S.now-x.since):""}</span></div>
     <div class="r2"><span class="st ${x.state}">${STL[x.state]}</span>${(S.sandbox_roles||[]).includes(x.role)?`<span class="vm" title="Runs in its own Docker Sandbox">SANDBOX</span>`:""}${newReplies(x.name)&&!(sel===x.name&&atab==="msgs")?`<span class="chip reply" title="New answers to you">💬 ${newReplies(x.name)}</span>`:""}${x.key?`<span class="key">${esc(x.key)}</span>`:""}${x.a&&agentCost(x.a)?`<span class="chip cost">$${(((S.cost||{}).agents||{})[x.name]??x.a.cost??0).toFixed(2)}</span>`:""}</div>
     ${x.note?`<div class="note" title="${esc(x.note)}">${esc(x.note)}</div>`:""}
     ${i<9?`<span class="kbd" aria-hidden="true">${i+1}</span>`:""}</button>`).join("")||
    `<div class="empty">No agents yet.<br>They appear when the run starts.</div>`;
  const opts=["all","lead","developer","qa",...S.agents.map(a=>a.name)];const cur=$("to").value;
  $("to").innerHTML=opts.map(o=>`<option value="${esc(o)}">@${esc(o)}</option>`).join("");
  $("to").value=sel&&opts.includes(sel)?sel:opts.includes(cur)?cur:"all";
  const fw=$("fwho").value;$("fwho").innerHTML=`<option value="">Everyone</option>`+S.agents.filter(a=>a.role!=="planner").map(a=>`<option>${esc(a.name)}</option>`).join("");$("fwho").value=fw}

/* right: the selected agent (Live / Task / Messages) or the team feed */
function lineClass(t){return t.startsWith("$ ")?"cmd":/^(edit|write) /.test(t)?"edit":t.startsWith("💭")?"think":/^(message|✓)/.test(t)?"msg":t.startsWith("browser")?"browser":"read"}
function renderAgentPane(){const ag=agentList(),x=ag.find(a=>a.name===sel);
  if(sel&&!x&&S.agents.length){sel=null}
  document.querySelectorAll("[data-atab]").forEach(b=>{const t=b.dataset.atab;b.disabled=!ag.length&&t!=="feed";
    b.title=b.disabled?"No agents yet: they appear when the team starts":"";b.setAttribute("aria-selected",t===atab)});
  ["alive","atask","amsgs"].forEach(id=>$(id).hidden=true);$("feedwrap").hidden=atab!=="feed";
  if(!x){$("aph").innerHTML=`<div><div class="nm">Team feed</div><div class="sub">Everything the team does and says. Pick an agent on the left for its live view.</div></div>`;
    if(atab!=="feed"){atab="feed";$("feedwrap").hidden=false}return}
  $("aph").innerHTML=`<span class="av ${x.lead?"lead":esc(x.role)}">${x.lead?"LD":ini(x.name)}</span>
    <div style="min-width:0"><div class="nm">${esc(x.label)} <span class="st ${x.state}">${STL[x.state]}</span></div>
    <div class="sub">${esc(x.role)}${x.a&&x.a.worktree?` · <span class="mono">${esc(x.a.worktree)}</span>`:""}</div></div>
    <button class="icon-btn x" data-agent="" aria-label="Back to the team feed">✕</button>`;
  if(atab==="live"){const lv=(S.live||{})[x.name];let rows=(lv&&lv.recent)||[];
    if(!rows.length)rows=S.events.filter(e=>e.actor===x.name&&["activity","comment","message","qa","merge"].includes(e.kind)).slice(-40).map(e=>({text:e.kind==="activity"?e.text:"💭 "+e.text,ts:e.ts}));
    $("alive").hidden=false;const box=$("alive"),atBottom=box.scrollHeight-box.scrollTop-box.clientHeight<40;
    box.innerHTML=`<div class="term" role="log" aria-label="${esc(x.label)} live">${rows.map(r=>`<div class="l"><span class="ts">${esc((r.ts||"").slice(11,19))}</span><span class="${lineClass(r.text)}">${esc(r.text)}</span></div>`).join("")||
      `<div class="l read">No steps yet.</div>`}${x.state==="working"?`<div class="l"><span class="cursor"></span></div>`:""}</div>`;
    if(atBottom)box.scrollTop=box.scrollHeight}
  else if(atab==="task"){$("atask").hidden=false;const t=x.key&&S.items.find(i=>i.key===x.key);
    if(!t){$("atask").innerHTML=`<div class="empty">${x.lead?"The lead works on the whole change, not one task. Its documents are in Review.":"No task assigned right now."}</div>`}
    else{const c=((S.cost||{}).tasks||{})[t.key];
      $("atask").innerHTML=`<div class="sub mono">${esc(t.key)}</div><div style="font-size:15.5px;font-weight:700;margin:3px 0 8px">${esc(t.title)}</div>${badge(t.status)}
        <div class="kv2"><div><span>Cost so far</span><b>${c?"$"+c.toFixed(2):"—"}</b></div><div><span>QA rounds</span><b>${t.qa_rounds||0}</b></div>
        <div><span>Branch</span><b class="mono" style="font-size:11.5px">${esc(t.branch||"—")}</b></div><div><span>On it for</span><b>${x.since?dur(S.now-x.since):"—"}</b></div></div>
        ${(t.acceptance||[]).length?`<div class="sec">Acceptance criteria</div><ul class="ac">${t.acceptance.map(a=>`<li>${esc(a)}</li>`).join("")}</ul>`:""}
        ${(t.files||[]).length?`<div class="sec">Files it may change</div><div class="mono" style="font-size:12px;line-height:1.7">${t.files.map(esc).join("<br>")}</div>`:""}
        ${t.description?`<div class="sec">Description</div><pre class="desc">${esc(t.description)}</pre>`:""}
        <div style="margin-top:14px"><button class="btn ghost" data-key="${esc(t.key)}">Open the card</button></div>`}}
  else if(atab==="msgs"){$("amsgs").hidden=false;
    const ms=chatWith(x);seenReplies(x.name);const byId=Object.fromEntries(S.messages.map(m=>[m.id,m]));
    $("amsgs").innerHTML=ms.map(m=>{const me=m.sender==="human",q=m.reply_to&&byId[m.reply_to];
      return `<div class="bub ${me?"me":""}"><div class="w">${me?"You":esc(m.sender)}${me&&m.recipient!==x.name?` → @${esc(m.recipient)}`:!me&&m.recipient!=="human"?` → @${esc(m.recipient)}`:""}${m.item_key?` · ${esc(m.item_key)}`:""} · ${ago(m.ts)}</div>
        ${q?`<div class="quote">↳ ${esc((q.text||"").slice(0,90))}</div>`:""}<div class="b">${esc(m.text)}</div>
        ${me?`<div class="w">${m.read?"✓ delivered":"waiting for its next step…"}</div>`:""}</div>`}).join("")||
      `<div class="empty">No messages yet.<br>${x.lead?"Messages to the lead reach it when it finishes its current step.":"Write below: it reaches "+esc(x.name)+" at its next step."}</div>`;
    $("amsgs").scrollTop=$("amsgs").scrollHeight}}
function chatWith(x){const roleOf=x.a&&x.a.role||x.role;
  return S.messages.filter(m=>m.sender===x.name||m.recipient===x.name||(m.sender==="human"&&(m.recipient==="all"||(!x.lead&&m.recipient===roleOf))))}
const seen={};try{Object.assign(seen,JSON.parse(store.get("sdlc-replies-seen")||"{}"))}catch(e){}
function newReplies(name){return S.messages.filter(m=>m.sender===name&&m.recipient==="human"&&m.id>(seen[name]||0)).length}
function seenReplies(name){const last=Math.max(0,...S.messages.filter(m=>m.sender===name&&m.recipient==="human").map(m=>m.id));
  if(last>(seen[name]||0)){seen[name]=last;try{store.set("sdlc-replies-seen",JSON.stringify(seen))}catch(e){}}}
function pickAgent(name){sel=name||null;if(sel&&atab==="feed")atab="live";if(!sel)atab="feed";render()}

/* needs you: every decision waiting on a person, in one list */
function inboxItems(){const out=[],R=(S.review||{}).items||[];
  const att=(S.attention||{}).lead;
  if(att&&att.state==="needs")out.push({id:"lead",kind:"question",title:"The lead is waiting for you in Claude Code",detail:att.note,acts:[["msgs","Message the lead","ghost"]]});
  for(const a of R){
    if(a.kind==="escalation")out.push({id:a.id,kind:"escalated",title:`${a.key||"A task"} is stuck and was handed to you`,detail:a.title||"Read why, then give the team guidance or stop it.",acts:[["open","Read why","ghost"],["resume","Resume with guidance","warn"]]});
    else if(a.kind==="design")out.push({id:a.id,kind:"design",title:`Design ${a.key} is ready for your review`,detail:a.title||"",acts:[["open","Open mockup & notes","ghost"],["approve","Approve","ok"]]});
    else out.push({id:a.id,kind:"gate",title:`${a.name||"A document"} is waiting for your approval`,detail:a.kind==="architecture"?"Nothing is planned until the architecture is approved.":"The run continues once you approve it.",acts:[["open","Open in Review","ghost"],["approve","Approve","ok"]]})}
  for(const x of S.blocked_sites||[])out.push({id:x.id,kind:"network",title:"A sandboxed agent wants to reach a blocked site",detail:x.text,acts:[["dismiss","Keep blocked","ghost"],["allow","Allow","warn"]]});
  return out}
function renderInbox(){const it=inboxItems(),b=$("inboxBtn");b.hidden=!it.length&&!inboxOpen;$("inboxN").textContent=it.length;
  if(it.length>lastInbox){b.classList.remove("pulse");void b.offsetWidth;b.classList.add("pulse")}lastInbox=it.length;
  b.setAttribute("aria-expanded",inboxOpen);$("inbox").hidden=!inboxOpen;if(!inboxOpen)return;
  $("inbox").innerHTML=`<div class="ih"><div class="grow"><b>Needs you · ${it.length}</b><div class="sub">Everything waiting on a person</div></div><button class="icon-btn" data-inbox-close aria-label="Close">✕</button></div>`+
    (it.map(x=>`<div class="it"><div class="r"><span class="kind ${x.kind}">${esc(x.kind==="gate"?"Approve":x.kind)}</span>
      <div style="min-width:0"><b>${esc(x.title)}</b>${x.detail?`<div class="sub" style="margin-top:3px">${esc(x.detail)}</div>`:""}</div></div>
      <div class="acts">${x.acts.map(([a,l,c])=>`<button class="btn ${c}" data-inbox="${esc(a)}" data-iid="${esc(x.id)}">${esc(l)}</button>`).join("")}</div></div>`).join("")||
     `<div class="empty">Nothing is waiting on you.</div>`)}
async function inboxAct(action,id){
  if(action==="open"){inboxOpen=false;setTab("review",id);render();return}
  if(action==="msgs"){inboxOpen=false;sel="lead";atab="msgs";render();$("msg").focus();return}
  if(action==="allow"||action==="dismiss"){const r=await postJSON("api/sandbox/approval",{id,option:action});
    toast(r.error||(action==="allow"?"Allowed. The agent can reach it now.":"Kept blocked."));lastSig="";return}
  let text="";if(action==="resume"){text=prompt("Guidance for the team:");if(!text)return}
  const r=await postJSON("api/review/decide",{id,action,text});if(r.error){toast(r.error);return}
  toast(action==="approve"?"Approved. The run carries on.":"Sent to the team.");lastSig=""}

let lastNowId=0;
function renderNow(){const want=["comment","qa","merge","message","help","assign","design"];
  const e=[...S.events].reverse().find(x=>want.includes(x.kind)&&!(x.kind==="assign"&&/^task created|^assigned to/.test(x.text)));
  if(!e){$("now").innerHTML="";return}
  const icon={qa:e.text.startsWith("PASS")?"✅":"❌",merge:"🔀",comment:"💬",message:"✉️",help:"🤝",assign:"▶️",design:"🎨"}[e.kind]||"•";
  $("now").innerHTML=`<span class="lbl">Now</span><span aria-hidden="true">${icon}</span><span class="msg"><b>${esc(e.actor)}</b>${e.item_key?` <a href="#" data-key="${esc(e.item_key)}" class="mono">${esc(e.item_key)}</a>`:""} · ${esc(e.text)}</span><span class="t">${ago(e.ts)} ago</span>`;
  if(e.id!==lastNowId){if(lastNowId){$("now").classList.remove("flash");void $("now").offsetWidth;$("now").classList.add("flash")}lastNowId=e.id}}
function evClass(e){if(e.kind==="message"||e.kind==="comment")return"msg";if(e.kind==="qa")return e.text.startsWith("PASS")?"qa-pass":"qa-fail";if(e.kind==="merge")return"merge";return""}
function renderFeed(){const only=$("onlymsg").checked,q=$("q").value.trim().toLowerCase();
  const evs=S.events.filter(e=>(!only||["message","qa","help","comment"].includes(e.kind))&&(!q||(e.text+" "+e.actor+" "+(e.item_key||"")).toLowerCase().includes(q))).slice(-200);
  const f=$("feed"),atBottom=f.scrollHeight-f.scrollTop-f.clientHeight<40,prev=f.scrollTop;
  f.innerHTML=evs.map(e=>`<div class="ev ${evClass(e)}"><div class="av ${esc(roleOf(e.actor))}">${ini(e.actor)}</div><div style="min-width:0;flex:1">
    <div><span class="who">${esc(e.actor)}</span>${e.item_key?` <a href="#" data-key="${esc(e.item_key)}" class="mono">${esc(e.item_key)}</a>`:""}<span class="when">${ago(e.ts)}</span></div>
    <div class="txt" title="${esc(e.text)}">${esc(e.text)}</div></div></div>`).join("")||`<div class="empty">Quiet so far</div>`;
  f.scrollTop=atBottom?f.scrollHeight:prev}

/* detail dialog */
function detail(key){const t=S.items.find(i=>i.key===key);if(!t)return;openKey=key;
  const story=S.items.find(i=>i.key===t.parent_key)||{},kids=S.items.filter(i=>i.parent_key===key),evs=S.events.filter(e=>e.item_key===key);
  $("dkey").textContent=`${t.type.toUpperCase()} · ${t.key}`;$("dtitle").textContent=t.title;
  $("dbody").innerHTML=`<dl class="kv"><dt>Status</dt><dd>${badge(t.status)}${t.qa_rounds?` <span class="chip red">↺ QA ${t.qa_rounds}</span>`:""}</dd>
   ${t.parent_key?`<dt>Parent</dt><dd><a href="#" data-key="${esc(story.key)}">${esc(story.key)}</a> ${esc(story.title)}</dd>`:""}
   ${t.assignee?`<dt>Developer</dt><dd>${esc(t.assignee)}</dd>`:""}${t.qa_by?`<dt>QA</dt><dd>${esc(t.qa_by)}</dd>`:""}
   ${t.branch?`<dt>Branch</dt><dd class="mono">${esc(t.branch)}</dd>`:""}
   ${(t.depends_on||[]).length?`<dt>Depends on</dt><dd>${t.depends_on.map(d=>`<a href="#" data-key="${esc(d)}">${esc(d)}</a>`).join(", ")}</dd>`:""}
   ${(t.files||[]).length?`<dt>Files</dt><dd class="mono" style="font-size:12px">${t.files.map(esc).join("<br>")}</dd>`:""}
   ${t.ext_url?`<dt>${esc(S.meta.tracker)}</dt><dd><a href="${esc(t.ext_url)}" target="_blank" rel="noopener">${esc(t.ext_key)} ↗</a></dd>`:""}
   ${t.type==="design"&&t.status!=="todo"?`<dt>Mockup</dt><dd><a href="design/${esc(t.key)}" target="_blank" rel="noopener">open mockup ↗</a> · <a href="design/${esc(t.key)}/notes" target="_blank" rel="noopener">design notes</a></dd>`:""}
   ${t.type==="design"&&t.status==="review"?`<dt>Decision</dt><dd><button class="btn ok" data-design="approve" data-dkey="${esc(t.key)}">Approve</button> <button class="btn warn" data-design="changes" data-dkey="${esc(t.key)}">Request changes</button> <button class="btn ghost" data-review="design:${esc(t.key)}">Review &amp; ask</button></dd>`:""}
   ${(S.meta.escalated||[]).includes(t.key)?`<dt>Escalated</dt><dd><button class="btn warn" data-resume="${esc(t.key)}">Resume with guidance</button> <button class="btn ghost" data-review="escalated:${esc(t.key)}">Open in Review</button></dd>`:""}</dl>
   ${t.description?`<div class="sec">Description</div><pre class="desc">${esc(t.description)}</pre>`:""}
   ${(t.acceptance||[]).length?`<div class="sec">Acceptance criteria</div><ul class="ac">${t.acceptance.map(a=>`<li>${esc(a)}</li>`).join("")}</ul>`:""}
   ${kids.length?`<div class="sec">${t.type==="epic"?"Stories":"Tasks"}</div>${kids.map(k=>`<div class="kid" data-key="${esc(k.key)}"><span class="mono sub">${esc(k.key)}</span><span class="grow">${esc(k.title)}</span>${badge(k.status)}</div>`).join("")}`:""}
   <div class="sec">History</div>${evs.map(e=>`<div class="ev ${evClass(e)}" style="padding:6px 0"><div class="av ${esc(roleOf(e.actor))}">${ini(e.actor)}</div><div style="min-width:0"><span class="who">${esc(e.actor)}</span><span class="when">${esc((e.ts||"").slice(11,19))}</span><div class="txt" style="-webkit-line-clamp:unset">${esc(e.text)}</div></div></div>`).join("")||`<div class="sub">No history yet</div>`}`;
  if(!$("dlg").open)$("dlg").showModal()}

function render(){keepScroll(()=>{renderHeader();renderBanner();renderNow();renderNav();renderCrumb();renderTeam();
  view==="board"?renderBoard():renderList();renderAgentPane();if(atab==="feed")renderFeed();renderInbox();if($("dlg").open&&openKey)detail(openKey)})}
async function poll(){try{if(S.view){const h=await (await fetch("api/history?change="+encodeURIComponent(S.view))).json();
      Object.assign(S,{items:h.items||[],agents:h.agents||[],meta:h.meta||{},messages:h.messages||[],events:h.events||[],progress:{},live:{},
        cost:h.cost||{},review:{},stages:h.stages||{},controls:h.controls||S.controls,runs:h.runs||S.runs});
      const sig=JSON.stringify([h.items,h.stages,S.view]);if(sig!==lastSig){lastSig=sig;render()}return}
    const r=await fetch("api/board?since="+since);const d=await r.json();S.stages=d.stages||{};S.controls=d.controls||{};S.runs=d.runs||[];
    S.items=d.items;S.agents=d.agents;S.meta=d.meta;S.messages=d.messages;S.progress=d.progress||{};S.live=d.live||{};S.cost=d.cost||{};S.review=d.review||{};S.attention=d.attention||{};S.run=d.run||{};S.blocked_sites=d.blocked_sites||[];S.sandbox_roles=d.sandbox_roles||[];S.now=d.now||Date.now()/1000;
    if(d.events.length){S.events=since?S.events.concat(d.events).slice(-800):d.events;since=d.events[d.events.length-1].id}
    const sig=JSON.stringify([d.items,d.agents,d.meta,since,d.progress,d.live,d.cost,d.review,d.stages,d.controls,d.runs,d.attention,d.messages.length,d.run,d.blocked_sites,d.sandbox_roles]);if(sig!==lastSig){lastSig=sig;render()}
  }catch(e){$("runstate").textContent="offline";$("rundot").className="dot needs-human"}finally{setTimeout(poll,1500)}}

/* events */
function setView(v){view=v;document.querySelectorAll(".seg button").forEach(b=>b.setAttribute("aria-selected",b.dataset.view===v));
  $("board").hidden=v!=="board";$("list").hidden=v!=="list";store.set("sdlc-board-view",v);render()}
document.addEventListener("click",e=>{
  const rv=e.target.closest("[data-review]");if(rv){e.preventDefault();e.stopPropagation();if($("dlg").open)$("dlg").close();setTab("review",rv.dataset.review);return}
  const tb=e.target.closest("[data-tab]");if(tb){setTab(tb.dataset.tab);return}
  if(e.target.closest("#rpRefresh")){rpAt=0;loadReport();return}
  const da=e.target.closest("[data-design]");if(da){designAction(da.dataset.dkey,da.dataset.design);return}
  const rs=e.target.closest("[data-resume]");if(rs){resumeTask(rs.dataset.resume);return}
  const sv=e.target.closest(".seg button");if(sv){setView(sv.dataset.view);return}
  const ep=e.target.closest("[data-epic]");if(ep&&!e.target.closest("a")){const k=ep.dataset.epic;closedEpics.has(k)?closedEpics.delete(k):closedEpics.add(k);render();return}
  const gp=e.target.closest("[data-group]");if(gp){const k=gp.dataset.group;closedGroups.has(k)?closedGroups.delete(k):closedGroups.add(k);render();return}
  const st=e.target.closest("[data-story]");if(st){fstory=st.dataset.story;render();return}
  if(e.target.closest("#inboxBtn")){inboxOpen=!inboxOpen;renderInbox();return}
  if(e.target.closest("[data-inbox-close]")){inboxOpen=false;renderInbox();return}
  const ia=e.target.closest("[data-inbox]");if(ia){inboxAct(ia.dataset.inbox,ia.dataset.iid);return}
  const ag=e.target.closest("[data-agent]");if(ag){pickAgent(ag.dataset.agent);return}
  const at=e.target.closest("[data-atab]");if(at&&!at.disabled){atab=at.dataset.atab;
    if(atab!=="feed"&&!sel){const first=agentList()[0];if(first)sel=first.name}  // Live with nobody picked: the agent that needs you, else the busiest
    render();return}
  const lf=e.target.closest("[data-left]");if(lf){left=lf.dataset.left;document.querySelectorAll("[data-left]").forEach(b=>b.setAttribute("aria-selected",b.dataset.left===left));
    $("team").hidden=left!=="team";$("nav").hidden=left!=="stories";store.set("sdlc-board-left",left);return}
  const sg=e.target.closest("[data-stage]");if(sg){setTab("review",STAGE_DOC(sg.dataset.stage));return}
  if(e.target.closest("#yolo")||e.target.closest("#yoloOff")){toggleYolo();return}
  if(e.target.closest("#settings")){openSetup();return}
  if(e.target.closest("#newRun")){loadSetup().then(()=>SU&&!SU.onboarded?openSetup():openStart());return}
  if(e.target.closest("#setupPill")){loadSetup().then(()=>openChecks());return}
  if(e.target.closest("#suSave")){createTeam();return}
  if(e.target.closest("#ckAgain")){loadSetup().then(()=>{openChecks($("checks").dataset.then==="start");toast("Checked again")});return}
  if(e.target.closest("#ckDone")){$("checks").hidden=true;if($("checks").dataset.then==="start")openStart();return}
  if(e.target.closest("#stGo")){startTeam();return}
  if(e.target.closest("#stEdit")){$("startDlg").hidden=true;openSetup();return}
  const cl=e.target.closest("[data-close]");if(cl){$(cl.dataset.close).hidden=true;return}
  const cp=e.target.closest("[data-copy]");if(cp){navigator.clipboard?.writeText(cp.dataset.copy).then(()=>toast("Copied"),()=>toast(cp.dataset.copy));return}
  if(e.target.closest("#stopRun")){if(confirm("Stop the run the board started? Committed work stays."))postJSON("api/stop",{}).then(r=>{toast(r.error||r.message);lastSig=""});return}
  if(e.target.closest("#suClose")){$("setup").hidden=true;return}
  const su=e.target.closest("[data-su]");if(su&&!su.disabled&&su.tagName!=="SELECT"){e.preventDefault();suAct(su.dataset.su,su.dataset.v);return}
  if(e.target.closest("#setclose")){$("setdlg").close();return}
  const ab=e.target.closest("[data-all]");if(ab){document.querySelectorAll("#mtable select").forEach(s=>s.value=ab.dataset.all);return}
  if(e.target.closest("#msave")){saveModels();return}
  const k=e.target.closest("[data-key]");if(k&&!e.target.closest("a[target]")){e.preventDefault();detail(k.dataset.key)}});
document.addEventListener("keydown",e=>{
  const typing=["INPUT","TEXTAREA","SELECT"].includes(document.activeElement.tagName);
  if(e.key==="/"&&!typing){e.preventDefault();document.body.classList.add("searching");$("q").focus();return}
  if(e.key==="Escape"&&inboxOpen){inboxOpen=false;renderInbox();return}
  if(!typing&&/^[1-9]$/.test(e.key)&&!e.metaKey&&!e.ctrlKey){const a=agentList()[+e.key-1];if(a){pickAgent(a.name);return}}
  if(e.key==="Escape"&&document.activeElement===$("q")){$("q").value="";render();$("q").blur();document.body.classList.remove("searching");return}
  if(e.key==="Enter"||e.key===" "){const t=e.target;if(!t.closest)return;
    const x=t.closest("[data-epic],[data-group],[data-story],[data-key][role=button]");if(x&&x===t){e.preventDefault();x.click()}}});
async function designAction(key,action){let text="";
  if(action==="changes"){text=prompt("What should the designer change?");if(!text)return}
  const r=await fetch("api/design",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({key,action,text})});
  if(!r.ok){alert((await r.json()).error||"failed")}lastSig=""}
async function resumeTask(key){const text=prompt(`Guidance for the team on ${key}:`);if(!text)return;
  const r=await fetch("api/resume",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({key,text})});
  if(!r.ok){alert((await r.json()).error||"failed")}lastSig=""}
$("dclose").onclick=()=>{openKey=null;$("dlg").close()};$("dlg").addEventListener("close",()=>openKey=null);
["q","fwho","onlymsg"].forEach(id=>$(id).addEventListener("input",render));
$("compose").onsubmit=async e=>{e.preventDefault();const text=$("msg").value.trim();if(!text)return;$("msg").value="";
  const to=$("to").value;
  await fetch("api/message",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({to,text,task:openKey})});
  if(agentList().some(a=>a.name===to)){sel=to;atab="msgs"}lastSig="";render()};
(function theme(){const saved=store.get("sdlc-board-theme");if(saved)document.documentElement.dataset.theme=saved;
  $("theme").onclick=()=>{const cur=document.documentElement.dataset.theme||(matchMedia("(prefers-color-scheme: light)").matches?"light":"dark");
    const nx=cur==="light"?"dark":"light";document.documentElement.dataset.theme=nx;store.set("sdlc-board-theme",nx)}})();
const STAGE_DOC=k=>{const c=(S.stages||{}).change||"";return k==="architecture"?"file:sdlc/ARCHITECTURE.md":
  ["intent","spec","plan","review"].includes(k)&&c?`file:sdlc/changes/${c}/${k}.md`:(S.review.first||"")};
function toast(t){$("toast").textContent=t;clearTimeout(toast.t);toast.t=setTimeout(()=>$("toast").textContent="",6000)}
async function postJSON(u,b){const r=await fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)});return r.json()}
async function toggleYolo(){const on=$("yolo").getAttribute("aria-checked")!=="true";
  const r=await postJSON("api/controls",{yolo:on});if(r.error){toast(r.error);return}S.controls=r;renderControls();lastSig="";
  toast(on?"YOLO on: nothing waits for your approval from now on (also what is waiting right now). Pushes to main and production deploys still need you."
          :"YOLO off: approvals come to the Review tab again.")}
function openSettings(){const c=S.controls||{},ch=c.choices||[];
  $("allbtns").innerHTML=ch.map(m=>`<button class="btn ghost" data-all="${esc(m)}">${esc(m)}</button>`).join(" ")+` <button class="btn ghost" data-all="">config</button>`;
  $("mtable").innerHTML=(c.models||[]).map(m=>`<tr><td><b>${esc(m.label)}</b></td><td><select data-phase="${esc(m.phase)}"><option value="">config (${esc(m.default)})</option>
    ${ch.map(x=>`<option value="${esc(x)}" ${m.override===x?"selected":""}>${esc(x)}</option>`).join("")}</select></td><td class="def">now: ${esc(m.model)}</td></tr>`).join("");
  $("mnote").textContent="";$("setdlg").showModal()}
async function saveModels(){const models={};document.querySelectorAll("#mtable select").forEach(s=>models[s.dataset.phase]=s.value);
  const r=await postJSON("api/controls",{models});if(r.error){$("mnote").textContent=r.error;return}S.controls=r;openSettings();$("mnote").textContent="Saved. New agent runs use these models.";lastSig=""}
/* first run: Welcome (pick the team) → checklist, only if something is missing → Start team */
let SU=null,D=null;
const MORE_ROLES=[["architect","Architect","Designs the system first, when a change needs it"],["design","Designer","Draws a clickable mockup when there are new screens"],
  ["review","Reviewers","Security, bugs and spec checks on every change"]];
const GATE_TXT={intent:"What you asked for, in your words",spec:"What will be built, and how we know it works",architecture:"Components, data and the hard decisions",
  plan:"Stories and tasks, who does what",design:"New screens, as a clickable mockup",review:"The final review of the whole change"};
const PRESETS=[["Ask me at every step","You read each document before work goes on. Best for your first runs.",{yolo:false,auto:[]}],
  ["Only the big decisions","You approve the architecture and the plan; the rest runs by itself.",{yolo:false,auto:["intent","spec","design","review"]}],
  ["Full auto","Stops only when stuck. Production deploys still need you.",{yolo:true,auto:[]}]];
const missing=()=>SU?SU.checks.filter(c=>c.status==="fail"&&(c.need==="required"||(D&&D.mode==="sandbox"&&c.name==="Docker Sandboxes"))):[];
async function loadSetup(){try{const d=await (await fetch("api/setup")).json();if(d&&!d.error)SU=d}catch(e){}setupPill();return SU}
function setupPill(){const n=SU?SU.checks.filter(c=>c.status==="fail"&&(c.need==="required"||(SU.team.mode==="sandbox"&&c.name==="Docker Sandboxes"))).length:0;
  const b=$("setupPill");b.hidden=!n;b.textContent=`Setup · ${n} to fix`}
async function openSetup(){if(!(await loadSetup())){toast("Could not load the settings");return}
  D={mode:SU.team.mode==="sandbox"&&!SU.sandbox.ok?"local":SU.team.mode,developers:SU.team.developers,qa_agents:SU.team.qa_agents,models:{...SU.models},yolo:SU.yolo,auto:[...SU.auto_approve],commands:{...SU.commands}};
  $("suTitle").textContent=SU.onboarded?"Team settings":"Welcome";
  $("suSave").textContent=SU.onboarded?"Save":"Create team";
  $("suSub").innerHTML=`Set up the AI team for <b>${esc(SU.project)}</b>.${SU.onboarded?"":" You can change all of this later with the ⚙ button."}`;
  renderSetup();$("setup").hidden=false}
function preset(){return PRESETS.findIndex(p=>p[2].yolo===D.yolo&&(D.yolo||JSON.stringify([...p[2].auto].sort())===JSON.stringify([...D.auto].sort())))}
function renderSetup(){const keep=$("suBody").querySelector("details.more");const open=keep&&keep.open;
  const msel=(phase)=>`<select class="msel" data-su="model" data-v="${phase}" aria-label="Model">${SU.choices.map(c=>`<option ${D.models[phase]===c?"selected":""}>${esc(c)}</option>`).join("")}</select>`;
  const step=(k,n,min,max,lab)=>`<span class="stepper"><button type="button" data-su="${k}" data-v="-1" aria-label="Fewer ${lab}" ${n<=min?"disabled":""}>−</button><b>${n}</b><button type="button" data-su="${k}" data-v="1" aria-label="More ${lab}" ${n>=max?"disabled":""}>+</button></span>`;
  const row=(av,cls,name,what,ctl)=>`<div class="rrow"><span class="av ${cls}">${av}</span><div class="who"><b>${name}</b><small>${what}</small></div>${ctl}</div>`;
  const sbx=SU.sandbox,pi=preset();
  $("suBody").innerHTML=`<div class="wsec"><h3>Team</h3><p>The lead plans and hands out tasks. Each developer builds one task at a time in its own copy of the repo; QA tests it before review.</p>
    <div class="box">${row("LD","lead","Lead","Writes the spec and the plan, assigns tasks",msel("spec"))}
      ${row("DV","developer",`Developers`,"Build tasks, with tests",step("dev",D.developers,1,6,"developers")+msel("build"))}
      ${row("QA","qa","QA","Test every task in a real browser and the API",step("qa",D.qa_agents,0,3,"QA agents")+msel("qa"))}</div></div>
  <div class="wsec"><h3>Where agents run</h3><div class="modes two">
    <button type="button" class="mode" data-su="mode" data-v="local" aria-pressed="${D.mode==="local"}"><b>Local</b><span>On this machine, each in its own git worktree. They ask before risky commands.</span></button>
    <button type="button" class="mode" data-su="mode" data-v="sandbox" aria-pressed="${D.mode==="sandbox"}" ${sbx.ok?"":"disabled"}><b>Docker Sandbox</b><span>Each agent in its own small VM: no permission prompts, websites blocked until you allow them.</span></button></div>
    ${sbx.ok?"":`<p class="sub" style="margin:8px 0 0;font-size:12.5px">Docker Sandbox is not ready: ${esc(sbx.why)}. <a href="#" data-su="checks">How to fix</a></p>`}</div>
  <div class="wsec"><h3>How much should it ask you?</h3><div class="chooser">${PRESETS.map((p,i)=>`<button type="button" class="mode" data-su="preset" data-v="${i}" aria-pressed="${pi===i}"><b>${esc(p[0])}</b><span>${esc(p[1])}</span></button>`).join("")}</div></div>
  <details class="more" ${open?"open":""}><summary>More options <small>· other roles, each approval, commands</small></summary><div class="inner">
    <div class="box">${MORE_ROLES.map(([ph,n,w])=>row({architect:"AR",design:"DS",review:"RV"}[ph],ph==="design"?"designer":ph==="review"?"helper":"architect",n,w,msel(ph))).join("")}</div>
    <div class="box">${SU.gates.map(g=>{const a=D.yolo||D.auto.includes(g);
      return `<div class="rrow"><div class="who"><b>${esc(g[0].toUpperCase()+g.slice(1))}</b><small>${esc(GATE_TXT[g]||"")}</small></div>
        <span class="segm" role="group" aria-label="${esc(g)} approval"><button type="button" data-su="gate" data-v="${g}:ask" aria-pressed="${!a}" ${D.yolo?"disabled":""}>Ask me</button><button type="button" data-su="gate" data-v="${g}:auto" aria-pressed="${a}" ${D.yolo?"disabled":""}>Auto</button></span></div>`}).join("")}
      <div class="rrow"><div class="who"><b>Release</b><small>Deploying to production</small></div><span class="sub">Always asks you</span></div></div>
    <label style="display:flex;flex-direction:column;gap:5px"><span class="sub">Test command <small>(empty: the lead finds it)</small></span><input class="suinput" id="suTest" value="${esc(D.commands.test)}" placeholder="e.g. .venv/bin/python -m pytest -q"></label>
    <label style="display:flex;flex-direction:column;gap:5px"><span class="sub">Start command for QA, {port} is filled in</span><input class="suinput" id="suStart" value="${esc(D.commands.start)}" placeholder="e.g. .venv/bin/uvicorn app.main:app --port {port}"></label>
  </div></details>`}
function suKeep(){const t=$("suTest"),st=$("suStart");if(t)D.commands.test=t.value;if(st)D.commands.start=st.value}
async function suSave(){suKeep();const models={...D.models};models.plan=D.models.spec;
  const r=await postJSON("api/setup",{mode:D.mode,developers:D.developers,qa_agents:D.qa_agents,models,yolo:D.yolo,auto_approve:D.auto,commands:D.commands});
  if(r.error){toast(r.error);return false}lastSig="";return true}
function suAct(a,v){suKeep();
  if(a==="checks"){openChecks();return}
  else if(a==="mode"){D.mode=v}else if(a==="dev"){D.developers=Math.max(1,Math.min(6,D.developers+ +v))}else if(a==="qa"){D.qa_agents=Math.max(0,Math.min(3,D.qa_agents+ +v))}
  else if(a==="preset"){const p=PRESETS[+v][2];D.yolo=p.yolo;D.auto=[...p.auto]}
  else if(a==="gate"){const [g,how]=v.split(":");D.auto=D.auto.filter(x=>x!==g).concat(how==="auto"?[g]:[])}
  renderSetup()}
async function createTeam(){const first=!SU.onboarded;if(!(await suSave()))return;$("setup").hidden=true;await loadSetup();
  if(!first){toast("Saved to sdlc.yaml");return}
  if(missing().length)openChecks(true);else openStart()}
function openChecks(thenStart){const bad=SU.checks.filter(c=>c.status==="fail").length;
  $("ckSub").textContent=bad?"Anything missing is listed with the command that fixes it. Optional tools only matter for the feature named.":"Everything the team needs is here.";
  $("ckList").innerHTML=[...SU.checks].sort((a,b)=>(a.status==="ok")-(b.status==="ok")).map(c=>`<div class="crow"><span class="ic ${esc(c.status)}">${c.status==="ok"?"✓":c.status==="warn"?"!":"✗"}</span>
    <div style="min-width:0;flex:1"><div><b>${esc(c.name)}</b> <span class="sub">${esc(c.need)}</span></div><div class="sub" style="font-size:13px">${esc(c.detail)}</div>
    ${c.fix&&c.status!=="ok"?`<div class="fixline"><code>${esc(c.fix)}</code><button class="btn ghost" data-copy="${esc(c.fix)}">Copy</button></div>`:""}</div></div>`).join("");
  $("checks").dataset.then=thenStart?"start":"";$("checks").hidden=false}
function openStart(){const asks=SU?SU.gates.filter(g=>!(SU.yolo||SU.auto_approve.includes(g))):[];
  if(SU)$("stSummary").innerHTML=[SU.team.mode==="sandbox"?"Docker Sandbox":"Local",`Lead · ${SU.models.spec}`,`${SU.team.developers} developer${SU.team.developers>1?"s":""} · ${SU.models.build}`,
    `${SU.team.qa_agents} QA · ${SU.models.qa}`,SU.yolo?"Full auto":asks.length?"Asks you at: "+asks.join(", "):"Approves itself"].map(x=>`<span class="chip">${esc(x)}</span>`).join("");
  $("stNote").textContent="";$("startDlg").hidden=false;setTimeout(()=>$("stIdea").focus(),30)}
async function startTeam(){const idea=$("stIdea").value.trim();if(!idea){$("stNote").textContent="Describe what to build first.";$("stIdea").focus();return}
  $("stGo").disabled=true;const r=await postJSON("api/start",{idea,team:$("stTeam").checked});$("stGo").disabled=false;
  if(r.error){$("stNote").textContent=r.error;return}$("startDlg").hidden=true;$("stIdea").value="";toast(r.message||"The team is starting.");lastSig=""}
(async()=>{await loadSetup();if(SU&&!SU.onboarded&&!location.hash.startsWith("#review"))openSetup()})();
document.addEventListener("change",e=>{const m=e.target.closest('select[data-su="model"]');if(m&&D){D.models[m.dataset.v]=m.value}});
document.addEventListener("keydown",e=>{if(e.key!=="Escape")return;for(const id of ["startDlg","checks","setup"])if(!$(id).hidden&&(id!=="setup"||SU&&SU.onboarded)){$(id).hidden=true;break}});
$("runSel").addEventListener("change",e=>{S.view=e.target.value||null;since=0;lastSig="";S.events=[];document.body.classList.toggle("hist",!!S.view);
  rvLoaded=false;if(document.body.classList.contains("rv"))setTab("review")});
let rvLoaded=false;
function setTab(t,id){document.body.classList.toggle("rv",t==="review");document.body.classList.toggle("rp",t==="report");
  $("reportView").hidden=t!=="report";if(t==="report")loadReport();
  document.querySelectorAll("[data-tab]").forEach(b=>b.setAttribute("aria-selected",b.dataset.tab===t));
  const f=$("reviewView");f.hidden=t!=="review";
  if(t==="review"){if(!rvLoaded){f.src="review"+(S.view?"?change="+encodeURIComponent(S.view):"")+(id?"#"+encodeURIComponent(id):"");rvLoaded=true}
    else if(id){try{f.contentWindow.location.hash=encodeURIComponent(id)}catch(e){f.src="review#"+encodeURIComponent(id)}}}
  history.replaceState(null,"",t==="review"?"#review"+(id?"="+encodeURIComponent(id):""):t==="report"?"#report":location.pathname+location.search)}
if(store.get("sdlc-board-view")==="list")setView("list");
if(store.get("sdlc-board-left")==="stories")document.querySelector('[data-left="stories"]').click();
if(location.hash.startsWith("#review"))setTab("review",decodeURIComponent(location.hash.slice(8)));
if(location.hash==="#report")setTab("report");
/* Report: was this run worth it — cost, time, rework, what it needed from you, and what to change */
let RP=null,rpAt=0;
async function loadReport(){if(Date.now()-rpAt<5000&&RP){renderReport();return}
  try{RP=await (await fetch("api/report")).json();rpAt=Date.now()}catch(e){RP={error:"could not load the report"}}renderReport()}
const money=v=>"$"+(+v||0).toFixed(2);
function renderReport(){const el=$("reportView");if(!RP||RP.error){el.innerHTML=`<div class="rp-wrap"><p class="sub">${esc(RP&&RP.error||"Loading…")}</p></div>`;return}
  const s=RP.summary,done=s.done||0,fp=done?Math.round(100*s.first_pass/done):0,max=Math.max(0.0001,...RP.agents.map(a=>a.cost));
  const k=(v,l,cls="")=>`<div class="kpi ${cls}"><div class="v">${v}</div><div class="l">${l}</div></div>`;
  el.innerHTML=`<div class="rp-wrap">
  <div class="rp-head"><h2>Run report</h2><span class="sub">${esc(RP.change||"this run")} · ${esc(RP.status||"")}</span>
    <span class="grow"></span><button class="btn ghost" id="rpRefresh">Refresh</button></div>
  <div class="kpis">${k(`${done}<small>/${s.tasks}</small>`,"tasks done",s.tasks&&done===s.tasks?"good":"")}
    ${k(money(s.cost),"cost (API prices)")}${k(`${Math.round(s.minutes)}<small> min</small>`,"start to last step")}
    ${k(`${fp}%`,"right first time (no QA fail)",fp>=80?"good":fp>=50?"warn":done?"bad":"")}
    ${k(s.sent_back+s.retries,"sent back or retried",s.sent_back+s.retries?"warn":"good")}
    ${k(s.your_approvals+s.your_messages+s.escalated,`needed you <small>· ${s.auto_approvals} approved itself</small>`)}</div>
  <div class="rp-grid">
    <div class="card2"><h3>Cost by agent</h3>${RP.agents.filter(a=>a.cost>0).map(a=>`<div class="hbar"><span>${esc(a.name)}</span>
      <span class="bar"><i style="width:${Math.max(2,100*a.cost/max)}%"></i></span><span class="n">${money(a.cost)}</span></div>`).join("")||`<p class="sub">No model calls counted yet.</p>`}
      ${Object.keys(s.models||{}).length?`<p class="sub" style="margin:10px 0 0;font-size:12px">By model: ${Object.entries(s.models).sort((a,b)=>b[1]-a[1]).map(([m,c])=>`${esc(m)} ${money(c)}`).join(" · ")}</p>`:""}
    ${(()=>{const tm=RP.tasks.filter(t=>t.minutes).sort((a,b)=>b.minutes-a.minutes),mx=Math.max(1,...tm.map(t=>t.minutes));
      return tm.length?`<h3 style="margin-top:18px">Time per task <small>· first step to done</small></h3>${tm.map(t=>`<div class="hbar"><span class="mono">${esc(t.key)}</span>
        <span class="bar"><i style="width:${Math.max(2,100*t.minutes/mx)}%;background:${t.qa_fails||t.escalated?"var(--amber)":"var(--teal)"}"></i></span><span class="n">${Math.round(t.minutes)} min</span></div>`).join("")}
        <p class="sub" style="margin:8px 0 0;font-size:12px">Amber: sent back by QA or escalated.</p>`:""})()}</div>
    <div class="card2"><h3>What to change next time <small>· from this run's problems</small></h3>
      ${RP.problems.length?RP.problems.map(p=>`<div class="prob"><div class="c">${p.count}×</div><div><b>${esc(p.label)}</b><p>${esc(p.hint)}</p>
        ${p.examples.map(e=>`<code title="${esc(e.text)}">${esc([e.key,e.agent].filter(Boolean).join(" · "))}${e.key||e.agent?": ":""}${esc(e.text)}</code>`).join("")}</div></div>`).join("")
      :`<p class="sub">No problems: nothing was sent back, blocked or stuck.</p>`}</div></div>
  <div class="card2"><h3>Tasks <small>· most expensive first</small></h3><table class="rtab"><thead><tr><th>Task</th><th>Who</th><th>Status</th>
    <th class="num">Cost</th><th class="num">Minutes</th><th class="num">QA fails</th></tr></thead><tbody>
    ${RP.tasks.map(t=>`<tr><td><span class="mono">${esc(t.key)}</span> ${esc(t.title)}${t.escalated?` <span class="chip" style="color:var(--red)">escalated</span>`:""}</td>
      <td>${esc(t.assignee||"–")}</td><td>${esc(t.status.replace("_"," "))}</td><td class="num">${money(t.cost)}</td>
      <td class="num">${t.minutes==null?"–":Math.round(t.minutes)}</td><td class="num">${t.qa_fails||""}</td></tr>`).join("")||`<tr><td colspan="6" class="sub">No tasks: a single-agent run.</td></tr>`}</tbody></table></div>
  </div>`}
poll();
</script>
</body>
</html>
"""


_PROGRESS = {"at": 0.0, "data": {}}


def _git(cwd: Path, *args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=10).stdout
    except Exception:
        return ""


def live_progress(board: Board, root: Path, cfg: dict) -> dict:
    """Per in-progress task: planned files written so far, whether it is committed, and when its worktree last
    changed — read straight from the developer's git worktree, so the board moves while the work happens."""
    if time.time() - _PROGRESS["at"] < 4:
        return _PROGRESS["data"]
    out: dict = {}
    try:
        meta = board.meta()
        integ = meta.get("integration_branch") or ""
        wt_root = root / ((cfg.get("team") or {}).get("worktree_dir") or ".sdlc/worktrees")
        tasks = [t for t in board.items(type_="task") if t["status"] in ("in_progress", "blocked") and t.get("assignee")]
        by_wt: dict = {}
        for t in tasks:
            by_wt.setdefault(t["assignee"], []).append(t)
        for agent, ts in by_wt.items():
            wt = wt_root / agent
            if not (wt / ".git").exists() or not integ:
                continue
            changed = set(_git(wt, "diff", "--name-only", f"{integ}...HEAD").split())
            for line in _git(wt, "status", "--porcelain", "-uall").splitlines():
                path = line[3:].strip().strip('"')
                if " -> " in path:
                    path = path.split(" -> ")[-1]
                if path:
                    changed.add(path.replace("\\", "/"))
            changed = {c for c in changed if not c.startswith(".sdlc/")}
            subjects = _git(wt, "log", "--format=%s", f"{integ}..HEAD").splitlines()
            newest, newest_file = 0.0, ""
            for c in changed:
                try:
                    m = (wt / c).stat().st_mtime
                except OSError:
                    continue
                if m > newest:
                    newest, newest_file = m, c
            for t in ts:
                planned = [f.replace("\\", "/") for f in (t.get("files") or [])]
                hit = lambda f: f in changed or any(c.startswith(f.rstrip("/") + "/") for c in changed)
                done = [f for f in planned if hit(f)]
                committed = any(sub.startswith(t["key"] + ":") for sub in subjects)
                others = {f.replace("\\", "/") for o in ts if o is not t for f in (o.get("files") or [])}
                if not committed and not any(hit(f) for f in planned if f not in others):
                    done = []  # only files another task of this developer also changes: not started yet
                out[t["key"]] = {"files_done": len(done), "files_total": len(planned), "changed": len(changed),
                                 "committed": committed,
                                 "last_change": newest, "last_file": newest_file}
    except Exception:
        pass
    _PROGRESS.update(at=time.time(), data=out)
    return out


_COST = {"at": 0.0, "data": {}}


def live_cost(board: Board, root: Path) -> dict:
    """API-equivalent cost of this run, read from Claude Code's session records (also on a subscription): the total,
    per teammate, per model and per card (each call split over the cards its agent was assigned at that moment)."""
    if time.time() - _COST["at"] < 15:
        return _COST["data"]
    out: dict = {}
    try:
        import cost_report
        from datetime import datetime
        created = board.meta().get("created_at") or ""
        try:
            since = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=__import__("datetime").timezone.utc).timestamp() - 3600  # the planning before the board, too
        except ValueError:
            since = time.time() - 24 * 3600
        try:   # a tool that restarts work in this folder (a benchmark reset) writes the moment to count from
            since = max(since, float((root / ".sdlc" / "state" / "cost-since").read_text().strip()))
        except (OSError, ValueError):
            pass
        calls = cost_report.collect(root, since)
        with board.conn() as c:
            rows = c.execute("SELECT ts, text FROM events WHERE kind='assign' AND actor='lead' ORDER BY id").fetchall()
        assigns = []
        for r in rows:
            m = re.match(r"^(\S+) ← \S+ (.+)$", r["text"] or "")
            if m:
                try:
                    ts = datetime.strptime(r["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(
                        tzinfo=__import__("datetime").timezone.utc).timestamp()
                except ValueError:
                    continue
                assigns.append((ts, m.group(1), [k.strip() for k in m.group(2).split(",") if k.strip()]))
        out = {**cost_report.summary(calls), "tasks": cost_report.by_task(calls, assigns)}
    except Exception as e:  # cost is a convenience: never break the board
        out = {"error": str(e)[:200]}
    _COST.update(at=time.time(), data=out)
    return out


_LIVE = {"at": 0.0, "data": {}}
ONBOARDED = "onboarded.json"  # .sdlc/state/: the person finished the setup screens in this folder


def _which(*names: str) -> str | None:
    import shutil
    return next((shutil.which(n) for n in names if shutil.which(n)), None)


AGENT_BODY_MAX = 40 * 1024 * 1024
AGENT_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")


def agent_call(root: Path, db: Path, d: dict) -> tuple[dict, int]:
    """A board.py command from an agent in a Docker Sandbox (board.py forward). It runs here exactly as the agent's
    own board.py would locally, as that agent: the same guards apply (agents never act as the human). Evidence
    bytes are written here first, keeping the file's time, so the freshness check still works."""
    import base64
    agent, role, argv = str(d.get("agent") or ""), d.get("role"), d.get("argv")
    if not AGENT_NAME.fullmatch(agent) or agent == "human":
        return {"error": "unknown agent"}, 400
    if role is not None and role not in ("developer", "qa", "designer", "helper"):
        return {"error": "unknown role"}, 400
    if not isinstance(argv, list) or not all(isinstance(x, str) for x in argv) or "--as" in argv or "--role" in argv:
        return {"error": "bad command"}, 400
    argv = list(argv)
    inbox = root / ".sdlc" / "state" / "evidence-in" / agent
    written = []
    ev = argv.index("--evidence") if "--evidence" in argv else -1
    for k, f in enumerate(d.get("files") or []):
        i = f.get("arg")
        if ev < 0 or not isinstance(i, int) or not ev < i < len(argv):
            return {"error": "evidence does not match the command"}, 400
        inbox.mkdir(parents=True, exist_ok=True)
        target = inbox / f"{int(time.time())}-{k:02d}-{re.sub(r'[^A-Za-z0-9._-]', '_', str(f.get('name') or 'proof'))[:80]}"
        target.write_bytes(base64.b64decode(f.get("data") or ""))
        mt = float(f.get("mtime") or time.time())
        os.utime(target, (mt, mt))
        argv[i] = str(target)
        written.append(target)
    env = {k: v for k, v in os.environ.items() if k not in ("SDLC_BOARD_URL", "SDLC_BOARD_TOKEN")}
    env.update({"SDLC_AGENT": agent, "SDLC_BOARD_DB": str(db), "PYTHONIOENCODING": "utf-8"})
    env.pop("SDLC_ROLE", None)
    if role:
        env["SDLC_ROLE"] = role
    try:
        r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "board.py"), *argv], cwd=root,
                           env=env, capture_output=True, text=True, timeout=120)
    finally:
        for t in written:
            t.unlink(missing_ok=True)
    return {"code": r.returncode, "out": r.stdout, "err": r.stderr}, 200


_APPROVALS: dict = {"at": 0.0, "items": []}


def sandbox_approvals(cfg: dict) -> list[dict]:
    """Sites a sandboxed agent tried to reach that its policy blocks, waiting for Allow / Dismiss (checked every
    10 s at most: sbx is a separate program)."""
    if not SB.enabled(cfg):
        return []
    if time.time() - _APPROVALS["at"] > 10:
        _APPROVALS.update(at=time.time(), items=SB.approvals())
    return _APPROVALS["items"]


def sandbox_status() -> dict:
    """Whether Docker Sandboxes can run agents here: the sbx CLI, a supported machine, signed in."""
    import platform
    sbx = _which("sbx")
    if not sbx:
        return {"ok": False, "why": "Docker Sandboxes (sbx) is not installed", "fix": {
            "Darwin": "brew trust docker/tap && brew install docker/tap/sbx", "Windows": "winget install Docker.sbx"}.get(
            platform.system(), "curl -fsSL https://get.docker.com | sudo SBX=1 sh")}
    try:
        r = subprocess.run([sbx, "ls", "--json"], capture_output=True, text=True, timeout=15)
    except Exception as e:
        return {"ok": False, "why": f"sbx did not answer: {e}", "fix": "sbx version"}
    if r.returncode:
        err = (r.stderr or r.stdout).strip().splitlines()[-1:] or [""]
        login = re.search(r"log ?in|sign ?in|auth", err[0], re.I)
        return {"ok": False, "why": "not signed in to Docker" if login else err[0][:160],
                "fix": "sbx login && sbx policy init balanced" if login else "sbx version"}
    return {"ok": True, "why": "installed and signed in", "fix": ""}


def setup_checks(root: Path) -> list[dict]:
    """The machine check on the first screen: doctor's checks that matter before a run, plus the optional tools."""
    want = {"python", "git", "git repo", "git identity", "config", "kit scripts", "claude CLI", "verify commands", "agent teams"}
    out = []
    try:
        import doctor
        for c in doctor.run_checks(root, need_claude=True):
            if c["name"] in want:
                out.append({**c, "need": "optional" if c["name"] in ("agent teams",) else "required"})
    except Exception as e:
        out.append({"name": "kit checks", "status": "warn", "detail": f"could not run: {e}", "fix": "", "need": "required"})
    npx = _which("npx", "npx.cmd")
    out.append({"name": "browser for QA", "status": "ok" if npx else "warn", "need": "optional · UI testing",
                "detail": "Node and npx found: QA can drive a real browser" if npx else "QA tests only the API until Node is installed",
                "fix": "" if npx else "install Node.js 20+ (https://nodejs.org)"})
    gh = _which("gh")
    out.append({"name": "GitHub CLI", "status": "ok" if gh else "warn", "need": "optional · pull requests",
                "detail": "installed" if gh else "not installed: the team merges locally", "fix": "" if gh else "brew install gh && gh auth login"})
    sb = sandbox_status()
    out.append({"name": "Docker Sandboxes", "status": "ok" if sb["ok"] else "warn", "need": "optional · Sandbox mode",
                "detail": sb["why"], "fix": sb["fix"]})
    return out


def read_attention(root: Path) -> dict:
    """What the main session (the lead) is doing, written by the kit's hooks: {"lead": {state, note, ts, since}}.
    A state older than 6 hours is stale (the session was closed)."""
    try:
        d = json.loads((root / ".sdlc" / "state" / "attention.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    lead = d.get("lead") or {}
    try:
        age = time.time() - datetime.strptime(lead.get("ts", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return {}
    return {} if age > 6 * 3600 else {"lead": lead}
_AGENT_RE = re.compile(r"assignments[\\/]+((?:dev|qa)-\d+|designer)-")


def _describe(block: dict, root: str) -> str | None:
    if block.get("type") == "text" and (block.get("text") or "").strip():
        return "💭 " + " ".join(block["text"].split())[:110]
    if block.get("type") != "tool_use":
        return None
    n, i = block.get("name", ""), block.get("input") or {}
    rel = lambda f: re.split(r"worktrees[\\/][^\\/]+[\\/]", str(f or ""))[-1].replace("\\", "/")
    if n == "Bash":
        cmd = re.sub(r'^\s*cd\s+("[^"]*"|\S+)\s*&&\s*', "", " ".join((i.get("command") or "").split()))
        return "$ " + cmd[:110]
    if n in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return f"{'write' if n == 'Write' else 'edit'} {rel(i.get('file_path'))}"
    if n == "Read":
        return f"read {rel(i.get('file_path'))}"
    if n in ("Grep", "Glob"):
        return f"search {str(i.get('pattern') or '')[:60]}"
    if n.startswith("mcp__playwright__"):
        return f"browser: {n.split('__')[-1].replace('browser_', '')} {str(i.get('url') or i.get('element') or '')[:60]}"
    if n == "Skill":
        return f"skill: {i.get('skill', '')}"
    if n == "SendMessage":
        msg = str(i.get("message") or "")
        return ("✓ " + msg[:100]) if msg.lower().startswith("done") else f"message → {i.get('to', '')}: {msg[:70]}"
    if n == "SubagentHandback":
        return "✓ " + str(i.get("message") or "finished")[:100]
    if n in ("TaskUpdate", "TaskCreate", "TaskList", "TaskGet"):
        return None
    return n


def _first_prompt_agent(head: str) -> str | None:
    for line in head.splitlines():
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("type") != "user":
            continue
        c = (d.get("message") or {}).get("content")
        text = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict)
                                                    and x.get("type") == "text")
        if not text.strip():
            continue
        m = _AGENT_RE.search(text) or re.search(r"\byou are ((?:dev|qa)-\d+|designer)\b", text, re.I)
        return m.group(1).lower() if m else None
    return None


def live_activity(root: Path) -> dict:
    """What every agent-team teammate is doing right now, read from Claude Code's own transcripts
    (~/.claude/projects/*/<session>/subagents/agent-*.jsonl) — the same data its agent panel shows. No hooks."""
    if time.time() - _LIVE["at"] < 2.5:
        return _LIVE["data"]
    out: dict = {}
    try:
        base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
        want = str(root).replace("\\", "/").rstrip("/").lower()
        cutoff = time.time() - 6 * 3600
        for f in base.glob("*/**/*.jsonl"):  # every recent transcript; a teammate's starts with its assignment
            try:
                st = f.stat()
                if st.st_mtime < cutoff:
                    continue
                with open(f, "rb") as fh:
                    head = fh.read(16384).decode("utf-8", "replace")
                    fh.seek(max(0, st.st_size - 65536))
                    tail = fh.read().decode("utf-8", "replace")
            except OSError:
                continue
            m = re.search(r'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"', head)
            cwd = json.loads('"' + m.group(1) + '"').replace("\\", "/").rstrip("/").lower() if m else ""
            if cwd != want and not cwd.startswith(want + "/"):
                continue
            agent = _first_prompt_agent(head)  # only the first prompt names the teammate (the lead's own
            if not agent:                      # transcript mentions every assignment, so never read names elsewhere)
                # the session the person talks to: in the project folder itself, not a subagent's transcript
                if cwd != want or "subagents" in f.parts:
                    continue
                agent = "lead"
            recent = []  # the agent's last steps, oldest first, for the board's Live view
            for line in tail.splitlines()[1:]:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("type") != "assistant":
                    continue
                for blk in (d.get("message") or {}).get("content") or []:
                    t = _describe(blk, str(root))
                    if t:
                        recent.append({"text": t, "ts": d.get("timestamp") or ""})
            recent = recent[-40:]
            last, ts = (recent[-1]["text"], recent[-1]["ts"]) if recent else (None, "")
            if last and (agent not in out or ts > out[agent]["ts"]):
                out[agent] = {"text": last, "ts": ts, "recent": recent}
    except Exception:
        pass
    _LIVE.update(at=time.time(), data=out)
    return out


RUN = "board-run.json"  # .sdlc/state/: the lead session the board started (pid, what it was asked)
HEADLESS_NOTE = ("You were started from the team board, not from a chat: nobody reads this session's output. "
                 "Never wait for an answer in the chat. Every question for the person goes through the kit's gates and "
                 "escalations (they appear on the board under Needs you), and messages the person sends on the board "
                 "reach you when a step ends. Keep going until the change is done or waits on a gate. "
                 "Your session ends when your turn ends, so a background gate wait dies with it: here, run every "
                 "gate.py ask in the foreground with --wait 9 and run it again on timeout, until it returns a decision. "
                 "Never end your turn while a gate is open.")


def _alive(pid: int) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    try:  # a finished child the board started stays a zombie until reaped
        return os.waitpid(pid, os.WNOHANG) == (0, 0)
    except ChildProcessError:
        return True


def run_state(root: Path) -> dict:
    try:
        d = json.loads((root / ".sdlc" / "state" / RUN).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {**d, "alive": _alive(int(d.get("pid") or 0))}


def start_run(root: Path, idea: str, team: bool) -> dict:
    """Start the lead: a headless Claude Code session running /sdlc:loop in the project, in auto permission mode.
    Its gates and questions come to the board (Needs you); its steps show on the lead's card."""
    import shutil
    idea = " ".join(str(idea or "").split())[:4000]
    if not idea:
        return {"error": "describe what to build"}
    cur = run_state(root)
    if cur.get("alive"):
        return {"error": "a run started from the board is still going: stop it first"}
    for m in re.findall(r"(?:~|/)[\w.@~+/-]*", idea):
        try:
            other = Path(m).expanduser().resolve()
            if other.is_dir() and (other / ".git").exists() and other != root.resolve() and root.resolve() not in other.parents:
                return {"error": f"This board belongs to {root}. Your request names another repository ({other}): a run "
                                 f"started here would not show on this board. Open that project's board instead: "
                                 f"cd {other} && sdlc-hq"}
        except (OSError, RuntimeError, ValueError):
            pass
    exe = shutil.which("claude")
    if not exe:
        return {"error": "Claude Code (claude) is not on PATH for the board; start the board from a terminal where it is"}
    logs = root / ".sdlc" / "state" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / f"lead-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    prompt = f"/sdlc:loop {'--team ' if team else ''}{idea}"
    cmd = [exe, "-p", prompt, "--permission-mode", "auto", "--output-format", "stream-json", "--verbose",
           "--append-system-prompt", HEADLESS_NOTE]
    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    with open(log_path, "w", encoding="utf-8") as out:
        proc = subprocess.Popen(cmd, cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **flags)
    who = (git(root, "config", "user.name") or "").strip() or "human"
    d = {"pid": proc.pid, "started": time.time(), "idea": idea, "team": bool(team), "by": who, "log": str(log_path.relative_to(root))}
    (root / ".sdlc" / "state" / RUN).write_text(json.dumps(d, indent=2), encoding="utf-8")
    try:
        from sdlc_core import audit
        audit(root, "board-start", by=who + " on the board", idea=idea[:200], team=bool(team))
    except Exception:
        pass
    return {"ok": True, "message": "The lead is starting. Its card shows what it does; anything it needs from you appears under Needs you."}


def stop_run(root: Path) -> dict:
    cur = run_state(root)
    if not cur.get("alive"):
        return {"error": "no run started from the board is going"}
    pid = int(cur["pid"])
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            import signal
            os.killpg(pid, signal.SIGTERM)
    except OSError as e:
        return {"error": f"could not stop it: {e}"}
    _run_note(root, stopped=True)
    return {"ok": True, "message": "Stopped. Work already committed stays; start again any time."}


_RESUME_LOCK = threading.Lock()


def resume_run(root: Path, note: str) -> dict:
    """The lead the board started has ended its turn (a headless session exits then). Wake the same session with a
    note, so a gate decision or a board message carries the run on without anyone at a terminal."""
    import shutil
    with _RESUME_LOCK:
        cur = run_state(root)
        if not cur or cur.get("alive") or cur.get("stopped"):
            return {}
        try:
            ids = re.findall(r'"session_id":"([0-9a-f-]{36})"', (root / cur["log"]).read_text(encoding="utf-8", errors="replace"))
        except (OSError, KeyError):
            ids = []
        exe = shutil.which("claude")
        if not ids or not exe:
            return {}
        logs = root / ".sdlc" / "state" / "logs"
        log_path = logs / f"lead-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
        cmd = [exe, "-p", note, "--resume", ids[-1], "--permission-mode", "auto", "--output-format", "stream-json",
               "--verbose", "--append-system-prompt", HEADLESS_NOTE]
        flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        with open(log_path, "w", encoding="utf-8") as out:
            proc = subprocess.Popen(cmd, cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **flags)
        d = {k: v for k, v in cur.items() if k != "alive"}
        d.update(pid=proc.pid, log=str(log_path.relative_to(root)), resumed=int(cur.get("resumed") or 0) + 1, stopped=False, told="")
        (root / ".sdlc" / "state" / RUN).write_text(json.dumps(d, indent=2), encoding="utf-8")
        try:
            from sdlc_core import audit
            audit(root, "board-resume", note=note[:200])
        except Exception:
            pass
        return {"ok": True}


def _recent_steps(root: Path, n: int = 12) -> list[str]:
    """The lead's last few actions, from the log of the session the board started."""
    try:
        lines = (root / run_state(root)["log"]).read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
    except (OSError, KeyError):
        return []
    out = []
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if d.get("type") != "assistant":
            continue
        for b in (d.get("message") or {}).get("content") or []:
            if b.get("type") == "text" and b.get("text", "").strip():
                out.append("said: " + " ".join(b["text"].split())[:300])
            elif b.get("type") == "tool_use":
                i = b.get("input") or {}
                out.append("did: " + " ".join(str(i.get("description") or i.get("file_path") or i.get("command") or b.get("name")).split())[:200])
    return out[-n:]


ONE_SHOT = ("planner", "architect")  # run once and never read messages


def quick_reply(root: Path, board: Board, mid: int, text: str, who: str = "lead") -> dict:
    """The lead is in the middle of a step and reads its messages only between steps. So the person is not left
    waiting, a short side call answers now, in the lead's name, from what the run is doing. A question it can answer
    is marked read; an instruction stays unread so the lead still acts on it when its step ends."""
    import shutil, tempfile
    exe = shutil.which("claude")
    if not exe:
        return {}
    lead = (read_attention(root).get("lead") or {})
    steps = _recent_steps(root) if who == "lead" else []
    state = f"{lead.get('state', 'unknown')} since {lead.get('ts', '?')}"
    if who != "lead":
        with board.conn() as c:
            row = c.execute("SELECT status, activity FROM agents WHERE name=?", (who,)).fetchone()
            steps = [f"{r[0]} {r[1]}" for r in c.execute(
                "SELECT ts, substr(text,1,220) FROM events WHERE actor=? ORDER BY id DESC LIMIT 12", (who,)).fetchall()][::-1]
        state = f"{row[0]}: {row[1]}" if row else "not running"
    extra = (f"You answer for the {who} agent. It runs once and cannot receive instructions: if the person wants "
             "something changed, tell them to send it to @lead, and set handled to true. ") if who in ONE_SHOT else \
            (f"You answer for the {who} agent. " if who != "lead" else "")
    gates = {}
    for g in (root / ".sdlc" / "state" / "gates").glob("*.json"):
        try:
            gates[g.stem] = {k: v.get("status") for k, v in json.loads(g.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, AttributeError):
            pass
    prompt = (extra + "You answer for an agent of a software run while it is busy in a long step. "
              "Reply to the person's message in 1-3 plain sentences using only the facts below; never invent progress. "
              "If the message asks for something to be changed or done, say the lead will pick it up when its current "
              "step ends, and set handled to false. If it is only a question you fully answered, set handled to true.\n"
              'Return only JSON: {"reply": "...", "handled": true|false}\n\n'
              f"Agent state: {state}\n"
              f"Approvals so far: {json.dumps(gates)}\n"
              "The agent's latest actions (oldest first):\n- " + "\n- ".join(steps or ["(none logged yet)"]) +
              f"\n\nThe person's message: {text[:1500]}")
    try:
        r = subprocess.run([exe, "-p", prompt, "--model", "haiku", "--output-format", "json", "--max-turns", "1"],
                           cwd=tempfile.gettempdir(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        res = str(json.loads(r.stdout).get("result") or "")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}
    m = re.search(r"\{.*\}", res, re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        d = {}
    reply = str(d.get("reply") or "").strip() or res.strip()
    if not reply:
        return {}
    handled = d.get("handled") is True
    board.send(who, "human", reply[:1200] + f"  (quick reply while the {who} works)", None, mid)
    if handled or who in ONE_SHOT:
        with board.conn() as c:
            c.execute("UPDATE messages SET read=1 WHERE id=?", (mid,))
    return {"ok": True, "handled": handled}


_AUTH_RE = re.compile(r"Failed to authenticate|OAuth session|Invalid API key|Please run /login|authentication_error", re.I)
_LIMIT_RE = re.compile(r"usage limit|rate limit|rate_limit|overloaded|limit reached|out of extra usage", re.I)
AUTO_RESUMES_PER_HOUR = 3


def _run_note(root: Path, **kw) -> None:
    f = root / ".sdlc" / "state" / RUN
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    d.update(kw)
    f.write_text(json.dumps(d, indent=2), encoding="utf-8")


def watch_lead_once(root: Path, review, board: Board, now: float | None = None) -> str:
    """The lead the board started is not running. Say why, and carry on when that is safe:
    login expired -> tell the person once; usage limit -> tell once, try again every 10 minutes;
    a gate is waiting or the change is done -> nothing; anything else (a crash, a turn that just ended) ->
    resume the same session, at most AUTO_RESUMES_PER_HOUR times, then ask the person."""
    now = now or time.time()
    cur = run_state(root)
    if not cur or cur.get("alive") or cur.get("stopped"):
        return "idle"
    try:
        tail = (root / cur["log"]).read_text(encoding="utf-8", errors="replace")[-6000:]
    except (OSError, KeyError):
        tail = ""
    auto = [x for x in (cur.get("auto") or []) if now - x < 3600]

    def tell(kind: str, text: str) -> None:
        if cur.get("told") != kind:
            board.send("board", "human", text)
            _run_note(root, told=kind)

    if _AUTH_RE.search(tail):
        tell("auth", "The lead stopped because the Claude login expired. In Terminal run: claude auth login. "
                     "Then send any message here and the run continues where it stopped.")
        return "auth"
    limited = bool(_LIMIT_RE.search(tail[-1500:]))
    if limited:
        tell("limit", "The lead stopped at Claude's usage limit. The board tries again every 10 minutes; nothing is lost.")
        if auto and now - auto[-1] < 600:
            return "limit-wait"
    else:
        try:
            st = [s.get("state") for s in (review.stages(None).get("stages") or [])] if review else []
        except Exception:
            st = []
        if "waiting" in st:
            return "gate"
        if st and all(s in ("done", "skipped") for s in st):
            return "done"
        if len(auto) >= AUTO_RESUMES_PER_HOUR:
            tell("stuck", f"The lead stopped {AUTO_RESUMES_PER_HOUR} times in an hour and the board has stopped restarting it. "
                          "Open its Live tab to see the last error, then send a message here to try again.")
            return "stuck"
        if auto and now - auto[-1] < 60:
            return "wait"
    r = resume_run(root, "Your session ended before the change was finished. Check gate.py status and your board messages, "
                         "then continue /sdlc:loop from where it stopped.")
    if r.get("ok"):
        _run_note(root, auto=auto + [now], told="" if not limited else "limit")
        return "resumed"
    return "cannot"


def watch_lead(root: Path, review, board: Board, every: float = 20.0) -> None:
    while True:
        time.sleep(every)
        try:
            watch_lead_once(root, review, board)
        except Exception:
            pass


def resume_if_waiting(root: Path) -> dict:
    """At board start: a gate was decided after the lead's session ended, so nobody heard it. Carry on."""
    cur = run_state(root)
    if not cur or cur.get("alive"):
        return {}
    try:
        ended = (root / cur["log"]).stat().st_mtime
        newer = [g for g in (root / ".sdlc" / "state" / "gates").glob("*.json") if g.stat().st_mtime > ended]
    except (OSError, KeyError):
        return {}
    if not newer:
        return {}
    return resume_run(root, "A gate was decided on the board after your last turn ended. Check it with gate.py status, "
                            "read your board messages, and continue /sdlc:loop from there.")


def save_setup(root: Path, d: dict) -> dict:
    """The setup screens' choices into sdlc.yaml (the one settings file), then mark this folder as set up."""
    cfg = load_config(root)
    choices = cfg.get("model_choices") or ["haiku", "sonnet", "opus"]
    up: dict = {}
    try:
        if "developers" in d:
            n = int(d["developers"])
            if not 1 <= n <= 6:
                return {"error": "developers: 1 to 6"}
            up["team.developers"] = n
        if "qa_agents" in d:
            n = int(d["qa_agents"])
            if not 0 <= n <= 3:
                return {"error": "QA agents: 0 to 3"}
            up["team.qa_agents"] = n
    except (TypeError, ValueError):
        return {"error": "team sizes must be numbers"}
    if "mode" in d:
        if d["mode"] not in ("local", "sandbox"):
            return {"error": "mode: local or sandbox"}
        if d["mode"] == "sandbox" and not sandbox_status()["ok"]:
            return {"error": "Docker Sandboxes is not ready on this machine: " + sandbox_status()["why"]}
        up["team.mode"] = d["mode"]
    for ph, m in (d.get("models") or {}).items():
        if ph not in PHASE_KEYS or (m and m not in choices):
            return {"error": f"unknown phase or model: {ph}={m}"}
        up[f"models.{ph}"] = m or ""
    if "yolo" in d:
        up["yolo"] = bool(d["yolo"])
    if "auto_approve" in d:
        bad = [g for g in d["auto_approve"] or [] if g not in GATES]
        if bad:
            return {"error": f"these gates cannot approve themselves: {', '.join(bad)}"}
        up["auto_approve"] = ", ".join(g for g in GATES if g in (d["auto_approve"] or []))
    for k in ("test", "start"):
        if k in (d.get("commands") or {}):
            up[f"commands.{k}"] = str(d["commands"][k] or "").strip()[:400]
    if up:
        update_settings(root, up)
    st = root / ".sdlc" / "state"
    st.mkdir(parents=True, exist_ok=True)
    who = (git(root, "config", "user.name") or "").strip() or "human"
    (st / ONBOARDED).write_text(json.dumps({"by": who, "at": time.time()}), encoding="utf-8")
    try:
        from sdlc_core import audit
        audit(root, "setup", by=who + " on the board", **{k: str(v) for k, v in up.items()})
    except Exception:
        pass
    return {"ok": True, "saved": sorted(up)}


class QuietServer(ThreadingHTTPServer):
    """A browser that refreshes or closes the tab mid-poll drops the connection; that is normal, not an error."""
    daemon_threads = True

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):  # aborted / reset / broken pipe
            return
        super().handle_error(request, client_address)


class AgentHandler(BaseHTTPRequestHandler):
    """The only door sandboxed agents get (team.sandbox.agent_port): POST /api/agent with the project's agent token.
    The board itself (approvals, settings, Start) stays on its own port, which sandboxes are never allowed to reach."""
    root: Path | None = None
    db: Path | None = None

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        import hmac
        if urlparse(self.path).path != "/api/agent":
            return self._json({"error": "not found"}, 404)
        tok = self.root / ".sdlc" / "state" / SB.TOKEN if self.root else None
        given = self.headers.get("X-SDLC-Token") or ""
        if not tok or not tok.is_file() or not given or \
                not hmac.compare_digest(given, tok.read_text(encoding="utf-8").strip()):
            return self._json({"error": "not allowed"}, 403)
        n = int(self.headers.get("Content-Length") or 0)
        if n > AGENT_BODY_MAX:
            return self._json({"error": "too large"}, 413)
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._json({"error": "bad json"}, 400)
        if not isinstance(d, dict):
            return self._json({"error": "bad json"}, 400)
        r, code = agent_call(self.root, self.db, d)
        return self._json(r, code)


def serve_agents(host: str, port: int, root: Path, db: Path) -> None:
    import threading
    AgentHandler.root, AgentHandler.db = root, db
    try:
        srv = QuietServer((host, port), AgentHandler)
    except OSError:
        print(f"agent port {port} is taken: sandboxed agents cannot report (set team.sandbox.agent_port)", flush=True)
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    board: Board = None  # set in main
    root: Path = None
    cfg: dict = {}
    review: Review = None

    def _send(self, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict | None:
        n = int(self.headers.get("Content-Length") or 0)
        try:
            d = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
        except json.JSONDecodeError:
            return None
        return d if isinstance(d, dict) else None

    def design_file(self, name: str) -> Path | None:
        """The design file from the designer's worktree (latest) or the integration branch (approved)."""
        m = self.board.meta()
        change = m.get("change")
        if not change or not self.root:
            return None
        rel = Path(self.cfg.get("changes_dir", "sdlc/changes")) / change / "design" / name
        wt = self.root / (self.cfg.get("team", {}).get("worktree_dir") or ".sdlc/worktrees")
        for base in (wt / "designer", wt / "integration", self.root):
            p = (base / rel).resolve()
            if p.is_file() and str(p).startswith(str(self.root.resolve())):
                return p
        return None

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path.startswith("/design/"):
            parts = u.path.strip("/").split("/")
            name = "design-notes.md" if len(parts) > 2 and parts[2] == "notes" else "mockup.html"
            p = self.design_file(name)
            if not p:
                return self._json({"error": "no design yet"}, 404)
            body = p.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8" if name.endswith(".html") else "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/review":
            self._send(REVIEW_PAGE.encode(), "text/html; charset=utf-8")
        elif u.path.startswith("/api/review"):
            self.review_get(u.path, {k: v[0] for k, v in parse_qs(u.query).items()})
        elif u.path == "/api/board":
            since = int((parse_qs(u.query).get("since") or ["0"])[0] or 0)
            snap = self.board.snapshot(since=since)
            cur = self.review.current_change() if self.review else ""
            if cur and snap["meta"].get("change") and snap["meta"]["change"] != cur:
                # the board still holds an earlier, finished run: show the new run (stages + documents) live; the
                # earlier one stays under the run picker
                snap = {"meta": {"change": cur, "project": snap["meta"].get("project", ""), "status": "starting"},
                        "items": [], "agents": [], "events": [], "messages": [], "board_change": snap["meta"]["change"]}
            elif cur and not snap["meta"].get("change"):
                snap["meta"] = {**snap["meta"], "change": cur, "status": snap["meta"].get("status") or "starting"}
            if self.root:
                snap["meta"] = {"project": self.root.name, **snap["meta"]}
            snap["progress"] = live_progress(self.board, self.root, self.cfg) if self.root else {}
            snap["live"] = live_activity(self.root) if self.root else {}
            snap["attention"] = read_attention(self.root) if self.root else {}
            snap["run"] = run_state(self.root) if self.root else {}
            cfg = load_config(self.root) if self.root else {}
            snap["blocked_sites"] = sandbox_approvals(cfg) if self.root else []
            snap["sandbox_roles"] = ((cfg["team"].get("sandbox") or {}).get("roles") or []) if SB.enabled(cfg) else []
            snap["cost"] = live_cost(self.board, self.root) if self.root else {}
            snap["review"] = self.review_summary()
            snap.update(self.run_info())
            snap["now"] = time.time()
            self._json(snap)
        elif u.path == "/api/history":
            ch = (parse_qs(u.query).get("change") or [""])[0]
            if not self.review or not self.review.change_dir(ch) or self.review.change_dir(ch).name != ch:
                return self._json({"error": "unknown run"}, 404)
            snap = self.review.snapshot(ch) or {"meta": {"change": ch}, "items": [], "agents": [], "events": [], "messages": []}
            snap.update(self.run_info(ch))
            self._json(snap)
        elif u.path == "/api/controls":
            self._json(self.controls())
        elif u.path == "/api/report":
            if not self.root:
                return self._json({"error": "no project here"}, 404)
            try:
                import run_report
                return self._json(run_report.build(self.root, self.board, live_cost(self.board, self.root)))
            except Exception as e:
                return self._json({"error": f"report failed: {e}"[:300]}, 500)
        elif u.path == "/api/setup":
            if not self.root:
                return self._json({"error": "no project"}, 404)
            cfg = load_config(self.root)
            st = read_settings(self.root)
            self._json({"onboarded": (self.root / ".sdlc" / "state" / ONBOARDED).is_file(),
                        "checks": setup_checks(self.root), "sandbox": sandbox_status(),
                        "yolo": yolo(self.root), "auto_approve": auto_gates(self.root), "gates": list(GATES),
                        "models": {m["phase"]: m["model"] for m in phase_models(self.root)},
                        "choices": cfg.get("model_choices") or ["haiku", "sonnet", "opus"],
                        "team": {"developers": cfg["team"]["developers"], "qa_agents": cfg["team"]["qa_agents"],
                                 "mode": cfg["team"].get("mode") or "local"},
                        "commands": {"test": cfg["verify"].get("test") or "", "start": cfg["team"]["qa"].get("start_cmd") or ""},
                        "project": self.root.name, "settings_file": str(self.root / "sdlc.yaml"), "raw": st})
        else:
            self._json({"error": "not found"}, 404)

    def run_info(self, change: str | None = None) -> dict:
        if not self.review:
            return {}
        try:
            return {"stages": self.review.stages(change), "runs": self.review.runs(), "controls": self.controls()}
        except Exception as e:  # never break the board over this
            return {"stages": {}, "runs": [], "controls": self.controls(), "run_error": str(e)[:200]}

    def controls(self) -> dict:
        if not self.root:
            return {}
        c = read_controls(self.root)
        return {"yolo": yolo(self.root), "models": phase_models(self.root), "choices": load_config(self.root).get("model_choices") or [],
                "updated_by": c.get("updated_by", ""), "updated_at": c.get("updated_at", ""),
                "auto_approved": self.auto_approved(), "root": str(self.root)}

    def auto_approved(self) -> list[dict]:
        """Every approval of the live run that passed by itself (YOLO or auto_approve), so the person can see what was
        decided for them: [{what, at}]."""
        out = []
        try:
            ch = self.review.current_change() if getattr(self, "review", None) else ""
            g = json.loads((self.root / ".sdlc" / "state" / "gates" / f"{ch}.json").read_text(encoding="utf-8")) if ch else {}
        except (OSError, ValueError):
            g = {}
        for kind, e in g.items():
            if isinstance(e, dict) and e.get("status") == "approved" and (
                    str(e.get("by") or "").startswith("YOLO") or "automatically" in str(e.get("text") or "")):
                out.append({"what": kind.replace("design:", "design ").replace("escalated:", "stuck task "), "at": e.get("decided") or ""})
        try:
            with self.board.conn() as c:
                for r in c.execute("SELECT item_key, ts FROM events WHERE kind='design' AND text LIKE 'APPROVED: approved automatically%'"):
                    if r[0] and not any(o["what"] == f"design {r[0]}" for o in out):
                        out.append({"what": f"design {r[0]}", "at": r[1]})
        except Exception:
            pass
        return out

    def review_summary(self) -> dict:
        try:
            arts = [a for a in self.review.artifacts() if a["needs"]] if self.review else []
        except Exception:
            arts = []
        needs = [a["id"] for a in arts]
        items = [{"id": a["id"], "name": a.get("name", ""), "kind": a.get("kind", ""), "agent": a.get("agent", ""),
                  "key": a.get("key", ""), "title": a.get("title", ""), "status": a.get("status", "")} for a in arts]
        return {"count": len(needs), "first": needs[0] if needs else "", "items": items}

    def review_get(self, path: str, q: dict):
        if not self.review:
            return self._json({"error": "review needs a project folder"}, 404)
        ch = q.get("change") or None
        if path == "/api/review":
            arts = self.review.artifacts(change=ch)
            return self._json({"artifacts": arts, "count": sum(a["needs"] for a in arts), "yolo": yolo(self.root)})
        if path == "/api/review/doc":
            d = self.review.doc(q.get("id", ""), q.get("ver", ""), ch)
            return self._json(d) if d else self._json({"error": "unknown document"}, 404)
        if path == "/api/review/chat":
            if not self.review.find(q.get("id", ""), ch):
                return self._json({"error": "unknown document"}, 404)
            return self._json(self.review.chat(q["id"]))
        if path == "/api/review/file":
            p = self.review.file(q.get("path", ""))
            if not p:
                return self._json({"error": "not found"}, 404)
            types = {".png": "image/png", ".svg": "image/svg+xml", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
            return self._send(p.read_bytes(), types[p.suffix.lower()],
                              {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
                               "X-Content-Type-Options": "nosniff"})
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/sandbox/approval":
            d = self._body() or {}
            problem = SB.respond(str(d.get("id") or ""), str(d.get("option") or ""))
            _APPROVALS["at"] = 0.0
            return self._json({"error": problem} if problem else {"ok": True}, 400 if problem else 200)
        if path == "/api/controls":
            if not self.root:
                return self._json({"error": "no project"}, 404)
            d = self._body()
            if d is None:
                return self._json({"error": "bad json"}, 400)
            ch, upd = load_config(self.root).get("model_choices") or [], {}
            if "yolo" in d:
                upd["yolo"] = bool(d["yolo"])
            if isinstance(d.get("models"), dict):
                bad = [f"{k}={v}" for k, v in d["models"].items() if k not in PHASE_KEYS or (v and v not in ch)]
                if bad:
                    return self._json({"error": f"unknown phase or model: {', '.join(bad)}"}, 400)
                upd["models"] = {k: v or "" for k, v in d["models"].items()}
            if not upd:
                return self._json({"error": "nothing to change"}, 400)
            write_controls(self.root, by=((git(self.root, "config", "user.name") or "").strip() or "human") + " on the board", **upd)
            return self._json(self.controls())
        if path in ("/api/start", "/api/stop"):
            if not self.root:
                return self._json({"error": "no project"}, 404)
            d = self._body() or {}
            r = start_run(self.root, d.get("idea") or "", d.get("team", True)) if path == "/api/start" else stop_run(self.root)
            return self._json(r, 400 if r.get("error") else 200)
        if path == "/api/setup":
            if not self.root:
                return self._json({"error": "no project"}, 404)
            d = self._body()
            if d is None:
                return self._json({"error": "bad json"}, 400)
            r = save_setup(self.root, d)
            return self._json(r, 400 if r.get("error") else 200)
        if path in ("/api/review/chat", "/api/review/decide"):
            if not self.review:
                return self._json({"error": "review needs a project folder"}, 404)
            d = self._body()
            if d is None:
                return self._json({"error": "bad json"}, 400)
            id_, text = str(d.get("id") or ""), str(d.get("text") or "").strip()
            if path == "/api/review/chat":
                if not text:
                    return self._json({"error": "empty"}, 400)
                r = self.review.post(id_, text[:4000], str(d.get("quote") or "")[:600], str(d.get("section") or "")[:120],
                                     str(d.get("change") or "") or None)
            else:
                r = self.review.decide(id_, str(d.get("action") or ""), text, str(d.get("change") or "") or None,
                                       ((git(self.root, "config", "user.name") or "").strip() or "human") + " on the board")
                if not r.get("error") and self.root:
                    resume_run(self.root, f"The person decided a gate on the board: {str(d.get('action') or '')} {text[:500]}. "
                                          "Check it with gate.py status and continue /sdlc:loop from there.")
            return self._json(r, 400 if r.get("error") else 200)
        if path == "/api/design":
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
            except json.JSONDecodeError:
                return self._json({"error": "bad json"}, 400)
            it = self.board.item(str(d.get("key") or ""))
            if not it or it["type"] != "design" or it["status"] != "review":
                return self._json({"error": "that design is not waiting for approval"}, 409)
            if d.get("action") == "approve":
                self.board.approve_design(it["key"], str(d.get("text") or "")[:1000])
            elif d.get("action") == "changes" and str(d.get("text") or "").strip():
                self.board.request_design_changes(it["key"], str(d["text"]).strip()[:2000])
            else:
                return self._json({"error": "action must be approve, or changes with text"}, 400)
            return self._json({"ok": True})
        if path == "/api/resume":
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
            except json.JSONDecodeError:
                return self._json({"error": "bad json"}, 400)
            key, text = str(d.get("key") or ""), str(d.get("text") or "").strip()[:2000]
            if key not in self.board.meta().get("escalated", []):
                return self._json({"error": "that task is not escalated"}, 409)
            if not text:
                return self._json({"error": "give the team some guidance"}, 400)
            self.board.resume(key, text)
            return self._json({"ok": True})
        if path != "/api/message":
            return self._json({"error": "not found"}, 404)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            d = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
        except json.JSONDecodeError:
            return self._json({"error": "bad json"}, 400)
        text = str(d.get("text") or "").strip()[:2000]
        if not text:
            return self._json({"error": "empty"}, 400)
        mid = self.board.send("human", str(d.get("to") or "all")[:40], text, d.get("task") or None)
        if self.root and str(d.get("to") or "all") in ("lead", "all"):
            woke = resume_run(self.root, "The person sent you a message on the board. Read your board messages, answer there, "
                                         "and continue the change.")
            busy = run_state(self.root).get("alive") or (read_attention(self.root).get("lead") or {}).get("state") == "working"
            if not woke and busy:
                threading.Thread(target=quick_reply, args=(self.root, self.board, mid, text), daemon=True).start()
        elif self.root:
            to = str(d.get("to") or "")[:40]
            with self.board.conn() as c:
                row = c.execute("SELECT status FROM agents WHERE name=?", (to,)).fetchone()
            if to in ONE_SHOT or (row and row[0] == "working"):
                threading.Thread(target=quick_reply, args=(self.root, self.board, mid, text, to), daemon=True).start()
        self._json({"id": mid})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int)
    ap.add_argument("--db")
    ap.add_argument("--agent-port", type=int, help="port for sandboxed agents (default team.sandbox.agent_port; 0 = off)")
    a = ap.parse_args()
    port = a.port
    if not port:
        try:
            from sdlc_core import ensure_settings, find_root, load_config
            root = find_root()
            if root:
                ensure_settings(root)  # sdlc.yaml: the one settings file (ports, models, YOLO, commands)
            port = load_config(root)["team"]["board_port"] if root else 8765
        except Exception:
            port = 8765
    Handler.board = Board(Path(a.db) if a.db else None)
    try:
        from sdlc_core import find_root, load_config
        Handler.root = find_root() or Handler.board.path.parent.parent.parent
        Handler.cfg = load_config(Handler.root) if (Handler.root / ".sdlc" / "config.json").is_file() else {}
    except Exception:
        Handler.root = Handler.board.path.parent.parent.parent
    if Handler.root and (Handler.root / ".git").exists():
        Handler.review = Review(Handler.root, Handler.cfg, Handler.board)
    srv, mine = None, str(Handler.root)
    for port in ([port] if a.port else range(port, port + 20)):
        try:
            srv = QuietServer((a.host, port), Handler)
            break
        except OSError:
            import urllib.request
            try:
                with urllib.request.urlopen(f"http://{a.host}:{port}/api/controls", timeout=3) as r:
                    other = str(json.loads(r.read() or b"{}").get("root") or "")
            except Exception:
                other = "?"
            if other == mine:  # started twice (e.g. by /sdlc:loop and again by /sdlc:team): the one running is fine
                break
            if other and other != "?":
                print(f"port {port} shows the board of another project ({other}); trying the next port", flush=True)
            elif a.port:
                break
    if srv is None:
        import urllib.request
        try:
            with urllib.request.urlopen(f"http://{a.host}:{port}/api/controls", timeout=3):
                print(f"team board: http://{a.host}:{port}   (already running)", flush=True)
                return
        except Exception:
            sys.exit(f"port {port} is taken by another program; set ports.board in sdlc.yaml (or pass --port N)")
    print(f"team board: http://{a.host}:{port}   (db {Handler.board.path})", flush=True)
    ap_port = a.agent_port if a.agent_port is not None else \
        int(((Handler.cfg.get("team") or {}).get("sandbox") or {}).get("agent_port") or 0)
    if ap_port and Handler.root:
        serve_agents(a.host, ap_port, Handler.root, Path(Handler.board.path))
    if Handler.root:
        try:
            resume_if_waiting(Handler.root)
        except Exception:
            pass
        threading.Thread(target=watch_lead, args=(Handler.root, getattr(Handler, "review", None), Handler.board), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
