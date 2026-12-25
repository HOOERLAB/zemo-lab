#!/usr/bin/env python3
"""HOOERLAB 留存三件套：失效检测 + 新 App 日报 + 许愿池入口注入。
在每日 update_source.py 合并逻辑之上扩展：先存旧名单，合并后对比，
再轻量探测每个 App 最新下载链接，只报告不删除（连续失效才移除的策略留到上线版）。
"""
import concurrent.futures
import datetime
import html
import json
import os
import re
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
HKT = datetime.timezone(datetime.timedelta(hours=8))
UPSTREAMS = [
    "https://raw.githubusercontent.com/vaeann/AltSource/main/apps-all.json",
    "https://kb01111.github.io/Sideload-Sources/source.json",
]
REPO = "https://github.com/HOOERLAB/zemo-lab"


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "HOOERLAB"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def version_of(app):
    vs = app.get("versions") or []
    if vs:
        return str(vs[0].get("version", "")), str(vs[0].get("date", ""))[:10]
    return str(app.get("version", "")), str(app.get("versionDate", ""))[:10]


def download_url(app):
    vs = app.get("versions") or []
    if vs and vs[0].get("downloadURL"):
        return vs[0]["downloadURL"]
    return app.get("downloadURL", "")


def merge(old):
    sources, errors = [], []
    for u in UPSTREAMS:
        try:
            sources += get_json(u).get("apps", [])
        except Exception as e:  # 上游挂了不拖垮整源
            errors.append(f"{u}: {e}")
    # 安全合并：以旧名单为底，上游只做更新和新增，永不因上游故障冲掉已有 App。
    # 旧逻辑（上游失败就只剩另一源）实测会把 373 个冲到 56 个，必须废弃。
    # App 的移除只走失效检测的连续失效策略，不走上游缺席。
    pinned = {a.get("bundleIdentifier") for a in old["apps"][:3]}
    by_bid, order = {}, []
    for a in old["apps"]:
        bid = a.get("bundleIdentifier")
        if bid and bid not in by_bid:
            by_bid[bid] = a
            order.append(bid)
    for a in sources:
        bid = a.get("bundleIdentifier")
        if not bid or bid in pinned:
            continue
        if bid not in by_bid:
            order.append(bid)
            by_bid[bid] = a
        elif version_of(a)[1] > version_of(by_bid[bid])[1]:
            # 只接受日期更新的上游版本，防止上游旧数据把精选版倒退覆盖
            by_bid[bid] = a
    return [by_bid[b] for b in order], errors


def diff(old_apps, new_apps):
    old = {a["bundleIdentifier"]: a for a in old_apps if a.get("bundleIdentifier")}
    new = {a["bundleIdentifier"]: a for a in new_apps if a.get("bundleIdentifier")}
    added, updated, removed = [], [], []
    for bid, a in new.items():
        v, d = version_of(a)
        item = {"name": a.get("name", bid), "bundleIdentifier": bid,
                "version": v, "date": d, "iconURL": a.get("iconURL", ""),
                "downloadURL": download_url(a)}
        if bid not in old:
            added.append(item)
        elif version_of(old[bid])[0] != v:
            item["fromVersion"] = version_of(old[bid])[0]
            updated.append(item)
    for bid, a in old.items():
        if bid not in new:
            removed.append({"name": a.get("name", bid), "bundleIdentifier": bid})
    added.sort(key=lambda x: x["date"], reverse=True)
    updated.sort(key=lambda x: x["date"], reverse=True)
    return added, updated, removed


def probe(url):
    """只探状态不下载本体：HEAD，405/403 时用 Range 0-0 兜底。"""
    for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        req = urllib.request.Request(
            url, method=method,
            headers={"User-Agent": "HOOERLAB-HealthCheck", **headers})
        try:
            with urllib.request.urlopen(req, timeout=12) as r:
                code = r.status
            if code in (200, 206):
                return "ok", code
            if code in (404, 410):
                return "dead", code
            if method == "GET":
                return "unknown", code
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return "dead", e.code
            if method == "GET":
                return "unknown", e.code
        except Exception:
            if method == "GET":
                return "unknown", 0
    return "unknown", 0


