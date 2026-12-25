#!/usr/bin/env python3
"""Local Django viewer for disk-index.py's SQLite database."""
import argparse
import hashlib
import json
import os
import platform
from collections import Counter
from datetime import datetime
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys

import actions
import host_identity
import reconcile


def connect(path):
    db = sqlite3.connect(Path(path).expanduser().resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    return db


def human(n):
    if n is None:
        return '—'
    n = float(n)
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'):
        if abs(n) < 1024 or unit == 'PiB':
            return f'{n:,.1f} {unit}' if unit != 'B' else f'{n:,.0f} B'
        n /= 1024


def review_group(path):
    path = Path(path.removeprefix('/System/Volumes/Data'))
    for home in (Path.home(), Path('/Users') / Path.home().name):
        if path.is_relative_to(home):
            folder = path.relative_to(home).parts[0] if path != home else ''
            if folder in actions.PERSONAL:
                return folder.lower()
    return 'other'


def layout(rows, x=0, y=0, width=100, height=100):
    """Split positive folder weights along the longer axis of a 2:1 map."""
    if not rows:
        return
    if len(rows) == 1:
        rows[0].update(x=x, y=y, width=width, height=height)
        return
    total = sum(row['value'] for row in rows)
    def weight(i):
        return sum(row['value'] for row in rows[:i])
    cut = min(range(1, len(rows)), key=lambda i: abs(total - 2 * weight(i)))
    ratio = weight(cut) / total
    if width * 2 >= height:
        split = width * ratio
        layout(rows[:cut], x, y, split, height)
        layout(rows[cut:], x + split, y, width - split, height)
    else:
        split = height * ratio
        layout(rows[:cut], x, y, width, split)
        layout(rows[cut:], x, y + split, width, height - split)


def load(db, folder=None, page=1, section='overview'):
    latest = db.execute('SELECT * FROM scans ORDER BY id DESC LIMIT 1').fetchone()
    if latest is None:
        return {'scan': None, 'section': section}
    # Display the newest inventory, even when it is still being built.
    scan = dict(latest)
    sid = scan['id']
    partial = scan['status'] not in ('complete', 'complete_with_errors')
    vols = []
    for v in db.execute('SELECT * FROM volumes WHERE scan_id=? AND total_bytes>0 ORDER BY mount', (sid,)):
        d = dict(v)
        d.update(total=human(v['total_bytes']), free=human(v['free_bytes']), used=human(v['used_bytes']))
        vols.append(d)
    primary = next((v for v in vols if v['mount']=='/System/Volumes/Data'), None) or next((v for v in vols if v['mount']=='/'), None)
    if primary:
        primary['available_percent'] = max(0, min(100, round(100 * primary['free_bytes']/primary['total_bytes'], 1)))
    data = dict(scan=scan, partial=partial, section=section, primary=primary, vols=vols, pending_updates=reconcile.pending_count(db),
                status_label={'running':'Scanning', 'failed':'Scan interrupted', 'complete':'Scan complete', 'complete_with_errors':'Finished with skipped items'}.get(scan['status'], scan['status']))
    cols = 'id,parent_id,path,path_bytes,kind,traversal,logical_bytes,allocated_bytes,accounted_bytes,tree_bytes'

    def visible(records):
        # Check only this page. Permission errors do not prove a file is gone.
        local = host_identity.matches(scan['host'])
        for row in records:
            if local and row['kind'] == 'file':
                try:
                    os.lstat(row['path_bytes'])
                except (FileNotFoundError, NotADirectoryError):
                    continue
                except OSError:
                    pass
            yield row

    def item(row):
        r = dict(row)
        r['name'] = r['path'].rstrip('/').rsplit('/', 1)[-1] or '/'
        if r['parent_id'] is None:
            r['name'] = {'/System/Volumes/Data':'Macintosh HD – Data', '/nix':'Nix store volume', '/':'System /'}.get(r['path'], r['path'])
        r['value'] = r['tree_bytes'] if r['tree_bytes'] is not None else (r['accounted_bytes'] if r['kind'] != 'directory' else None)
        r['size'] = human(r['value']) if r['value'] is not None else 'Scanning…' if scan['status']=='running' else 'Not finalized'
        r['logical'] = human(r['logical_bytes']); r['allocated'] = human(r['allocated_bytes'])
        r['incomplete'] = r['kind']=='directory' and r['traversal'] not in ('scanned','alias')
        return r

    def bar_rows(records):
        rows = [item(row) for row in visible(records)]
        maximum = max((r['value'] or 0 for r in rows), default=0)
        for r in rows:
            r['bar'] = round(100*(r['value'] or 0)/maximum, 1) if maximum else 0
        return rows
    if section in ('overview', 'browse'):
        # SQLite may otherwise walk the entire scan in size order. Older
        # inventories without the parent index still use their default plan.
        source = 'entries'
        if any(row[1] == 'entries_parent' for row in db.execute('PRAGMA index_list(entries)')):
            source = 'entries INDEXED BY entries_parent'
    if section == 'overview':
        root = db.execute(f"""
            SELECT id FROM {source} WHERE scan_id=? AND parent_id IS NULL
            ORDER BY CASE path WHEN '/System/Volumes/Data' THEN 0
                               WHEN '/' THEN 1 ELSE 2 END, id LIMIT 1
        """, (sid,)).fetchone()
        data['root'] = root[0] if root else None
        data['highlights'] = []
        if root:
            rows = db.execute(f"""
                SELECT {cols} FROM {source}
                WHERE scan_id=? AND parent_id=? AND kind='directory' AND tree_bytes>0
                ORDER BY tree_bytes DESC, id LIMIT 5
            """, (sid, root[0]))
            data['highlights'] = bar_rows(rows)
        layout(data['highlights'])
    elif section == 'browse':
        current = None
        if folder is not None:
            current = db.execute(
                "SELECT * FROM entries WHERE scan_id=? AND id=? AND kind='directory'",
                (sid, folder),
            ).fetchone()
            if current is None:
                raise LookupError('Folder not found in current scan')

        # SQLite IS matches NULL for roots and the folder ID for children.
        children = f'FROM {source} WHERE scan_id=? AND parent_id IS ?'
        total = db.execute(f'SELECT count(*) {children}', (sid, folder)).fetchone()[0]
        page_size = 50
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(1, page), pages)
        rows = db.execute(f"""
            SELECT {cols} {children}
            ORDER BY (tree_bytes IS NULL AND kind='directory') DESC,
                     coalesce(tree_bytes, accounted_bytes) DESC, id
            LIMIT ? OFFSET ?
        """, (sid, folder, page_size, (page - 1) * page_size))
        data.update(
            current=item(current) if current else None, rows=bar_rows(rows),
            folder=folder, page=page, pages=pages, prev=page-1, next=page+1, total=total,
        )
    elif section == 'review':
        rows = db.execute("SELECT * FROM entries WHERE scan_id=? AND kind='file' AND accounted_bytes>0 ORDER BY accounted_bytes DESC LIMIT 200", (sid,))
        data['rows'] = []
        data['scan_date'] = datetime.fromtimestamp(scan['finished_at'] or scan['started_at']).strftime('%d %b %Y')
        for row in visible(rows):
            r = item(row)
            r.update(group=review_group(r['path']), parent=str(Path(r['path']).parent),
                     modified=datetime.fromtimestamp(r['mtime_ns']/1e9).strftime('%d %b %Y'),
                     plan_bytes=r['accounted_bytes'] if r['nlink']==1 else 0)
            data['rows'].append(r)
    elif section == 'files':
        # Indexed ordering: no unbounded full-table sort.
        rows=db.execute('SELECT '+cols+" FROM entries WHERE scan_id=? AND kind='file' ORDER BY accounted_bytes DESC LIMIT 50",(sid,))
        data['rows'] = bar_rows(rows)
    elif section == 'details':
        summary=db.execute('SELECT count(*),coalesce(sum(accounted_bytes),0) FROM entries WHERE scan_id=?',(sid,)).fetchone()
        data.update(count=f'{summary[0]:,}',size=human(summary[1]),errors=db.execute('SELECT count(*) FROM errors WHERE scan_id=?',(sid,)).fetchone()[0],sample_errors=[dict(r) for r in db.execute('SELECT path,message FROM errors WHERE scan_id=? LIMIT 30',(sid,))])
    return data


