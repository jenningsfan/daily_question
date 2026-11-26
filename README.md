# Two a day: Further Maths practice

A daily Mechanics question and Discrete question from AQA Further Maths past papers (June 2019 to 2025).
The pair is picked from the date, so it is the same all day, and every question is used once before any repeats.

## 1. Build the question images (once)

You need Python 3.9+.

    pip install pdfplumber pypdfium2 pillow numpy
    python split_papers.py --debug

This downloads each paper and mark scheme into `pdfs/`, cuts them into one image per question, and writes
`questions.json` plus `q/...` and `ms/...` beside `index.html`.

**Check the `debug/` folder on the first run.** Each image is a page with red lines where it thinks a question
starts, green lines where it crops, and a blue box showing where it looks for question numbers.
The script prints the number of questions found per paper, so any paper with an odd count stands out.

## 2. View it

    python3 -m http.server 8000

Open http://localhost:8000. To publish with GitHub Pages, push these root-level files and folders,
then select your branch and `/(root)` under **Settings → Pages**. For Netlify or Cloudflare Pages,
deploy the repository root. Note the questions are AQA's copyright, so a private or
password-protected host is the safer choice.

## If a paper splits badly

Tune with flags (all are fractions of the page unless stated), then re-run:

| Problem | Flag |
|---|---|
| Question numbers not found (QP) | `--qp-margin 0.16` (widen the number zone) |
| Question numbers not found (MS) | `--ms-margin 0.22` |
| Header or footer text appears in crops | `--qp-top`, `--qp-bottom`, `--ms-top`, `--ms-bottom` |
| Top of a question is clipped | `--pad-qp 20` / `--pad-ms 10` (points) |
| Diagrams squashed by the blank-space shortening | `--collapse-over 0` (turns it off) |
| Just one year is wrong | `--years 2021` |

If detection still fails for one paper, add its question start positions by hand in `overrides.json`
(page number counted from 1, y in points from the top of the page, in question order):

    { "mechanics/2021/QP": [[3, 96.5], [3, 410.2], [4, 120.0]] }

Keys are `topic/year/QP` or `topic/year/MS`.
