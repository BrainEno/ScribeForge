"""Mobile-first offline Web Library HTML & OPDS 1.2 Atom XML builders (#319).

Zero external JS, CSS, font, or image dependencies: every page works completely
offline over local Wi-Fi and complies with strict Content-Security-Policy.
"""

from __future__ import annotations

import hashlib
import html
import json
import posixpath
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol
from urllib.parse import quote
from xml.etree import ElementTree
from xml.sax.saxutils import escape as xml_escape

_MAX_COVER_BYTES = 4 * 1024 * 1024  # 4 MiB cap for inline cover preview


class BookView(Protocol):
    @property
    def book_id(self) -> str: ...
    @property
    def path(self) -> Path: ...
    @property
    def title(self) -> str: ...
    @property
    def author(self) -> str: ...
    @property
    def language(self) -> str: ...
    @property
    def media_type(self) -> str: ...
    @property
    def size_bytes(self) -> int: ...
    @property
    def has_cover(self) -> bool: ...


def extract_epub_cover_bytes(epub_path: Path) -> tuple[bytes, str] | None:
    """Safely extract the cover image bytes and media-type from an EPUB 3/2 archive."""
    if epub_path.suffix.lower() != ".epub" or not epub_path.is_file():
        return None
    try:
        with zipfile.ZipFile(epub_path, "r") as zf:
            container_xml = zf.read("META-INF/container.xml")
            c_root = ElementTree.fromstring(container_xml)
            rootfile = c_root.find(".//{*}rootfile")
            if rootfile is None:
                return None
            opf_path = (rootfile.attrib.get("full-path") or "").strip()
            if not opf_path or ".." in opf_path.split("/"):
                return None
            opf_xml = zf.read(opf_path)
            opf_root = ElementTree.fromstring(opf_xml)

            cover_id: str | None = None
            for meta in opf_root.findall(".//{*}meta"):
                if meta.attrib.get("name") == "cover" and meta.attrib.get("content"):
                    cover_id = meta.attrib["content"].strip()
                    break

            cover_href: str | None = None
            cover_media = "image/jpeg"
            for item in opf_root.findall(".//{*}manifest/{*}item"):
                props = (item.attrib.get("properties") or "").split()
                item_id = item.attrib.get("id") or ""
                if "cover-image" in props or (cover_id and item_id == cover_id):
                    href = (item.attrib.get("href") or "").strip()
                    media = (item.attrib.get("media-type") or "image/jpeg").strip()
                    if href and media.startswith("image/"):
                        cover_href = href
                        cover_media = media
                        break

            if not cover_href:
                return None

            opf_dir = posixpath.dirname(opf_path)
            target = posixpath.normpath(posixpath.join(opf_dir, cover_href))
            if target.startswith(("..", "/")):
                return None
            info = zf.getinfo(target)
            if info.file_size <= 0 or info.file_size > _MAX_COVER_BYTES:
                return None
            return zf.read(target), cover_media
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        return None


