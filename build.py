#!/usr/bin/env python3
"""오늘의픽 (TodayPick) — dependency-free static site builder.

Usage:
    python3 build.py                 # build to ./dist and run built-in validation
    python3 build.py --out dist      # build to a custom directory
    python3 build.py --no-verify     # build only

Only Python standard library is required (Python 3.10+).
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from email.utils import format_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
KST = ZoneInfo("Asia/Seoul")

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
AFFILIATE_HOSTS = ("link.coupang.com", "coupang.com", "sharelink.toss.im", "toss.shopping")
PLACEHOLDER_MARK = "PLACEHOLDER"
REQUIRED_DISCLOSURE_TOKENS = ("쿠팡 파트너스", "토스쇼핑 쉐어링크", "수수료")
REQUIRED_JSONLD_TYPES = ("WebSite", "ItemList", "Article", "FAQPage")

INLINE_RE = re.compile(r"\[([^\]]+)\]\(((?:https?://|/)[^)\s]+)\)|\*\*([^*]+)\*\*")
ANCHOR_TAG_RE = re.compile(r"<a\b[^>]*>", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def esc(value) -> str:
    return html.escape(str(value), quote=False)


def attr(value) -> str:
    return html.escape(str(value), quote=True)


def now_kst() -> datetime:
    return datetime.now(KST)


def parse_dt(value: str | None) -> datetime:
    if not value:
        return now_kst()
    raw = value.strip()
    if len(raw) == 10:
        raw += "T00:00:00+09:00"
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def fmt_date_kr(dt: datetime) -> str:
    return f"{dt.year}. {dt.month:02d}. {dt.day:02d}."


def fmt_date_iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def fmt_won(value) -> str:
    if value is None or value == "":
        return "—"
    try:
        return f"{int(round(float(value))):,}원"
    except (TypeError, ValueError):
        return esc(str(value))


def reading_minutes(post: dict) -> int:
    if post.get("readingMinutes"):
        try:
            return max(1, int(post["readingMinutes"]))
        except (TypeError, ValueError):
            pass
    text = " ".join([post.get("title", ""), post.get("description", "")] + list(post.get("intro", []) or []))
    return max(1, round(len(text) / 500))


def is_affiliate_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == h or host.endswith("." + h) for h in AFFILIATE_HOSTS)


def is_placeholder_url(url: str) -> bool:
    return PLACEHOLDER_MARK in (url or "")


def full_url(cfg: dict, path: str) -> str:
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return cfg["siteUrl"].rstrip("/") + "/" + path.lstrip("/")


def asset_version(rel_path: str) -> str:
    """Short content hash so immutable /assets/* URLs bust cache on every change."""
    try:
        return hashlib.sha1((ROOT / rel_path.lstrip("/")).read_bytes()).hexdigest()[:10]
    except OSError:
        return ""


_LOCAL_IMG_REF_RE = re.compile(
    r"(?P<url>(?:https?://[^\s\"'<>()]+)?/assets/img/[^\s\"'<>()?#]+?\.(?:svg|jpe?g|png|webp|gif|avif))"
    r"(?:\?v=[0-9a-f]{10})?(?=[\s\"'<>()]|$)",
    re.IGNORECASE,
)


def bust_image_cache(text: str) -> str:
    """Append content-hash ?v= to every local /assets/img/* URL (relative or absolute)."""
    def _repl(match: re.Match) -> str:
        url = match.group("url")
        version = asset_version(url[url.index("/assets/img/"):])
        return f"{url}?v={version}" if version else url

    return _LOCAL_IMG_REF_RE.sub(_repl, text)


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Inline rendering & links
# ---------------------------------------------------------------------------

def make_tokens(cfg: dict) -> dict[str, str]:
    email = cfg.get("contactEmail", "")
    return {
        "{{siteName}}": esc(cfg["siteName"]),
        "{{brandName}}": esc(cfg["brandName"]),
        "{{tagline}}": esc(cfg.get("tagline", "")),
        "{{contactEmail}}": f'<a href="mailto:{attr(email)}">{esc(email)}</a>' if email else "",
        "{{disclosureText}}": esc(cfg.get("disclosureText", "")),
        "{{coupangChannelNote}}": esc(cfg.get("coupangChannelNote", "")),
        "{{tossNote}}": esc(cfg.get("tossNote", "")),
    }


def apply_tokens(escaped_text: str, cfg: dict) -> str:
    out = escaped_text
    for token, replacement in make_tokens(cfg).items():
        if token in out:
            out = out.replace(token, replacement)
    return out


def anchor(url: str, label_html: str, classes: str = "", extra_attrs: str = "") -> str:
    """Build an <a>. Affiliate links always get rel="sponsored noopener noreferrer" target="_blank"."""
    url = (url or "").strip()
    if not url:
        return label_html
    if url.startswith("mailto:"):
        cls = f' class="{attr(classes)}"' if classes else ""
        return f'<a href="{attr(url)}"{cls}>{label_html}</a>'
    cls = f' class="{attr(classes)}"' if classes else ""
    if is_affiliate_url(url):
        placeholder = is_placeholder_url(url)
        cls = f' class="{attr((classes + " is-placeholder").strip())}"' if placeholder else cls
        extra = f' data-placeholder="true" title="초안용 자리표시자 링크입니다. 발행 전 실제 링크로 교체하세요."' if placeholder else ""
        return (
            f'<a href="{attr(url)}"{cls} rel="sponsored noopener noreferrer" target="_blank"'
            f' data-affiliate="true"{extra}{extra_attrs}>{label_html}</a>'
        )
    if url.startswith(("http://", "https://")):
        return f'<a href="{attr(url)}"{cls} rel="noopener noreferrer" target="_blank"{extra_attrs}>{label_html}</a>'
    return f'<a href="{attr(url)}"{cls}{extra_attrs}>{label_html}</a>'


def render_inline(text: str, cfg: dict) -> str:
    """Escape text, apply {{tokens}}, **bold**, and [label](url) links."""
    text = str(text)
    out: list[str] = []
    pos = 0
    for match in INLINE_RE.finditer(text):
        out.append(apply_tokens(esc(text[pos:match.start()]), cfg))
        if match.group(2):
            out.append(anchor(match.group(2), esc(match.group(1))))
        else:
            inner = apply_tokens(esc(match.group(3)), cfg)
            out.append(f"<strong>{inner}</strong>")
        pos = match.end()
    out.append(apply_tokens(esc(text[pos:]), cfg))
    return "".join(out)


def normalize_affiliate_anchors(doc: str) -> str:
    """Safety net: force rel/target attributes on every affiliate anchor in output HTML."""
    def fix_tag(match: re.Match) -> str:
        tag = match.group(0)
        href_match = re.search(r'href="([^"]*)"', tag)
        if not href_match:
            return tag
        href = html.unescape(href_match.group(1))
        if not is_affiliate_url(href):
            return tag
        tag = re.sub(r'\s+rel="[^"]*"', "", tag)
        tag = re.sub(r'\s+target="[^"]*"', "", tag)
        additions = ['rel="sponsored noopener noreferrer"', 'target="_blank"']
        if "data-affiliate=" not in tag:
            additions.append('data-affiliate="true"')
        if is_placeholder_url(href) and "data-placeholder=" not in tag:
            additions.append('data-placeholder="true"')
            if "title=" not in tag:
                additions.append('title="초안용 자리표시자 링크입니다. 발행 전 실제 링크로 교체하세요."')
        tag = tag.rstrip()
        if not tag.endswith(">"):
            return tag
        return tag[:-1].rstrip() + " " + " ".join(additions) + ">"
    return ANCHOR_TAG_RE.sub(fix_tag, doc)


# ---------------------------------------------------------------------------
# Icons & shared components
# ---------------------------------------------------------------------------

ICON_PATHS = {
    "deals": '<path d="M13 2 4 14h7l-1 8 9-12h-7l1-8z"/>',
    "best": '<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0V4zM7 6H4a2 2 0 0 0 0 4h3M17 6h3a2 2 0 0 1 0 4h-3"/>',
    "steady": '<path d="M12 3l7 3v5c0 4.4-2.9 8.2-7 10-4.1-1.8-7-5.6-7-10V6l7-3z"/><path d="m9 12 2 2 4-4"/>',
    "season": '<path d="M12 3v18M4.2 7.5l15.6 9M19.8 7.5 4.2 16.5"/>',
    "spark": '<path d="M12 3l2 5.5L19.5 10 14 12 12 17.5 10 12 4.5 10 10 8.5 12 3z"/>',
}
ICON_LABELS = {"deals": "오늘만 특가", "best": "베스트", "steady": "스테디", "season": "시즌 픽"}


def icon_svg(name: str, extra_class: str = "") -> str:
    path = ICON_PATHS.get(name, ICON_PATHS["spark"])
    cls = f' class="{attr(extra_class)}"' if extra_class else ""
    return (
        f'<svg{cls} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">{path}</svg>'
    )


def brand_mark() -> str:
    return (
        '<span class="brand-mark" aria-hidden="true">'
        '<svg viewBox="0 0 24 24" fill="none" focusable="false">'
        '<path d="M12 2.6l2.2 6L20.4 10.8l-6.2 2.2L12 19.2l-2.2-6.2L3.6 10.8l6.2-2.2L12 2.6z" fill="currentColor"/>'
        "</svg></span>"
    )


# High-impact product card building blocks (all optional JSON fields — cards render
# automatically as soon as a post supplies them).
PRODUCT_ICONS = {
    "bolt": '<path d="M13 2 4 14h7l-1 8 9-12h-7l1-8z"/>',
    "filter": '<path d="M3 5h18l-7 8v5l-4 2v-7L3 5z"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "drop": '<path d="M12 3c3.5 4.2 6 7.4 6 10.5A6 6 0 0 1 6 13.5C6 10.4 8.5 7.2 12 3z"/>',
    "moon": '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z"/>',
    "cube": '<path d="M12 3 4 7.5v9L12 21l8-4.5v-9L12 3z"/><path d="M4 7.5 12 12l8-4.5M12 12v9"/>',
    "wind": '<path d="M3 8h11a3 3 0 1 0-3-3M3 12h16a3 3 0 1 1-3 3M3 16h8a2.5 2.5 0 1 1-2.5 2.5"/>',
    "battery": '<rect x="2" y="8" width="17" height="8" rx="2"/><path d="M22 11v2"/>',
    "sound": '<path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16.5 8.5a5 5 0 0 1 0 7"/>',
    "shield": '<path d="M12 3l7 3v5c0 4.4-2.9 8.2-7 10-4.1-1.8-7-5.6-7-10V6l7-3z"/><path d="m9 12 2 2 4-4"/>',
    "spark": '<path d="M12 3l2 5.5L19.5 10 14 12 12 17.5 10 12 4.5 10 10 8.5 12 3z"/>',
}
PLATFORM_SHORT = {"coupang": "쿠팡", "toss": "토스"}
PLATFORM_FULL = {"coupang": "쿠팡 파트너스", "toss": "토스쇼핑 쉐어링크"}
PLATFORM_SUBJECT = {"coupang": "쿠팡이", "toss": "토스가"}
FAST_SHIPPING_TOKENS = ("로켓", "내일", "당일", "새벽", "오늘 도착")


def to_num(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def feature_icon(name: str) -> str:
    key = (name or "").strip()
    path = PRODUCT_ICONS.get(key) or ICON_PATHS.get(key)
    if path:
        return (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">{path}</svg>'
        )
    return f'<span class="feature-emoji" aria-hidden="true">{esc(key)}</span>' if key else ""


def is_fast_shipping(side: dict) -> bool:
    if side.get("fast") is True:
        return True
    if side.get("fast") is False:
        return False
    text = str(side.get("shipping") or "")
    return any(tok in text for tok in FAST_SHIPPING_TOKENS)


def savings_for_product(product: dict) -> dict:
    """Compare coupang/toss price fields: {"side": "toss"|"coupang"|None, "diff": int|None, "equal": bool}."""
    cp = to_num((product.get("coupang") or {}).get("price"))
    ts = to_num((product.get("toss") or {}).get("price"))
    if cp is None or ts is None:
        return {"side": None, "diff": None, "equal": False}
    if cp == ts:
        return {"side": None, "diff": 0, "equal": True}
    if ts < cp:
        return {"side": "toss", "diff": int(round(cp - ts)), "equal": False}
    return {"side": "coupang", "diff": int(round(ts - cp)), "equal": False}


def post_savings(post: dict) -> dict | None:
    """Biggest price gap across the post's products: {"side": key, "max": int} or None."""
    best = None
    for product in post.get("products") or []:
        info = savings_for_product(product)
        if info["diff"] and info["diff"] > 0:
            if best is None or info["diff"] > best["max"]:
                best = {"side": info["side"], "max": info["diff"]}
    return best


def auto_cover_badges(post: dict) -> list[str]:
    savings = post_savings(post)
    badges: list[str] = []
    if savings:
        badges.append(f"🔥 최대 {fmt_won(savings['max'])} 차")
    badges.append("⚡ 비교 필수")
    return badges


def discount_pct(price, list_price) -> int | None:
    p, lp = to_num(price), to_num(list_price)
    if p is None or lp is None or lp <= p or lp <= 0:
        return None
    return int(round((lp - p) / lp * 100))


def site_header(cfg: dict, active: str | None = None, exact: bool = False) -> str:
    links = []
    for key in cfg.get("categoryOrder", list(cfg["categories"].keys())):
        cat = cfg["categories"][key]
        classes = "is-active" if active == key else ""
        aria = ' aria-current="page"' if (active == key and exact) else ""
        links.append(f'<a href="/{key}/"{f" class=\"{classes}\"" if classes else ""}{aria}>{esc(cat["name"])}</a>')
    about_classes = "nav-about" + (" is-active" if active == "about" else "")
    about_aria = ' aria-current="page"' if active == "about" else ""
    links.append(f'<a href="/about/" class="{about_classes}"{about_aria}>소개</a>')
    return f"""
<nav class="family-nav" aria-label="오예스픽 패밀리 사이트">
  <a href="https://ohyespick.com"><span class="fam-n">오예스픽</span><span class="fam-s">불교굿즈</span></a>
  <a href="https://today.ohyespick.com" aria-current="page"><span class="fam-n">오늘의픽</span><span class="fam-s">쿠팡vs토스</span></a>
  <a href="https://ready.ohyespick.com"><span class="fam-n">비상픽</span><span class="fam-s">72시간대비</span></a>
  <a href="https://safe.ohyespick.com"><span class="fam-n">안심픽</span><span class="fam-s">안전용품</span></a>
  <a href="https://sos.ohyespick.com"><span class="fam-n">SOS픽</span><span class="fam-s">비상용품</span></a>
  <a href="https://power.ohyespick.com"><span class="fam-n">전력픽</span><span class="fam-s">대기전력</span></a>
</nav>
<header class="site-header">
  <div class="container header-inner">
    <a class="brand" href="/" aria-label="{attr(cfg['siteName'])} 홈">
      {brand_mark()}
      <span class="brand-text"><strong>{esc(cfg['siteName'])}</strong><small>{esc(cfg.get('siteNameEn', 'TodayPick'))}</small></span>
    </a>
    <nav class="site-nav" aria-label="주요 메뉴">
      {"".join(links)}
    </nav>
  </div>
</header>"""


def site_footer(cfg: dict) -> str:
    year = now_kst().year
    cat_links = "".join(
        f'<a href="/{key}/">{esc(cfg["categories"][key]["name"])}</a>'
        for key in cfg.get("categoryOrder", list(cfg["categories"].keys()))
    )
    return f"""
<footer class="site-footer">
  <div class="container">
    <div class="footer-grid">
      <div>
        <a class="footer-brand" href="/">{brand_mark()}<strong>{esc(cfg['brandName'])}</strong></a>
        <p class="footer-desc">{esc(cfg['description'])}</p>
        <p class="footer-note">{esc(cfg['disclosureText'])}<br>가격·재고·쿠폰은 실시간으로 변동될 수 있으니 구매 전 판매 페이지에서 최종 조건을 확인하세요.</p>
      </div>
      <nav class="footer-links" aria-label="하단 메뉴">
        {cat_links}
        <a href="/about/">소개</a>
        <a href="/disclosure/">제휴 고지</a>
        <a href="/privacy/">개인정보처리방침</a>
        <a href="/rss.xml">RSS</a>
        <a href="/sitemap.xml">사이트맵</a>
      </nav>
    </div>
    <div class="footer-bottom">
      <span>© {year} {esc(cfg['brandName'])}. All rights reserved.</span>
      <span>쿠팡 파트너스 · 토스쇼핑 쉐어링크 제휴 활동으로 수수료를 받을 수 있습니다.</span>
    </div>
  </div>
</footer>"""


def post_disclosure_top(cfg: dict) -> str:
    """제휴 글 제목 바로 아래 도입부 대가성 고지(1줄).

    토스쇼핑 쉐어링크 고지 기준(sharelink-docs.toss.im/disclosure/disclosure):
    블로그·커뮤니티 글은 제목·도입부 또는 상품 소개 바로 앞에 대가성 문구를 표시해야 하며,
    본문 끝에만 넣으면 안 된다. 하단 고지(post_disclosure_bottom)와 함께 표시한다.
    """
    return f"""
        <p class="post-disclosure-top" role="note" aria-label="제휴 활동 고지">{esc(cfg['disclosureText'])}</p>"""


def post_disclosure_bottom(cfg: dict) -> str:
    """제휴 글 본문 하단 고지 — 작고 얇은 회색 안내(1~2줄, 노란 배경·테두리 없음)."""
    return f"""
      <div class="post-disclosure-bottom" role="note" aria-label="제휴 활동 고지">
        <p>{esc(cfg['disclosureText'])} 가격·재고·쿠폰은 실시간으로 변동될 수 있으니 구매 전 판매 페이지에서 최종 조건을 확인하세요.</p>
      </div>"""


def draft_notice(post: dict) -> str:
    if post.get("status", "draft") == "published":
        return ""
    return """
<div class="draft-notice" role="status">
  <strong>초안(DRAFT) · 아직 공개 전인 샘플 페이지입니다</strong>
  <p>이 페이지는 블로그 템플릿 구조 검증용 초안입니다. 상품명·가격·평점·링크는 모두 예시이며, 본인 개인 계정의 실제 링크와 실제 판매 정보로 교체한 뒤 <code>status</code>를 <code>published</code>로 바꾸면 검색·RSS·사이트맵에 반영됩니다.</p>
</div>"""


def render_breadcrumb(items: list[tuple[str, str | None]]) -> str:
    parts = []
    for label, href in items:
        if href:
            parts.append(f'<li><a href="{attr(href)}">{esc(label)}</a></li>')
        else:
            parts.append(f'<li aria-current="page">{esc(label)}</li>')
    return f'<nav class="breadcrumb" aria-label="현재 위치"><ol>{"".join(parts)}</ol></nav>'


def render_blocks(blocks: list[dict], cfg: dict) -> str:
    out: list[str] = []
    for block in blocks or []:
        kind = block.get("type")
        if kind == "heading":
            level = min(max(int(block.get("level", 2)), 2), 4)
            out.append(f"<h{level}>{render_inline(block.get('text', ''), cfg)}</h{level}>")
        elif kind == "paragraph":
            out.append(f"<p>{render_inline(block.get('text', ''), cfg)}</p>")
        elif kind == "list":
            tag = "ol" if block.get("ordered") else "ul"
            items = "".join(f"<li>{render_inline(item, cfg)}</li>" for item in block.get("items", []))
            out.append(f"<{tag}>{items}</{tag}>")
        elif kind == "callout":
            tone = " tone-disclosure" if block.get("tone") == "disclosure" else ""
            title = f"<h3>{render_inline(block['title'], cfg)}</h3>" if block.get("title") else ""
            if block.get("items"):
                inner = "<ul>" + "".join(f"<li>{render_inline(i, cfg)}</li>" for i in block["items"]) + "</ul>"
            elif block.get("text"):
                inner = f"<p>{render_inline(block['text'], cfg)}</p>"
            else:
                inner = ""
            out.append(f'<div class="callout{tone}">{title}{inner}</div>')
        elif kind == "categories":
            out.append(render_category_grid(cfg, posts_by_cat={}))
    return "\n".join(out)


def render_category_grid(cfg: dict, posts_by_cat: dict[str, int] | None = None) -> str:
    cards = []
    for key in cfg.get("categoryOrder", list(cfg["categories"].keys())):
        cat = cfg["categories"][key]
        count = (posts_by_cat or {}).get(key)
        more = f"글 {count}편 · 보러 가기 →" if count is not None else "보러 가기 →"
        cards.append(
            f'<a class="category-card cat-card-{key}" href="/{key}/">'
            f'<span class="category-icon" aria-hidden="true">{icon_svg(key)}</span>'
            f'<h3>{esc(cat["name"])}</h3>'
            f'<p>{esc(cat["description"])}</p>'
            f'<span class="category-more">{esc(more)}</span>'
            f"</a>"
        )
    return f'<div class="category-grid">{"".join(cards)}</div>'


def render_post_card(post: dict, cfg: dict) -> str:
    cat_key = post["category"]
    cat_name = cfg["categories"][cat_key]["name"]
    published = parse_dt(post.get("publishedAt"))
    badges = f'<span class="cat-badge cat-{cat_key}">{esc(cat_name)}</span>'
    if post.get("status", "draft") != "published":
        badges += '<span class="draft-badge">초안</span>'
    cover = post.get("coverImage")
    if cover:
        cover_badges = post.get("coverBadges") or auto_cover_badges(post)
        punch_html = "".join(f'<span class="thumb-punch">{esc(str(b))}</span>' for b in cover_badges[:2])
        pos = post.get("coverImagePos")
        pos_style = f' style="object-position:{attr(pos)}"' if pos else ""
        thumb_html = f'''
    <div class="post-card-thumb has-cover thumb-{cat_key}">
      <img class="post-card-cover" src="{attr(cover)}" alt="{attr(post.get('coverAlt') or post['title'])}" width="640" height="400" loading="lazy" decoding="async"{pos_style}>
      <span class="thumb-shade" aria-hidden="true"></span>
      <div class="thumb-top">{badges}</div>
      <div class="thumb-punch-row">{punch_html}</div>
    </div>'''
        meta_html = ""
    else:
        thumb_html = f'''
    <div class="post-card-thumb thumb-{cat_key}">
      <span class="thumb-icon" aria-hidden="true">{icon_svg(cat_key)}</span>
      <span class="thumb-label">{esc(cat_name)}<span class="thumb-sub">TODAYPICK</span></span>
    </div>'''
        meta_html = f'<div class="post-card-meta">{badges}</div>'
    return f"""
<article class="post-card">
  <a class="post-card-link" href="/p/{attr(post['slug'])}/">
    {thumb_html}
    <div class="post-card-body">
      {meta_html}
      <h3>{esc(post['title'])}</h3>
      <p>{esc(post['description'])}</p>
      <div class="post-card-foot">
        <time datetime="{attr(fmt_date_iso(published))}">{esc(fmt_date_kr(published))}</time>
        <span>읽기 {reading_minutes(post)}분</span>
      </div>
    </div>
  </a>
</article>"""


def render_summary_box(post: dict, cfg: dict) -> str:
    points = post.get("summaryPoints") or []
    if not points:
        return ""
    items = "".join(f"<li>{render_inline(p, cfg)}</li>" for p in points)
    return (
        '<section class="summary-box" aria-labelledby="summary-title">'
        '<h2 id="summary-title">한눈에 보기</h2>'
        f"<ul>{items}</ul>"
        "</section>"
    )


def render_faq(post: dict, cfg: dict) -> str:
    faqs = post.get("faq") or []
    if not faqs:
        return ""
    items = []
    for idx, faq in enumerate(faqs):
        open_attr = " open" if idx == 0 else ""
        items.append(
            f'<details class="faq-item"{open_attr}>'
            f"<summary><span>{render_inline(faq.get('q', ''), cfg)}</span></summary>"
            f'<div class="faq-answer"><p>{render_inline(faq.get("a", ""), cfg)}</p></div>'
            f"</details>"
        )
    return f"""
<section class="faq-section" id="faq" aria-labelledby="faq-title">
  <h2 id="faq-title">자주 묻는 질문 (FAQ)</h2>
  <div class="faq-list">{"".join(items)}</div>
</section>"""


def discount_text(price, list_price) -> str:
    if price is None or list_price is None:
        return "—"
    try:
        p = float(price)
        lp = float(list_price)
    except (TypeError, ValueError):
        return "—"
    if lp <= p:
        return "—"
    diff = int(round(lp - p))
    pct = int(round((lp - p) / lp * 100))
    return f"{diff:,}원 할인 ({pct}%)"


def render_product_card(product: dict, post: dict, cfg: dict) -> str:
    cp = product.get("coupang") or {}
    ts = product.get("toss") or {}
    cp_num, ts_num = to_num(cp.get("price")), to_num(ts.get("price"))
    is_draft = post.get("status", "draft") != "published"
    basis = "예시 가격 기준" if is_draft else "작성 시점 기준"

    savings = savings_for_product(product)
    cheaper = savings["side"]
    diff = savings["diff"]
    # 채널별 상품(모델·용량·사이즈)이 다를 때: "최저가·더 저렴" 대신 "표시가" 중립 표현으로 표기하고 비교 주의 문구를 붙인다.
    compare_note = str(product.get("compareNote") or "").strip()
    # 서로 다른 모델·용량·사이즈를 비교할 때(compareNote 있음)는 "더 저렴·최저가·승!" 같은 우열 단정 대신
    # "표시가 기준" 중립 표현만 쓴다(실제 결제금액이 확인되지 않은 외부 추적가 비교도 같은 원칙).
    is_cross_model = bool(compare_note)
    winner_label = "표시가 낮음" if is_cross_model else "최저가"
    caveat_html = f'<p class="duel-caveat">{render_inline(compare_note, cfg)}</p>' if compare_note else ""
    if savings["equal"]:
        diff_html = f"<strong>두 채널 판매가 동일</strong> · {basis}"
        punch_html = "동일가 <b>승부!</b>"
    elif cheaper and diff:
        if is_cross_model:
            diff_html = f"<strong>표시 가격 차이 {fmt_won(diff)}</strong> · {basis}"
            punch_html = f"{PLATFORM_SHORT[cheaper]} <b>-{fmt_won(diff)}</b> 차이"
        else:
            diff_html = f"<strong>{PLATFORM_SUBJECT[cheaper]} {fmt_won(diff)} 저렴</strong> · {basis}"
            punch_html = f"{PLATFORM_SHORT[cheaper]} <b>-{fmt_won(diff)}</b> 승!"
    else:
        diff_html = "판매가·배송비는 구매 전 판매 페이지에서 확인하세요."
        punch_html = "⚡ 비교 필수"

    max_price = max([v for v in (cp_num, ts_num) if v is not None], default=None)

    def bar_pct(num) -> int:
        if num is None or not max_price:
            return 0
        return max(8, int(round(num / max_price * 100)))

    def price_cell(side: dict, is_best: bool) -> str:
        if side.get("price") is None:
            note = str(side.get("priceNote") or "").strip()
            if note:
                return f'<span class="muted">{esc(note)}</span>'
            return "—"
        best = f'<span class="best-flag">{winner_label}</span>' if is_best else ""
        was = ""
        lp = to_num(side.get("listPrice"))
        p = to_num(side.get("price"))
        if lp is not None and p is not None and lp > p:
            was = f'<span class="price-was">정가 {fmt_won(side["listPrice"])}</span>'
        return f'<span class="price-now">{fmt_won(side["price"])}{best}</span>{was}'

    def action_cell(side: dict, platform: str) -> str:
        url = side.get("url")
        if not url:
            return '<span class="muted">링크 준비 중</span>'
        if platform == "coupang":
            return anchor(url, "쿠팡에서 보기", "btn btn-coupang btn-sm")
        return anchor(url, "토스에서 보기", "btn btn-toss btn-sm")

    def duel_card(key: str, side: dict) -> str:
        num = to_num(side.get("price"))
        is_winner = cheaper == key
        is_fast = is_fast_shipping(side)
        chips = []
        if is_winner:
            win_icon = "" if is_cross_model else "🏆 "
            chips.append(f'<span class="chip chip-win">{win_icon}{winner_label}</span>')
        if is_fast:
            chips.append('<span class="chip chip-fast">⚡ 내일 도착</span>')
        chip_html = f'<span class="duel-chips">{"".join(chips)}</span>' if chips else ""
        plat_cls = "platform-coupang" if key == "coupang" else "platform-toss"
        if num is None:
            note = str(side.get("priceNote") or "").strip()
            if note:
                price_html = f'<strong class="duel-none duel-note">{esc(note)}</strong>'
            else:
                price_html = '<strong class="duel-none">—</strong>'
        else:
            lp = to_num(side.get("listPrice"))
            was = f"<s>{fmt_won(side['listPrice'])}</s>" if (lp is not None and lp > num) else ""
            pct = discount_pct(side.get("price"), side.get("listPrice"))
            off = f'<span class="duel-off">-{pct}%</span>' if pct else ""
            price_html = f'<strong>{fmt_won(side["price"])}</strong>{was}{off}'
        side_price_note = str(side.get("priceNote") or "").strip()
        footnote_html = (
            f'<p class="duel-footnote">{render_inline(side_price_note, cfg)}</p>'
            if (num is not None and side_price_note) else ""
        )
        width = bar_pct(num)
        bar_label = (
            f'{PLATFORM_SHORT[key]} {fmt_won(side["price"])} · 가격 비교 막대 {width}%'
            if num is not None else f"{PLATFORM_SHORT[key]} 가격 미확인"
        )
        side_name = str(side.get("name") or "").strip()
        side_name_html = f'<p class="duel-product">{esc(side_name)}</p>' if side_name else ""
        return f"""
      <div class="duel-card{' is-winner' if is_winner else ''}">
        <div class="duel-top"><span class="duel-platform {plat_cls}">{PLATFORM_FULL[key]}</span>{chip_html}</div>
        {side_name_html}
        <div class="duel-price">{price_html}</div>
        {footnote_html}
        <div class="duel-bar" role="img" aria-label="{attr(bar_label)}"><span style="width:{width}%"></span></div>
        <dl class="duel-meta">
          <div><dt>배송</dt><dd>{render_inline(side.get('shipping', '판매 페이지 확인'), cfg)}</dd></div>
          <div><dt>평점</dt><dd>{render_inline(side.get('rating', '—'), cfg)}</dd></div>
        </dl>
        <div class="duel-action">{action_cell(side, key)}</div>
      </div>"""

    cp_link_url = cp.get("url", "")
    ts_link_url = ts.get("url", "")
    cp_placeholder = is_placeholder_url(cp_link_url)
    ts_placeholder = is_placeholder_url(ts_link_url)

    dismiss = ""
    if cp_placeholder and ts_placeholder:
        dismiss = '<p class="image-note"><strong>초안 안내:</strong> 두 구매 버튼은 자리표시자(PLACEHOLDER) 링크입니다. 실제 발행 전 본인 개인 계정 링크로 교체하세요.</p>'

    badge_text = product.get("badge", "오늘의 픽")
    rank_raw = product.get("rank")
    rank_label = f"PICK {int(rank_raw):02d}" if isinstance(rank_raw, int) or (isinstance(rank_raw, str) and rank_raw.isdigit()) else ""
    top_chips = []
    if product.get("category"):
        top_chips.append(f'<span class="hero-chip hero-chip-cat">{esc(product["category"])}</span>')
    if badge_text:
        top_chips.append(f'<span class="hero-chip hero-chip-hot">{esc(badge_text)}</span>')
    if rank_label:
        top_chips.append(f'<span class="hero-chip hero-chip-rank">{esc(rank_label)}</span>')

    name_html = f"<h3>{esc(product.get('name', '상품 이름'))}</h3>"
    image_src = product.get("image")
    image_is_text_card = bool(image_src) and str(image_src).split("?")[0].lower().endswith(".svg")
    if image_src:
        pos = product.get("imagePos")
        pos_style = f' style="object-position:{attr(pos)}"' if pos else ""
        if image_is_text_card:
            # 자체 제작 SVG 텍스트 카드(제목·가격이 이미 이미지 안에 있음): 오버레이 제목·칩을 덮지 않고 카드 그대로 보여준다.
            hero_html = f"""
  <div class="product-hero text-card">
    <img class="product-hero-img" src="{attr(image_src)}" alt="{attr(product.get('imageAlt') or product.get('name', '상품 이미지'))}" width="1200" height="750" loading="lazy" decoding="async"{pos_style}>
    <h3 class="sr-only">{esc(product.get('name', '상품 이름'))}</h3>
  </div>"""
        else:
            hero_html = f"""
  <div class="product-hero">
    <img class="product-hero-img" src="{attr(image_src)}" alt="{attr(product.get('imageAlt') or product.get('name', '상품 이미지'))}" width="1200" height="750" loading="lazy" decoding="async"{pos_style}>
    <div class="product-hero-top">{''.join(top_chips)}</div>
    <div class="product-hero-bottom">
      {name_html}
      <p class="price-diff">{diff_html}</p>
    </div>
    <span class="punch-badge">{punch_html}</span>
  </div>"""
    else:
        hero_html = f"""
  <div class="product-hero no-image">
    <div class="product-hero-top">{''.join(top_chips)}</div>
    <div class="product-hero-bottom">
      {name_html}
      <p class="price-diff">{diff_html}</p>
    </div>
    <span class="punch-badge">{punch_html}</span>
  </div>"""

    feature_items = product.get("featureHighlights") or []
    if feature_items:
        tiles = []
        for item in feature_items[:3]:
            tiles.append(
                '<div class="feature-tile">'
                f'<span class="feature-icon" aria-hidden="true">{feature_icon(item.get("icon", ""))}</span>'
                f'<strong class="feature-value">{render_inline(item.get("value", ""), cfg)}</strong>'
                f'<span class="feature-punch">{render_inline(item.get("punch", ""), cfg)}</span>'
                "</div>"
            )
        features_html = f'<div class="feature-tiles">{"".join(tiles)}</div>'
    else:
        features_html = ""

    reasons = [x for x in (product.get("buyReasons") or []) if x]
    if reasons:
        reason_items = "".join(f"<li>{render_inline(x, cfg)}</li>" for x in reasons[:4])
        reasons_html = (
            '<section class="buy-reasons" aria-label="구매 이유">'
            f'<h4>🔥 {render_inline(product.get("buyReasonsTitle") or "왜 지금 사야 하나", cfg)}</h4>'
            f"<ul>{reason_items}</ul>"
            "</section>"
        )
    else:
        reasons_html = ""

    pros = "".join(f"<li>{render_inline(x, cfg)}</li>" for x in product.get("pros", []))
    cons = "".join(f"<li>{render_inline(x, cfg)}</li>" for x in product.get("cons", []))
    recommend = render_inline(product.get("recommendedFor", ""), cfg) or "—"
    skip_for = render_inline(product.get("skipFor", ""), cfg)

    source = product.get("imageSource", "unspecified")
    guide_comment = (
        "<!-- [상품 이미지 가이드 · 체크] 토스쇼핑 상품 원본 이미지는 크롭·합성·편집 금지. "
        "썸네일은 원본 그대로 사용하거나 자체 제작 비교 카드·텍스트 UI만 사용하세요. "
        f"imageSource={source} -->"
    )
    image_note = product.get("imageNote") or "상품 이미지는 각 판매처의 이미지 가이드를 따릅니다. 토스쇼핑 원본 이미지는 크롭·합성·편집하지 않습니다."

    return f"""
{guide_comment}
<article class="product-card" id="product-{attr(product.get('id') or product.get('rank', 'pick'))}">
  {hero_html}
  <div class="product-body">
    {features_html}
    <section class="price-duel" aria-label="{attr(product.get('name', '상품'))} 쿠팡·토스 가격 비교">
      {duel_card('coupang', cp)}
      {duel_card('toss', ts)}
      {caveat_html}
    </section>
    {reasons_html}
    <div class="fit-grid">
      <div class="fit-box fit-yes">
        <h4>✅ 딱 이런 분만!</h4>
        <p class="fit-lead">{recommend}</p>
        <ul>{pros or '<li>—</li>'}</ul>
      </div>
      <div class="fit-box fit-no">
        <h4>❌ 이런 분은 패스!</h4>
        {f'<p class="fit-lead">{skip_for}</p>' if skip_for else ''}
        <ul>{cons or '<li>—</li>'}</ul>
      </div>
    </div>
    <details class="spec-details">
      <summary><span>가격·배송·혜택 전체 비교표 펼쳐보기</span></summary>
      <div class="spec-body">
        <div class="compare-table-wrap">
          <table class="compare-table">
            <caption class="sr-only">{esc(product.get('name', ''))} 쿠팡 파트너스와 토스쇼핑 쉐어링크 가격 비교표</caption>
            <thead>
              <tr>
                <th scope="col">구분</th>
                <th scope="col">쿠팡 파트너스</th>
                <th scope="col">토스쇼핑 쉐어링크</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">판매가</th>
                <td>{price_cell(cp, cheaper == 'coupang')}</td>
                <td>{price_cell(ts, cheaper == 'toss')}</td>
              </tr>
              <tr>
                <th scope="row">할인</th>
                <td>{esc(discount_text(cp.get('price'), cp.get('listPrice')))}</td>
                <td>{esc(discount_text(ts.get('price'), ts.get('listPrice')))}</td>
              </tr>
              <tr>
                <th scope="row">배송</th>
                <td>{render_inline(cp.get('shipping', '판매 페이지 확인'), cfg)}</td>
                <td>{render_inline(ts.get('shipping', '판매 페이지 확인'), cfg)}</td>
              </tr>
              <tr>
                <th scope="row">평점</th>
                <td>{render_inline(cp.get('rating', '—'), cfg)}</td>
                <td>{render_inline(ts.get('rating', '—'), cfg)}</td>
              </tr>
              <tr>
                <th scope="row">혜택</th>
                <td>{render_inline(cp.get('benefit', '—'), cfg)}</td>
                <td>{render_inline(ts.get('benefit', '—'), cfg)}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </details>
    <p class="image-note">이미지: {render_inline(image_note, cfg)}</p>
    {dismiss}
  </div>
</article>"""

def render_compare_section(post: dict, cfg: dict) -> str:
    products = post.get("products") or []
    if not products:
        return ""
    cards = "\n".join(render_product_card(p, post, cfg) for p in products)
    title = post.get("compareTitle") or "쿠팡 vs 토스, 누가 더 싼가?"
    lead = post.get("compareLead") or "가격·배송·혜택은 작성 시점 기준이며 실시간으로 달라질 수 있습니다. 구매 전 판매 페이지에서 최종 가격과 조건을 확인하세요."
    return f"""
<section class="compare-section" id="compare" aria-labelledby="compare-title">
  <h2 id="compare-title">{render_inline(title, cfg)}</h2>
  <p class="compare-lead">{render_inline(lead, cfg)}</p>
  {cards}
</section>"""


# ---------------------------------------------------------------------------
# JSON-LD schemas
# ---------------------------------------------------------------------------

def website_schema(cfg: dict) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "@id": cfg["siteUrl"] + "/#website",
        "name": cfg["siteName"],
        "alternateName": cfg.get("siteNameEn", ""),
        "url": cfg["siteUrl"] + "/",
        "description": cfg["description"],
        "inLanguage": "ko-KR",
        "publisher": {
            "@type": "Organization",
            "name": cfg["brandName"],
            "url": cfg["siteUrl"] + "/",
        },
    }


def itemlist_schema(cfg: dict, name: str, posts: list[dict]) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": name,
        "numberOfItems": len(posts),
        "itemListOrder": "https://schema.org/ItemListOrderDescending",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": idx + 1,
                "url": full_url(cfg, f"/p/{post['slug']}/"),
                "name": post["title"],
            }
            for idx, post in enumerate(posts)
        ],
    }


def breadcrumb_schema(cfg: dict, items: list[tuple[str, str]]) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": idx + 1,
                "name": name,
                "item": url,
            }
            for idx, (name, url) in enumerate(items)
        ],
    }


def article_schema(post: dict, cfg: dict, word_count: int | None = None) -> dict:
    url = full_url(cfg, f"/p/{post['slug']}/")
    published = parse_dt(post.get("publishedAt"))
    updated = parse_dt(post.get("updatedAt") or post.get("publishedAt"))
    image_path = post.get("ogImage") or post.get("coverImage") or cfg.get("ogImage", "/assets/img/og-default.png")
    image_url = image_path if image_path.startswith("http") else cfg["siteUrl"] + image_path
    schema = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": post["title"],
        "description": post["description"],
        "url": url,
        "mainEntityOfPage": {"@type": "WebPage", "@id": url},
        "datePublished": fmt_date_iso(published),
        "dateModified": fmt_date_iso(updated),
        "inLanguage": "ko-KR",
        "articleSection": cfg["categories"][post["category"]]["name"],
        "keywords": ", ".join(post.get("tags", [])),
        "author": {"@type": "Organization", "name": cfg.get("author", cfg["siteName"])},
        "publisher": {
            "@type": "Organization",
            "name": cfg["brandName"],
            "url": cfg["siteUrl"] + "/",
        },
        "image": [image_url],
        "isAccessibleForFree": True,
        "timeRequired": f"PT{reading_minutes(post)}M",
    }
    if word_count:
        schema["wordCount"] = int(word_count)
    return schema


def faq_schema(post: dict) -> dict | None:
    faqs = post.get("faq") or []
    if not faqs:
        return None
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": re.sub(r"<[^>]+>", "", faq.get("q", "")),
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": re.sub(r"<[^>]+>", "", faq.get("a", "")),
                },
            }
            for faq in faqs
        ],
    }


def product_itemlist_schema(post: dict) -> dict | None:
    products = post.get("products") or []
    if not products:
        return None
    return {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": f"{post['title']} — 비교 상품",
        "numberOfItems": len(products),
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": idx + 1,
                "name": p.get("name", ""),
            }
            for idx, p in enumerate(products)
        ],
    }


# ---------------------------------------------------------------------------
# Page shell
# ---------------------------------------------------------------------------

def jsonld_script(schema: dict) -> str:
    payload = json.dumps(schema, ensure_ascii=False).replace("</", "<\\/")
    return f'<script type="application/ld+json">{payload}</script>'


VISIT_ENDPOINT = "/api/visit"


def visitor_badge_html() -> str:
    """홈 히어로의 금일 입장 카운터 배지. 숫자는 assets/app.js가 /api/visit에서 받아 채운다(실패 시 숨김)."""
    return f"""
        <div class="visitor-badge" data-visit-badge data-visit-endpoint="{attr(VISIT_ENDPOINT)}" role="status" aria-live="polite" hidden>
          <span class="visitor-badge-dot" aria-hidden="true"></span>
          <span class="visitor-badge-item">오늘 입장 <strong data-visit-today>–</strong>명</span>
          <span class="visitor-badge-sep" aria-hidden="true">·</span>
          <span class="visitor-badge-item">누적 <strong data-visit-total>–</strong>명</span>
        </div>"""


CLOUDFLARE_BEACON_SRC = "https://static.cloudflareinsights.com/beacon.min.js"
CLOUDFLARE_BEACON_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")


def cloudflare_analytics_snippet(cfg: dict) -> str:
    """Cloudflare Web Analytics 비콘 스니펫. 토큰이 비어 있거나 형식이 틀리면 빈 문자열."""
    token = str(cfg.get("cloudflareWebAnalyticsToken") or "").strip()
    if not token or not CLOUDFLARE_BEACON_TOKEN_RE.match(token):
        return ""
    beacon_config = '{"token": "' + token + '"}'
    return (
        "<!-- Cloudflare Web Analytics -->"
        f"<script type='module' src='{CLOUDFLARE_BEACON_SRC}' data-cf-beacon='{beacon_config}'></script>"
        "<!-- End Cloudflare Web Analytics -->"
    )


def render_page(
    cfg: dict,
    *,
    path: str,
    title: str,
    description: str,
    main_html: str,
    active: str | None = None,
    active_exact: bool = False,
    page_type: str = "website",
    robots: str | None = None,
    canonical: bool = True,
    published_time: str | None = None,
    modified_time: str | None = None,
    image: str | None = None,
    schemas: list[dict] | None = None,
) -> str:
    canonical_url = full_url(cfg, path)
    image_path = image or cfg.get("ogImage", "/assets/img/og-default.png")
    image_url = image_path if image_path.startswith("http") else cfg["siteUrl"] + image_path
    robots_value = robots or cfg.get("defaultRobots", "index, follow")
    schemas = schemas or []
    all_schemas = [website_schema(cfg)] + [s for s in schemas if s]

    head_parts = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(title)}</title>",
        f'<meta name="description" content="{attr(description)}">',
        f'<meta name="robots" content="{attr(robots_value)}">',
        f'<meta name="theme-color" content="#ff5a2c">',
        f'<meta name="author" content="{attr(cfg.get("author", cfg["siteName"]))}">',
        f'<meta property="og:locale" content="{attr(cfg.get("locale", "ko_KR"))}">',
        f'<meta property="og:site_name" content="{attr(cfg["brandName"])}">',
        f'<meta property="og:type" content="{attr(page_type)}">',
        f'<meta property="og:title" content="{attr(title)}">',
        f'<meta property="og:description" content="{attr(description)}">',
        f'<meta property="og:url" content="{attr(canonical_url)}">',
        f'<meta property="og:image" content="{attr(image_url)}">',
        f'<meta property="og:image:width" content="{attr(cfg.get("ogImageWidth", 1200))}">',
        f'<meta property="og:image:height" content="{attr(cfg.get("ogImageHeight", 630))}">',
        f'<meta property="og:image:alt" content="{attr(cfg["brandName"])} 대표 이미지">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{attr(title)}">',
        f'<meta name="twitter:description" content="{attr(description)}">',
        f'<meta name="twitter:image" content="{attr(image_url)}">',
    ]
    for verification_name, verification_key in (
        ("google-site-verification", "googleSiteVerification"),
        ("naver-site-verification", "naverSiteVerification"),
    ):
        verification_value = str(cfg.get(verification_key) or "").strip()
        if verification_value:
            head_parts.append(f'<meta name="{verification_name}" content="{attr(verification_value)}">')
    # 같은 계정의 추가 Google Search Console 속성(예: today.ohyespick.com URL 접두어)을 위한 보조 소유확인 토큰
    for extra_google_token in cfg.get("googleSiteVerificationExtra") or []:
        extra_google_token = str(extra_google_token or "").strip()
        if extra_google_token:
            head_parts.append(f'<meta name="google-site-verification" content="{attr(extra_google_token)}">')
    # 새 사이트 속성 등록용 추가 네이버 서치어드바이저 소유확인 토큰(기존 naverSiteVerification 태그는 그대로 유지)
    for extra_naver_token in cfg.get("naverSiteVerificationExtra") or []:
        extra_naver_token = str(extra_naver_token or "").strip()
        if extra_naver_token:
            head_parts.append(f'<meta name="naver-site-verification" content="{attr(extra_naver_token)}">')
    if canonical:
        head_parts.append(f'<link rel="canonical" href="{attr(canonical_url)}">')
    if page_type == "article":
        if published_time:
            head_parts.append(f'<meta property="article:published_time" content="{attr(published_time)}">')
        if modified_time:
            head_parts.append(f'<meta property="article:modified_time" content="{attr(modified_time)}">')
    head_parts.extend([
        '<link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">',
        f'<link rel="stylesheet" href="/assets/style.css?v={asset_version("/assets/style.css")}">',
        '<link rel="alternate" type="application/rss+xml" title="오늘의픽 RSS" href="/rss.xml">',
        '<link rel="alternate" type="application/feed+json" title="오늘의픽 JSON Feed" href="/feed.json">',
    ])
    head_parts.extend(jsonld_script(s) for s in all_schemas)

    tail_parts = [f'<script src="/assets/app.js?v={asset_version("/assets/app.js")}" defer></script>']
    analytics_snippet = cloudflare_analytics_snippet(cfg)
    if analytics_snippet:
        tail_parts.append(analytics_snippet)
    body_tail = chr(10).join(tail_parts)

    doc = f"""<!DOCTYPE html>
<html lang="{attr(cfg.get('lang', 'ko'))}">
<head>
{chr(10).join(head_parts)}
</head>
<body>
<a class="skip-link" href="#main">본문으로 바로가기</a>
{site_header(cfg, active=active, exact=active_exact)}
{main_html}
{site_footer(cfg)}
{body_tail}
</body>
</html>
"""
    return bust_image_cache(doc)


# ---------------------------------------------------------------------------
# Page builders
# ---------------------------------------------------------------------------

def sort_posts(posts: list[dict]) -> list[dict]:
    return sorted(posts, key=lambda p: (parse_dt(p.get("publishedAt")), p.get("slug", "")), reverse=True)


def hero_image_of(post: dict | None) -> str | None:
    """홈 히어로에 쓸 이미지 — 글 전용 heroImage → 대표 커버 coverImage 순서."""
    if not post:
        return None
    return post.get("heroImage") or post.get("coverImage")


def pick_featured(posts: list[dict]) -> dict | None:
    """홈 히어로 featured 글 선택. published 글을 draft보다 항상 우선한다.

    같은 상태 안에서는 히어로 이미지(heroImage/coverImage)가 있는 글을 먼저 고른다.
    """
    ordered = sort_posts(posts)
    pools = (
        [p for p in ordered if p.get("status") == "published"],
        [p for p in ordered if p.get("status") != "published"],
    )
    for pool in pools:
        if not pool:
            continue
        with_image = next((p for p in pool if hero_image_of(p)), None)
        return with_image or pool[0]
    return None


def render_home_hero(cfg: dict, featured: dict | None) -> str:
    cover = hero_image_of(featured)
    if featured and cover:
        headline = featured.get("heroHeadline") or featured["title"]
        badges = featured.get("heroBadges") or featured.get("coverBadges") or auto_cover_badges(featured)
        badge_html = "".join(f"<span>{esc(str(b))}</span>" for b in badges[:3])
        savings = post_savings(featured)
        is_draft = featured.get("status", "draft") != "published"
        strip_label = featured.get("heroStripLabel") or "오늘의 가격차"
        if featured.get("heroStrip"):
            strip_main = str(featured["heroStrip"])
        elif savings:
            strip_main = f"{PLATFORM_SUBJECT[savings['side']]} 최대 {fmt_won(savings['max'])} 차이"
        else:
            strip_main = "같은 상품, 쿠팡 vs 토스 나란히 비교"
        note = featured.get("heroStripNote") or ("예시 가격 기준" if is_draft else "작성 시점 기준")
        pos = featured.get("heroImagePos") or featured.get("coverImagePos")
        pos_style = f' style="object-position:{attr(pos)}"' if pos else ""
        hero_alt = featured.get("heroImageAlt") or featured.get("coverAlt") or featured["title"]
        cat_key = featured["category"]
        cat_name = cfg["categories"][cat_key]["name"]
        slug = attr(featured["slug"])
        return f"""
  <section class="hero hero-featured">
    <div class="container hero-grid">
      <div class="hero-copy">
        <p class="eyebrow">DAILY PICK · 오늘의 핫딜 비교</p>
        <h1>{render_inline(headline, cfg)}</h1>
        <p class="lead">{esc(featured['description'])}</p>
        <div class="hero-actions">
          <a class="btn btn-primary btn-lg" href="/p/{slug}/">가격 비교 바로 보기 →</a>
          <a class="btn btn-ghost" href="/{attr(cat_key)}/">{esc(cat_name)} 전체</a>
        </div>
        <ul class="hero-points">
          <li>쿠팡 파트너스 × 토스쇼핑 쉐어링크 판매가 나란히 비교</li>
          <li>특징·구매 이유·사면 안 되는 사람까지 상품 카드 한 장에</li>
          <li>제휴 글 제목 아래 도입부·본문 하단에 대가성 문구 고지</li>
        </ul>{visitor_badge_html()}
      </div>
      <div class="hero-visual">
        <a class="hero-cover" href="/p/{slug}/" aria-label="{attr(featured['title'])} 가격 비교 보기">
          <img src="{attr(cover)}" alt="{attr(hero_alt)}" width="864" height="1152" fetchpriority="high" decoding="async"{pos_style}>
          <span class="hero-cover-badges">{badge_html}</span>
          <span class="hero-cover-strip">
            <small>{esc(strip_label)}</small>
            <strong>{esc(strip_main)}</strong>
            <em>{esc(note)} · {esc(cfg['siteName'])} {'AI 생성 컨셉 이미지' if featured.get('coverAiGenerated') else '자체 제작 이미지'}</em>
          </span>
        </a>
      </div>
    </div>
  </section>"""
    if featured:
        # 이미지 없는 featured 글: 카드형 히어로 — 좌측 카피 + 우측에 대표 글 카드를 그대로 렌더해 글 페이지로 연결
        headline = featured.get("heroHeadline") or featured["title"]
        cat_key = featured["category"]
        cat_name = cfg["categories"][cat_key]["name"]
        slug = attr(featured["slug"])
        return f"""
  <section class="hero hero-featured hero-cardmode">
    <div class="container hero-grid">
      <div class="hero-copy">
        <p class="eyebrow">DAILY PICK · 오늘의 핫딜 비교</p>
        <h1>{render_inline(headline, cfg)}</h1>
        <p class="lead">{esc(featured['description'])}</p>
        <div class="hero-actions">
          <a class="btn btn-primary btn-lg" href="/p/{slug}/">가격 비교 바로 보기 →</a>
          <a class="btn btn-ghost" href="/{attr(cat_key)}/">{esc(cat_name)} 전체</a>
        </div>
        <ul class="hero-points">
          <li>쿠팡 파트너스 × 토스쇼핑 쉐어링크 판매가 나란히 비교</li>
          <li>특징·구매 이유·사면 안 되는 사람까지 상품 카드 한 장에</li>
          <li>제휴 글 제목 아래 도입부·본문 하단에 대가성 문구 고지</li>
        </ul>{visitor_badge_html()}
      </div>
      <div class="hero-visual hero-visual-card">
        {render_post_card(featured, cfg)}
      </div>
    </div>
  </section>"""
    return f"""
  <section class="hero">
    <div class="container hero-grid">
      <div class="hero-copy">
        <p class="eyebrow">DAILY PICK · 매일 아침 업데이트</p>
        <h1>오늘 사기 좋은 것만,<br><span class="highlight">{esc(cfg['siteName'])}</span></h1>
        <p class="lead">{esc(cfg['tagline'])}</p>
        <div class="hero-actions">
          <a class="btn btn-primary" href="/deals/">오늘만 특가 보기</a>
          <a class="btn btn-ghost" href="/about/">오늘의픽 소개</a>
        </div>
        <ul class="hero-points">
          <li>쿠팡 파트너스 × 토스쇼핑 쉐어링크 판매가 나란히 비교</li>
          <li>장점·단점·추천 대상까지 한눈에 정리</li>
          <li>제휴 글 제목 아래 도입부·본문 하단에 대가성 문구 고지</li>
        </ul>{visitor_badge_html()}
      </div>
      <div class="hero-card" aria-hidden="true">
        <div class="hero-card-top"><span>TODAY'S PICK</span><em>예시</em></div>
        <h3>같은 상품, 쿠팡 vs 토스</h3>
        <div class="mock-row"><span><small>쿠팡 파트너스</small>로켓배송</span><span class="mock-price">39,900원</span></div>
        <div class="mock-row is-winner"><span><small>토스쇼핑 쉐어링크</small>무료배송</span><span class="mock-price">36,900원</span></div>
        <p class="hero-card-foot">※ 예시 가격입니다. 실제 글에서는 작성 시점의 판매가와 혜택을 나란히 비교합니다.</p>
      </div>
    </div>
  </section>"""


def build_home(cfg: dict, posts: list[dict]) -> str:
    ordered = sort_posts(posts)
    counts = Counter(p["category"] for p in posts)
    cards = "\n".join(render_post_card(p, cfg) for p in ordered)
    featured = pick_featured(posts)
    latest = f'<div class="post-grid">{cards}</div>' if cards else (
        '<div class="empty-state"><h3>곧 첫 픽이 올라옵니다</h3>'
        '<p>content/posts/ 에 첫 글을 올리고 status를 published로 바꾸면 이곳에 나타납니다.</p>'
        '<a class="btn btn-primary" href="/about/">오늘의픽 소개 보기</a></div>'
    )
    main = f"""
<main id="main">
{render_home_hero(cfg, featured)}

  <section class="section" aria-labelledby="category-title">
    <div class="container">
      <div class="section-head">
        <div>
          <p class="eyebrow">CATEGORIES</p>
          <h2 id="category-title">오늘의 4가지 픽</h2>
          <p>상황과 시기에 맞는 카테고리로 바로 들어가세요.</p>
        </div>
      </div>
      {render_category_grid(cfg, posts_by_cat=counts)}
    </div>
  </section>

  <section class="section" aria-labelledby="latest-title">
    <div class="container">
      <div class="section-head">
        <div>
          <p class="eyebrow">LATEST</p>
          <h2 id="latest-title">최신 픽</h2>
          <p>매일 아침 새 픽이 올라옵니다.</p>
        </div>
        <a class="section-link" href="/rss.xml">RSS로 구독하기 →</a>
      </div>
      {latest}
    </div>
  </section>

  <section class="section" aria-labelledby="trust-title">
    <div class="container">
      <div class="section-head">
        <div>
          <p class="eyebrow">HOW WE PICK</p>
          <h2 id="trust-title">오늘의픽이 고르는 방식</h2>
        </div>
      </div>
      <div class="trust-grid">
        <div class="trust-item"><span aria-hidden="true">⚖️</span><h3>쿠팡 vs 토스 나란히 비교</h3><p>같은 상품의 판매가·배송·혜택·장단점을 한 표에서 비교하고, 추천 대상을 좁혀 씁니다.</p></div>
        <div class="trust-item"><span aria-hidden="true">📌</span><h3>대가성 문구 도입부·하단 고지</h3><p>모든 제휴 글의 제목 바로 아래 도입부와 본문 하단에 수수료 제공 사실을 안내하고, 제휴 링크에는 sponsored 속성을 붙입니다.</p></div>
        <div class="trust-item"><span aria-hidden="true">🖼️</span><h3>이미지 원본 편집 금지</h3><p>토스쇼핑 상품 이미지는 크롭·합성·편집하지 않고, 원본 그대로 또는 자체 제작 비교 카드·텍스트 UI만 씁니다.</p></div>
      </div>
      <p class="site-disclosure-note">{esc(cfg['disclosureText'])} 가격·재고·쿠폰은 실시간으로 변동될 수 있으니 구매 전 판매 페이지에서 최종 조건을 확인하세요.</p>
    </div>
  </section>
</main>"""
    schemas = [itemlist_schema(cfg, f"{cfg['siteName']} 최신 픽", ordered)]
    return render_page(
        cfg,
        path="/",
        title=f"{cfg['brandName']} — {cfg['tagline']}",
        description=cfg["description"],
        main_html=main,
        active=None,
        schemas=schemas,
    )


def build_category(cfg: dict, cat_key: str, posts: list[dict]) -> str:
    cat = cfg["categories"][cat_key]
    cat_posts = sort_posts([p for p in posts if p["category"] == cat_key])
    draft_count = sum(1 for p in cat_posts if p.get("status", "draft") != "published")
    count_text = f"총 {len(cat_posts)}편" + (f" · 초안 {draft_count}편 포함" if draft_count else "")
    cards = "\n".join(render_post_card(p, cfg) for p in cat_posts)
    if cards:
        content_html = f'<div class="post-grid">{cards}</div>'
    else:
        content_html = (
            '<div class="empty-state"><h3>아직 이 카테고리의 픽이 없습니다</h3>'
            '<p>첫 글을 올리면 이곳에 나타납니다. 다른 카테고리의 픽도 함께 둘러보세요.</p>'
            '<a class="btn btn-primary" href="/">홈으로 가기</a></div>'
        )
    main = f"""
<main id="main">
  <div class="container">
    {render_breadcrumb([("홈", "/"), (cat["name"], None)])}
    <header class="page-hero">
      <div class="page-hero-inner cat-card-{cat_key}">
        <span class="category-icon" aria-hidden="true">{icon_svg(cat_key)}</span>
        <div>
          <h1>{esc(cat["name"])}</h1>
          <p>{esc(cat["description"])}</p>
          <span class="page-count">{esc(count_text)}</span>
        </div>
      </div>
    </header>
    <section class="section" aria-label="{attr(cat['name'])} 글 목록">
      {content_html}
      <p class="site-disclosure-note">{esc(cfg['disclosureText'])}</p>
    </section>
  </div>
</main>"""
    schemas = [itemlist_schema(cfg, f"{cfg['siteName']} — {cat['name']}", cat_posts)]
    return render_page(
        cfg,
        path=f"/{cat_key}/",
        title=f"{cat['name']} | {cfg['brandName']}",
        description=cat["description"],
        main_html=main,
        active=cat_key,
        active_exact=True,
        schemas=schemas,
    )


def build_post(cfg: dict, post: dict, all_posts: list[dict]) -> str:
    cat_key = post["category"]
    cat = cfg["categories"][cat_key]
    slug = post["slug"]
    path = f"/p/{slug}/"
    canonical_url = full_url(cfg, path)
    published = parse_dt(post.get("publishedAt"))
    updated = parse_dt(post.get("updatedAt") or post.get("publishedAt"))
    is_draft = post.get("status", "draft") != "published"
    is_affiliate = bool(post.get("affiliate", False))

    badges = f'<a class="cat-badge cat-{cat_key}" href="/{cat_key}/">{esc(cat["name"])}</a>'
    if is_draft:
        badges += '<span class="draft-badge">초안(DRAFT)</span>'

    meta_parts = [
        f'<span>{esc(cfg.get("author", cfg["siteName"]))}</span>',
        '<span class="dot" aria-hidden="true"></span>',
        f'<span>발행 <time datetime="{attr(fmt_date_iso(published))}">{esc(fmt_date_kr(published))}</time></span>',
    ]
    if updated.date() != published.date():
        meta_parts.extend([
            '<span class="dot" aria-hidden="true"></span>',
            f'<span>수정 <time datetime="{attr(fmt_date_iso(updated))}">{esc(fmt_date_kr(updated))}</time></span>',
        ])
    meta_parts.extend([
        '<span class="dot" aria-hidden="true"></span>',
        f'<span>읽기 {reading_minutes(post)}분</span>',
        '<span class="dot" aria-hidden="true"></span>',
        f'<button class="copy-link" type="button" data-copy-url="{attr(canonical_url)}">링크 복사</button>',
        '<span id="copy-status" class="sr-only" aria-live="polite"></span>',
    ])

    intro_html = "".join(f"<p>{render_inline(p, cfg)}</p>" for p in (post.get("intro") or []))
    sections_html = render_blocks(post.get("sections") or [], cfg)
    faq_html = render_faq(post, cfg)
    summary_html = render_summary_box(post, cfg)
    compare_html = render_compare_section(post, cfg)

    # Related posts: same category first, then newest others (max 3)
    peers = [p for p in sort_posts(all_posts) if p["slug"] != slug]
    related = [p for p in peers if p["category"] == cat_key][:3]
    if len(related) < 3:
        seen = {p["slug"] for p in related}
        for p in peers:
            if len(related) >= 3:
                break
            if p["slug"] not in seen:
                related.append(p)
                seen.add(p["slug"])
    related_html = ""
    if related:
        related_html = f"""
<section class="related-section" aria-labelledby="related-title">
  <h2 id="related-title">함께 보면 좋은 픽</h2>
  <div class="post-grid">{"".join(render_post_card(p, cfg) for p in related)}</div>
</section>"""

    top_disclosure_html = post_disclosure_top(cfg) if is_affiliate else ""
    disclosure_html = post_disclosure_bottom(cfg) if is_affiliate else ""
    bottom_note = disclosure_html or f'<p class="site-disclosure-note">{esc(cfg["disclosureText"])} 가격·재고·쿠폰은 실시간으로 변동될 수 있으니 구매 전 판매 페이지에서 최종 조건을 확인하세요.</p>'
    draft_html = draft_notice(post)
    cover = post.get("coverImage")
    cover_html = ""
    if cover:
        cover_badges = post.get("coverBadges") or auto_cover_badges(post)
        cb_html = "".join(f"<span>{esc(str(b))}</span>" for b in cover_badges[:3])
        pos = post.get("coverImagePos")
        pos_style = f' style="object-position:{attr(pos)}"' if pos else ""
        default_cover_caption = (
            "오늘의픽 AI 생성 컨셉 이미지 · 실제 제품 사진 아님"
            if post.get("coverAiGenerated")
            else "오늘의픽 자체 제작 이미지"
        )
        cover_caption = str(post.get("coverCaption") or default_cover_caption)
        cover_html = f"""
      <figure class="post-cover">
        <img src="{attr(cover)}" alt="{attr(post.get('coverAlt') or post['title'])}" width="1200" height="750" fetchpriority="high" decoding="async"{pos_style}>
        <div class="post-cover-badges">{cb_html}</div>
        <figcaption>{esc(cover_caption)}{' · 예시 초안' if is_draft else ''}</figcaption>
      </figure>"""

    main = f"""
<main id="main">
  <div class="container">
    {render_breadcrumb([("홈", "/"), (cat["name"], f"/{cat_key}/"), (post["title"], None)])}
    <article class="article-container">
      {draft_html}
      <header class="post-header">
        <div class="post-card-meta">{badges}</div>
        <h1>{esc(post['title'])}</h1>
        {top_disclosure_html}
        <p class="post-desc">{esc(post['description'])}</p>
        <div class="post-meta">{"".join(meta_parts)}</div>
      </header>
      {cover_html}
      {summary_html}
      <div class="prose">{intro_html}{sections_html}</div>
      {compare_html}
      {faq_html}
      {related_html}
      {bottom_note}
    </article>
  </div>
</main>"""

    schemas = [article_schema(post, cfg, word_count=len(re.sub(r"<[^>]+>", " ", intro_html + summary_html + sections_html + compare_html + faq_html).split()))]
    faq_s = faq_schema(post)
    if faq_s:
        schemas.append(faq_s)
    product_list = product_itemlist_schema(post)
    if product_list:
        schemas.append(product_list)
    schemas.append(breadcrumb_schema(cfg, [
        ("홈", full_url(cfg, "/")),
        (cat["name"], full_url(cfg, f"/{cat_key}/")),
        (post["title"], canonical_url),
    ]))

    page_title = post.get("seoTitle") or post["title"]
    return render_page(
        cfg,
        path=path,
        title=f"{page_title} | {cfg['brandName']}",
        description=post["description"],
        main_html=main,
        active=cat_key,
        page_type="article",
        robots="noindex, follow" if is_draft else None,
        published_time=fmt_date_iso(published),
        modified_time=fmt_date_iso(updated),
        image=post.get("ogImage") or cover or None,
        schemas=schemas,
    )


def build_static_page(cfg: dict, page: dict, posts: list[dict]) -> str:
    slug = page["slug"]
    counts = Counter(p["category"] for p in posts)
    blocks_html = render_blocks_with_counts(page.get("blocks") or [], cfg, counts)
    updated = page.get("updatedAt")
    meta_html = f'<span class="page-meta">최종 업데이트 {esc(updated)}</span>' if updated else ""
    main = f"""
<main id="main">
  <div class="container">
    {render_breadcrumb([("홈", "/"), (page["title"], None)])}
    <header class="page-header">
      <p class="eyebrow">{esc(page.get('eyebrow', 'INFO'))}</p>
      <h1>{esc(page['title'])}</h1>
      <p class="page-desc">{esc(page['description'])}</p>
      {meta_html}
    </header>
    <div class="page-body prose">
      {blocks_html}
    </div>
  </div>
</main>"""
    return render_page(
        cfg,
        path=f"/{slug}/",
        title=f"{page['title']} | {cfg['brandName']}",
        description=page["description"],
        main_html=main,
        active="about" if slug == "about" else None,
        schemas=[],
    )


def render_blocks_with_counts(blocks: list[dict], cfg: dict, counts: Counter) -> str:
    out: list[str] = []
    for block in blocks or []:
        if block.get("type") == "categories":
            out.append(render_category_grid(cfg, posts_by_cat=counts))
        else:
            out.append(render_blocks([block], cfg))
    return "\n".join(out)


def build_404(cfg: dict) -> str:
    main = f"""
<main id="main" class="not-found">
  <div class="container">
    <div class="code">404</div>
    <h1>페이지를 찾을 수 없어요</h1>
    <p>주소가 바뀌었거나 삭제된 페이지입니다. 홈에서 오늘의 픽을 둘러보세요.</p>
    <a class="btn btn-primary" href="/">홈으로 가기</a>
  </div>
</main>"""
    return render_page(
        cfg,
        path="/404.html",
        title=f"페이지를 찾을 수 없어요 | {cfg['brandName']}",
        description="요청한 페이지를 찾을 수 없습니다. 오늘의픽 홈에서 오늘의 픽을 둘러보세요.",
        main_html=main,
        robots="noindex, follow",
        schemas=[],
    )


# ---------------------------------------------------------------------------
# Feeds & crawler files
# ---------------------------------------------------------------------------

def build_sitemap(cfg: dict, published: list[dict], pages: list[dict] | None = None) -> str:
    base = cfg["siteUrl"].rstrip("/")
    ordered = sort_posts(published)

    def post_day(post: dict) -> str:
        return parse_dt(post.get("updatedAt") or post.get("publishedAt")).date().isoformat()

    # lastmod 는 실제로 바뀐 날짜만 적는다(빌드할 때마다 오늘로 바뀌면 검색엔진이 lastmod 를 무시한다).
    latest = max((post_day(p) for p in ordered), default=now_kst().date().isoformat())
    entries: list[tuple[str, str, str, str]] = [
        (base + "/", latest, "daily", "1.0"),
    ]
    for key in cfg.get("categoryOrder", list(cfg["categories"].keys())):
        cat_days = [post_day(p) for p in ordered if p["category"] == key]
        entries.append((base + f"/{key}/", max(cat_days, default=latest), "daily", "0.8"))
    page_days = {pg.get("slug"): str(pg.get("updatedAt") or "")[:10] for pg in (pages or [])}
    for slug in ("about", "disclosure", "privacy"):
        day = page_days.get(slug) or ""
        entries.append((base + f"/{slug}/", day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else latest, "monthly", "0.4"))
    for post in ordered:
        entries.append((base + f"/p/{post['slug']}/", post_day(post), "weekly", "0.8"))
    body = "\n".join(
        f"  <url>\n    <loc>{esc(loc)}</loc>\n    <lastmod>{esc(lastmod)}</lastmod>\n"
        f"    <changefreq>{freq}</changefreq>\n    <priority>{prio}</priority>\n  </url>"
        for loc, lastmod, freq, prio in entries
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{body}\n</urlset>\n"
    )


def build_rss(cfg: dict, published: list[dict]) -> str:
    base = cfg["siteUrl"].rstrip("/")
    ordered = sort_posts(published)
    build_dt = now_kst()
    items_xml = []
    for post in ordered:
        url = f"{base}/p/{post['slug']}/"
        published = parse_dt(post.get("publishedAt"))
        updated = parse_dt(post.get("updatedAt") or post.get("publishedAt"))
        cat_name = cfg["categories"][post["category"]]["name"]
        intro = " ".join(post.get("intro") or [])
        summary = post.get("description", "")
        if intro:
            summary = f"{summary}\n\n{intro}"
        items_xml.append(
            "    <item>\n"
            f"      <title>{esc(post['title'])}</title>\n"
            f"      <link>{esc(url)}</link>\n"
            f'      <guid isPermaLink="true">{esc(url)}</guid>\n'
            f"      <pubDate>{esc(format_datetime(published.astimezone(timezone.utc), usegmt=True))}</pubDate>\n"
            f"      <category>{esc(cat_name)}</category>\n"
            f"      <description>{esc(summary)}</description>\n"
            "    </item>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        f"    <title>{esc(cfg['brandName'])}</title>\n"
        f"    <link>{esc(base + '/')}</link>\n"
        f'    <atom:link href="{attr(base + "/rss.xml")}" rel="self" type="application/rss+xml"/>\n'
        f"    <description>{esc(cfg['description'])}</description>\n"
        "    <language>ko-KR</language>\n"
        f"    <lastBuildDate>{esc(format_datetime(build_dt.astimezone(timezone.utc), usegmt=True))}</lastBuildDate>\n"
        + ("\n".join(items_xml) + "\n" if items_xml else "")
        + "  </channel>\n"
        "</rss>\n"
    )


def build_feed_json(cfg: dict, published: list[dict]) -> str:
    base = cfg["siteUrl"].rstrip("/")
    items = []
    for post in sort_posts(published):
        url = f"{base}/p/{post['slug']}/"
        published_dt = parse_dt(post.get("publishedAt"))
        updated_dt = parse_dt(post.get("updatedAt") or post.get("publishedAt"))
        text_parts = [post.get("description", "")] + list(post.get("intro") or []) + list(post.get("summaryPoints") or [])
        items.append({
            "id": url,
            "url": url,
            "title": post["title"],
            "summary": post.get("description", ""),
            "content_text": "\n\n".join(text_parts),
            "date_published": fmt_date_iso(published_dt),
            "date_modified": fmt_date_iso(updated_dt),
            "language": "ko-KR",
            "tags": post.get("tags", []),
        })
    feed = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": cfg["brandName"],
        "home_page_url": base + "/",
        "feed_url": base + "/feed.json",
        "description": cfg["description"],
        "language": "ko-KR",
        "icon": base + cfg.get("ogImage", "/assets/img/og-default.png"),
        "authors": [{"name": cfg.get("author", cfg["siteName"])}],
        "items": items,
    }
    return json.dumps(feed, ensure_ascii=False, indent=2) + "\n"


def build_robots(cfg: dict) -> str:
    base = cfg["siteUrl"].rstrip("/")
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "# 초안(status: draft) 글은 공개 빌드에서 제외되며 sitemap·RSS·feed.json에 포함되지 않습니다.\n"
        "\n"
        "# 검색엔진·AI 검색·답변 서비스 (명시적으로 허용)\n"
        "User-agent: GPTBot\nUser-agent: OAI-SearchBot\nUser-agent: ChatGPT-User\n"
        "User-agent: ClaudeBot\nUser-agent: Claude-SearchBot\nUser-agent: Claude-User\n"
        "User-agent: PerplexityBot\nUser-agent: Perplexity-User\nUser-agent: Google-Extended\nUser-agent: Applebot-Extended\n"
        "User-agent: Bingbot\nUser-agent: Yeti\nUser-agent: Daumoa\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "\n"
        f"Sitemap: {base}/sitemap.xml\n"
    )


def build_llms_txt(cfg: dict, posts: list[dict]) -> str:
    base = cfg["siteUrl"].rstrip("/")
    lines = [
        f"# {cfg['brandName']}",
        "",
        f"> {cfg['description']}",
        "",
        "## 사이트 정보",
        f"- 사이트명: {cfg['brandName']}",
        f"- 주소: {base}/",
        "- 언어: 한국어 (ko-KR)",
        "- 운영 방식: 데일리 1편, 쿠팡 파트너스 × 토스쇼핑 쉐어링크 가격 비교",
        "- 제휴 고지: 모든 제휴 글 제목 아래 도입부와 본문 하단에 대가성 문구 표시, 제휴 링크에 rel=\"sponsored noopener noreferrer\"",
        "- 이미지 원칙: 토스쇼핑 상품 원본 이미지는 크롭·합성·편집 금지(원본 그대로 또는 자체 제작 비교 카드·텍스트 UI). AI 생성 이미지는 AI 생성 컨셉 이미지임을 표시(실제 제품 사진 아님)",
        "",
        "## 주요 페이지",
        f"- [홈]({base}/): 최신 픽과 카테고리 안내",
    ]
    for key in cfg.get("categoryOrder", list(cfg["categories"].keys())):
        cat = cfg["categories"][key]
        lines.append(f"- [{cat['name']}]({base}/{key}/): {cat['description']}")
    lines.extend([
        f"- [오늘의픽 소개]({base}/about/): 운영 기준과 카테고리",
        f"- [제휴 고지]({base}/disclosure/): 쿠팡 파트너스·토스쇼핑 쉐어링크 수수료 고지와 이미지 원칙",
        f"- [개인정보처리방침]({base}/privacy/): 수집 정보와 쿠키 안내",
        "",
        "## 포스트",
    ])
    for post in sort_posts(posts):
        status = "공개" if post.get("status", "draft") == "published" else "초안(빌드 제외)"
        lines.append(f"- [{post['title']}]({base}/p/{post['slug']}/): {post['description']} ({status})")
    lines.extend([
        "",
        "## 피드",
        f"- [RSS]({base}/rss.xml)",
        f"- [JSON Feed]({base}/feed.json)",
        f"- [사이트맵]({base}/sitemap.xml)",
        "",
        "## 정책 요약",
        "- 이 사이트는 쿠팡 파트너스 및 토스쇼핑 쉐어링크 활동의 일환으로 일정액의 수수료를 제공받습니다.",
        "- 가격·재고·쿠폰은 작성 시점 기준이며 변동될 수 있습니다. 구매 전 판매처 페이지를 확인하세요.",
        "",
    ])
    return "\n".join(lines)


def write_indexnow_key(cfg: dict, out_dir: Path) -> bool:
    key = (cfg.get("indexNowKey") or "").strip()
    if not key or key.upper().startswith("REPLACE") or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", key):
        return False
    (out_dir / f"{key}.txt").write_text(key, encoding="utf-8")
    return True


# ---------------------------------------------------------------------------
# Build orchestration
# ---------------------------------------------------------------------------

def load_posts(cfg: dict) -> list[dict]:
    posts_dir = ROOT / "content" / "posts"
    posts: list[dict] = []
    seen_slugs: set[str] = set()
    if not posts_dir.exists():
        return posts
    for path in sorted(posts_dir.glob("*.json")):
        if path.name.startswith("_"):
            continue
        post = load_json(path)
        missing = [field for field in ("slug", "title", "description", "category", "publishedAt") if not post.get(field)]
        if missing:
            raise ValueError(f"{path.name}: 필수 필드 누락 {missing}")
        if post["category"] not in cfg["categories"]:
            raise ValueError(f"{path.name}: 알 수 없는 category '{post['category']}'")
        if post["slug"] in seen_slugs:
            raise ValueError(f"{path.name}: 중복 slug '{post['slug']}'")
        seen_slugs.add(post["slug"])
        post.setdefault("status", "draft")
        if post["status"] not in ("draft", "published"):
            raise ValueError(f"{path.name}: status는 draft 또는 published여야 합니다.")
        post["_source"] = path.name
        posts.append(post)
    return posts


def load_pages() -> list[dict]:
    pages_dir = ROOT / "content" / "pages"
    pages = []
    for slug in ("about", "disclosure", "privacy"):
        path = pages_dir / f"{slug}.json"
        if path.exists():
            page = load_json(path)
            page.setdefault("slug", slug)
            pages.append(page)
    return pages


def copy_static(out_dir: Path) -> None:
    assets_src = ROOT / "assets"
    if assets_src.exists():
        shutil.copytree(assets_src, out_dir / "assets")
    static_src = ROOT / "static"
    if static_src.exists():
        for item in static_src.iterdir():
            target = out_dir / item.name
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def build(out_dir: Path) -> dict:
    if not (out_dir.parent == ROOT or ROOT in out_dir.resolve().parents):
        raise ValueError(f"출력 경로는 프로젝트 폴더 안이어야 합니다: {out_dir}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = load_json(ROOT / "config.json")
    cfg["siteUrl"] = cfg["siteUrl"].rstrip("/")
    posts = load_posts(cfg)
    pages = load_pages()

    copy_static(out_dir)

    published = [p for p in posts if p.get("status") == "published"]

    # HTML pages — 초안(draft) 글은 공개 빌드(dist)에 아예 포함하지 않는다.
    # (원본이 필요하면 content/_archive/에 보관한다. 방문자는 발행 글만 볼 수 있다.)
    write_text(out_dir / "index.html", normalize_affiliate_anchors(build_home(cfg, published)))
    for key in cfg.get("categoryOrder", list(cfg["categories"].keys())):
        write_text(out_dir / key / "index.html", normalize_affiliate_anchors(build_category(cfg, key, published)))
    for post in published:
        write_text(out_dir / "p" / post["slug"] / "index.html", normalize_affiliate_anchors(build_post(cfg, post, published)))
    for page in pages:
        write_text(out_dir / page["slug"] / "index.html", normalize_affiliate_anchors(build_static_page(cfg, page, published)))
    write_text(out_dir / "404.html", normalize_affiliate_anchors(build_404(cfg)))

    # Feeds and crawler files
    write_text(out_dir / "sitemap.xml", build_sitemap(cfg, published, pages))
    write_text(out_dir / "rss.xml", build_rss(cfg, published))
    write_text(out_dir / "robots.txt", build_robots(cfg))
    write_text(out_dir / "feed.json", bust_image_cache(build_feed_json(cfg, published)))
    write_text(out_dir / "llms.txt", build_llms_txt(cfg, published))
    indexnow_written = write_indexnow_key(cfg, out_dir)

    return {
        "cfg": cfg,
        "posts": posts,
        "published": published,
        "pages": pages,
        "out_dir": out_dir,
        "indexnow_written": indexnow_written,
    }


# ---------------------------------------------------------------------------
# Built-in validation
# ---------------------------------------------------------------------------

class PageInspector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.tag_errors: list[str] = []
        self.a_tags: list[dict] = []
        self.src_refs: list[tuple[str, str]] = []
        self.ids: set[str] = set()
        self.h1_count = 0
        self.jsonld: list[str] = []
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []
        self.meta: dict[str, str] = {}
        self.canonical: str | None = None
        self.alternate_links: list[tuple[str, str]] = []
        self.stylesheets: list[str] = []
        self.title = ""
        self._in_title = False
        self._title_buf: list[str] = []
        self.html_lang = ""
        self.scripts: list[dict] = []

    def _collect_common(self, tag: str, attribute_list: list[tuple[str, str | None]]):
        attrs = {k.lower(): (v if v is not None else "") for k, v in attribute_list}
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if tag == "html":
            self.html_lang = attrs.get("lang", "")
        elif tag == "h1":
            self.h1_count += 1
        elif tag == "a":
            self.a_tags.append(attrs)
        elif tag == "meta":
            key = attrs.get("name") or attrs.get("property")
            if key:
                self.meta[key.lower()] = attrs.get("content", "")
        elif tag == "link":
            rel = attrs.get("rel", "").lower()
            href = attrs.get("href", "")
            if "canonical" in rel.split():
                self.canonical = href
            elif "stylesheet" in rel.split():
                self.stylesheets.append(href)
            elif "alternate" in rel.split():
                self.alternate_links.append((attrs.get("type", ""), href))
        elif tag == "script":
            src = attrs.get("src")
            if src:
                self.scripts.append({"src": src, "type": attrs.get("type", "")})
                self.src_refs.append(("script", src))
            if attrs.get("type", "").lower() == "application/ld+json":
                self._in_jsonld = True
                self._jsonld_buf = []
        elif tag in ("img", "source"):
            src = attrs.get("src")
            if src is not None:
                self.src_refs.append((tag, src))
        elif tag == "iframe":
            self.src_refs.append(("iframe", attrs.get("src", "")))
        return attrs

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        self._collect_common(tag, attrs)
        if tag == "title":
            self._in_title = True
            self._title_buf = []
        if tag not in VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        self._collect_common(tag, attrs)
        if self._in_jsonld:
            self._in_jsonld = False
            self.jsonld.append("".join(self._jsonld_buf))
            self._jsonld_buf = []

    def handle_data(self, data):
        if self._in_jsonld:
            self._jsonld_buf.append(data)
        if self._in_title:
            self._title_buf.append(data)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "script" and self._in_jsonld:
            self._in_jsonld = False
            self.jsonld.append("".join(self._jsonld_buf))
            self._jsonld_buf = []
        if tag == "title" and self._in_title:
            self._in_title = False
            self.title = "".join(self._title_buf).strip()
        if tag in VOID_TAGS:
            return
        if not self.stack:
            self.tag_errors.append(f"닫는 태그 </{tag}>에 짝이 없음")
            return
        if self.stack[-1] == tag:
            self.stack.pop()
            return
        if tag in self.stack:
            idx = len(self.stack) - 1 - self.stack[::-1].index(tag)
            unclosed = self.stack[idx + 1:]
            for u in reversed(unclosed):
                self.tag_errors.append(f"<{u}> 태그가 닫히지 않음 (</{tag}> 앞)")
            del self.stack[idx:]
        else:
            self.tag_errors.append(f"닫는 태그 </{tag}>에 짝이 없음")

    def close(self):
        super().close()
        if self._in_jsonld:
            self.jsonld.append("".join(self._jsonld_buf))
            self._in_jsonld = False
        for tag in reversed(self.stack):
            self.tag_errors.append(f"<{tag}> 태그가 문서 끝까지 닫히지 않음")
        self.stack = []


def resolve_dist_path(out_dir: Path, site_path: str) -> Path | None:
    clean = site_path.split("#")[0].split("?")[0]
    if not clean.startswith("/"):
        return None
    rel = clean.lstrip("/")
    if rel == "" or clean.endswith("/"):
        candidate = out_dir / rel / "index.html"
        return candidate if candidate.is_file() else None
    candidate = out_dir / rel
    if candidate.is_file():
        return candidate
    if (out_dir / rel / "index.html").is_file():
        return out_dir / rel / "index.html"
    return None


def human_size(num: int) -> str:
    if num < 1024:
        return f"{num} B"
    if num < 1024 * 1024:
        return f"{num / 1024:.1f} KB"
    return f"{num / (1024 * 1024):.2f} MB"


def validate(result: dict) -> tuple[bool, list[str], dict]:
    cfg = result["cfg"]
    posts = result["posts"]
    published = result["published"]
    out_dir: Path = result["out_dir"]
    errors: list[str] = []
    stats = {
        "affiliate_links": 0,
        "affiliate_ok": 0,
        "placeholder_links": 0,
        "real_affiliate_links": 0,
        "internal_links": 0,
        "jsonld_blocks": 0,
        "html_pages": 0,
        "jsonld_types": Counter(),
        "disclosure_checked": 0,
        "disclosure_ok": 0,
    }

    expected_files = [
        "index.html", "404.html",
        *[f"{k}/index.html" for k in cfg.get("categoryOrder", list(cfg["categories"].keys()))],
        *[f"p/{p['slug']}/index.html" for p in published],
        *[f"{slug}/index.html" for slug in ("about", "disclosure", "privacy")],
        "sitemap.xml", "rss.xml", "robots.txt", "feed.json", "llms.txt",
        "assets/style.css", "assets/app.js", "assets/favicon.svg",
        cfg.get("ogImage", "/assets/img/og-default.png").lstrip("/"),
        "_headers",
    ]
    for rel in expected_files:
        if not (out_dir / rel).is_file():
            errors.append(f"필수 생성 파일 누락: dist/{rel}")

    # CSS external-font check
    css_path = out_dir / "assets" / "style.css"
    if css_path.is_file():
        css_text = css_path.read_text(encoding="utf-8")
        if "@import" in css_text or "fonts.googleapis" in css_text or "fonts.gstatic" in css_text:
            errors.append("assets/style.css에 외부 폰트/import가 포함되어 있습니다.")

    # Google 소유확인 HTML 파일(static/google<16hex>.html)은 사이트 페이지가 아니므로 페이지 검증에서 제외한다.
    google_verify_re = re.compile(r"^google[0-9a-f]{16}\.html$")
    html_files = sorted(p for p in out_dir.rglob("*.html") if not google_verify_re.match(p.name))
    stats["html_pages"] = len(html_files)
    draft_slugs = [p["slug"] for p in posts if p.get("status", "draft") != "published"]

    for file_path in html_files:
        rel = file_path.relative_to(out_dir).as_posix()
        doc = file_path.read_text(encoding="utf-8")
        inspector = PageInspector()
        try:
            inspector.feed(doc)
            inspector.close()
        except Exception as exc:  # pragma: no cover - defensive
            errors.append(f"{rel}: HTML 파싱 예외 {exc}")
            continue

        for msg in inspector.tag_errors:
            errors.append(f"{rel}: HTML 태그 오류 — {msg}")
        if inspector.html_lang != cfg.get("lang", "ko"):
            errors.append(f"{rel}: <html lang> 값이 '{inspector.html_lang}'입니다.")
        if inspector.h1_count != 1:
            errors.append(f"{rel}: <h1> 개수가 {inspector.h1_count}개입니다 (1개여야 함).")
        if not inspector.title:
            errors.append(f"{rel}: <title>이 비어 있습니다.")
        if not inspector.meta.get("description"):
            errors.append(f"{rel}: meta description이 비어 있습니다.")
        for meta_key in ("og:title", "og:description", "og:image", "og:url"):
            if not inspector.meta.get(meta_key):
                errors.append(f"{rel}: {meta_key} 메타 태그 누락")
        if inspector.meta.get("twitter:card") != "summary_large_image":
            errors.append(f"{rel}: twitter:card 메타 태그 누락/형식 오류")
        if rel != "404.html" and not inspector.canonical:
            errors.append(f"{rel}: canonical 링크 누락")
        if inspector.canonical and inspector.canonical.startswith(cfg["siteUrl"]):
            path_part = inspector.canonical[len(cfg["siteUrl"]):] or "/"
            if resolve_dist_path(out_dir, path_part) is None:
                errors.append(f"{rel}: canonical 대상 파일 없음 ({inspector.canonical})")

        if "fonts.googleapis" in doc or "fonts.gstatic" in doc:
            errors.append(f"{rel}: 외부 폰트 링크가 포함되어 있습니다.")

        # JSON-LD parse
        for idx, raw in enumerate(inspector.jsonld):
            stats["jsonld_blocks"] += 1
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                errors.append(f"{rel}: JSON-LD #{idx + 1} 파싱 실패 — {exc}")
                continue
            schemas = data if isinstance(data, list) else [data]
            for s in schemas:
                if isinstance(s, dict) and s.get("@type"):
                    stats["jsonld_types"][s["@type"]] += 1

        # links
        for attrs in inspector.a_tags:
            if "href" not in attrs:
                errors.append(f"{rel}: href 속성이 없는 <a> 태그")
                continue
            href = attrs.get("href", "").strip()
            if href == "" or href == "#":
                errors.append(f"{rel}: 빈 링크 발견 ({attrs.get('class', '')})")
                continue
            if href.startswith("#"):
                if href[1:] not in inspector.ids:
                    errors.append(f"{rel}: 같은 페이지 앵커 대상 없음 ({href})")
                continue
            if href.startswith(("http://", "https://")):
                if is_affiliate_url(href):
                    stats["affiliate_links"] += 1
                    rel_tokens = set((attrs.get("rel") or "").lower().split())
                    target = attrs.get("target", "")
                    ok = {"sponsored", "noopener", "noreferrer"} <= rel_tokens and target == "_blank"
                    if ok:
                        stats["affiliate_ok"] += 1
                    else:
                        errors.append(f"{rel}: 제휴 링크 속성 누락 ({href}) rel={attrs.get('rel')} target={target}")
                    if is_placeholder_url(href):
                        stats["placeholder_links"] += 1
                    else:
                        stats["real_affiliate_links"] += 1
                else:
                    # external link sanity: make sure it isn't an empty host
                    host = urlparse(href).hostname
                    if not host:
                        errors.append(f"{rel}: 잘못된 외부 링크 ({href})")
                continue
            if href.startswith("mailto:") or href.startswith("tel:"):
                continue
            if href.startswith("/"):
                stats["internal_links"] += 1
                if resolve_dist_path(out_dir, href) is None:
                    errors.append(f"{rel}: 깨진 내부 링크 ({href})")
            else:
                # relative link: resolve against page folder
                base = file_path.parent
                if not (base / href.split("#")[0].split("?")[0]).exists():
                    errors.append(f"{rel}: 깨진 상대 링크 ({href})")

        for tag, src in inspector.src_refs:
            if src.strip() == "":
                errors.append(f"{rel}: 빈 {tag} src")
            elif src.startswith("/"):
                stats["internal_links"] += 1
                if resolve_dist_path(out_dir, src) is None:
                    errors.append(f"{rel}: 깨진 리소스 ({tag} src={src})")
            elif src.startswith(("http://", "https://")):
                continue
            elif not (file_path.parent / src).exists():
                errors.append(f"{rel}: 깨진 상대 리소스 ({tag} src={src})")

        for href in inspector.stylesheets + [href for _, href in inspector.alternate_links]:
            if href.startswith("/") and resolve_dist_path(out_dir, href) is None:
                errors.append(f"{rel}: 깨진 head 링크 ({href})")

        # post-level requirements
        if rel.startswith("p/") and rel.endswith("/index.html"):
            post = next((p for p in posts if f"p/{p['slug']}/index.html" == rel), None)
            if post:
                types = set()
                for raw in inspector.jsonld:
                    try:
                        data = json.loads(raw)
                        for s in (data if isinstance(data, list) else [data]):
                            if isinstance(s, dict) and s.get("@type"):
                                types.add(s["@type"])
                    except json.JSONDecodeError:
                        pass
                for required_type in ("Article", "WebSite"):
                    if required_type not in types:
                        errors.append(f"{rel}: JSON-LD {required_type} 누락")
                if post.get("faq") and "FAQPage" not in types:
                    errors.append(f"{rel}: FAQPage JSON-LD 누락")
                if post.get("products") and "ItemList" not in types:
                    errors.append(f"{rel}: ItemList JSON-LD 누락")

                if post.get("affiliate"):
                    stats["disclosure_checked"] += 1
                    disclosure_text = cfg.get("disclosureText", "")
                    if not all(tok in disclosure_text for tok in REQUIRED_DISCLOSURE_TOKENS):
                        errors.append("config.disclosureText에 필수 대가성 문구 요소가 빠졌습니다.")
                    # 토스쇼핑 쉐어링크 최신 고지 기준: 제목·도입부 또는 상품 소개 바로 앞에 대가성 문구를 표시한다.
                    # → 제목(<h1>) 바로 아래 1줄 고지(post-disclosure-top) + 본문 하단 고지(post-disclosure-bottom) 둘 다 확인한다.
                    main_start, main_end = doc.find("<main"), doc.find("</main>")
                    main_html = doc[main_start:main_end] if main_start != -1 and main_end != -1 else ""
                    top_count = main_html.count('class="post-disclosure-top"')
                    top_match = re.search(r'</h1>\s*<p class="post-disclosure-top"[^>]*>(.*?)</p>', main_html, re.S)
                    if top_count != 1:
                        errors.append(f"{rel}: 도입부 대가성 고지(post-disclosure-top)가 {top_count}개입니다 (제목 바로 아래 1개여야 함).")
                    if not top_match or disclosure_text not in top_match.group(1):
                        errors.append(f"{rel}: 제목 바로 아래 도입부 고지(post-disclosure-top)에 대가성 문구가 없습니다.")
                    else:
                        for marker in ('class="post-desc"', 'class="summary-box"', 'class="prose"', 'class="compare-section"'):
                            marker_pos = main_html.find(marker)
                            if marker_pos != -1 and top_match.start() > marker_pos:
                                errors.append(f"{rel}: 도입부 대가성 고지(post-disclosure-top)가 {marker} 뒤에 있습니다 (제목 바로 아래·상품 소개 전에 배치).")
                                break
                    bottom_match = re.search(r'<div class="post-disclosure-bottom"[^>]*>(.*?)</div>', main_html, re.S)
                    bottom_ok = bool(bottom_match) and disclosure_text in bottom_match.group(1)
                    if not bottom_ok:
                        errors.append(f"{rel}: 본문 하단 고지 영역(post-disclosure-bottom)에 대가성 문구가 없습니다.")
                    if top_match and bottom_ok:
                        stats["disclosure_ok"] += 1
                    if "disclosure-banner" in main_html:
                        errors.append(f"{rel}: 상단 대가성 배너(disclosure-banner)가 남아 있습니다.")

                products = post.get("products") or []
                if products:
                    expected_aff = sum(
                        (1 if p.get("coupang", {}).get("url") else 0) + (1 if p.get("toss", {}).get("url") else 0)
                        for p in products
                    )
                    page_aff = sum(1 for a in inspector.a_tags if is_affiliate_url(a.get("href", "")))
                    if page_aff != expected_aff:
                        errors.append(f"{rel}: 제휴 링크 수 불일치 (기대 {expected_aff}, 실제 {page_aff})")
                    if "토스쇼핑 상품 원본 이미지는 크롭·합성·편집 금지" not in doc:
                        errors.append(f"{rel}: 상품 이미지 가이드 주석 누락")
                    if post.get("status", "draft") != "published" and 'name="robots" content="noindex' not in doc:
                        errors.append(f"{rel}: 초안 페이지에 noindex가 없습니다.")
                    if post.get("status") == "published":
                        for product in products:
                            for side_key in ("coupang", "toss"):
                                if is_placeholder_url((product.get(side_key) or {}).get("url", "")):
                                    errors.append(f"{rel}: 발행 글에 자리표시자 링크가 남아 있습니다 ({side_key})")

        # sitemap / rss should never leak drafts
        # (handled below globally)

    # 초안(draft) 글은 공개 빌드에서 완전히 제외된다 — 페이지·링크가 하나도 남아 있으면 안 된다
    for draft in draft_slugs:
        if (out_dir / "p" / draft / "index.html").exists():
            errors.append(f"dist/p/{draft}/index.html: 초안(draft) 글 페이지가 공개 빌드에 포함되었습니다.")
        for file_path in html_files:
            rel_html = file_path.relative_to(out_dir).as_posix()
            if f'href="/p/{draft}/"' in file_path.read_text(encoding="utf-8"):
                errors.append(f"{rel_html}: 초안(draft) 글 링크가 공개 페이지에 노출되었습니다 ({draft})")

    # XML / JSON validation
    sitemap_path = out_dir / "sitemap.xml"
    if sitemap_path.is_file():
        try:
            tree = ET.fromstring(sitemap_path.read_text(encoding="utf-8"))
            ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
            locs = [el.text or "" for el in tree.findall("sm:url/sm:loc", ns)]
            stats["sitemap_urls"] = len(locs)
            for loc in locs:
                if not loc.startswith(cfg["siteUrl"]):
                    errors.append(f"sitemap.xml: siteUrl과 다른 loc ({loc})")
                else:
                    path_part = loc[len(cfg["siteUrl"]):] or "/"
                    if resolve_dist_path(out_dir, path_part) is None:
                        errors.append(f"sitemap.xml: 대상 파일 없음 ({loc})")
                for draft in draft_slugs:
                    if f"/p/{draft}/" in loc:
                        errors.append(f"sitemap.xml: 초안 글이 포함됨 ({loc})")
        except ET.ParseError as exc:
            errors.append(f"sitemap.xml XML 파싱 실패: {exc}")

    rss_path = out_dir / "rss.xml"
    if rss_path.is_file():
        try:
            rss_tree = ET.fromstring(rss_path.read_text(encoding="utf-8"))
            items = rss_tree.findall("./channel/item")
            stats["rss_items"] = len(items)
            if len(items) != len(published):
                errors.append(f"rss.xml: 발행 글 수 불일치 (기대 {len(published)}, 실제 {len(items)})")
            rss_text = rss_path.read_text(encoding="utf-8")
            for draft in draft_slugs:
                if f"/p/{draft}/" in rss_text:
                    errors.append(f"rss.xml: 초안 글이 포함됨 ({draft})")
        except ET.ParseError as exc:
            errors.append(f"rss.xml XML 파싱 실패: {exc}")

    feed_path = out_dir / "feed.json"
    if feed_path.is_file():
        try:
            feed = json.loads(feed_path.read_text(encoding="utf-8"))
            stats["feed_items"] = len(feed.get("items", []))
            if len(feed.get("items", [])) != len(published):
                errors.append("feed.json: 발행 글 수 불일치")
            if feed.get("version") != "https://jsonfeed.org/version/1.1":
                errors.append("feed.json: JSON Feed 1.1 버전이 아닙니다.")
        except json.JSONDecodeError as exc:
            errors.append(f"feed.json JSON 파싱 실패: {exc}")

    # Search-engine verification meta tags (only when configured)
    index_doc = out_dir / "index.html"
    if index_doc.is_file():
        index_text = index_doc.read_text(encoding="utf-8")
        for verification_name, verification_key in (
            ("google-site-verification", "googleSiteVerification"),
            ("naver-site-verification", "naverSiteVerification"),
        ):
            verification_value = str(cfg.get(verification_key) or "").strip()
            tag = f'<meta name="{verification_name}" content="{attr(verification_value)}">'
            if verification_value and tag not in index_text:
                errors.append(f"index.html: {verification_name} 메타 태그 누락")
            if not verification_value and verification_name in index_text:
                errors.append(f"index.html: {verification_name}가 비어 있는데 메타 태그가 출력됨")
        for extra_google_token in cfg.get("googleSiteVerificationExtra") or []:
            extra_google_token = str(extra_google_token or "").strip()
            extra_tag = f'<meta name="google-site-verification" content="{attr(extra_google_token)}">'
            if extra_google_token and extra_tag not in index_text:
                errors.append(f"index.html: google-site-verification 보조 메타 태그 누락 ({extra_google_token[:8]}…)")
        for extra_naver_token in cfg.get("naverSiteVerificationExtra") or []:
            extra_naver_token = str(extra_naver_token or "").strip()
            extra_tag = f'<meta name="naver-site-verification" content="{attr(extra_naver_token)}">'
            if extra_naver_token and extra_tag not in index_text:
                errors.append(f"index.html: naver-site-verification 보조 메타 태그 누락 ({extra_naver_token[:8]}…)")

    # Cloudflare Web Analytics beacon (only when configured)
    wa_token = str(cfg.get("cloudflareWebAnalyticsToken") or "").strip()
    wa_valid = bool(wa_token and CLOUDFLARE_BEACON_TOKEN_RE.match(wa_token))
    if wa_token and not wa_valid:
        errors.append("config.cloudflareWebAnalyticsToken 형식 오류 (32자리 영문 소문자·숫자만 허용)")
    if wa_valid:
        beacon_needle = '{"token": "' + wa_token + '"}'
        for file_path in html_files:
            rel = file_path.relative_to(out_dir).as_posix()
            doc = file_path.read_text(encoding="utf-8")
            if CLOUDFLARE_BEACON_SRC not in doc or beacon_needle not in doc:
                errors.append(f"{rel}: Cloudflare Web Analytics 비콘 누락")
        headers_path = out_dir / "_headers"
        if headers_path.is_file():
            csp_line = next(
                (ln for ln in headers_path.read_text(encoding="utf-8").splitlines() if "Content-Security-Policy" in ln),
                "",
            )
            for directive, host in (
                ("script-src", "https://static.cloudflareinsights.com"),
                ("connect-src", "https://cloudflareinsights.com"),
            ):
                m = re.search(rf"{directive}\s+([^;]+)", csp_line)
                if not m or host not in m.group(1):
                    errors.append(f"_headers: CSP {directive}에 {host} 허용 누락")
    elif not wa_token:
        for file_path in html_files:
            if "cloudflareinsights.com" in file_path.read_text(encoding="utf-8"):
                errors.append(f"{file_path.relative_to(out_dir).as_posix()}: 토큰이 비었는데 Web Analytics 비콘이 출력됨")

    # 금일 입장 카운터 배지 (홈 히어로 · /api/visit · KV TODAYPICK_STATS)
    home_doc = out_dir / "index.html"
    if home_doc.is_file():
        home_text = home_doc.read_text(encoding="utf-8")
        if "data-visit-badge" not in home_text or VISIT_ENDPOINT not in home_text:
            errors.append("index.html: 금일 입장 카운터 배지(data-visit-badge / /api/visit) 누락")
        # 홈 히어로 featured 글은 published를 draft보다 우선해야 한다
        hero_match = re.search(r'<section class="hero[^"]*">(.*?)</section>', home_text, re.S)
        if hero_match and published:
            hero_slugs = set(re.findall(r'href="/p/([^/"]+)/"', hero_match.group(1)))
            published_slugs = {p["slug"] for p in published}
            if hero_slugs and not (hero_slugs & published_slugs):
                errors.append(
                    "index.html: 홈 히어로가 발행 글(published)이 아닌 글을 가리킵니다 "
                    f"({', '.join(sorted(hero_slugs))})"
                )
    elif not home_doc.is_file():
        errors.append("index.html: 금일 입장 카운터 배지를 확인할 홈 파일이 없습니다.")
    for rel_asset, needle in (("assets/app.js", "data-visit-badge"), ("assets/style.css", ".visitor-badge")):
        asset_path = out_dir / rel_asset
        if asset_path.is_file() and needle not in asset_path.read_text(encoding="utf-8"):
            errors.append(f"{rel_asset}: 금일 입장 카운터 구현({needle}) 누락")
    wrangler_path = ROOT / "wrangler.jsonc"
    if wrangler_path.is_file():
        wrangler_text = wrangler_path.read_text(encoding="utf-8")
        for needle in ('"TODAYPICK_STATS"', '"run_worker_first"', '"/api/*"', '"main"'):
            if needle not in wrangler_text:
                errors.append(f"wrangler.jsonc: 금일 입장 카운터 Worker 설정({needle}) 누락")

    # IndexNow key file
    indexnow_key = (cfg.get("indexNowKey") or "").strip()
    if result.get("indexnow_written"):
        key_file = out_dir / f"{indexnow_key}.txt"
        if not key_file.is_file():
            errors.append(f"IndexNow 키 파일 누락: dist/{indexnow_key}.txt")
        elif key_file.read_text(encoding="utf-8").strip() != indexnow_key:
            errors.append(f"IndexNow 키 파일 내용 불일치: dist/{indexnow_key}.txt")
    elif indexnow_key and not indexnow_key.upper().startswith("REPLACE"):
        errors.append("IndexNow 키 형식 오류 (8~128자 영문·숫자·_- 만 허용)")

    robots_path = out_dir / "robots.txt"
    if robots_path.is_file():
        robots_text = robots_path.read_text(encoding="utf-8")
        if f"Sitemap: {cfg['siteUrl']}/sitemap.xml" not in robots_text:
            errors.append("robots.txt: Sitemap 라인이 없습니다.")

    llms_path = out_dir / "llms.txt"
    if llms_path.is_file():
        llms_text = llms_path.read_text(encoding="utf-8")
        if cfg["siteName"] not in llms_text or cfg["siteUrl"] not in llms_text:
            errors.append("llms.txt: 사이트명/주소가 포함되지 않았습니다.")

    # Static _headers sanity
    headers_path = out_dir / "_headers"
    if headers_path.is_file():
        headers_text = headers_path.read_text(encoding="utf-8")
        if "X-Content-Type-Options" not in headers_text:
            errors.append("_headers: 기본 보안 헤더가 없습니다.")

    # file stats
    all_files = [p for p in out_dir.rglob("*") if p.is_file()]
    stats["total_files"] = len(all_files)
    stats["total_bytes"] = sum(p.stat().st_size for p in all_files)
    stats["html_bytes"] = sum(p.stat().st_size for p in html_files)
    stats["errors"] = len(errors)
    return len(errors) == 0, errors, stats


def print_report(result: dict, ok: bool, errors: list[str], stats: dict) -> None:
    cfg = result["cfg"]
    out_dir: Path = result["out_dir"]
    print(f"오늘의픽 (TodayPick) 빌드 — {cfg['siteUrl']}")
    print(f"출력: {out_dir.relative_to(ROOT) if ROOT in out_dir.resolve().parents else out_dir}/")
    if "example" in cfg["siteUrl"]:
        print("siteUrl        : 플레이스홀더 상태 — 도메인 확정 후 config.json에서 교체")
    print("-" * 58)
    print(f"생성 파일      : {stats.get('total_files', 0)}개 · 총 {human_size(stats.get('total_bytes', 0))} (HTML {stats.get('html_pages', 0)}페이지, {human_size(stats.get('html_bytes', 0))})")
    print(f"제휴 링크      : {stats.get('affiliate_links', 0)}개 · rel=\"sponsored noopener noreferrer\" target=\"_blank\" {stats.get('affiliate_ok', 0)}/{stats.get('affiliate_links', 0)} 통과")
    print(f"  └ 자리표시자 : {stats.get('placeholder_links', 0)}개 (PLACEHOLDER) · 실제 링크 {stats.get('real_affiliate_links', 0)}개")
    print(f"내부 링크/자원 : {stats.get('internal_links', 0)}개 검사 · 깨진 링크 {sum(1 for e in errors if '깨진' in e)}건")
    types = ", ".join(f"{k}×{v}" for k, v in sorted(stats.get("jsonld_types", {}).items()))
    print(f"JSON-LD        : {stats.get('jsonld_blocks', 0)}블록 · 파싱 오류 {sum(1 for e in errors if 'JSON-LD' in e)}건 · {types}")
    print(f"대가성 문구    : 제휴 글 {stats.get('disclosure_checked', 0)}/{stats.get('disclosure_checked', 0)} 제목 아래 도입부 + 본문 하단 확인 (통과 {stats.get('disclosure_ok', 0)})")
    print(f"피드           : sitemap.xml {stats.get('sitemap_urls', 0)} URL · rss.xml {stats.get('rss_items', 0)}건 · feed.json {stats.get('feed_items', 0)}건")
    print(f"IndexNow 키 파일: {'생성됨 (dist/' + (cfg.get('indexNowKey') or '').strip() + '.txt)' if result.get('indexnow_written') else '미생성 (config.indexNowKey 자리표시자)'}")
    verif = []
    for label, key in (("Google", "googleSiteVerification"), ("Naver", "naverSiteVerification")):
        verif.append(f"{label} {'설정됨' if str(cfg.get(key) or '').strip() else '미설정'}")
    extra_google_count = len([t for t in (cfg.get("googleSiteVerificationExtra") or []) if str(t or "").strip()])
    if extra_google_count:
        verif.append(f"Google 보조 {extra_google_count}개")
    extra_naver_count = len([t for t in (cfg.get("naverSiteVerificationExtra") or []) if str(t or "").strip()])
    if extra_naver_count:
        verif.append(f"Naver 보조 {extra_naver_count}개")
    print(f"소유확인 메타: {' · '.join(verif)}")
    wa_token = str(cfg.get("cloudflareWebAnalyticsToken") or "").strip()
    if wa_token and CLOUDFLARE_BEACON_TOKEN_RE.match(wa_token):
        wa_state = "설정됨 (전체 HTML 비콘 삽입)"
    elif wa_token:
        wa_state = "형식 오류"
    else:
        wa_state = "미설정"
    print(f"Web Analytics : Cloudflare {wa_state}")
    print(f"입장 카운터    : 홈 히어로 배지 · {VISIT_ENDPOINT} (KV TODAYPICK_STATS)")
    draft_names = [p["slug"] for p in result["posts"] if p.get("status", "draft") != "published"]
    if draft_names:
        print(f"초안(빌드 제외): {', '.join(draft_names)}")
    print("-" * 58)
    if ok:
        print("검증 결과: PASS — 오류 0건")
    else:
        print(f"검증 결과: FAIL — 오류 {len(errors)}건")
        for idx, msg in enumerate(errors[:40], 1):
            print(f"  {idx:2d}. {msg}")
        if len(errors) > 40:
            print(f"  ... 외 {len(errors) - 40}건")


def main() -> int:
    parser = argparse.ArgumentParser(description="오늘의픽 (TodayPick) 정적 사이트 빌더")
    parser.add_argument("--out", default="dist", help="출력 디렉터리 (기본: dist)")
    parser.add_argument("--no-verify", action="store_true", help="빌드 후 검증 건너뛰기")
    args = parser.parse_args()
    out_dir = (ROOT / args.out).resolve()
    try:
        result = build(out_dir)
    except Exception as exc:
        print(f"빌드 실패: {exc}", file=sys.stderr)
        return 1
    if args.no_verify:
        print(f"빌드 완료: {out_dir}")
        return 0
    ok, errors, stats = validate(result)
    print_report(result, ok, errors, stats)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
