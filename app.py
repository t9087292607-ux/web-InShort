import json
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urljoin, urlparse


import requests
from bs4 import BeautifulSoup
from flask import Flask, redirect, render_template, request, url_for

app = Flask(__name__)


CACHE_TTL_SECONDS = 60 * 60
CACHE_FILE = Path(__file__).with_name("cache.json")
PURGE_EVERY_SECONDS = 5 * 60
MIN_DELAY_SECONDS = 1.0
MAX_DELAY_SECONDS = 2.0


POSITIVE_KEYWORDS = [
    "отличн",
    "интересн",
    "рекоменд",
    "захватыва",
    "потряса",
    "великолеп",
    "увлекатель",
    "сильн",
    "глубок",
    "ярк",
    "динамич",
    "трогатель",
    "атмосфер",
    "жив",
    "напряж",
    "остроум",
    "красив",
    "мастерск",
    "продуман",
    "впечатля",
    "понравил",
    "любим",
    "вдохнов",
    "умн",
    "талантлив",
    "эмоциональн",
    "смешн",
    "супер",
]


NEGATIVE_KEYWORDS = [
    "скучн",
    "разочар",
    "плох",
    "неинтерес",
    "трата времени",
    "затянут",
    "слаб",
    "поверхност",
    "банал",
    "предсказуем",
    "нудн",
    "раздраж",
    "бессмыслен",
    "сыр",
    "недоработ",
    "клише",
    "плоск",
    "путан",
    "тяжело читать",
    "не зашло",
    "уныл",
    "монотон",
    "не понравил",
    "скомкан",
    "пуст",
    "перегруж",
    "скатил",
]


ASPECT_PATTERNS: Dict[str, List[str]] = {
    "сюжет": ["сюжет", "история", "развязк", "финал", "концовк", "повествован", "интриг"],
    "персонажи": ["персонаж", "геро", "характер", "образы", "мотивац"],
    "язык": ["язык", "стиль", "слог", "написан", "перевод", "описан", "лексик"],
    "динамика": ["динамик", "темп", "затянут", "скучн", "нудн", "медленн", "быстр"],
    "эмоции": ["эмоц", "трогатель", "вдохнов", "пережив", "атмосфер", "напряж"],
    "логика": ["логик", "правдоподоб", "несостыков", "путан", "непонят"],
}


@dataclass
class CacheEntry:
    created_at: float
    payload: dict


_cache: Dict[str, CacheEntry] = {}
_cache_loaded = False
_last_purge_ts: float = 0.0


def _now_ts() -> float:
    return time.time()


def _maybe_load_cache() -> None:
    global _cache_loaded
    if _cache_loaded:
        return
    load_cache_from_disk()
    _cache_loaded = True


def _maybe_purge(force: bool = False) -> None:
    global _last_purge_ts
    now = _now_ts()
    if not force and _last_purge_ts and (now - _last_purge_ts) < PURGE_EVERY_SECONDS:
        return
    _last_purge_ts = now
    removed = purge_expired_cache()
    if removed:
        save_cache_to_disk()


def normalize_text(s: str) -> str:
    s = (s or "").strip().lower()
    s = s.replace("ё", "е")
    s = re.sub(r"\s+", " ", s)
    return s


def cache_key(title: str, author: str) -> str:
    return f"{normalize_text(title)}||{normalize_text(author)}"


def load_cache_from_disk() -> None:
    global _cache
    if not CACHE_FILE.exists():
        return
    try:
        raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        items = {}
        for k, v in raw.items():
            if not isinstance(v, dict):
                continue
            created_at = float(v.get("created_at", 0))
            payload = v.get("payload", {})
            if created_at <= 0 or not isinstance(payload, dict):
                continue
            items[k] = CacheEntry(created_at=created_at, payload=payload)
        _cache = items
        _maybe_purge(force=True)
    except Exception:
        # Мягкий режим: если кэш битый, просто игнорируем.
        _cache = {}


def save_cache_to_disk() -> None:
    try:
        data = {k: {"created_at": v.created_at, "payload": v.payload} for k, v in _cache.items()}
        CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        # Мягкий режим: ошибки записи не должны ломать приложение.
        return