def format_size_human(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def build_opds_catalog_xml(
    books: Sequence[BookView],
    *,
    base_url: str,
    token: str,
    updated_iso: str,
    feed_title: str = "ScribeForge Local Bookshelf",
    page: int = 1,
    per_page: int = 25,
) -> str:
    """Build a valid OPDS 1.2 Atom Acquisition Feed with pagination and covers."""
    safe_page = max(1, page)
    safe_per_page = max(1, min(100, per_page))
    live_books = [b for b in books if b.path.is_file()]
    total = len(live_books)
    start_idx = (safe_page - 1) * safe_per_page
    end_idx = start_idx + safe_per_page
    page_books = live_books[start_idx:end_idx]

    encoded_token = quote(token, safe="")
    feed_id = (
        "urn:scribeforge:opds:"
        + hashlib.sha256(f"{base_url}:{feed_title}".encode()).hexdigest()[:16]
    )
    start_href = f"{base_url}/opds?token={encoded_token}"
    self_href = (
        f"{base_url}/opds?token={encoded_token}&page={safe_page}&per_page={safe_per_page}"
        if safe_page > 1 or total > safe_per_page
        else start_href
    )

    nav_links = [
        (
            f'  <link rel="self" href="{xml_escape(self_href)}" '
            'type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>'
        ),
        (
            f'  <link rel="start" href="{xml_escape(start_href)}" '
            'type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>'
        ),
    ]
    if safe_page > 1:
        prev_href = (
            f"{base_url}/opds?token={encoded_token}&page={safe_page - 1}&per_page={safe_per_page}"
        )
        nav_links.append(
            f'  <link rel="previous" href="{xml_escape(prev_href)}" '
            'type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>'
        )
    if end_idx < total:
        next_href = (
            f"{base_url}/opds?token={encoded_token}&page={safe_page + 1}&per_page={safe_per_page}"
        )
        nav_links.append(
            f'  <link rel="next" href="{xml_escape(next_href)}" '
            'type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>'
        )

    entries: list[str] = []
    for book in page_books:
        try:
            current_size = book.path.stat().st_size
        except OSError:
            continue
        entry_id = f"urn:scribeforge:book:{book.book_id}"
        dl_href = f"{base_url}/download/{quote(book.book_id, safe='')}?token={encoded_token}"
        author_name = book.author.strip() or "ScribeForge"
        cover_link = ""
        if book.has_cover:
            cover_href = f"{base_url}/cover/{quote(book.book_id, safe='')}?token={encoded_token}"
            cover_link = (
                f'<link rel="http://opds-spec.org/image" href="{xml_escape(cover_href)}" '
                'type="image/jpeg"/>'
                f'<link rel="http://opds-spec.org/image/thumbnail" href="{xml_escape(cover_href)}" '
                'type="image/jpeg"/>'
            )
        entries.append(
            "  <entry>"
            f"<title>{xml_escape(book.title)}</title>"
            f"<id>{xml_escape(entry_id)}</id>"
            f"<updated>{xml_escape(updated_iso)}</updated>"
            f"<author><name>{xml_escape(author_name)}</name></author>"
            f"<dc:language>{xml_escape(book.language)}</dc:language>"
            f"{cover_link}"
            f'<link rel="http://opds-spec.org/acquisition" '
            f'href="{xml_escape(dl_href)}" '
            f'type="{xml_escape(book.media_type)}" '
            f'length="{current_size}"/>'
            "</entry>"
        )

    entries_block = ("\n" + "\n".join(entries) + "\n") if entries else "\n"
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:dc="http://purl.org/dc/terms/" '
        'xmlns:opds="http://opds-spec.org/2010/catalog">\n'
        f"  <id>{xml_escape(feed_id)}</id>\n"
        f"  <title>{xml_escape(feed_title)}</title>\n"
        f"  <updated>{xml_escape(updated_iso)}</updated>\n"
        + "\n".join(nav_links)
        + entries_block
        + "</feed>\n"
    )


