import argparse
import csv
import json
import os
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests


DEFAULT_INPUT = "Pain Points - Sheet1.csv"
DEFAULT_OUTPUT = "reddit_data_parsed.json"
DEFAULT_USER_AGENT = "script:pain-point-research:v1.0 (by /u/your_reddit_username)"


def make_json_url(post_url: str) -> str:
    """Convert a Reddit post URL to its public JSON endpoint."""
    post_url = post_url.strip()
    parts = urlsplit(post_url)
    path = parts.path.rstrip("/")

    if not path.endswith(".json"):
        path = f"{path}/.json"

    return urlunsplit((parts.scheme or "https", parts.netloc, path, parts.query, ""))


def public_json_urls(json_url: str):
    """Return public endpoint variants because Reddit may block one frontend."""
    parts = urlsplit(json_url)
    query = dict(parse_qsl(parts.query))
    query.update({"raw_json": "1", "limit": "500"})

    hosts = [parts.netloc, "old.reddit.com"]
    return [
        urlunsplit(("https", host, parts.path, urlencode(query), ""))
        for host in dict.fromkeys(hosts)
    ]


def oauth_json_url(json_url: str):
    parts = urlsplit(json_url)
    path = parts.path
    if path.endswith("/.json"):
        path = path[: -len("/.json")]
    elif path.endswith(".json"):
        path = path[: -len(".json")]

    return urlunsplit(
        ("https", "oauth.reddit.com", path, urlencode({"raw_json": 1, "limit": 500}), "")
    )