def purge_expired_cache() -> int:
    cutoff = _now_ts() - CACHE_TTL_SECONDS
    to_del = [k for k, v in _cache.items() if v.created_at < cutoff]
    for k in to_del:
        _cache.pop(k, None)
    return len(to_del)


def cache_get(key: str) -> Optional[dict]:
    _maybe_load_cache()
    _maybe_purge()
    entry = _cache.get(key)
    if not entry:
        return None
    if entry.created_at < (_now_ts() - CACHE_TTL_SECONDS):
        _cache.pop(key, None)
        save_cache_to_disk()
        return None
    return entry.payload


def cache_set(key: str, payload: dict) -> None:
    _maybe_load_cache()
    _maybe_purge()
    _cache[key] = CacheEntry(created_at=_now_ts(), payload=payload)
    save_cache_to_disk()


def polite_delay() -> None:
    time.sleep(random.uniform(MIN_DELAY_SECONDS, MAX_DELAY_SECONDS))


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.5,en;q=0.3",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
    )
    return s


def safe_get(session: requests.Session, url: str, timeout: int = 15) -> Tuple[Optional[str], Optional[str]]:
    try:
        polite_delay()
        resp = session.get(url, timeout=timeout)
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code} при запросе: {url}"
        resp.encoding = resp.encoding or "utf-8"
        return resp.text, None
    except requests.RequestException as e:
        return None, f"Ошибка сети при запросе: {url} ({e})"


def is_same_domain(url: str, domain: str) -> bool:
    try:
        return urlparse(url).netloc.endswith(domain)
    except Exception:
        return False


def pick_first_relevant_link(
    base_url: str,
    html: str,
    domain: str,
    prefer_substrings: List[str],
    query_tokens: Optional[List[str]] = None,
) -> Optional[str]:
    soup = BeautifulSoup(html, "lxml")
    candidates = []
    q = [normalize_text(t) for t in (query_tokens or []) if normalize_text(t)]
    for a in soup.select("a[href]"):
        href = a.get("href") or ""
        href = href.strip()
        if not href or href.startswith("#"):
            continue
        full = urljoin(base_url, href)
        if not is_same_domain(full, domain):
            continue
        text = normalize_text(a.get_text(" ", strip=True))
        score = 0
        for s in prefer_substrings:
            if s in full:
                score += 2
        if q:
            # бонус за совпадения слов запроса в анкоре/URL
            hay = f"{text} {normalize_text(full)}"
            score += sum(1 for t in q if t and t in hay)
        if any(s in text for s in ["книга", "роман", "повесть", "сборник"]):
            score += 1
        if len(full) > 10:
            candidates.append((score, full))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def extract_text_blocks(html: str, selectors: List[str]) -> List[str]:
    soup = BeautifulSoup(html, "lxml")
    out: List[str] = []
    for sel in selectors:
        for node in soup.select(sel):
            t = node.get_text(" ", strip=True)
            t = normalize_text(t)
            if not t:
                continue
            if len(t) < 40:
                continue
            out.append(t)
    # дедуп
    uniq = []
    seen = set()
    for t in out:
        if t in seen:
            continue
        seen.add(t)
        uniq.append(t)
    return uniq


def _extract_next_data_json(html: str) -> Optional[dict]:
    soup = BeautifulSoup(html, "lxml")
    node = soup.select_one("script#__NEXT_DATA__")
    if not node:
        return None
    raw = (node.string or "").strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except Exception:
        return None
    return None


def _walk_json(obj, visit):
    stack = [obj]
    while stack:
        cur = stack.pop()
        visit(cur)
        if isinstance(cur, dict):
            for v in cur.values():
                stack.append(v)
        elif isinstance(cur, list):
            for v in cur:
                stack.append(v)


def _is_plausible_review_text(t: str) -> bool:
    t = normalize_text(t)
    if len(t) < 40:
        return False
    # отсекаем “шумовые” куски интерфейса
    bad = [
        "в корзину",
        "добавить в корзину",
        "войти",
        "регистрация",
        "показать еще",
        "читать дальше",
        "оставить отзыв",
        "все отзывы",
        "оценка",
        "звезд",
        "звёзд",
        "cookie",
    ]
    if any(b in t for b in bad):
        # иногда в отзывах встречается слово “оценка”, поэтому не рубим совсем,
        # но сильный сигнал шума — короткие тексты.
        if len(t) < 120:
            return False
    # немного “языковой” эвристики
    if sum(1 for ch in t if "а" <= ch <= "я") < 15:
        return False
    return True