def health_check(apps):
    by_url = {}
    for a in apps:
        u = download_url(a)
        if u:
            by_url.setdefault(u, []).append(a.get("name", ""))
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        futs = {ex.submit(probe, u): u for u in by_url}
        for f in concurrent.futures.as_completed(futs):
            results[futs[f]] = f.result()
    dead, unknown, ok = [], [], 0
    for u, (status, code) in results.items():
        entry = {"apps": by_url[u], "url": u, "code": code}
        if status == "ok":
            ok += len(by_url[u])
        elif status == "dead":
            dead.append(entry)
        else:
            unknown.append(entry)
    return {"unique_urls": len(by_url), "ok_apps": ok,
            "dead": dead, "unknown": unknown}


def esc(s):
    return html.escape(str(s), quote=True)


def build_section(today, total, added, updated, removed, health, checked_at):
    dead_n = sum(len(d["apps"]) for d in health["dead"])
    unk_n = sum(len(u["apps"]) for u in health["unknown"])
    stat = lambda n, label, en_label, color: (
        f'<div style="flex:1;min-width:70px;text-align:center;background:#1c1238;'
        f'border:2px solid #7c3aed;border-radius:18px;padding:14px 6px">'
        f'<div style="font-size:28px;font-weight:900;color:{color}">{n}</div>'
        f'<div data-en="{en_label}" style="color:#cdc3e1;font-size:14px;margin-top:4px">{label}</div></div>')
    rows = ""
    for tag, en_tag, color, items in (("新增", "New", "#bef264", added), ("升级", "Updated", "#ffd778", updated)):
        for it in items[:10]:
            icon = (f'<img src="{esc(it["iconURL"])}" style="width:46px;height:46px;'
                    f'border-radius:12px;flex:none" loading="lazy">' if it["iconURL"] else "")
            ver = f'v{esc(it["version"])}' if it["version"] else ""
            if it.get("fromVersion"):
                ver = f'v{esc(it["fromVersion"])} → v{esc(it["version"])}'
            rows += (
                f'<a href="{esc(it["downloadURL"])}" style="display:flex;gap:14px;align-items:center;'
                f'border:2px solid #7c3aed;border-radius:18px;padding:12px 16px;margin:10px 0;'
                f'background:linear-gradient(135deg,#1c1238,#120a28)">{icon}'
                f'<span style="flex:1;color:#aad4ff;font-weight:800;font-size:19px">{esc(it["name"])}</span>'
                f'<span style="color:#cdc3e1;font-size:15px">{ver}</span>'
                f'<span style="color:#120826;background:{color};font-weight:900;border-radius:999px;'
                f'padding:4px 12px;font-size:14px" data-en="{en_tag}">{tag}</span></a>')
    if not rows:
        rows = ('<p data-en="No new or updated apps today. Check back after midnight." '
                'style="color:#cdc3e1;font-size:17px">今日无新增、无升级，明天凌晨再来看看。</p>')
    btn = lambda href, text, en_text: (
        f'<a href="{href}" data-en="{en_text}" style="flex:1;text-align:center;background:#581c87;color:#fff;'
        f'border:2px solid #facc15;border-radius:999px;padding:14px 8px;font-weight:900;'
        f'font-size:17px">{text}</a>')
    return f"""<!--RETENTION-->
<h2 class="sec" id="daily" data-en="⚡ Today\'s Updates · {today[5:]}">⚡ 今日更新 · {today[5:]}</h2>
<div style="display:flex;gap:10px;flex-wrap:wrap">
{stat(total, '精选 App', 'Curated Apps', '#ffd778')}{stat(len(added), '今日新增', 'New Today', '#bef264')}{stat(len(updated), '今日升级', 'Updated Today', '#aad4ff')}{stat(health['ok_apps'], '链接可用', 'Links OK', '#bef264')}{stat(dead_n, '明确失效', 'Dead Links', '#fda4af')}
</div>
<p data-en="Link check {checked_at} · {health['unique_urls']} download links probed · {unk_n} unconfirmed (timeouts/rate limits don\'t count as dead) · apps are removed only after repeated failures" style="color:#cdc3e1;font-size:15px;margin:12px 2px">失效检测 {checked_at} · 共探 {health['unique_urls']} 个下载链接 · 待确认 {unk_n} 个（超时/限流不算失效）· 连续失效才移除，不误杀</p>
{rows}
<h2 class="sec" id="wish" data-en="🌠 Wish Pool">🌠 许愿池</h2>
<div style="display:flex;gap:10px;flex-wrap:wrap">
{btn(REPO + '/issues/new?template=wish.yml', '许愿一个 App', 'Wish for an App')}
{btn(REPO + '/issues/new?template=bug.yml', '报告失效', 'Report a Dead Link')}
{btn(REPO + '/issues?q=is%3Aissue+label%3Awish', '看大家许愿', 'See All Wishes')}
</div>
<p data-en="Wishes are tallied weekly and voted on for priority inclusion; we reply with the link once added. Wishing doesn\'t guarantee inclusion — publicly distributable links only." style="color:#cdc3e1;font-size:15px;margin:12px 2px">每周汇总许愿排名，投票定优先收录；收录后回帖附链接。许愿不保证收录，只收公开可分发的链接。</p>
<!--/RETENTION-->"""


