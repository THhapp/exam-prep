"""Convert local documents to Markdown with the MinerU cloud API v4."""

import argparse
import http.client
import io
import json
import math
import os
import re
import sys
import time
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit


TERMINAL_STATES = {"done", "failed", "error"}
FALLBACK_NOTE = "<!-- note: no content_list.json in archive, page anchors unavailable -->"
IMAGE_LINK = re.compile(
    r'''(!\[[^\]\n]*\]\(\s*<?|<img\b[^>]*?\bsrc=["'])(?:\./)?images/([^)\s>"']+)'''
)


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(1)


def request(method, url, *, action, headers=None, body=None, timeout=60):
    try:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            fail(f"{action}: expected an HTTP or HTTPS URL")
        connection_type = (
            http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        )
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        connection = connection_type(parts.hostname, parts.port, timeout=timeout)
        try:
            connection.request(method, target, body=body, headers=headers or {})
            response = connection.getresponse()
            status, raw = response.status, response.read()
        finally:
            connection.close()
    except (OSError, http.client.HTTPException, ValueError) as exc:
        fail(f"{action}: {exc}")

    if not 200 <= status < 300:
        fail(f"{action}: HTTP {status}\n{raw.decode('utf-8', errors='replace')}")
    return status, raw


def api_request(method, url, *, action, headers, body=None, timeout=60):
    status, raw = request(method, url, action=action, headers=headers, body=body, timeout=timeout)
    response_text = raw.decode("utf-8", errors="replace")
    if status != 200:
        fail(f"{action}: HTTP {status}\n{response_text}")
    try:
        response = json.loads(raw)
    except ValueError:
        fail(f"{action}: HTTP {status}, invalid JSON\n{response_text}")
    if not isinstance(response, dict) or response.get("code") != 0:
        fail(f"{action}: HTTP {status}, MinerU API error\n{response_text}")
    if not isinstance(response.get("data"), dict):
        fail(f"{action}: HTTP {status}, missing response data\n{response_text}")
    return response["data"], response_text


def poll_results(url, headers, file_count, interval, timeout):
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        data, response_text = api_request(
            "GET", url, action="Poll MinerU batch", headers=headers, timeout=remaining,
        )
        results = data.get("extract_result")
        if not isinstance(results, list) or any(
            not isinstance(result, dict) or not isinstance(result.get("state"), str) for result in results
        ):
            fail(f"Poll MinerU batch: HTTP 200, invalid extract_result list\n{response_text}")
        states = Counter(result["state"] for result in results)
        summary = ", ".join(f"{state}={count}" for state, count in states.items()) or "awaiting results"
        print(f"MinerU batch {len(results)}/{file_count}: {summary}", file=sys.stderr)

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        if len(results) == file_count and states.keys() <= TERMINAL_STATES:
            failures = [result for result in results if result["state"] != "done"]
            if failures:
                errors = [
                    f"{result.get('file_name') or result.get('data_id')}: "
                    f"{result['state']}: {result.get('err_msg', '')}"
                    for result in failures
                ]
                fail("\n".join(errors))
            return results
        time.sleep(min(interval, remaining))
    fail(f"MinerU batch polling timed out after {timeout:g} s")


def caption(value):
    return "\n".join(value) if isinstance(value, list) else value or ""


def image_url(path):
    return re.sub(r"[ ()#]", lambda match: quote(match[0], safe=""), path)


def rewrite_image_links(markdown, image_dir_name):
    return IMAGE_LINK.sub(
        lambda match: match[1] + image_url(f"{image_dir_name}/{PurePosixPath(match[2]).name}"), markdown
    )


def render_page_anchored_md(content_list, image_dir_name=None) -> str:
    """Render MinerU content blocks in source order with one-based page anchors."""
    sections = []
    previous_page = None
    for block in content_list:
        page = block.get("page_idx")
        if page is not None and page != previous_page:
            sections.append(f"<!-- page: {page + 1} -->")
            previous_page = page

        text = block.get("text") or ""
        kind = block.get("type")
        if kind in {"text", "title"}:
            level = block.get("text_level")
            if text and type(level) is int and level > 0:
                text = f"{'#' * level} {text}"
            parts = [text]
        elif kind == "equation":
            equation = block.get("equation")
            parts = [text or (f"$$\n{equation}\n$$" if equation else "")]
        elif kind == "list":
            items = block.get("list_items")
            listing = "\n".join(item for item in items if item) if isinstance(items, list) else ""
            parts = [listing or text]
        elif kind == "code":
            code_body = block.get("code_body") or text
            parts = [caption(block.get("code_caption"))]
            if code_body:
                lang = (block.get("guess_lang") or "").strip()
                longest_run = max((len(run) for run in re.findall(r"`{3,}", code_body)), default=2)
                fence = "`" * (longest_run + 1)
                line_end = "" if code_body.endswith("\n") else "\n"
                parts.append(f"{fence}{lang}\n{code_body}{line_end}{fence}")
        elif kind == "table":
            body = block.get("table_body") or ""
            if image_dir_name:
                body = rewrite_image_links(body, image_dir_name)
            parts = [caption(block.get("table_caption") or text), body, caption(block.get("table_footnote"))]
        elif kind == "image":
            path = block.get("img_path")
            if path and image_dir_name:
                basename = PurePosixPath(path.replace("\\", "/")).name
                path = f"{image_dir_name}/{basename}"
            parts = [
                caption(block.get("image_caption") or block.get("img_caption") or text),
                f"![]({image_url(path)})" if path else "",
            ]
        else:
            continue
        sections.extend(part for part in parts if part)

    return "\n\n".join(sections) + ("\n" if sections else "")