def _reviews_from_next_data(next_data: dict, limit: int) -> List[str]:
    reviews: List[str] = []

    def visit(node):
        if not isinstance(node, dict):
            return
        # Частые названия полей в next/state/json
        for key in ["text", "content", "reviewText", "review_text", "comment", "body"]:
            val = node.get(key)
            if isinstance(val, str) and _is_plausible_review_text(val):
                reviews.append(normalize_text(val))

    _walk_json(next_data, visit)

    # дедуп + лимит
    uniq = []
    seen = set()
    for t in reviews:
        if t in seen:
            continue
        seen.add(t)
        uniq.append(t)
        if len(uniq) >= limit:
            break
    return uniq


def _collect_reviews_from_pages(
    session: requests.Session,
    urls: List[str],
    selectors: List[str],
    limit: int,
) -> Tuple[List[str], Optional[str]]:
    collected: List[str] = []
    last_err: Optional[str] = None
    for u in urls:
        html, err = safe_get(session, u)
        if err or not html:
            last_err = err or last_err
            continue

        next_data = _extract_next_data_json(html)
        if next_data:
            collected.extend(_reviews_from_next_data(next_data, limit=limit))

        blocks = extract_text_blocks(html, selectors)
        for t in blocks:
            if _is_plausible_review_text(t):
                collected.append(t)

        # дедуп и ранний выход
        uniq = []
        seen = set()
        for t in collected:
            if t in seen:
                continue
            seen.add(t)
            uniq.append(t)
            if len(uniq) >= limit:
                break
        collected = uniq
        if len(collected) >= limit:
            break

    if not collected:
        return [], last_err
    return collected[:limit], None


def fetch_litres_reviews(title: str, author: str, limit: int = 20) -> Tuple[List[str], Optional[str]]:
    session = make_session()
    q = quote_plus(f"{title} {author}".strip())
    search_url = f"https://www.litres.ru/search/?q={q}"
    search_html, err = safe_get(session, search_url)
    if err or not search_html:
        return [], f"Литрес: не удалось открыть поиск ({err})."

    book_url = pick_first_relevant_link(
        base_url="https://www.litres.ru/",
        html=search_html,
        domain="www.litres.ru",
        prefer_substrings=["/book/", "/audiobook/", "/audiobook-"],
        query_tokens=[title, author],
    )
    if not book_url:
        return [], "Литрес: не удалось найти страницу книги по запросу."

    base = book_url.rstrip("/") + "/"
    review_pages = [
        base,
        urljoin(base, "otzivi/"),
        urljoin(base, "reviews/"),
    ]

    # 1–2 страницы (если сайт отдаёт параметр page)
    for p in [2]:
        review_pages.append(review_pages[1].rstrip("/") + f"/?page={p}")

    selectors = [
        # более точные попытки
        "[data-testid='review-text']",
        "[data-testid*='review'][data-testid*='text']",
        "[class*='review'][class*='text']",
        "[class*='Review'][class*='text']",
        "[class*='review__text']",
        # fallback (осторожно)
        "article",
    ]

    reviews, last_err = _collect_reviews_from_pages(session, review_pages, selectors, limit=limit)
    if not reviews:
        if last_err:
            return [], f"Литрес: не удалось получить отзывы ({last_err})."
        return [], "Литрес: отзывы не найдены (возможно, они подгружаются скриптами или требуют авторизации)."
    return reviews[:limit], None