def get_oauth_token(session, client_id, client_secret, timeout):
    response = session.post(
        "https://www.reddit.com/api/v1/access_token",
        auth=(client_id, client_secret),
        data={"grant_type": "client_credentials"},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    token = payload.get("access_token")
    if not token:
        raise RuntimeError("Reddit OAuth response did not contain an access token")
    return token


def utc_datetime(timestamp):
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def parse_comments(children, depth=0):
    """Flatten Reddit's nested comment tree while retaining parent/depth data."""
    comments = []

    for child in children:
        if child.get("kind") != "t1":
            continue

        data = child.get("data", {})
        comments.append(
            {
                "id": data.get("id"),
                "parent_id": data.get("parent_id"),
                "depth": depth,
                "author": data.get("author"),
                "body": data.get("body", ""),
                "score": data.get("score", 0),
                "created_utc": utc_datetime(data.get("created_utc")),
                "permalink": (
                    f"https://www.reddit.com{data['permalink']}"
                    if data.get("permalink")
                    else None
                ),
            }
        )

        replies = data.get("replies")
        if isinstance(replies, dict):
            reply_children = replies.get("data", {}).get("children", [])
            comments.extend(parse_comments(reply_children, depth + 1))

    return comments


def parse_reddit_response(payload):
    if not isinstance(payload, list) or not payload:
        raise ValueError("Unexpected Reddit JSON response")

    post_children = payload[0].get("data", {}).get("children", [])
    if not post_children:
        raise ValueError("Reddit response does not contain a post")

    post = post_children[0].get("data", {})
    comment_children = (
        payload[1].get("data", {}).get("children", []) if len(payload) > 1 else []
    )

    return {
        "post": {
            "id": post.get("id"),
            "subreddit": post.get("subreddit"),
            "title": post.get("title", ""),
            "author": post.get("author"),
            "text": post.get("selftext", ""),
            "score": post.get("score", 0),
            "upvote_ratio": post.get("upvote_ratio"),
            "comment_count": post.get("num_comments", 0),
            "created_utc": utc_datetime(post.get("created_utc")),
            "permalink": (
                f"https://www.reddit.com{post['permalink']}"
                if post.get("permalink")
                else None
            ),
        },
        "comments": parse_comments(comment_children),
    }


def fetch_reddit_post(session, json_url, timeout, retries, oauth_token=None):
    candidates = []
    if oauth_token:
        candidates.append((oauth_json_url(json_url), oauth_token))
    candidates.extend((url, None) for url in public_json_urls(json_url))
    errors = []

    for candidate_url, token in candidates:
        headers = {"Authorization": f"bearer {token}"} if token else {}

        for attempt in range(retries + 1):
            try:
                response = session.get(candidate_url, headers=headers, timeout=timeout)
                response.raise_for_status()
                return parse_reddit_response(response.json()), candidate_url
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else None
                errors.append(f"{candidate_url}: HTTP {status}")
                # Authentication and access errors will not improve by retrying.
                if status in {401, 403, 404}:
                    break
            except (requests.RequestException, ValueError, KeyError, json.JSONDecodeError) as exc:
                errors.append(f"{candidate_url}: {exc}")

            if attempt < retries:
                time.sleep(2**attempt)

    message = "; ".join(dict.fromkeys(errors))
    if not oauth_token:
        message += (
            ". Reddit blocked public JSON access. Set REDDIT_CLIENT_ID and "
            "REDDIT_CLIENT_SECRET to use OAuth."
        )
    raise RuntimeError(message)


def scrape_csv(input_path, delay, timeout, retries, user_agent):
    grouped_results = defaultdict(list)
    errors = []

    with requests.Session() as session:
        session.headers.update({"User-Agent": user_agent, "Accept": "application/json"})
        client_id = os.getenv("REDDIT_CLIENT_ID")
        client_secret = os.getenv("REDDIT_CLIENT_SECRET")
        oauth_token = None

        if client_id and client_secret:
            print("Authenticating with Reddit OAuth...")
            try:
                oauth_token = get_oauth_token(
                    session, client_id, client_secret, timeout
                )
            except (requests.RequestException, ValueError, RuntimeError) as exc:
                raise RuntimeError(f"Reddit OAuth authentication failed: {exc}") from exc
        else:
            print(
                "OAuth credentials not found; trying Reddit's public JSON endpoints."
            )

        with input_path.open("r", encoding="utf-8-sig", newline="") as input_file:
            reader = csv.DictReader(input_file)
            if not reader.fieldnames or "Post Link" not in reader.fieldnames:
                raise ValueError("Input CSV must contain a 'Post Link' column")

            for row_number, row in enumerate(reader, start=2):
                post_link = (row.get("Post Link") or "").strip()
                if not post_link:
                    continue

                pain_point = (row.get("Pain Point") or "Uncategorized").strip()
                json_url = make_json_url(post_link)
                print(f"[row {row_number}] Fetching {json_url}")

                try:
                    parsed, fetched_url = fetch_reddit_post(
                        session, json_url, timeout, retries, oauth_token
                    )
                    parsed["source"] = {
                        "platform": (row.get("Platform") or "Reddit").strip(),
                        "post_link": post_link,
                        "json_url": json_url,
                        "fetched_url": fetched_url,
                        "pain_point": pain_point,
                    }
                    grouped_results[pain_point].append(parsed)
                except RuntimeError as exc:
                    print(f"[row {row_number}] Failed: {exc}")
                    errors.append(
                        {
                            "row": row_number,
                            "post_link": post_link,
                            "json_url": json_url,
                            "error": str(exc),
                        }
                    )

                if delay > 0:
                    time.sleep(delay)

    post_count = sum(len(posts) for posts in grouped_results.values())
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "post_count": post_count,
        "error_count": len(errors),
        "posts_by_pain_point": dict(grouped_results),
        "errors": errors,
    }


def parse_args():
    parser = argparse.ArgumentParser(
        description="Fetch Reddit post JSON from links in a CSV and organize the data."
    )
    parser.add_argument("-i", "--input", default=DEFAULT_INPUT, type=Path)
    parser.add_argument("-o", "--output", default=DEFAULT_OUTPUT, type=Path)
    parser.add_argument("--delay", default=1.5, type=float)
    parser.add_argument("--timeout", default=20.0, type=float)
    parser.add_argument("--retries", default=2, type=int)
    parser.add_argument(
        "--user-agent",
        default=os.getenv("REDDIT_USER_AGENT", DEFAULT_USER_AGENT),
        help="Reddit API User-Agent; can also be set with REDDIT_USER_AGENT.",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    result = scrape_csv(
        args.input, args.delay, args.timeout, args.retries, args.user_agent
    )

    with args.output.open("w", encoding="utf-8") as output_file:
        json.dump(result, output_file, indent=2, ensure_ascii=False)

    print(
        f"Done: saved {result['post_count']} posts to {args.output} "
        f"({result['error_count']} errors)."
    )


if __name__ == "__main__":
    main()