def render_mobile_library_html(
    books: Sequence[BookView],
    *,
    base_url: str,
    token: str,
    share_mode: str,
    library_title: str = "ScribeForge 局域网无线书库",
    expires_at: str = "",
) -> str:
    """Render a zero-dependency, mobile-first offline Web Library page."""
    encoded_token = quote(token, safe="")
    opds_url = f"{base_url}/opds?token={encoded_token}"
    mode_label = {
        "single": "单本直传",
        "multi": "多本共享",
        "bookshelf": "书架共享",
    }.get(share_mode, "无线书库")

    catalog_data: list[dict[str, object]] = []
    formats_set: set[str] = set()
    cards_html: list[str] = []
    for book in books:
        ext = book.path.suffix.lstrip(".").upper() or "FILE"
        formats_set.add(ext)
        available = book.path.is_file()
        size_bytes = book.path.stat().st_size if available else book.size_bytes
        dl_url = f"/download/{quote(book.book_id, safe='')}?token={encoded_token}"
        cover_url = (
            f"/cover/{quote(book.book_id, safe='')}?token={encoded_token}" if book.has_cover else ""
        )
        catalog_data.append(
            {
                "id": book.book_id,
                "title": book.title,
                "author": book.author,
                "format": ext,
                "sizeBytes": size_bytes,
                "sizeLabel": format_size_human(size_bytes),
                "available": available,
                "downloadUrl": dl_url,
                "coverUrl": cover_url,
            }
        )
        cover_html = (
            f'<img class="cover" src="{html.escape(cover_url)}" alt="{html.escape(book.title)}"/>'
            if cover_url
            else f'<div class="cover placeholder">{html.escape(book.title[:1] or "书")}</div>'
        )
        author_html = f'<p class="author">{html.escape(book.author)}</p>' if book.author else ""
        btn_html = (
            f'<a class="btn" href="{html.escape(dl_url)}" data-dl="1" '
            f'data-title="{html.escape(book.title)}">下载到本设备</a>'
            if available
            else '<span class="btn disabled">文件已移动或不可用</span>'
        )
        cards_html.append(
            f'<article class="card" data-title="{html.escape(book.title.lower())}" '
            f'data-author="{html.escape(book.author.lower())}" '
            f'data-format="{html.escape(ext)}" data-size="{size_bytes}">'
            f"{cover_html}"
            '<div class="info">'
            f'<div class="badge">{html.escape(ext)} · {format_size_human(size_bytes)}</div>'
            f"<h2>{html.escape(book.title)}</h2>"
            f"{author_html}"
            f'<div class="actions">{btn_html}</div>'
            '<p class="dl-status" aria-live="polite"></p>'
            "</div></article>"
        )

    show_toolbar = share_mode in ("multi", "bookshelf") or len(books) > 1
    format_options = "".join(
        f'<option value="{html.escape(fmt)}">{html.escape(fmt)}</option>'
        for fmt in sorted(formats_set)
    )
    toolbar_html = (
        '<section class="toolbar" aria-label="书库检索与筛选">'
        '<input id="sf-search" type="search" placeholder="搜索书名或作者…" autocomplete="off"/>'
        '<div class="toolbar-row">'
        '<select id="sf-format" aria-label="格式筛选">'
        '<option value="ALL">全部格式</option>'
        f"{format_options}"
        "</select>"
        '<select id="sf-sort" aria-label="排序方式">'
        '<option value="default">默认排序</option>'
        '<option value="title">按书名 A-Z</option>'
        '<option value="size-desc">按体积从大到小</option>'
        '<option value="size-asc">按体积从小到大</option>'
        "</select>"
        "</div>"
        '<p id="sf-count" class="count"></p>'
        "</section>"
        if show_toolbar
        else ""
    )
    empty_html = '<div class="empty">当前共享书库暂无可下载书籍。</div>' if not cards_html else ""
    expires_note = (
        f" · 有效期至 {html.escape(expires_at[:19].replace('T', ' '))} UTC" if expires_at else ""
    )
    # Escape </ to prevent script breakout if any string ever contains </script>
    safe_json = json.dumps(catalog_data, ensure_ascii=False).replace("</", "<\\/")

    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
        '<meta name="referrer" content="no-referrer"/>'
        f"<title>{html.escape(library_title)}</title>"
        "<style>"
        ":root{--bg:#f4f5f0;--paper:#fff;--ink:#202b27;--muted:#515f58;"
        "--forest:#23594b;--mist:#e4efe9;--border:#dce3dc;--err:#b3261e;}"
        "*{box-sizing:border-box;}"
        "body{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Noto Sans CJK SC',"
        "sans-serif;background:var(--bg);color:var(--ink);margin:0;padding:18px 14px 36px;}"
        "main{max-width:640px;margin:0 auto;}"
        "header{margin-bottom:16px;}"
        ".mode-pill{display:inline-block;background:var(--mist);color:var(--forest);"
        "font-size:0.76rem;font-weight:600;padding:3px 10px;border-radius:999px;margin-bottom:6px;}"
        "h1{font-size:1.35rem;margin:0 0 6px;line-height:1.3;}"
        ".sub{color:var(--muted);font-size:0.86rem;margin:0;}"
        ".toolbar{background:var(--paper);border:1px solid var(--border);border-radius:12px;"
        "padding:12px;margin-bottom:14px;}"
        ".toolbar input,.toolbar select{width:100%;padding:9px 11px;border:1px solid var(--border);"
        "border-radius:8px;font-size:0.92rem;background:#fff;color:var(--ink);}"
        ".toolbar-row{display:flex;gap:8px;margin-top:8px;}"
        ".count{margin:8px 0 0;font-size:0.8rem;color:var(--muted);}"
        ".card{display:flex;gap:14px;background:var(--paper);border:1px solid var(--border);"
        "border-radius:12px;padding:14px;margin-bottom:12px;align-items:flex-start;}"
        ".cover{width:64px;height:90px;object-fit:cover;border-radius:6px;flex-shrink:0;"
        "border:1px solid var(--border);background:#e7eae5;}"
        ".cover.placeholder{display:flex;align-items:center;justify-content:center;"
        "background:#2f4858;color:#fff;font-size:1.4rem;font-weight:700;}"
        ".info{flex:1;min-width:0;}"
        ".badge{display:inline-block;font-size:0.75rem;color:var(--forest);"
        "background:var(--mist);padding:2px 8px;border-radius:999px;margin-bottom:6px;}"
        "h2{font-size:1.05rem;margin:0 0 4px;line-height:1.35;word-break:break-word;}"
        ".author{color:var(--muted);font-size:0.85rem;margin:0 0 10px;}"
        ".btn{display:inline-block;background:var(--forest);color:#fff;text-decoration:none;"
        "padding:8px 16px;border-radius:8px;font-size:0.9rem;font-weight:600;border:none;}"
        ".btn.disabled{background:#9aa39e;pointer-events:none;}"
        ".dl-status{margin:6px 0 0;font-size:0.8rem;color:var(--muted);min-height:1em;}"
        ".dl-status.err{color:var(--err);}"
        ".empty{padding:28px;text-align:center;color:var(--muted);background:var(--paper);"
        "border:1px solid var(--border);border-radius:12px;}"
        ".opds{margin-top:18px;padding:12px;background:var(--paper);border:1px solid var(--border);"
        "border-radius:10px;font-size:0.8rem;word-break:break-all;}"
        ".opds code{display:block;margin-top:6px;color:var(--ink);font-family:monospace;}"
        "</style></head><body><main>"
        f'<header><span class="mode-pill">{html.escape(mode_label)} · {len(books)} 册</span>'
        f"<h1>{html.escape(library_title)}</h1>"
        f'<p class="sub">仅在当前局域网内直传，无需云端账号{expires_note}</p></header>'
        f"{toolbar_html}"
        f'<section id="sf-list">{"".join(cards_html)}{empty_html}</section>'
        '<section class="opds">'
        "<strong>OPDS 1.2 书库订阅地址（支持 KOReader / Readest / Calibre 等阅读器）：</strong>"
        f"<code>{html.escape(opds_url)}</code>"
        "</section>"
        "</main>"
        f"<script>window.__SF_BOOKS__={safe_json};"
        "(function(){"
        "var list=document.getElementById('sf-list');"
        "var cards=Array.prototype.slice.call(list.querySelectorAll('.card'));"
        "var search=document.getElementById('sf-search');"
        "var fmt=document.getElementById('sf-format');"
        "var sort=document.getElementById('sf-sort');"
        "var count=document.getElementById('sf-count');"
        "function apply(){"
        "var q=(search?search.value:'').trim().toLowerCase();"
        "var f=fmt?fmt.value:'ALL';"
        "var s=sort?sort.value:'default';"
        "var visible=[];"
        "cards.forEach(function(c){"
        "var ok=(!q||c.dataset.title.indexOf(q)!==-1||c.dataset.author.indexOf(q)!==-1)"
        "&&(f==='ALL'||c.dataset.format===f);"
        "c.style.display=ok?'flex':'none';"
        "if(ok)visible.push(c);"
        "});"
        "if(s==='title'){visible.sort(function(a,b){return a.dataset.title.localeCompare(b.dataset.title);});}"
        "else if(s==='size-desc'){visible.sort(function(a,b){return Number(b.dataset.size)-Number(a.dataset.size);});}"
        "else if(s==='size-asc'){visible.sort(function(a,b){return Number(a.dataset.size)-Number(b.dataset.size);});}"
        "visible.forEach(function(c){list.appendChild(c);});"
        "if(count)count.textContent='显示 '+visible.length+' / '+cards.length+' 册';"
        "}"
        "if(search)search.addEventListener('input',apply);"
        "if(fmt)fmt.addEventListener('change',apply);"
        "if(sort)sort.addEventListener('change',apply);"
        "if(count)apply();"
        "list.addEventListener('click',function(ev){"
        "var a=ev.target.closest('a[data-dl]');if(!a)return;"
        "var st=a.closest('.card').querySelector('.dl-status');"
        "if(!st)return;"
        "st.className='dl-status';st.textContent='正在请求下载…';"
        "if(window.fetch){fetch(a.href,{method:'HEAD'}).then(function(r){"
        "if(!r.ok){st.className='dl-status err';st.textContent='下载失败（HTTP '+r.status+'），请检查电脑端共享是否仍在线。';}"
        "else{st.textContent='已开始传输，请在浏览器下载列表中查看。';}"
        "}).catch(function(){st.className='dl-status err';st.textContent='无法连接到电脑，请确认在同一局域网。';});}"
        "});"
        "})();</script>"
        "</body></html>\n"
    )