def write_result(raw, out_dir, stem, *, save_images=False, keep_zip=False):
    image_dir_name = f"{stem}_images" if save_images else None
    md_path = out_dir / f"{stem}.md"
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        files = [member for member in archive.infolist() if not member.is_dir()]
        content_file = next((m for m in files if m.filename.endswith("_content_list.json")), None)
        if content_file is None:
            content_file = next((m for m in files if PurePosixPath(m.filename).name == "content_list.json"), None)
        if content_file is not None:
            content_list = json.loads(archive.read(content_file))
            if not isinstance(content_list, list):
                raise ValueError("content_list.json must contain a list of blocks")
            markdown = render_page_anchored_md(content_list, image_dir_name)
        else:
            full_md = next((m for m in files if PurePosixPath(m.filename).name == "full.md"), None)
            if full_md is None:
                raise ValueError("ZIP contains neither content_list.json nor full.md")
            markdown = archive.read(full_md).decode("utf-8-sig")
            if image_dir_name:
                markdown = rewrite_image_links(markdown, image_dir_name)
            markdown = f"{FALLBACK_NOTE}\n\n{markdown}"

        out_dir.mkdir(parents=True, exist_ok=True)
        if image_dir_name:
            image_dir = out_dir / image_dir_name
            image_dir.mkdir(exist_ok=True)
            seen = set()
            for member in files:
                path = PurePosixPath(member.filename)
                if "images" not in path.parts[:-1]:
                    continue
                name = path.name
                key = os.path.normcase(name)
                if name == ".." or "\\" in name or ":" in name or key in seen:
                    raise ValueError(f"Invalid or duplicate image filename: {member.filename}")
                seen.add(key)
                (image_dir / name).write_bytes(archive.read(member))

    if keep_zip:
        (out_dir / f"{stem}.zip").write_bytes(raw)
    md_path.write_text(markdown, encoding="utf-8", newline="\n")
    return md_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", metavar="FILE", type=Path, nargs="+")
    parser.add_argument("--out-dir", metavar="DIR", type=Path, required=True)
    parser.add_argument("--model", choices=("vlm", "pipeline"), default="vlm")
    parser.add_argument("--ocr", action="store_true")
    parser.add_argument("--poll-interval", metavar="SECONDS", type=float, default=5.0)
    parser.add_argument("--timeout", metavar="SECONDS", type=float, default=600.0)
    parser.add_argument("--base-url", metavar="URL", default="https://mineru.net")
    parser.add_argument("--save-images", action="store_true")
    parser.add_argument("--keep-zip", action="store_true")
    args = parser.parse_args(argv)

    token = os.environ.get("MINERU_API_KEY", "").strip()
    if not token:
        fail("MINERU_API_KEY is missing or empty")
    try:
        for path in args.files:
            if not path.is_file():
                fail(f"Input file does not exist or is not a file: {path}")
    except OSError as exc:
        fail(f"Cannot check input files: {exc}")
    if len({os.path.normcase(path.stem) for path in args.files}) != len(args.files):
        fail("Input files must have different stems to produce distinct output files")
    for option, value in (("--poll-interval", args.poll_interval), ("--timeout", args.timeout)):
        if not math.isfinite(value) or value < 0:
            fail(f"{option} must be a finite, non-negative number")

    base_url = args.base_url.rstrip("/")
    auth = {"Authorization": f"Bearer {token}"}
    files = [
        {"name": path.name, "data_id": f"f{index}", "is_ocr": args.ocr}
        for index, path in enumerate(args.files)
    ]
    payload = {"model_version": args.model, "enable_formula": True, "enable_table": True, "files": files}
    batch, response_text = api_request(
        "POST", f"{base_url}/api/v4/file-urls/batch", action="Request upload URLs",
        headers={**auth, "Content-Type": "application/json"}, body=json.dumps(payload).encode("utf-8"),
    )
    urls, batch_id = batch.get("file_urls"), batch.get("batch_id")
    if not isinstance(urls, list) or len(urls) != len(files) or not isinstance(batch_id, str) or not batch_id:
        fail(f"Request upload URLs: HTTP 200, expected a batch ID and one URL per input file\n{response_text}")
    for path, url in zip(args.files, urls):
        try:
            body = path.read_bytes()
        except OSError as exc:
            fail(f"Cannot read {path}: {exc}")
        request("PUT", url, action=f"Upload {path.name}", body=body)

    results = poll_results(
        f"{base_url}/api/v4/extract-results/batch/{quote(batch_id, safe='')}",
        auth, len(files), args.poll_interval, args.timeout,
    )
    by_id = {result["data_id"]: result for result in results if result.get("data_id")}
    by_name = {result.get("file_name"): result for result in results if not result.get("data_id")}
    for path, file in zip(args.files, files):
        result = by_id.get(file["data_id"]) or by_name.get(path.name, {})
        zip_url = result.get("full_zip_url")
        if not zip_url:
            fail(f"{path.name}: missing result ZIP URL")
        _, raw = request("GET", zip_url, action=f"Download result for {path.name}")
        try:
            md_path = write_result(raw, args.out_dir, path.stem, save_images=args.save_images, keep_zip=args.keep_zip)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            fail(f"Cannot write result for {path.name}: {exc}")
        print(md_path)


if __name__ == "__main__":
    main()
