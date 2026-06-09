import csv
import io
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import streamlit as st
from streamlit.runtime.scriptrunner import get_script_run_ctx

from main import parse_reddit_response


if __name__ == "__main__" and get_script_run_ctx(suppress_warning=True) is None:
    try:
        exit_code = subprocess.call(
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                str(Path(__file__).resolve()),
                *sys.argv[1:],
            ]
        )
    except KeyboardInterrupt:
        exit_code = 0
    raise SystemExit(exit_code)


st.set_page_config(
    page_title="Reddit JSON Explorer",
    page_icon="R",
    layout="wide",
)


def load_json(raw_text):
    if not raw_text or not raw_text.strip():
        raise ValueError("No JSON data was provided.")
    return json.loads(raw_text)


def normalize_payload(payload):
    """Accept raw Reddit JSON, one parsed post, or scraper aggregate output."""
    if isinstance(payload, list):
        return [parse_reddit_response(payload)]

    if not isinstance(payload, dict):
        raise ValueError("Expected a Reddit JSON list or parsed JSON object.")

    if "post" in payload and "comments" in payload:
        return [payload]

    grouped = payload.get("posts_by_pain_point")
    if isinstance(grouped, dict):
        posts = []
        for pain_point, entries in grouped.items():
            for entry in entries:
                normalized = dict(entry)
                normalized.setdefault("source", {})["pain_point"] = pain_point
                posts.append(normalized)
        return posts

    raise ValueError(
        "Unsupported JSON structure. Upload a Reddit /.json response or this "
        "scraper's parsed output."
    )


def friendly_date(value):
    if not value:
        return "Unknown"
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime(
            "%d %b %Y, %H:%M UTC"
        )
    except (ValueError, AttributeError):
        return str(value)


def comments_to_csv(comments):
    output = io.StringIO()
    fields = [
        "id",
        "parent_id",
        "depth",
        "author",
        "body",
        "score",
        "created_utc",
        "permalink",
    ]
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(comments)
    return output.getvalue()


def apply_comment_filters(comments, query, minimum_score, max_depth, sort_by):
    query = query.casefold().strip()
    filtered = [
        comment
        for comment in comments
        if (comment.get("score") or 0) >= minimum_score
        and (comment.get("depth") or 0) <= max_depth
        and (
            not query
            or query in (comment.get("body") or "").casefold()
            or query in (comment.get("author") or "").casefold()
        )
    ]

    if sort_by == "Highest score":
        return sorted(filtered, key=lambda item: item.get("score") or 0, reverse=True)
    if sort_by == "Newest":
        return sorted(
            filtered, key=lambda item: item.get("created_utc") or "", reverse=True
        )
    if sort_by == "Oldest":
        return sorted(filtered, key=lambda item: item.get("created_utc") or "")
    return filtered


