#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
아울북 도서 모니터링 수집기 v6
- 매시간 GitHub Actions에서 실행
- 교보 종합 주간 베스트 + 어린이(초등) 분야 베스트를 실제 목록에서 직접 탐색
- 교보/YES24/알라딘 공개 리뷰 본문을 브라우저 렌더링까지 포함해 수집
- 순위권 밖/미수집은 0이 아니라 null로 저장
"""
from __future__ import annotations

import json
import re
import time
import html as html_lib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
BOOKS_PATH = ROOT / "books.json"
LATEST_PATH = DATA / "latest.json"
HISTORY_PATH = DATA / "history.jsonl"

KST = timezone(timedelta(hours=9))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0 Safari/537.36")

session = requests.Session()
session.headers.update({
    "User-Agent": UA,
    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.7",
    "Cache-Control": "no-cache",
})

def get(url, *, timeout=25, referer=None):
    headers = {"Referer": referer} if referer else None
    r = session.get(url, timeout=timeout, headers=headers)
    r.raise_for_status()
    return r

def text_clean(s):
    s = html_lib.unescape(s or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s

def as_int(v):
    if v is None:
        return None
    m = re.search(r"-?\d[\d,]*", str(v))
    if not m:
        return None
    try:
        return int(m.group(0).replace(",", ""))
    except Exception:
        return None

def positive_rank(v):
    # A rank must be an explicit positive integer, not a substring of a metric.
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return v if v > 0 else None
    if not isinstance(v, str):
        return None
    match = re.fullmatch(r'\s*([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\s*(?:위)?\s*', v)
    if not match:
        return None
    n = int(match.group(1).replace(',', ''))
    return n if n > 0 else None

def unique(seq):
    out, seen = [], set()
    for x in seq:
        if x and x not in seen:
            seen.add(x); out.append(x)
    return out

def compact_history_snapshot(snap):
    """그래프에 필요한 숫자만 남긴 작은 히스토리 행."""
    def pick(store, names):
        src = snap.get(store) or {}
        fields = list(names) + ["overallRankStatus", "childrenRankStatus", "overallRankSource", "childrenRankSource", "rankValidationIssues"]
        return {k: src.get(k) for k in fields if k in src}

    return {
        "t": snap.get("t"),
        "book": snap.get("book"),
        "title": snap.get("title"),
        "isbn": snap.get("isbn"),
        "kyobo": pick("kyobo", [
            "overallRank", "childrenRank", "reviewCount", "reviewScore",
            "onlineStock", "storeStockTotal"
        ]),
        "yes24": pick("yes24", [
            "overallRank", "childrenRank", "reviewCount", "reviewScore", "salesIndex"
        ]),
        "aladin": pick("aladin", [
            "overallRank", "childrenRank", "reviewCount", "reviewScore",
            "commentCount", "salesPoint"
        ]),
    }

def rewrite_history(new_rows, now):
    """기존 상세 스냅샷을 보존하고 새 지표 행을 추가."""
    cutoff = datetime.min.replace(tzinfo=KST)  # preserve existing historical dates
    kept = {}

    if HISTORY_PATH.exists():
        with HISTORY_PATH.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    t = row.get("t")
                    book = row.get("book")
                    if not t or not book:
                        continue
                    dt = datetime.fromisoformat(t)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=KST)
                    if dt < cutoff:
                        continue
                    kept[(book, t)] = row
                except Exception:
                    continue

    for row in new_rows:
        small = compact_history_snapshot(row)
        if small.get("book") and small.get("t"):
            key = (small["book"], small["t"])
            # A retry at the same timestamp must not erase existing detail fields.
            old = kept.get(key, {})
            merged = {**old, **small}
            for store in ("kyobo", "yes24", "aladin"):
                merged[store] = {**(old.get(store) or {}), **(small.get(store) or {})}
            kept[key] = merged

    rows = sorted(kept.values(), key=lambda x: (x.get("t") or "", x.get("book") or ""))
    # Write beside the destination so interrupted collection cannot truncate history.
    temporary = HISTORY_PATH.with_suffix(".jsonl.tmp")
    with temporary.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    temporary.replace(HISTORY_PATH)

# ---------- 상품 ID ----------
def discover_kyobo(isbn):
    # JSON 검색을 1순위로 사용
    try:
        j = get(
            "https://www.kyobobook.co.kr/api/gw/aco/search/commodity"
            f"?keyword={quote(isbn)}&gbCode=TOT&page=1"
        ).json()
        docs = (((j or {}).get("data") or {}).get("resultDocuments") or [])
        for d in docs:
            if str(d.get("cmdtcode") or "") == isbn and d.get("sale_CMDTID"):
                return str(d["sale_CMDTID"])
        # Do not assign an unrelated search result to this ISBN.
    except Exception:
        pass

    try:
        h = get(f"https://search.kyobobook.co.kr/search?keyword={quote(isbn)}&gbCode=TOT&target=total").text
        return None  # Search HTML alone does not establish ISBN identity.
    except Exception:
        return None

def discover_yes24(isbn):
    try:
        h = get(f"https://www.yes24.com/Product/Search?domain=ALL&query={quote(isbn)}").text
        ids = re.findall(r"/Product/Goods/(\d+)", h, re.I)
        return ids[0] if ids else None
    except Exception:
        return None

def discover_aladin(isbn):
    try:
        h = get(f"https://www.aladin.co.kr/shop/wproduct.aspx?ISBN={quote(isbn)}").text
        ids = re.findall(r"ItemId=(\d+)", h, re.I)
        return ids[0] if ids else None
    except Exception:
        return None

# ---------- 순위 ----------
def extract_ids_from_html(html, patterns):
    vals = []
    for p in patterns:
        vals.extend(re.findall(p, html, re.I))
    return unique(vals)

def kyobo_rank_maps(books):
    from selenium.webdriver.support.ui import WebDriverWait
    targets = {str(b["kyobo"]) for b in books if b.get("kyobo")}
    def scan(base):
        found, seen = {}, set()
        for page in range(1, 51):
            url = f"{base}?page={page}&pcMode=on"
            try:
                d = get_driver()
                d.get(url)
                WebDriverWait(d, 12).until(lambda x: x.execute_script(
                    "return document.querySelectorAll('.prod_item').length") > 0)
                rows = d.execute_script("""
                    return Array.from(document.querySelectorAll('.prod_item')).map(el => {
                        const rank = el.querySelector('.rank, .rank_num, .badge_rank');
                        const link = el.querySelector('a[href*="/detail/"]');
                        const id = (link && link.href.match(/S[0-9]+/)) ||
                            el.outerHTML.match(/S[0-9]{8,}/);
                        const r = rank && rank.innerText.trim().match(/^([0-9]+)$/);
                        return [id && id[0], r && Number(r[1])];
                    }).filter(x => x[0] && x[1]);
                """) or []
                if not rows:
                    print(f"[kyobo rank] no explicit ranks: {url}")
                    break
                fresh = [(pid, rank) for pid, rank in rows if pid not in seen]
                if not fresh:
                    break
                if page > 1 and min(r for _, r in fresh) <= 1:
                    print(f"[kyobo rank] pagination rank reset: {url}")
                    break
                for pid, rank in fresh:
                    seen.add(pid)
                    if pid in targets:
                        found[pid] = rank
                if targets.issubset(found):
                    break
            except Exception as e:
                print(f"[kyobo rank] {url}: {e}")
                break
        print(f"[kyobo rank] scanned {len(seen)}, matched {len(found)}")
        return found
    return scan("https://store.kyobobook.co.kr/bestseller/online/weekly/domestic"), scan("https://store.kyobobook.co.kr/bestseller/online/weekly/domestic/42")

def yes24_rank_maps(books):
    # Product rank module supplies explicit ranks; generic link order is not evidence.
    return {}, {}

def aladin_rank_maps(books):
    # Only explicitly labelled weekly ranks on product pages are accepted.
    return {}, {}

# ---------- Selenium: 공개 리뷰 본문 ----------
_DRIVER = None

def get_driver():
    global _DRIVER
    if _DRIVER is not None:
        return _DRIVER

    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    opt = Options()
    opt.add_argument("--headless=new")
    opt.add_argument("--no-sandbox")
    opt.add_argument("--disable-dev-shm-usage")
    opt.add_argument("--disable-gpu")
    opt.add_argument("--window-size=1440,1200")
    opt.add_argument(f"--user-agent={UA}")
    opt.add_argument("--lang=ko-KR")
    opt.page_load_strategy = "eager"
    _DRIVER = webdriver.Chrome(options=opt)
    _DRIVER.set_page_load_timeout(35)
    return _DRIVER

DATE_RE = re.compile(r"20\d{2}[.\-/]\d{1,2}[.\-/]\d{1,2}")

def review_candidates_from_dom(driver, store, limit=5):
    """
    각 서점 리뷰 영역 주변의 실제 렌더링 DOM에서 리뷰 카드 후보를 찾는다.
    클래스명이 바뀌어도 review/comment/klover 키워드 + 날짜/본문 길이로 재필터링.
    """
    selectors = {
        "kyobo": [
            "[class*='klover'] [class*='comment']",
            "[class*='klover'] [class*='review']",
            "[id*='klover'] [class*='comment']",
            "[class*='review'] [class*='comment']",
            "[class*='review_item']", "[class*='comment_item']",
        ],
        "aladin": [
            "[class*='review']", "[id*='review']",
            "[class*='Ere_prod_mblog']", "[class*='blog']",
            "[class*='MyReview']", "[class*='myreview']",
        ],
        "yes24": [
            "[class*='review']", "[id*='review']",
            "[class*='cmt']", "[class*='rvw']",
        ],
    }[store]

    js = """
    const sels = arguments[0];
    const out = [];
    for (const s of sels) {
      for (const el of document.querySelectorAll(s)) {
        const t = (el.innerText || '').trim();
        if (t) out.push(t);
      }
    }
    return out;
    """
    raw = driver.execute_script(js, selectors) or []

    # Only review-specific DOM candidates; unrelated page dates are not review evidence.
    out, seen = [], set()
    trash = (
        "리뷰 작성", "리뷰 신고", "구매자", "신고", "도움이", "펼쳐보기",
        "접어보기", "최신순", "공감순", "상품정보", "배송", "장바구니"
    )

    for txt in raw:
        txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
        if len(txt) < 18 or len(txt) > 3000:
            continue
        # 날짜가 있거나, 리뷰 클래스에서 뽑힌 충분한 문장만 허용
        if not DATE_RE.search(txt):
            continue

        lines2 = [x.strip() for x in txt.splitlines() if x.strip()]
        content_lines = []
        date = None
        author = None
        score = None

        for ln in lines2:
            if date is None:
                dm = DATE_RE.search(ln)
                if dm:
                    date = dm.group(0).replace(".", "-").replace("/", "-")
                    continue
            sm = re.search(r"(?:평점|별점)\s*([0-9.]+)", ln)
            if sm and score is None:
                try: score = float(sm.group(1))
                except: pass
                continue
            if len(ln) <= 32 and ("*" in ln or re.fullmatch(r"[A-Za-z0-9가-힣._*-]{2,32}", ln)):
                if author is None and not any(t in ln for t in trash):
                    author = ln
                    continue
            if any(ln == t for t in trash):
                continue
            if ln.startswith(("리뷰 ", "회원리뷰", "Klover 리뷰", "100자평")) and len(ln) < 40:
                continue
            content_lines.append(ln)

        content = " ".join(content_lines)
        content = re.sub(r"\s+", " ", content).strip()
        # 너무 긴 섹션 전체가 잡혔으면 버림
        if any(marker in content for marker in ("AI 연관 추천", "출간 기념 이벤트", "증정상품이 발송", "툴팁 열기")):
            continue
        if len(content) < 15 or len(content) > 1200:
            continue

        # 동일 리뷰 중복 제거
        key = re.sub(r"\W+", "", content)[:120]
        if len(key) < 12 or key in seen:
            continue
        seen.add(key)

        out.append({
            "author": author or f"{store} 회원",
            "date": date,
            "score": score,
            "content": content[:1000],
        })
        if len(out) >= limit:
            break
    return out

def selenium_reviews(store, url, review_link=None, limit=5):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC

    d = get_driver()
    if review_link and not review_link.startswith(('https://', 'http://')):
        review_link = None
    target = review_link or url
    d.get(target)
    time.sleep(1.5)

    # lazy-load 리뷰가 내려가야 생기는 사이트 대응
    for ratio in (.35, .65, .9, 1.0):
        try:
            d.execute_script(f"window.scrollTo(0, document.body.scrollHeight*{ratio});")
            time.sleep(.45)
        except Exception:
            pass

    # 상품 페이지에 리뷰 버튼이 있으면 클릭
    if not review_link:
        labels = {
            "kyobo": ["Klover 리뷰", "리뷰"],
            "aladin": ["리뷰"],
            "yes24": ["회원리뷰", "리뷰"],
        }[store]
        for label in labels:
            try:
                els = d.find_elements(By.XPATH, f"//*[self::a or self::button][contains(normalize-space(.), '{label}')]")
                if els:
                    d.execute_script("arguments[0].click();", els[0])
                    time.sleep(1.2)
                    for ratio in (.7, 1.0):
                        d.execute_script(f"window.scrollTo(0, document.body.scrollHeight*{ratio});")
                        time.sleep(.4)
                    break
            except Exception:
                pass

    return review_candidates_from_dom(d, store, limit)

# ---------- 서점별 상세 ----------
def collect_kyobo(book, overall, children):
    pid = str(book["kyobo"])
    isbn = book["isbn"]
    url = f"https://product.kyobobook.co.kr/detail/{pid}"
    out = {
        "id": pid, "url": url,
        "overallRank": positive_rank(overall),
        "childrenRank": positive_rank(children),
        "rankBasis": "종합 주간 베스트 / 어린이 전체 주간 베스트",
    }

    # 상단 JSON
    try:
        j = get(f"https://product.kyobobook.co.kr/api/gw/pdt/v2/product/component/{pid}/top").json()
        top = (((j or {}).get("data") or {}).get("top") or {})
        info = top.get("info") or {}
        out["rank"] = []
        if "weeklyBest" not in info:
            out["rankError"] = "Kyobo weeklyBest field missing from product API"
        weekly_best = info.get("weeklyBest")
        if weekly_best is not None and not isinstance(weekly_best, list):
            out["rankError"] = "Kyobo weeklyBest has invalid format"
        for item in weekly_best if isinstance(weekly_best, list) else []:
            if not isinstance(item, dict):
                out["rankError"] = "Kyobo weeklyBest contains invalid entries"
                continue
            label = str(item.get("label") or "").strip()
            rank = positive_rank(item.get("rank"))
            if not rank:
                continue
            out["rank"].append({"label": label, "rank": rank})
            if label in ("국내도서", "종합", "국내도서 종합"):
                out["overallRank"] = rank
                out["overallRankSource"] = "weeklyBest API"
            elif label in ("어린이", "어린이 종합"):
                out["childrenRank"] = rank
                out["childrenRankSource"] = "weeklyBest API"
        review = info.get("review") or {}
        out["reviewCount"] = as_int(review.get("count"))
        try: out["reviewScore"] = float(review.get("score")) if review.get("score") is not None else None
        except: out["reviewScore"] = None
    except Exception as e:
        out["detailError"] = str(e)

    # 재고
    try:
        j = get(f"https://product.kyobobook.co.kr/api/gw/pdt/v2/product/{pid}/location-inventory").json()
        stores = []
        for group in (j.get("data") or []):
            for s in (group.get("list") or []):
                stores.append({
                    "name": s.get("strName"),
                    "stock": as_int(s.get("realInvnQntt")),
                    "address": text_clean(s.get("strAdrs") or ""),
                })
        out["stores"] = stores
        out["storeStockTotal"] = sum(x["stock"] for x in stores) if stores and all(x["stock"] is not None for x in stores) else None
    except Exception as e:
        out["inventoryError"] = str(e)

    try:
        j = get(f"https://product.kyobobook.co.kr/api/gw/pdt/v2/product/{pid}").json()
        p = (j.get("data") or {})
        info = p.get("info") or {}
        out["onlineStock"] = as_int(info.get("realInvnQntt"))
        policy = p.get("policy") or {}
        out["likeCount"] = as_int(policy.get("likeCount"))
        out["flags"] = {k: policy.get(k) for k in ("mdChoice", "soldout", "reStock", "todayBook", "limitSale", "coupon")}
    except Exception as e:
        out["productError"] = str(e)

    # Related books and review statistics: independent public endpoints.
    try:
        barcode = isbn
        if barcode:
            related = get(f"https://product.kyobobook.co.kr/api/ai/picks-bought-together?barcode={quote(str(barcode))}&ejk_gb=KOR&size=10", referer=url).json()
            out["boughtTogether"] = [{"title": x.get("book_nm"), "author": x.get("author_nm"), "id": x.get("sale_cmdtid")} for x in (related.get("persona") or []) if isinstance(x, dict) and x.get("book_nm")]
    except Exception as e:
        out["relatedError"] = str(e)
    try:
        stats = get(f"https://product.kyobobook.co.kr/api/gw/shrd/review/Statistics?saleCmdtid={pid}&saleCmdtids={pid}", referer=url).json().get("data") or {}
        out["reviewStats"] = {k: stats.get(k) for k in ("whlRevwCont", "buyRevwNumc", "revwRvgrAvg", "revwRvgrNumc1", "revwRvgrNumc2", "revwRvgrNumc3", "revwRvgrNumc4")}
    except Exception as e:
        out["reviewStatsError"] = str(e)

    return out

def collect_yes24(book, overall, children):
    gid = str(book["yes24"])
    url = f"https://www.yes24.com/product/goods/{gid}"
    h = get(url).text
    soup = BeautifulSoup(h, "html.parser")
    t = text_clean(soup.get_text(" ", strip=True))

    out = {
        "id": gid, "url": url,
        "cover": f"https://image.yes24.com/goods/{gid}/XL",
        "overallRank": positive_rank(overall),
        "childrenRank": positive_rank(children),
        "rankBasis": "국내도서 종합 베스트 / 어린이 종합 베스트",
    }

    out["rank"] = []
    categories = unique(re.findall(r"BestSellerRank_Book/\d+/\?categoryNumber=(\d+)", h, re.I))
    if not categories:
        out["rankError"] = "YES24 rank module reference not found"
    module_errors = []
    for cat in categories:
        try:
            module = get(f"https://www.yes24.com/Product/addModules/BestSellerRank_Book/{gid}/?categoryNumber={cat}&FreePrice=N", referer=url).text
            for el in BeautifulSoup(module, "html.parser").select(".gd_best"):
                label = text_clean(el.get_text(" ", strip=True))
                out.setdefault("rankText", []).append(label)
                for name, n in re.findall(r"([가-힣() ]+?)\s*([\d,]+)위", label):
                    name = re.sub(r"^베스트\s+", "", name.strip()).strip()
                    rank = positive_rank(n)
                    if rank:
                        out["rank"].append({"label": name, "rank": rank})
                        if name in ("어린이", "어린이 종합"): out["childrenRank"] = rank
                        elif name in ("종합", "국내도서", "국내도서 종합"): out["overallRank"] = rank
        except Exception as e:
            module_errors.append(f"category {cat}: {type(e).__name__}: {e}")
    if module_errors:
        out["rankError"] = "; ".join(module_errors)
    elif categories and not out["rank"]:
        out["rankError"] = "YES24 rank modules returned no explicit rank"
    m = re.search(r"판매지수\s*([\d,]+)", t)
    out["salesIndex"] = as_int(m.group(1)) if m else None

    # YES24: 회원리뷰 총합이 아니라 '종이책 리뷰' 또는 리뷰/한줄평의 첫 숫자
    rc = None
    for pat in [
        r"종이책\s*리뷰\s*\(\s*([\d,]+)\s*건",
        r"리뷰/한줄평\s*\(\s*([\d,]+)\s*/\s*[\d,]+\s*\)",
        r"리뷰\s*\(\s*([\d,]+)\s*건\s*\)",
    ]:
        m = re.search(pat, t)
        if m:
            rc = as_int(m.group(1)); break
    out["reviewCount"] = rc

    m = re.search(r"(?:리뷰\s*)?총점\s*([0-9.]+)", t)
    try: out["reviewScore"] = float(m.group(1)) if m else None
    except: out["reviewScore"] = None

    return out

def collect_aladin(book, overall, children):
    isbn = book["isbn"]
    aid = str(book.get("aladinItemId") or "")
    url = f"https://www.aladin.co.kr/shop/wproduct.aspx?ItemId={aid}" if aid else f"https://www.aladin.co.kr/shop/wproduct.aspx?ISBN={quote(isbn)}"
    h = get(url).text
    soup = BeautifulSoup(h, "html.parser")
    t = text_clean(soup.get_text(" ", strip=True))

    out = {
        "url": url, "itemId": aid or None,
        "overallRank": positive_rank(overall),
        "childrenRank": positive_rank(children),
        "rankBasis": "주간 베스트 종합 / 어린이",
    }

    m = re.search(r"(?:Sales\s*Point|세일즈포인트)\s*:?\s*([\d,]+)", t, re.I)
    out["salesPoint"] = as_int(m.group(1)) if m else None

    head = t.split("기본정보", 1)[0][:20000]
    out["rank"] = []
    for name, period, n in re.findall(r"([가-힣A-Za-z0-9/ ]{1,20}?)\s*(주간|월간)\s*([\d,]+)위", head):
        rank = positive_rank(n)
        if rank:
            out["rank"].append({"label": name.strip(), "period": period, "rank": rank})
            if period == "주간":
                if name.strip() in ("어린이", "어린이 종합"): out["childrenRank"] = rank
                elif name.strip() in ("종합", "국내도서", "국내도서 종합"): out["overallRank"] = rank
    if not out["rank"]:
        out["rankError"] = "No explicit product-page rank found"
    m = re.search(r"100자평\s*\(\s*([\d,]+)\s*\)\s*리뷰\s*\(\s*([\d,]+)\s*\)", t)
    if m:
        out["commentCount"] = as_int(m.group(1))
        out["reviewCount"] = as_int(m.group(2))
    else:
        out["commentCount"] = None
        out["reviewCount"] = None

    m = re.search(r"별점\s*([0-9.]+)", t)
    try: out["reviewScore"] = float(m.group(1)) if m else None
    except: out["reviewScore"] = None

    return out

def dedicated_reviews(store, book):
    rows = []
    if store == "kyobo":
        pid = book["kyobo"]
        for page in range(1, 11):
            data = get(f"https://product.kyobobook.co.kr/api/gw/shrd/review/list?page={page}&pageLimit=50&reviewSort=002&revwPatrCode=001&saleCmdtid={pid}").json()["data"]
            items = data.get("reviewList") or []
            for item in items:
                body = text_clean(item.get("revwCntt"))
                if body:
                    rows.append(dict(id=str(item["revwNum"]) if item.get("revwNum") is not None else None, content=body, date=str(item.get("cretDttm") or "")[:10], author=item.get("mmbrId"), score=item.get("revwRvgr")))
            if len(items) < 50: break
    elif store == "yes24":
        gid = book["yes24"]
        for page in range(1, 11):
            url = f"https://www.yes24.com/Product/communityModules/GoodsReviewList/{gid}?goodsSetYn=N&Sort=1&PageNumber={page}"
            soup = BeautifulSoup(get(url, referer=f"https://www.yes24.com/product/goods/{gid}").text, "html.parser")
            cards = soup.select(".reviewInfoGrp")
            for card in cards:
                body = card.select_one(".reviewInfoBot.origin .review_cont, .review_cont")
                date = card.select_one(".txt_date")
                if body and date:
                    rows.append(dict(content=text_clean(body.get_text(" ", strip=True)), date=date.get_text(strip=True)))
            if not cards or not any(int(n)>page for n in re.findall(r"PageNumber=(\d+)", str(soup))): break
    else:
        aid = book["aladinItemId"]
        for kind in ("MyReview", "CommentReview"):
            for start in range(1, 1001, 100):
                url = f"https://www.aladin.co.kr/ucl/shop/product/ajax/GetCommunityListAjax.aspx?ProductItemId={aid}&itemId={aid}&communitytype={kind}&nStart={start}&nEnd={start+99}&IsOrderTime=true&pageCount=100"
                soup = BeautifulSoup(get(url, referer=f"https://www.aladin.co.kr/shop/wproduct.aspx?ItemId={aid}").text, "html.parser")
                cards = soup.select(".hundred_list")
                for card in cards:
                    body = card.select_one('[id^="divPaper"], [id^="paperShort_"]')
                    date = DATE_RE.search(card.get_text(" ", strip=True))
                    if body and date:
                        rows.append(dict(content=text_clean(body.get_text(" ", strip=True)), date=date.group(), type=kind))
                if len(cards)<100: break
    unique_rows = {}
    for row in rows:
        if row.get("content"):
            unique_rows[(row.get("id"), row.get("type"), row.get("date"), row["content"])] = row
    return list(unique_rows.values())

def atomic_json_write(path, value, newline=False):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + ("\n" if newline else ""), encoding="utf-8")
    temporary.replace(path)


def save_reviews(book, snap):
    path = DATA / "reviews" / (book["id"] + ".json")
    path.parent.mkdir(exist_ok=True)
    previous = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(previous, dict) or any(
        not isinstance(previous.get(store, []), list)
        or any(not isinstance(row, dict) for row in previous.get(store, []))
        for store in ("kyobo", "yes24", "aladin")
    ):
        raise ValueError(f"Invalid existing review data: {path}; refusing to overwrite")
    # Preserve unrelated metadata from older review-file schemas.
    result = {**previous, "updated": snap["t"], "errors": {}}
    for store in ("kyobo", "yes24", "aladin"):
        try:
            rows = dedicated_reviews(store, book)
            if not rows and ((snap.get(store, {}).get("reviewCount") or 0)>0 or (store == "aladin" and (snap.get(store, {}).get("commentCount") or 0)>0)):
                if store in ("kyobo", "yes24", "aladin") and snap.get(store, {}).get("url"):
                    # Fall back to the public rendered review section for every bookstore.
                    rows = selenium_reviews(store, snap[store]["url"], limit=5)
                if not rows:
                    raise ValueError("Review count positive but no review bodies parsed")
            # Keep previously collected review bodies when the public endpoint is paginated.
            merged = {}
            for row in rows + previous.get(store, []):
                if row.get("content"):
                    key = (row.get("type"), row.get("date"), row["content"])
                    if key not in merged:
                        merged[key] = row
            result[store] = list(merged.values())
        except Exception as e:
            result[store] = previous.get(store, [])
            result["errors"][store] = str(e)
        if store in snap:
            snap[store]["reviews"] = result[store][:5]
            if store in result["errors"]:
                snap[store]["reviewContentError"] = result["errors"][store]
    atomic_json_write(path, result)

def validate_ranks(store, info):
    candidates = {"overallRank": set(), "childrenRank": set()}
    evidence = info.get("rank")
    # Reject malformed containers rather than aborting the entire collection.
    for item in evidence if isinstance(evidence, (list, tuple)) else []:
        if not isinstance(item, dict):
            continue
        period = str(item.get("period") or "").strip()
        if (store == "aladin" and period != "주간") or (period and period != "주간"):
            continue
        label = re.sub(r"^베스트\s+", "", str(item.get("label") or "").strip())
        label = re.sub(r"\s+", " ", label).strip()
        field = ("childrenRank" if label in ("어린이", "어린이 종합", "어린이 전체")
                 else "overallRank" if label in ("종합", "국내도서", "국내도서 종합") else None)
        rank = positive_rank(item.get("rank"))
        if field and rank:
            candidates[field].add(rank)
    issues = []
    for field, values in candidates.items():
        if len(values) == 1:
            rank = next(iter(values))
            if info.get(field) != rank:
                issues.append(field + ": explicit rank restored")
            info[field] = rank
            info[field + "Status"] = "explicit_source"
            info[field + "Source"] = {"kyobo": "weeklyBest API", "yes24": "BestSellerRank_Book", "aladin": "explicit weekly product rank"}[store]
        elif len(values) > 1:
            info[field] = None
            info[field + "Status"] = "conflicting_source"
            info.pop(field + "Source", None)
            issues.append(field + ": conflicting explicit ranks")
        else:
            info[field] = None
            info[field + "Status"] = "not_verified"
            info.pop(field + "Source", None)
    if issues:
        info["rankValidationIssues"] = issues
    else:
        info.pop("rankValidationIssues", None)
    return issues

def main():
    DATA.mkdir(exist_ok=True)
    books = json.loads(BOOKS_PATH.read_text(encoding="utf-8"))
    latest = {}
    if LATEST_PATH.exists():
        latest = json.loads(LATEST_PATH.read_text(encoding="utf-8"))
        if not isinstance(latest, dict):
            raise ValueError("Existing latest data must be a JSON object; refusing to overwrite")

    changed = False
    for i, b in enumerate(books, 1):
        print(f"[ID {i}/{len(books)}] {b['title']}")
        if not b.get("kyobo"):
            x = discover_kyobo(b["isbn"])
            if x: b["kyobo"] = x; changed = True
        if not b.get("yes24"):
            x = discover_yes24(b["isbn"])
            if x: b["yes24"] = x; changed = True
        if not b.get("aladinItemId"):
            x = discover_aladin(b["isbn"])
            if x: b["aladinItemId"] = x; changed = True

    if changed:
        atomic_json_write(BOOKS_PATH, books, newline=True)

    print("[RANK] Kyobo")
    ko, kc = {}, {}  # explicit product API only
    print("[RANK] YES24")
    yo, yc = {}, {}  # no inferred ranks
    print("[RANK] Aladin")
    ao, ac = {}, {}  # no inferred ranks

    now = datetime.now(KST).replace(microsecond=0)
    history_rows = []

    for i, b in enumerate(books, 1):
        print(f"[BOOK {i}/{len(books)}] {b['title']}")
        snap = {
            "t": now.isoformat(),
            "book": b["id"],
            "title": b["title"],
            "isbn": b["isbn"],
        }

        if b.get("kyobo"):
            try:
                pid = str(b["kyobo"])
                snap["kyobo"] = collect_kyobo(b, ko.get(pid), kc.get(pid))
            except Exception as e:
                snap["kyoboError"] = f"{type(e).__name__}: {e}"

        else:
            snap["kyoboError"] = "Product ID unavailable; ISBN match not established"

        if b.get("yes24"):
            try:
                gid = str(b["yes24"])
                snap["yes24"] = collect_yes24(b, yo.get(gid), yc.get(gid))
            except Exception as e:
                snap["yes24Error"] = f"{type(e).__name__}: {e}"

        else:
            snap["yes24Error"] = "Product ID unavailable"

        try:
            aid = str(b.get("aladinItemId") or "")
            snap["aladin"] = collect_aladin(b, ao.get(aid), ac.get(aid))
        except Exception as e:
            snap["aladinError"] = f"{type(e).__name__}: {e}"

        for store in ("kyobo", "yes24", "aladin"):
            info = snap.get(store)
            if info is not None:
                for issue in validate_ranks(store, info):
                    print("[RANK VALIDATION]", b["id"], store, issue)
        try:
            save_reviews(b, snap)
        except Exception as e:
            # Preserve invalid or inaccessible review files and continue collecting other books.
            snap["reviewStorageError"] = f"{type(e).__name__}: {e}"
            print("[REVIEW STORAGE ERROR]", b["id"], snap["reviewStorageError"])
        latest[b["id"]] = snap
        history_rows.append(snap)
        time.sleep(.18)

    atomic_json_write(LATEST_PATH, latest, newline=True)
    rewrite_history(history_rows, now)

    try:
        if _DRIVER is not None:
            _DRIVER.quit()
    except Exception:
        pass

    print(f"DONE {now.isoformat()} / {len(books)} books")

if __name__ == "__main__":
    main()
