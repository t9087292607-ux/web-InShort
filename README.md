# InShort — Book Review Summary

A small Flask app that looks up a book by **title** and **author**, collects reviews from **Chitai-Gorod**, **Labirint**, and **MyBook**, and produces a short summary:

- **Strengths** (2–3 points)
- **Weaknesses** (2–3 points)

The UI and analysis are in Russian; reviews are from Russian bookstores.

## Run

```bash
pip install -r requirements.txt
python app.py
```

Open in a browser: `http://127.0.0.1:5000/`

## Test examples

- `1984` — `George Orwell` (Джордж Оруэлл)
- `Мастер и Маргарита` — `Михаил Булгаков`
- `Преступление и наказание` — `Фёдор Достоевский`

## Search URLs (for manual checks)

- Chitai-Gorod: `https://www.chitai-gorod.ru/search?phrase=title+author`
- Labirint: `https://www.labirint.ru/search/query/`
- MyBook: `https://mybook.ru/search/books/?q=query`

## Results page

On the results page you get:

- Strong and weak sides derived from keyword analysis of the reviews.
- **Links to the review pages** on Chitai-Gorod, Labirint, and MyBook (when available), so you can read the full reviews there.

## Notes

Scraping is best-effort: site layout and protections may change, so the app does not crash—it shows a clear message when reviews could not be fetched and suggests refining the query (e.g. full author name or different spelling).