def render_post(parsed):
    post = parsed.get("post", {})
    comments = parsed.get("comments", [])
    source = parsed.get("source", {})

    st.title(post.get("title") or "Untitled Reddit post")
    byline = (
        f"r/{post.get('subreddit') or 'unknown'} · "
        f"u/{post.get('author') or '[deleted]'} · "
        f"{friendly_date(post.get('created_utc'))}"
    )
    st.caption(byline)

    metric_columns = st.columns(5)
    metric_columns[0].metric("Score", f"{post.get('score', 0):,}")
    ratio = post.get("upvote_ratio")
    metric_columns[1].metric(
        "Upvote ratio", f"{ratio:.0%}" if isinstance(ratio, (int, float)) else "N/A"
    )
    metric_columns[2].metric("Reported comments", f"{post.get('comment_count', 0):,}")
    metric_columns[3].metric("Loaded comments", f"{len(comments):,}")
    metric_columns[4].metric(
        "Max depth", max((comment.get("depth", 0) for comment in comments), default=0)
    )

    if source.get("pain_point"):
        st.info(f"Pain point: {source['pain_point']}")

    st.subheader("Post")
    body = post.get("text") or "_This post has no text body._"
    st.markdown(body)
    if post.get("permalink"):
        st.link_button("Open on Reddit", post["permalink"])

    st.divider()
    st.subheader("Comments")
    st.caption(
        "Loaded comments may be lower than Reddit's reported count because the "
        "public response can contain `more` placeholders."
    )

    max_available_depth = max(
        (comment.get("depth", 0) for comment in comments), default=0
    )
    filter_columns = st.columns([2, 1, 1, 1])
    query = filter_columns[0].text_input(
        "Search comments", placeholder="Text or author"
    )
    minimum_score = filter_columns[1].number_input(
        "Minimum score", value=-100, step=1
    )
    max_depth = filter_columns[2].number_input(
        "Maximum depth",
        min_value=0,
        max_value=max(max_available_depth, 0),
        value=max_available_depth,
        step=1,
    )
    sort_by = filter_columns[3].selectbox(
        "Sort by", ["Thread order", "Highest score", "Newest", "Oldest"]
    )

    filtered = apply_comment_filters(
        comments, query, minimum_score, max_depth, sort_by
    )
    st.write(f"Showing **{len(filtered)}** of **{len(comments)}** loaded comments")

    view_mode = st.radio(
        "View", ["Readable cards", "Data table"], horizontal=True, label_visibility="collapsed"
    )

    if view_mode == "Readable cards":
        for comment in filtered:
            author = comment.get("author") or "[deleted]"
            depth = comment.get("depth", 0)
            score = comment.get("score", 0)
            with st.container(border=True):
                st.markdown(
                    f"**u/{author}** · {score:,} points · "
                    f"depth {depth} · {friendly_date(comment.get('created_utc'))}"
                )
                st.markdown(comment.get("body") or "_No comment body_")
                if comment.get("permalink"):
                    st.caption(f"[Open comment]({comment['permalink']})")
    else:
        rows = [
            {
                "Author": item.get("author"),
                "Score": item.get("score"),
                "Depth": item.get("depth"),
                "Comment": item.get("body"),
                "Created": friendly_date(item.get("created_utc")),
                "Parent ID": item.get("parent_id"),
            }
            for item in filtered
        ]
        st.dataframe(rows, use_container_width=True, hide_index=True)

    download_columns = st.columns(2)
    download_columns[0].download_button(
        "Download filtered comments as CSV",
        comments_to_csv(filtered),
        file_name=f"reddit_{post.get('id', 'post')}_comments.csv",
        mime="text/csv",
        use_container_width=True,
    )
    download_columns[1].download_button(
        "Download parsed post as JSON",
        json.dumps(parsed, indent=2, ensure_ascii=False),
        file_name=f"reddit_{post.get('id', 'post')}_parsed.json",
        mime="application/json",
        use_container_width=True,
    )

    with st.expander("Inspect parsed JSON"):
        st.json(parsed)


st.sidebar.title("Reddit JSON Explorer")
st.sidebar.write(
    "Upload the response downloaded from a Reddit post URL ending in `/.json`, "
    "or paste the complete response."
)

input_mode = st.sidebar.radio("Input method", ["Upload file", "Paste JSON"])
raw_json = None

if input_mode == "Upload file":
    uploaded_file = st.sidebar.file_uploader(
        "Choose a JSON or text file", type=["json", "txt"]
    )
    if uploaded_file:
        raw_json = uploaded_file.getvalue().decode("utf-8-sig")
else:
    raw_json = st.sidebar.text_area(
        "Paste Reddit JSON",
        height=300,
        placeholder='[{"kind": "Listing", "data": ...}, ...]',
    )

if not raw_json:
    st.title("Reddit JSON Explorer")
    st.write(
        "Load a raw Reddit JSON response to turn the post and its nested "
        "comments into a clean, searchable interface."
    )
    st.info("Use the sidebar to upload a `.json`/`.txt` file or paste JSON.")
    st.stop()

try:
    parsed_posts = normalize_payload(load_json(raw_json))
except (json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
    st.error(f"Could not parse this data: {exc}")
    st.stop()

if not parsed_posts:
    st.warning("The file is valid, but it contains no successfully parsed posts.")
    st.stop()

if len(parsed_posts) > 1:
    labels = [
        f"{item.get('post', {}).get('title', 'Untitled')} "
        f"({item.get('source', {}).get('pain_point', 'Uncategorized')})"
        for item in parsed_posts
    ]
    selected_index = st.sidebar.selectbox(
        "Select a post", range(len(labels)), format_func=lambda index: labels[index]
    )
else:
    selected_index = 0

render_post(parsed_posts[selected_index])