def fetch_chitai_reviews(title: str, author: str, limit: int = 20) -> Tuple[List[str], Optional[str]]:
    session = make_session()
    q = quote_plus(f"{title} {author}".strip())
    search_url = f"https://www.chitai-gorod.ru/search?phrase={q}"
    search_html, err = safe_get(session, search_url)
    if err or not search_html:
        return [], f"Читай‑Город: не удалось открыть поиск ({err})."

    book_url = pick_first_relevant_link(
        base_url="https://www.chitai-gorod.ru/",
        html=search_html,
        domain="www.chitai-gorod.ru",
        prefer_substrings=["/product/", "/books/", "/catalog/"],
        query_tokens=[title, author],
    )
    if not book_url:
        return [], "Читай‑Город: не удалось найти страницу книги по запросу."

    base = book_url.rstrip("/") + "/"
    review_pages = [
        base,
        base + "?tab=reviews",
        urljoin(base, "reviews/"),
    ]
    # иногда отзывы отдаются отдельной страницей/пагинацией
    for p in [2]:
        review_pages.append(base + f"?tab=reviews&page={p}")

    selectors = [
        "[data-testid='review-text']",
        "[data-testid*='review'][data-testid*='text']",
        "[class*='review'][class*='text']",
        "[class*='Review'][class*='text']",
        "[class*='review__text']",
        # на некоторых страницах отзывы в карточках
        "article",
    ]

    reviews, last_err = _collect_reviews_from_pages(session, review_pages, selectors, limit=limit)
    if not reviews:
        if last_err:
            return [], f"Читай‑Город: не удалось получить отзывы ({last_err})."
        return [], "Читай‑Город: отзывы не найдены (возможно, они подгружаются скриптами)."
    return reviews[:limit], None


def count_keyword_hits(text: str, keywords: List[str]) -> int:
    return len(keyword_hits(text, keywords))


def keyword_hits(text: str, keywords: List[str]) -> set:
    """
    Возвращает множество ключей, которые "сработали" в тексте.

    Важно: мы считаем уникальные попадания на отзыв, чтобы длинный отзыв
    не "перекосил" итоговый подсчёт.
    """
    t = normalize_text(text)
    hits = set()
    for k in keywords:
        if k and k in t:
            hits.add(k)
    return hits


def aspects_in_text(text: str) -> set:
    t = normalize_text(text)
    found = set()
    for aspect, pats in ASPECT_PATTERNS.items():
        if any(p in t for p in pats):
            found.add(aspect)
    return found


def classify_review(text: str) -> Tuple[str, int, int]:
    """
    Классификация по ключевым словам:
    - label: "pos" | "neg" | "neu"
    - pos_hits / neg_hits: количество уникальных попаданий
    """
    pos = keyword_hits(text, POSITIVE_KEYWORDS)
    neg = keyword_hits(text, NEGATIVE_KEYWORDS)
    pos_n = len(pos)
    neg_n = len(neg)
    diff = pos_n - neg_n
    if diff >= 1:
        return "pos", pos_n, neg_n
    if diff <= -1:
        return "neg", pos_n, neg_n
    return "neu", pos_n, neg_n


def aspect_sentiment_scores(reviews: List[str]) -> Tuple[Dict[str, int], Dict[str, int]]:
    pos_scores = {k: 0 for k in ASPECT_PATTERNS.keys()}
    neg_scores = {k: 0 for k in ASPECT_PATTERNS.keys()}

    for r in reviews:
        label, pos_hits, neg_hits = classify_review(r)
        if pos_hits == 0 and neg_hits == 0:
            continue

        aspects = aspects_in_text(r)
        if not aspects:
            continue

        if label == "pos":
            for a in aspects:
                pos_scores[a] += 1
        elif label == "neg":
            for a in aspects:
                neg_scores[a] += 1

    return pos_scores, neg_scores