TEMPLATE = '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Storage</title>
<style>
:root{color-scheme:light dark;--bg:#f5f5f7;--panel:#fff;--ink:#1d1d1f;--muted:#606067;--line:#d9d9df;--accent:#0067c9;--track:#e3e4e8;--soft:#e8f1fb;--warn:#8a5300;font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif}
@media(prefers-color-scheme:dark){:root{--bg:#18181a;--panel:#242426;--ink:#f5f5f7;--muted:#b3b3ba;--line:#414145;--accent:#79b8ff;--track:#414145;--soft:#283e55;--warn:#ffce81}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink)}a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}a:focus-visible,summary:focus-visible{outline:3px solid var(--accent);outline-offset:4px;border-radius:4px}.shell{display:grid;grid-template-columns:218px minmax(0,1fr);min-height:100vh}.sidebar{padding:34px 16px;position:sticky;top:0;height:100vh;border-right:1px solid var(--line)}.brand{font-size:17px;font-weight:650;letter-spacing:-.4px;margin:0 12px 34px}.brandmark{display:inline-grid;place-items:center;width:28px;height:28px;border-radius:8px;background:var(--soft);color:var(--accent);margin-right:7px}.nav a{display:block;color:var(--ink);padding:10px 12px;margin:4px 0;border-radius:8px}.nav a[aria-current=page]{background:var(--soft);color:var(--accent);font-weight:600}.nav a:hover{text-decoration:none;background:var(--soft)}.local{position:absolute;bottom:26px;left:28px;font-size:12px;color:var(--muted)}main{width:100%;max-width:1000px;padding:48px 48px 70px;margin:0 auto;min-width:0}.top{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:28px}h1{font-size:32px;letter-spacing:-1.3px;line-height:1.2;margin:0;font-weight:650}h2{font-size:19px;letter-spacing:-.4px;margin:0 0 14px;font-weight:650}.status{font-size:13px;color:var(--muted);display:flex;gap:12px;align-items:center;flex-wrap:wrap}.status .warning{color:var(--warn)}.panel{background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:26px;margin-bottom:26px}.eyebrow{color:var(--muted);font-size:14px}.hero{font-size:clamp(34px,6vw,57px);line-height:1.1;letter-spacing:-2.5px;font-weight:650;margin:10px 0 20px;font-variant-numeric:tabular-nums}.hero span{font-size:20px;letter-spacing:-.5px;font-weight:500;color:var(--muted)}.capacity{display:flex;height:14px;background:var(--track);border-radius:8px;overflow:hidden;margin:18px 0 10px}.capacity .free{background:var(--accent);height:100%;margin-left:auto}.caption{color:var(--muted);font-size:13px}.capacitylabels{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}.headrow{display:flex;justify-content:space-between;align-items:baseline;gap:12px}.headrow a{font-size:13px}.row{display:grid;grid-template-columns:minmax(0,1fr) 110px;gap:14px;align-items:center;padding:14px 0;border-bottom:1px solid var(--line)}.row:last-child{border-bottom:0}.name{font-weight:550;overflow-wrap:anywhere}.size{text-align:right;font-variant-numeric:tabular-nums;white-space:normal}.track{height:5px;background:var(--track);border-radius:5px;margin-top:7px;overflow:hidden}.fill{height:100%;background:var(--accent);border-radius:5px}.note{color:var(--muted);margin:0 0 20px;font-size:14px}.path{overflow-wrap:anywhere;color:var(--muted);font-size:12px}.crumb{margin-bottom:18px;display:flex;gap:16px;flex-wrap:wrap}.pager{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:20px}.row details{grid-column:1/-1;margin-top:-7px}.row details summary{font-size:12px;color:var(--muted);cursor:pointer}.row details p{margin:6px 0}.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:20px}.stat{font-size:24px;font-weight:600;font-variant-numeric:tabular-nums}.vol{padding:12px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}.vol:last-child{border:0}details summary{cursor:pointer}summary:hover{color:var(--accent)}.empty{padding:24px 0;color:var(--muted)}
@media(max-width:720px){.shell{display:block}.sidebar{position:static;height:auto;border-right:0;border-bottom:1px solid var(--line);padding:14px 16px}.brand{margin:0 0 10px}.nav{display:flex;flex-wrap:wrap;gap:4px}.nav a{margin:0;padding:8px 10px}.local{display:none}main{padding:24px 16px 40px}.panel{padding:19px}.top{align-items:flex-start;flex-direction:column;gap:8px}.row{grid-template-columns:minmax(0,1fr) 95px}.hero{letter-spacing:-1.5px}}
.filters,.decide{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.decide{grid-column:1/-1;font-size:13px}.choice[hidden]{display:none}select{font:inherit;color:var(--ink);background:var(--bg);padding:7px 10px;border:1px solid var(--line);border-radius:8px}.filters label{font-size:14px}.choice .path{margin:3px 0}.choice .size{font-weight:600}
button{font:inherit;cursor:pointer;color:var(--accent);background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:7px 12px}
button:disabled{opacity:.55;cursor:default}
button:focus-visible,input:focus-visible{outline:3px solid var(--accent);outline-offset:3px}
#trash{background:#ac2925;color:white}
.actions{position:sticky;top:0;background:var(--panel);border-bottom:1px solid var(--line);padding:12px 0;z-index:3}
.actions p{margin:4px 0}
.pick{accent-color:var(--accent);width:17px;height:17px;vertical-align:middle}
.map{position:relative;aspect-ratio:2;margin:16px 0}
.tile{position:absolute;display:grid;place-content:center;grid-template-columns:minmax(0,1fr);text-align:center;overflow:hidden;background:#155b93;color:white;box-shadow:inset 0 0 0 2px var(--panel);border-radius:8px;container-type:size}
.tile:nth-of-type(2n){background:#14665f}
.tile:nth-of-type(3n){background:#594792}
.tile span{display:none}
@container (min-width:84px) and (min-height:58px){.tile span{display:block;padding:0 8px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.tile-label{display:none}
.tile:focus-visible + .tile-label{display:block;position:absolute;bottom:100%;left:0;right:0;padding:6px;background:var(--panel);overflow-wrap:anywhere;z-index:2}
.tile:focus-visible{z-index:1;scroll-margin-block:100px;min-width:32px;min-height:32px;outline-offset:-4px;outline-color:white}
.tile:hover{text-decoration:underline;filter:brightness(1.1)}
@media(forced-colors:active){.tile{border:1px solid LinkText}}
</style>
{% if section == 'review' or section == 'browse' or section == 'files' %}
<script nonce="{{nonce}}">addEventListener('pageshow', event => {if(event.persisted) location.reload()})</script>
{% endif %}
</head><body><div class="shell"><aside class="sidebar"><div class="brand"><span class="brandmark" aria-hidden="true">▤</span>Storage</div><nav class="nav" aria-label="Main navigation"><a href="/" {% if section == 'overview' %}aria-current="page"{% endif %}>Overview</a><a href="/?section=review" {% if section == 'review' %}aria-current="page"{% endif %}>Review</a><a href="/?section=browse" {% if section == 'browse' %}aria-current="page"{% endif %}>Browse</a><a href="/?section=files" {% if section == 'files' %}aria-current="page"{% endif %}>Large files</a><a href="/?section=details" {% if section == 'details' %}aria-current="page"{% endif %}>Details</a></nav><div class="local">Local · On this device</div></aside><main>
<header class="top"><h1>{% if section == 'review' %}Review files{% elif section == 'browse' %}Browse{% elif section == 'files' %}Large files{% elif section == 'details' %}Details{% else %}Storage overview{% endif %}</h1>{% if scan %}<div class="status"><span {% if scan.status == 'failed' %}class="warning"{% endif %}>{{status_label}}</span><a href="?section={{section}}{% if folder %}&amp;folder={{folder}}{% endif %}{% if page %}&amp;page={{page}}{% endif %}">Refresh</a></div>{% endif %}</header>
{% if pending_updates %}<p class="note warning" role="status">Some recent changes could not be verified. Folder estimates may be stale; rescan to reconcile.</p>{% endif %}{% if scan and section != 'review' and section != 'files' %}<p class="caption">Folder sizes reflect the scan and verified Trash moves. Rescan to find external changes.</p>{% endif %}
{% if not scan %}<section class="panel"><h2>No scan yet</h2><p class="note">Run the filesystem scanner to see your storage here.</p></section>{% elif section == 'overview' %}
{% if primary %}<section class="panel" aria-label="Storage capacity"><div class="eyebrow">Available at scan start</div><div class="hero">{{primary.free}} <span>of {{primary.total}}</span></div><div class="capacity" role="img" aria-label="{{primary.available_percent}} percent available"><div class="free" style="width:{{primary.available_percent}}%"></div></div><div class="capacitylabels caption"><span>Not available</span><span>Available · {{primary.available_percent}}%</span></div></section>{% else %}<section class="panel"><p class="note">Storage capacity is not available yet.</p></section>{% endif %}
<section class="panel"><div class="headrow"><h2>Largest folders</h2><a href="/?section=browse{% if root %}&amp;folder={{root}}{% endif %}">Browse all ›</a></div>{% if highlights %}
<p class="note">Area compares up to five largest folders with saved sizes in this root. Open a folder from the map or list.{% if partial or scan.status == 'complete_with_errors' %} Incomplete scan · sizes may change or omit items.{% endif %}</p>
<div class="map" role="group" aria-label="Largest folders by size">
{% for r in highlights %}
<a class="tile" href="/?section=browse&amp;folder={{r.id}}" style="left:{{r.x|stringformat:'.6f'}}%;top:{{r.y|stringformat:'.6f'}}%;width:{{r.width|stringformat:'.6f'}}%;height:{{r.height|stringformat:'.6f'}}%" aria-label="{{r.name}}, {{r.size}}{% if r.incomplete %}, partial{% endif %}" title="{{r.name}} · {{r.size}}{% if r.incomplete %} · Partial{% endif %}"><span>{{r.name}}</span><span>{{r.size}}{% if r.incomplete %} · Partial{% endif %}</span></a>
<span class="tile-label" aria-hidden="true">{{r.name}} · {{r.size}}{% if r.incomplete %} · Partial{% endif %}</span>
{% endfor %}
</div>
{% endif %}{% for r in highlights %}<div class="row"><div><a class="name" href="/?section=browse&amp;folder={{r.id}}">{{r.name}}</a>{% if r.incomplete %} <span class="caption">· Partial</span>{% endif %}<div class="track" aria-hidden="true"><div class="fill" style="width:{{r.bar}}%"></div></div></div><div class="size">{{r.size}}</div></div>{% empty %}<p class="empty">{% if scan.status == 'running' %}Folder sizes will appear as scanning progresses.{% else %}No finalized folder sizes in this root.{% endif %}</p>{% endfor %}</section>
{% elif section == 'browse' %}<div class="crumb"><a href="/?section=browse">All roots</a>{% if current %}<a href="/?section=browse{% if current.parent_id %}&amp;folder={{current.parent_id}}{% endif %}">‹ Parent</a>{% endif %}</div><section class="panel"><h2>{% if current %}{{current.name}}{% else %}Volumes and roots{% endif %}</h2>{% if current %}<p class="path">{{current.path}}</p>{% endif %}{% if partial %}<p class="note">Saved results only. Some folders are unfinished.</p>{% endif %}
{% for r in rows %}<div class="row"><div>{% if r.kind == 'directory' %}<a class="name" href="/?section=browse&amp;folder={{r.id}}">{{r.name}} ›</a>{% else %}<span class="name">{{r.name}}</span>{% endif %}{% if r.incomplete and r.value != None %} <span class="caption">· Partial</span>{% endif %}{% if r.value != None %}<div class="track" aria-hidden="true"><div class="fill" style="width:{{r.bar}}%"></div></div>{% endif %}</div><div class="size">{{r.size}}</div><details><summary>File information</summary><p class="path">{{r.path}}</p><p class="caption">{{r.kind}} · Allocated {{r.allocated}} · Logical {{r.logical}} · {{r.traversal}}</p></details></div>{% empty %}<p class="empty">No visible entries on this page.</p>{% endfor %}<div class="pager caption"><span>{% if page > 1 %}<a href="?section=browse{% if folder %}&amp;folder={{folder}}{% endif %}&amp;page={{prev}}">‹ Previous</a>{% endif %}</span><span>Page {{page}} of {{pages}}</span><span>{% if page < pages %}<a href="?section=browse{% if folder %}&amp;folder={{folder}}{% endif %}&amp;page={{next}}">Next ›</a>{% endif %}</span></div></section>
{% elif section == 'review' %}
<p class="note">Up to 200 files by disk space at scan time · {{scan_date}}{% if partial or scan.status == 'complete_with_errors' %} · Incomplete scan{% endif %}</p>
<section class="panel">
<div class="stats" aria-live="polite">
<div><div class="eyebrow">Reviewed</div><div class="stat" id="progress"></div></div>
<div><div class="eyebrow">Archive</div><div class="stat" id="archive"></div></div>
<div><div class="eyebrow">Consider removing</div><div class="stat" id="remove"></div></div>
</div>
<p class="caption">Decisions only plan changes. Moving files requires confirmation. Totals cover all filters and exclude hard-linked files. Shared blocks and snapshots can reduce space recovered.</p>
<div class="filters">
<label>Location <select id="scope"><option value="personal">Personal folders</option><option value="downloads">Downloads</option><option value="movies">Movies</option><option value="all">All locations</option></select></label>
<label>Decision <select id="filter"><option value="all">All decisions</option><option value="later">Undecided</option><option value="keep">Keep</option><option value="archive">Archive</option><option value="remove">Consider removing</option></select></label></div>
<p id="privacy" class="caption">Decisions stay in this browser for this scan. Check your backup before removing anything.</p>
</section>
<section class="panel"><div class="headrow"><h2>Review queue</h2><span class="caption" id="count"></span></div>
<div class="actions">
<div class="filters"><strong id="estimate" aria-live="polite">0 selected</strong>
<button id="clear" disabled>Clear</button><button id="trash" disabled>Move to Trash…</button></div>
<p class="caption">Select up to 10 files. Space stays in use until you empty Trash.</p>
<p id="result" role="status"></p>
</div>
{% for r in rows %}
<article class="row choice" data-key="{{r.id}}" data-group="{{r.group}}" data-bytes="{{r.plan_bytes}}">
<div><div class="name">{{r.name}}</div><div class="path">{{r.parent}}</div><div class="caption">Modified {{r.modified}}{% if r.nlink > 1 %} · {{r.nlink}} hard links{% endif %}</div></div>
<div class="size">{{r.size}}</div>
<div class="decide">
{% if r.eligible %}<label><input class="pick" type="checkbox" aria-label="Select {{r.path}}"> Select</label>
{% elif r.group != 'other' %}<span class="caption">{% if r.protected %}Inspect only{% else %}Unavailable{% endif %} · {{r.unavailable|default:"Check permissions or rescan"}}</span>{% endif %}
{% if finder and r.revealable %}<button class="reveal" aria-label="Reveal {{r.name}} in Finder">Reveal in Finder</button>{% endif %}
{% if r.group == 'other' %}<span class="caption">Outside personal folders · Inspect only</span>{% else %}
<select aria-label="Decision for {{r.name}}"><option value="later">Undecided</option><option value="keep">Keep</option><option value="archive">Archive</option><option value="remove">Consider removing</option></select>{% endif %}
{% if r.parent_id %}<a href="?section=browse&amp;folder={{r.parent_id}}">Show folder ›</a>{% endif %}</div>
</article>{% endfor %}
<p class="empty" id="empty">No matches. Try another location or decision.</p></section>
<script nonce="{{nonce}}">
const el = id => document.getElementById(id);
const rows = [...document.querySelectorAll('.choice')];
const key = row => 'storage-v1-{{inventory}}-' + row.dataset.key;
function unavailable(){el('privacy').textContent='Browser storage unavailable. Decisions last only until you leave this page.'}
function size(n){return n<1024?n+' B':n<2**20?(n/1024).toFixed(1)+' KiB':n >= 2**30 ? (n/2**30).toFixed(1)+' GiB' : (n/2**20).toFixed(1)+' MiB'}
let busy=false;
const picked = () => rows.filter(row => !row.hidden && row.querySelector('.pick')?.checked);
function selection(){
  const files=picked();
  for(const button of document.querySelectorAll('.reveal')) button.disabled=busy;
  const bytes=files.reduce((sum,row)=>sum+Number(row.dataset.bytes),0);
  el('estimate').textContent=files.length+' selected · '+size(bytes)+' estimated';
  el('clear').disabled=el('trash').disabled=busy || !files.length;
  for(const box of document.querySelectorAll('.pick')) box.disabled=busy || (!box.checked && files.length>=10);
}
el('clear').onclick=()=>{for(const row of picked()) row.querySelector('.pick').checked=false; selection()};
async function act(action, files){
  if(busy || !files.length) return;
  busy=true;
  selection();
  const result=el('result');
  result.textContent=action==='trash'?'Confirm in the desktop dialog.':'Opening Finder…';
  try{
    const response=await fetch('/files',{
      method:'POST',headers:{'Content-Type':'application/json','X-Disk-Explorer':'review'},
      body:JSON.stringify({action,inventory:'{{inventory}}',ids:files.map(row=>Number(row.dataset.key))})
    });
    if(!response.ok) throw Error();
    const {moved,pending}=await response.json();
    for(const row of files){
      if(moved.includes(Number(row.dataset.key))){
        row.remove();
        rows.splice(rows.indexOf(row),1);
      }
    }
    result.textContent=action==='reveal'?'Opened in Finder.':moved.length
      ? moved.length+' of '+files.length+' moved to Trash. '+(pending?'Some index updates need a rescan.':'Folder estimates updated; space is retained until Trash is emptied.')
      : pending?'No confirmed moves; some index updates need a rescan.':'No successful moves reported. Cancelled or Trash unavailable.';
    update();
  }catch{
    result.textContent='Could not verify the action. Check Trash, permissions and the current scan before retrying.';
  }finally{busy=false; selection()}
}
el('trash').onclick=()=>act('trash',picked());
for(const row of rows){
  const box=row.querySelector('.pick'), reveal=row.querySelector('.reveal');
  if(box) box.onchange=selection;
  if(reveal) reveal.onclick=()=>act('reveal',[row]);
}
function update(){
  let shown=0, reviewed=0, total=0, archive=0, remove=0;
  for(const row of rows){
    const choice=row.querySelector('select')?.value;
    const group=row.dataset.group, scope=el('scope').value, filter=el('filter').value;
    if(choice) total++;
    if(choice && choice!=='later') reviewed++;
    if(choice==='archive') archive+=Number(row.dataset.bytes);
    if(choice==='remove') remove+=Number(row.dataset.bytes);
    row.hidden=!((scope==='all'||scope===group||(scope==='personal'&&group!=='other'))&&(filter==='all'||filter===choice));
    if(!row.hidden) shown++;
    else if(row.querySelector('.pick')) row.querySelector('.pick').checked=false;
  }
  selection();
  el('empty').hidden=!!shown;
  el('count').textContent=shown+' shown';
  el('progress').textContent=reviewed+' / '+total;
  el('archive').textContent=size(archive);
  el('remove').textContent=size(remove);
}
for(const row of rows){
  const select=row.querySelector('select');
  if(!select) continue;
  try{const saved=localStorage.getItem(key(row)); if(['keep','archive','remove','later'].includes(saved)) select.value=saved}catch{unavailable()}
  select.onchange=()=>{try{localStorage.setItem(key(row),select.value)}catch{unavailable()} update()};
}
el('scope').onchange=el('filter').onchange=update;
update();
</script>
{% elif section == 'files' %}<p class="note">Up to 50 files by disk space at scan time.{% if partial %} Results are incomplete.{% endif %}</p><section class="panel">{% for r in rows %}<div class="row"><div><div class="name">{{r.name}}</div><div class="track" aria-hidden="true"><div class="fill" style="width:{{r.bar}}%"></div></div></div><div class="size">{{r.size}}</div><details><summary>File information</summary><p class="path">{{r.path}}</p><p class="caption">Allocated {{r.allocated}} · Logical {{r.logical}}</p>{% if r.parent_id %}<a href="/?section=browse&amp;folder={{r.parent_id}}">Show containing folder ›</a>{% endif %}</details></div>{% empty %}<p class="empty">No indexed files yet.</p>{% endfor %}</section>
{% elif section == 'details' %}<section class="panel"><h2>Scan {{scan.id}}</h2><div class="stats"><div><div class="eyebrow">Entries</div><div class="stat">{{count}}</div></div><div><div class="eyebrow">Accounted storage</div><div class="stat">{{size}}</div></div><div><div class="eyebrow">Recorded errors</div><div class="stat">{{errors}}</div></div></div><p class="caption">Hard links are counted once. Snapshots, shared blocks, skipped paths and scan timing can affect totals.</p>{% if errors %}<details><summary>Show first 30 errors</summary>{% for e in sample_errors %}<p class="path">{{e.path}} · {{e.message}}</p>{% endfor %}</details>{% endif %}</section><section class="panel"><h2>Mounted volumes</h2><p class="note">Recorded at scan start. APFS volumes may share capacity; do not add their totals.</p>{% for v in vols %}<div class="vol"><strong>{{v.mount}}</strong><div class="caption">{{v.free}} available · {{v.total}} capacity · {{v.used}} volume used</div><div class="path">{{v.source}}</div></div>{% empty %}<p class="empty">No volume information.</p>{% endfor %}</section>{% endif %}</main></div></body></html>'''

def store_summary():
    """Estimate NAR sizes without traversing overlapping closures."""
    def query(*args):
        return subprocess.run(
            [*args, '--store', 'daemon'], check=True, timeout=300,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ).stdout.splitlines()

    sizes = {}
    for line in query('nix', 'path-info', '--all', '--size'):
        path, size = line.split()
        if not size.isdigit() or path in sizes:
            raise ValueError
        sizes[path] = int(size)
    # --print-dead selects the listing operation. Never invoke bare --gc.
    dead = set(query('nix-store', '--gc', '--print-dead'))
    # The daemon may also list dead entries without registered NAR sizes.
    excluded = len(dead - sizes.keys())
    dead.intersection_update(sizes)
    if excluded and not dead:
        raise ValueError
    total = sum(sizes.values())
    unused = sum(sizes[path] for path in dead)
    return '\n'.join([
        'Local Nix store · estimated NAR sizes',
        f'Total: {human(total)} ({len(sizes):,} paths)',
        f'Live: {human(total - unused)} ({len(sizes) - len(dead):,} paths)',
        f'Potentially reclaimable: {human(unused)} ({len(dead):,} dead paths)',
        f'Dead entries excluded for missing sizes: {excluded:,}',
        'Not a disk space guarantee. Shared files, compression and changing roots affect recovery.',
    ])


def generation_report(profiles=Path('/nix/var/nix/profiles')):
    roots = {}
    for link in profiles.glob('system-*-link'):
        number = link.name[7:-5]
        if number.isdigit() and link.is_symlink():
            root = link.resolve(strict=True)
            if root.parent != Path('/nix/store'):
                raise ValueError
            roots[int(number)] = str(root)
    if not roots:
        raise ValueError
    current = os.readlink(profiles / 'system') if (profiles / 'system').is_symlink() else ''
    result = subprocess.run(
        ['nix', 'path-info', '--store', 'daemon', '--json', '--recursive',
         *sorted(set(roots.values()))], check=True, timeout=300,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    graph = json.loads(result.stdout)
    return compare_generations(roots, graph, Path(current).name)


def compare_generations(roots, graph, current):
    def closure(root):
        seen, todo = set(), [root]
        while todo:
            path = todo.pop()
            if path not in seen:
                seen.add(path)
                todo.extend(graph[path]['references'])
        return seen

    closures = {n: closure(root) for n, root in roots.items()}
    counts = Counter(path for paths in closures.values() for path in paths)
    sizes = {p: graph[p]['narSize'] for p in counts}
    lines = ['System generations · NAR estimates',
             'Generation | Reachable | Shared | Only here | Direct references']
    for n in sorted(roots, reverse=True):
        paths = closures[n]
        total = sum(sizes[p] for p in paths)
        unique = sum(sizes[p] for p in paths if counts[p] == 1)
        refs = len(set(graph[roots[n]]['references']) - {roots[n]})
        label = ' (profile)' if current == f'system-{n}-link' else ''
        lines.append(f'{n}{label} | {human(total)} | {human(total-unique)} | {human(unique)} | {refs}')
    lines.append(f'Combined, counted once: {human(sum(sizes.values()))}')
    shared = [p for p in counts if counts[p] > 1 and p not in roots.values()]
    if shared:
        lines.append('Largest shared dependencies by own size')
        for path in sorted(shared, key=lambda p: (-sizes[p], p))[:5]:
            name = Path(path).name.partition('-')[2]
            owners = ', '.join(str(n) for n in sorted(closures) if path in closures[n])
            lines.append(f'{name} · {human(sizes[path])} · generations {owners}')
    lines.append('“Only here” means unique among listed system generations. Other roots can retain these paths.')
    lines.append('These sizes do not predict space recovered. No changes made.')
    return '\n'.join(lines)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',default='~/disk-index-v2.sqlite3')
    p.add_argument('--port',type=int,default=8766)
    revision = os.environ.get('DISK_EXPLORER_REVISION', 'unversioned')
    p.add_argument('--version', action='version', version=revision)
    reports = p.add_mutually_exclusive_group()
    reports.add_argument('--generations', action='store_true',
                         help='Compare system generation dependencies and exit')
    reports.add_argument('--store-summary', action='store_true',
                   help='Report local Nix store estimates and exit without opening an index')
    args=p.parse_args()
    if args.generations:
        try:
            print(generation_report())
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            p.exit(1, 'Generation report unavailable. Check system profiles and local Nix access.\n')
        return
    if args.store_summary:
        try:
            print(store_summary())
        except (OSError, subprocess.SubprocessError, ValueError):
            p.exit(1, 'Store report unavailable. Check local Nix and daemon access, then retry when idle.\n')
        return
    if not Path(args.db).expanduser().is_file():
        p.error('SQLite index not found; run disk-index.py first')
    # Resume any previously interrupted Trash reconciliation before serving views.
    try:
        try:
            with closing(connect(args.db)) as db:
                pending = reconcile.pending_count(db)
        except sqlite3.OperationalError:
            # SQLite may need a writable recovery of a hot rollback journal.
            pending = os.path.lexists(str(Path(args.db).expanduser().resolve()) + '-journal')
        if pending:
            with reconcile.locked(args.db) as db:
                reconcile.recover(db)
    except (OSError, sqlite3.Error, ValueError):
        pass  # Read-only or unavailable index; pending state remains visible.
    from django.conf import settings
    from django.core.management import execute_from_command_line
    from django.http import JsonResponse, HttpResponse, HttpResponseBadRequest, HttpResponseNotFound
    from django.template import Engine, Context
    from django.urls import path
    import secrets
    settings.configure(DEBUG=False,SECRET_KEY=secrets.token_hex(32),ROOT_URLCONF=__name__,ALLOWED_HOSTS=['127.0.0.1','localhost'],INSTALLED_APPS=[],MIDDLEWARE=['django.middleware.security.SecurityMiddleware'],SECURE_CONTENT_TYPE_NOSNIFF=True,USE_I18N=False)
    engine=Engine()
    template=engine.from_string(TEMPLATE)

    def snapshot(folder=None, page=1, section='overview'):
        with closing(connect(args.db)) as db:
            db.execute('BEGIN')
            return load(db, folder, page, section)

    def review():
        data = snapshot(section='review')
        scan = data['scan']
        if not scan:
            return data
        identity = (str(Path(args.db).expanduser().resolve()), scan['id'], scan['started_at'])
        data['inventory'] = hashlib.sha256(repr(identity).encode()).hexdigest()
        data['finder'] = sys.platform == 'darwin'
        local = not data['partial'] and host_identity.matches(scan['host'])
        for row in data['rows']:
            if local and row['group'] != 'other':
                try:
                    actions.checked(row, args.db)
                    row['eligible'] = True
                    row['revealable'] = True
                except PermissionError:
                    row['unavailable'] = 'Permission denied'
                except FileNotFoundError:
                    row['unavailable'] = 'File no longer exists; rescan'
                except actions.ChangedFile:
                    row['unavailable'] = 'File changed since scan; rescan'
                except actions.ProtectedFile as exc:
                    row['unavailable'] = str(exc) or 'Protected file or location'
                    row['protected'] = True
                    row['plan_bytes'] = 0
                    if data['finder']:
                        try:
                            actions.reveal_checked(row, args.db)
                            row['revealable'] = True
                        except (ValueError, OSError, RuntimeError):
                            pass
                except (ValueError, OSError, RuntimeError):
                    row['unavailable'] = 'Cannot verify file; check permissions or rescan'
            elif row['group'] != 'other':
                row['unavailable'] = 'Incomplete scan or different host'
        return data

    def files(request):
        origin = 'http://' + request.get_host()
        if (request.method != 'POST' or request.headers.get('Origin') != origin
                or request.content_type != 'application/json'
                or request.headers.get('X-Disk-Explorer') != 'review'):
            return HttpResponse(status=403)
        if not actions.busy.acquire(blocking=False):
            return HttpResponse(status=409)
        try:
            payload = json.loads(request.body)
            if not isinstance(payload, dict):
                raise ValueError
            ids = payload['ids']
            if (not isinstance(ids, list) or not 1 <= len(ids) <= 10
                    or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids)):
                raise ValueError
            if payload['action'] == 'reveal':
                data = review()
                if payload['inventory'] != data['inventory']:
                    raise ValueError
                available = {r['id']: r for r in data['rows'] if r.get('revealable')}
                return JsonResponse({'moved': actions.perform(payload['action'], [available[i] for i in ids], args.db), 'pending': 0})
            if payload['action'] != 'trash':
                raise ValueError
            with reconcile.locked(args.db) as db:
                # Refresh under the same exclusion lock as full-index replacement.
                data = review()
                if payload['inventory'] != data['inventory']:
                    raise ValueError
                available = {r['id']: r for r in data['rows'] if r.get('eligible')}
                selected = [available[i] for i in ids]
                reconcile.record(db, ids)
                try:
                    moved = actions.perform('trash', selected, args.db)
                finally:
                    pending = reconcile.recover(db)
                return JsonResponse({'moved': moved, 'pending': pending})
        except (ValueError, KeyError, RuntimeError, OSError, sqlite3.Error, subprocess.SubprocessError):
            return HttpResponse(status=409)
        finally:
            actions.busy.release()

    def view(request):
        if request.method not in ('GET','HEAD'):
            return HttpResponse(status=405)
        try:
            folder=int(request.GET['folder']) if 'folder' in request.GET else None
            page=int(request.GET.get('page',1))
            section=request.GET.get('section','browse' if folder is not None else 'overview')
            if section not in ('overview','browse','files','details','review'):
                raise ValueError
            if (folder is not None and not 0 < folder < 2**63) or not 0 < page < 2**63:
                raise ValueError
        except ValueError:
            return HttpResponseBadRequest('Invalid view, folder or page')
        try:
            data = review() if section == 'review' else snapshot(folder, page, section)
        except LookupError:
            return HttpResponseNotFound('Folder not found')
        except sqlite3.Error:
            return HttpResponse('Index unavailable or incompatible. Retry after the scan completes.',status=503)
        nonce = secrets.token_hex(16)
        data['nonce'] = nonce
        response=HttpResponse(template.render(Context(data)))
        response['Cache-Control']='no-store'
        response['Content-Security-Policy']=f"default-src 'none'; connect-src 'self'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
        return response
    def health(request):
        if request.method not in ('GET', 'HEAD'):
            return HttpResponse(status=405)
        try:
            snapshot()
        except (sqlite3.Error, LookupError):
            return HttpResponse(status=503)
        return HttpResponse(revision, content_type='text/plain', headers={'Cache-Control': 'no-store'})

    globals()['urlpatterns']=[path('',view), path('healthz', health), path('files', files)]
    import django
    django.setup()
    execute_from_command_line([sys.argv[0],'runserver',f'127.0.0.1:{args.port}','--noreload'])

if __name__=='__main__':
    main()
