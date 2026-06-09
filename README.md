# Reddit Pain Point Scraper

Reads Reddit post links from `Pain Points - Sheet1.csv`, appends `/.json` to
each post URL, fetches the public Reddit JSON response, and organizes posts and
comments by pain point.

Run it with:

```bash
python main.py
```

Reddit may return HTTP 403 for unauthenticated `.json` requests. For reliable
access, create a Reddit application at <https://www.reddit.com/prefs/apps>,
choose the `script` application type, and set its credentials:

```bash
export REDDIT_CLIENT_ID="your-client-id"
export REDDIT_CLIENT_SECRET="your-client-secret"
export REDDIT_USER_AGENT="script:pain-point-research:v1.0 (by /u/your_username)"
python main.py
```

Do not put the client secret directly in the source code or commit it.

Use different input and output files with:

```bash
python main.py --input posts.csv --output results.json
```

The input CSV must contain a `Post Link` column. `Platform` and `Pain Point`
are optional. The output includes post metadata, recursively parsed comments,
source information, and any fetch errors.

## Streamlit interface

Start the JSON explorer with:

```bash
uv run streamlit run app.py
```

`uv run python app.py` is also supported and automatically starts Streamlit.

Upload a raw Reddit `.json` response, paste its contents, or upload the
aggregated `reddit_data_parsed.json` output. The interface shows post details,
searchable comments, thread depth, sorting controls, and CSV/JSON downloads.