def summarize_points(reviews: List[str]) -> Tuple[List[str], List[str]]:
    positives: List[str] = []
    negatives: List[str] = []

    # агрегируем “тональность” и аспекты
    pos_reviews: List[str] = []
    neg_reviews: List[str] = []
    neutral_with_hits: List[str] = []

    for r in reviews:
        label, pos_hits, neg_hits = classify_review(r)
        if pos_hits == 0 and neg_hits == 0:
            continue
        if label == "pos":
            pos_reviews.append(r)
        elif label == "neg":
            neg_reviews.append(r)
        else:
            neutral_with_hits.append(r)

    pos_scores, neg_scores = aspect_sentiment_scores(reviews)

    def top_aspects(scores: Dict[str, int], n: int = 3) -> List[str]:
        items = [(k, v) for k, v in scores.items() if v > 0]
        items.sort(key=lambda x: x[1], reverse=True)
        return [k for k, _ in items[:n]]

    pos_top = top_aspects(pos_scores, 3)
    neg_top = top_aspects(neg_scores, 3)

    POS_TEMPLATES = {
        "сюжет": "Увлекающий сюжет и интересная подача истории.",
        "персонажи": "Запоминающиеся персонажи и живые характеры.",
        "язык": "Приятный стиль и выразительный язык.",
        "динамика": "Хороший темп: читается легко и не тянется.",
        "эмоции": "Сильная атмосфера и эмоциональный отклик.",
        "логика": "В целом понятная логика и продуманность деталей.",
    }
    NEG_TEMPLATES = {
        "сюжет": "Местами сюжет кажется предсказуемым или провисает.",
        "персонажи": "Некоторым читателям не хватило глубины персонажей.",
        "язык": "Стиль может показаться тяжеловатым или неровным.",
        "динамика": "Есть ощущения затянутости и проседания темпа.",
        "эмоции": "Эмоционально может «не зацепить» часть читателей.",
        "логика": "Встречаются спорные моменты и ощущение путанности.",
    }

    for a in pos_top:
        positives.append(POS_TEMPLATES.get(a, f"Сильная сторона: {a}."))
    for a in neg_top:
        negatives.append(NEG_TEMPLATES.get(a, f"Слабая сторона: {a}."))

    # если аспектов мало, добиваем “общими” выводами по ключевым словам
    if len(positives) < 2 and (pos_reviews or neutral_with_hits):
        positives.append(
            "В отзывах часто встречаются положительные оценки: книгу хвалят и отмечают, что она читается с интересом."
        )
    if len(negatives) < 2 and (neg_reviews or neutral_with_hits):
        negatives.append(
            "Встречается и критика: часть читателей говорит о скучных/затянутых местах или о том, что ожидания не оправдались."
        )

    return positives[:3], negatives[:3]


@app.get("/")
def index():
    _maybe_load_cache()
    _maybe_purge()
    return render_template("index.html", error=None, title="", author="")


@app.post("/analyze")
def analyze():
    _maybe_load_cache()
    _maybe_purge()
    title = (request.form.get("title") or "").strip()
    author = (request.form.get("author") or "").strip()
    if not title or not author:
        return render_template(
            "index.html",
            error="Пожалуйста, заполните название книги и автора.",
            title=title,
            author=author,
        )

    key = cache_key(title, author)
    cached = cache_get(key)
    if cached:
        return render_template(
            "results.html",
            title=title,
            author=author,
            positives=cached.get("positives", []),
            negatives=cached.get("negatives", []),
            litres_count=cached.get("litres_count", 0),
            chitai_count=cached.get("chitai_count", 0),
            warnings=cached.get("warnings", []),
            cache_status="попадание",
        )

    warnings: List[str] = []
    litres_reviews, litres_err = fetch_litres_reviews(title, author, limit=20)
    if litres_err:
        warnings.append(litres_err)

    chitai_reviews, chitai_err = fetch_chitai_reviews(title, author, limit=20)
    if chitai_err:
        warnings.append(chitai_err)

    combined = (litres_reviews or []) + (chitai_reviews or [])
    if not combined:
        positives, negatives = [], []
        warnings.append("Отзывы не найдены: попробуйте уточнить запрос (например, добавить имя/фамилию автора полностью).")
    else:
        positives, negatives = summarize_points(combined)
        if not positives and not negatives:
            warnings.append("Отзывы найдены, но по ключевым словам не удалось выделить явные сильные/слабые стороны.")

    payload = {
        "positives": positives,
        "negatives": negatives,
        "litres_count": len(litres_reviews),
        "chitai_count": len(chitai_reviews),
        "warnings": warnings,
        "created_at_iso": datetime.utcnow().isoformat() + "Z",
    }
    cache_set(key, payload)

    return render_template(
        "results.html",
        title=title,
        author=author,
        positives=positives,
        negatives=negatives,
        litres_count=len(litres_reviews),
        chitai_count=len(chitai_reviews),
        warnings=warnings,
        cache_status="промах",
    )


def _init():
    _maybe_load_cache()
    _maybe_purge(force=True)


if __name__ == "__main__":
    _init()
    app.run(host="127.0.0.1", port=5000, debug=True)