def main():
    now = datetime.datetime.now(HKT)
    today = now.strftime("%Y-%m-%d")
    checked_at = now.strftime("%m-%d %H:%M")
    with open(os.path.join(BASE, "source.json")) as f:
        old = json.load(f)
    apps, errors = merge(old)
    added, updated, removed = diff(old["apps"], apps)
    health = health_check(apps)
    dead_n = sum(len(d["apps"]) for d in health["dead"])

    daily = {"date": today, "total": len(apps),
             "added": added, "updated": updated, "removed": removed,
             "health": {"checked_at": checked_at, "ok_apps": health["ok_apps"],
                        "dead_apps": dead_n, "unique_urls": health["unique_urls"],
                        "dead": health["dead"], "unknown": health["unknown"]},
             "upstream_errors": errors}
    with open(os.path.join(BASE, "daily", f"{today}.json"), "w") as f:
        json.dump(daily, f, ensure_ascii=False, indent=2)
    with open(os.path.join(BASE, "health.json"), "w") as f:
        json.dump(daily["health"], f, ensure_ascii=False, indent=2)

    cur = dict(old)
    cur["apps"] = apps
    cur["subtitle"] = f"自己的软件源 · {len(apps)} 个精选 App"
    news_item = {
        "title": f"{today[5:]} 日报：新增 {len(added)} · 升级 {len(updated)}",
        "identifier": f"daily-{today}",
        "caption": f"共 {len(apps)} 个精选 App，链接可用 {health['ok_apps']} 个，明确失效 {dead_n} 个",
        "date": today, "tintColor": "#A855F7",
        "url": "https://hooerlab.github.io/zemo-lab/#daily"}
    cur["news"] = [news_item] + [n for n in old.get("news", [])
                                 if n.get("identifier") != news_item["identifier"]][:6]
    with open(os.path.join(BASE, "source.json"), "w") as f:
        f.write(json.dumps(cur, ensure_ascii=False, indent=2))

    with open(os.path.join(BASE, "index.html")) as f:
        page = f.read()
    page = re.sub(r"\d+ 个精选 App", f"{len(apps)} 个精选 App", page)
    section = build_section(today, len(apps), added, updated, removed, health, checked_at)
    if "<!--RETENTION-->" in page:
        page = re.sub(r"<!--RETENTION-->.*?<!--/RETENTION-->", section, page, flags=re.S)
    else:
        page = page.replace('<h2 class="sec" id="s">', section + '\n<h2 class="sec" id="s">', 1)
    if "[data-en]" not in page:
        page = page.replace(
            "document.getElementById('langToggle').textContent=en?'中文':'EN';",
            "document.getElementById('langToggle').textContent=en?'中文':'EN';"
            "document.querySelectorAll('[data-en]').forEach(e=>{if(!e.dataset.zh)e.dataset.zh=e.textContent;"
            "e.textContent=en?e.dataset.en:e.dataset.zh;});", 1)
    with open(os.path.join(BASE, "index.html"), "w") as f:
        f.write(page)

    print(json.dumps({"date": today, "total": len(apps), "added": len(added),
                      "updated": len(updated), "removed": len(removed),
                      "ok_apps": health["ok_apps"], "dead_apps": dead_n,
                      "unknown_apps": sum(len(u["apps"]) for u in health["unknown"]),
                      "unique_urls": health["unique_urls"],
                      "added_names": [a["name"] for a in added[:10]],
                      "updated_names": [a["name"] for a in updated[:10]],
                      "dead_names": [n for d in health["dead"] for n in d["apps"]][:20],
                      "upstream_errors": errors}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
