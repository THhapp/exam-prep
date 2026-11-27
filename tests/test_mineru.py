import io
import json
import os
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

from scripts import mineru_convert as mineru


UPLOAD_URL = "https://oss.example/input%20file?Signature=a%2Bb%3D&part=1"
ZIP_URL = "https://cdn.example/first.zip"
FALLBACK_NOTE = "<!-- note: no content_list.json in archive, page anchors unavailable -->"


def make_zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def response(body, status=200):
    if isinstance(body, dict):
        body = json.dumps(body).encode("utf-8")
    return Mock(status=status, read=Mock(return_value=body))


def batch_response(*urls):
    return response({"code": 0, "data": {"batch_id": "batch-1", "file_urls": list(urls)}})


def poll_response(*results):
    return response({"code": 0, "data": {"extract_result": list(results)}})


class RenderTests(unittest.TestCase):
    def test_renders_page_anchors_and_supported_blocks_in_order(self):
        blocks = [
            {"type": "title", "page_idx": 0, "text_level": 1, "text": "主标题"},
            {"type": "text", "page_idx": 0, "text_level": 2, "text": "小节"},
            {"type": "text", "page_idx": 0, "text_level": 0, "text": "正文"},
            {"type": "equation", "page_idx": 0, "text": "$$x=1$$", "equation": "ignore"},
            {"type": "equation", "page_idx": 1, "equation": "x^2=4"},
            {
                "type": "table", "page_idx": 1, "table_caption": ["表 1", "结果"],
                "table_body": "<table><tr><td>4</td></tr></table>", "table_footnote": "表注",
            },
            {
                "type": "image", "page_idx": 3, "image_caption": ["图 1", "结构"],
                "img_path": "images/nested/diagram.png",
            },
        ]
        expected = (
            "<!-- page: 1 -->\n\n# 主标题\n\n## 小节\n\n正文\n\n$$x=1$$\n\n"
            "<!-- page: 2 -->\n\n$$\nx^2=4\n$$\n\n表 1\n结果\n\n"
            "<table><tr><td>4</td></tr></table>\n\n表注\n\n"
            "<!-- page: 4 -->\n\n图 1\n结构\n\n![](lecture_images/diagram.png)\n"
        )
        self.assertEqual(mineru.render_page_anchored_md(blocks, "lecture_images"), expected)
        self.assertIn("![](images/nested/diagram.png)", mineru.render_page_anchored_md(blocks))

    def test_renders_caption_aliases_and_string_captions(self):
        body = "| row |"
        content = [
            {"type": "table", "page_idx": 0, "table_caption": "Table A", "table_body": body},
            {"type": "table", "page_idx": 0, "text": "Table B", "table_body": body},
            {"type": "image", "page_idx": 0, "img_caption": "Figure A", "img_path": "images/a.jpg"},
            {"type": "image", "page_idx": 0, "text": "Figure B", "img_path": "images/b.jpg"},
        ]
        markdown = mineru.render_page_anchored_md(content)
        self.assertIn(f"Table A\n\n{body}\n\nTable B\n\n{body}", markdown)
        self.assertIn("Figure A\n\n![](images/a.jpg)\n\nFigure B\n\n![](images/b.jpg)", markdown)

    def test_renders_list_markers_and_falls_back_to_text(self):
        blocks = [
            {"type": "list", "page_idx": 0, "list_items": ["1. First", "", "- Second"], "text": "unused"},
            {"type": "list", "page_idx": 0, "text": "* Fallback"},
            {"type": "list", "page_idx": 1, "list_items": [""], "text": "3. Also fallback"},
        ]
        self.assertEqual(
            mineru.render_page_anchored_md(blocks),
            "<!-- page: 1 -->\n\n1. First\n- Second\n\n* Fallback\n\n<!-- page: 2 -->\n\n3. Also fallback\n",
        )

    def test_renders_code_with_and_without_language_and_caption(self):
        blocks = [
            {
                "type": "code", "page_idx": 0, "code_body": "print(42)", "text": "unused",
                "guess_lang": " python ", "code_caption": ["Example", "Output 42"],
            },
            {"type": "code", "page_idx": 1, "text": "````\nexample\n````\n"},
        ]
        self.assertEqual(
            mineru.render_page_anchored_md(blocks),
            "<!-- page: 1 -->\n\nExample\nOutput 42\n\n```python\nprint(42)\n```\n\n"
            "<!-- page: 2 -->\n\n`````\n````\nexample\n````\n`````\n",
        )

    def test_skips_discarded_blocks(self):
        blocks = [
            {"type": "text", "page_idx": 0, "text": "Before"},
            {"type": "discarded", "page_idx": 0, "text": "Discarded footer"},
            {"type": "text", "page_idx": 0, "text": "After"},
        ]
        self.assertEqual(mineru.render_page_anchored_md(blocks), "<!-- page: 1 -->\n\nBefore\n\nAfter\n")


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out_dir = Path(temp.name) / "nested" / "output"

    def test_prefers_content_list_and_exports_images_and_original_zip(self):
        raw = make_zip({
            "wrapper/content_list.json": "[]",
            "wrapper/scan_content_list.json": json.dumps([
                {"type": "image", "page_idx": 1, "img_path": "images/nested/photo.jpg"},
            ]),
            "wrapper/full.md": "unused alternative",
            "wrapper/images/nested/photo.jpg": b"image bytes",
            "wrapper/other.txt": "unused file",
        })
        md = mineru.write_result(raw, self.out_dir, "scan notes", save_images=True, keep_zip=True)
        self.assertEqual(md, self.out_dir / "scan notes.md")
        self.assertEqual(md.read_text(encoding="utf-8"), "<!-- page: 2 -->\n\n![](scan%20notes_images/photo.jpg)\n")
        self.assertEqual((self.out_dir / "scan notes_images" / "photo.jpg").read_bytes(), b"image bytes")
        self.assertEqual((self.out_dir / "scan notes.zip").read_bytes(), raw)
        self.assertCountEqual(
            (path.name for path in self.out_dir.iterdir()), ["scan notes.md", "scan notes_images", "scan notes.zip"],
        )

    def test_falls_back_to_full_markdown_with_exact_note(self):
        content = "# 原文\n\n![图](./images/figure.png)\n<img src=\"images/figure.png\">\n"
        raw = make_zip({"full.md": content, "images/figure.png": b"figure"})
        md = mineru.write_result(raw, self.out_dir, "plain")
        self.assertEqual(md.read_text(encoding="utf-8"), f"{FALLBACK_NOTE}\n\n{content}")
        self.assertEqual(list(self.out_dir.iterdir()), [md])

        md = mineru.write_result(raw, self.out_dir, "plain", save_images=True)
        expected = f"{FALLBACK_NOTE}\n\n# 原文\n\n![图](plain_images/figure.png)\n<img src=\"plain_images/figure.png\">\n"
        self.assertEqual(md.read_text(encoding="utf-8"), expected)
        self.assertEqual((self.out_dir / "plain_images" / "figure.png").read_bytes(), b"figure")


class CliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.first = self.folder / "first.pdf"
        self.first.write_bytes(b"%PDF\x00\xff\n")
        self.out_dir = self.folder / "results"
        self.enterContext(patch.dict(os.environ, {"MINERU_API_KEY": "test-token"}))
        self.https = self.enterContext(patch.object(mineru.http.client, "HTTPSConnection"))
        self.http = self.enterContext(patch.object(mineru.http.client, "HTTPConnection"))
        self.connection = self.https.return_value
        self.http.return_value = self.connection

    def run_cli(self, *options, files=None, exit_code=None):
        paths = [self.first] if files is None else files
        args = [*(str(path) for path in paths), "--out-dir", str(self.out_dir), *options]
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            if exit_code is None:
                mineru.main(args)
            else:
                with self.assertRaises(SystemExit) as raised:
                    mineru.main(args)
                self.assertEqual(raised.exception.code, exit_code, stderr.getvalue())
        return stdout.getvalue(), stderr.getvalue()

    def test_missing_or_empty_api_key_fails_before_network(self):
        for value in (None, "", " "):
            with self.subTest(value=value):
                if value is None:
                    os.environ.pop("MINERU_API_KEY", None)
                else:
                    os.environ["MINERU_API_KEY"] = value
                stdout, stderr = self.run_cli(exit_code=1)
                self.assertEqual(stdout, "")
                self.assertIn("MINERU_API_KEY", stderr)
                self.https.assert_not_called()
                self.http.assert_not_called()
                self.assertFalse(self.out_dir.exists())

    def test_missing_input_fails_before_network_even_after_valid_file(self):
        missing = self.folder / "missing.pdf"
        _, stderr = self.run_cli(files=[self.first, missing], exit_code=1)
        self.assertIn(str(missing), stderr)
        self.https.assert_not_called()
        self.http.assert_not_called()
        self.assertFalse(self.out_dir.exists())

    def test_batch_flow_preserves_signed_urls_and_sends_bearer_only_to_api(self):
        second = self.folder / "second.pdf"
        second.write_bytes(b"second file")
        first_zip = make_zip({
            "first_content_list.json": json.dumps([
                {"type": "text", "page_idx": 0, "text": "first result"},
                {"type": "image", "page_idx": 0, "img_path": "images/first.jpg"},
            ]),
            "images/first.jpg": b"image",
        })
        second_zip = make_zip({"full.md": "second result\n"})
        finished_first = {"data_id": "f0", "file_name": "first.pdf", "state": "done", "full_zip_url": ZIP_URL}
        finished_second = {
            "file_name": "second.pdf", "state": "done", "full_zip_url": "http://cdn.example:8080/second.zip",
        }
        self.connection.getresponse.side_effect = [
            batch_response(UPLOAD_URL, "https://oss.example/second?Signature=two"),
            response(b"", status=204), response(b""),
            poll_response(finished_second), poll_response(finished_second, finished_first),
            response(first_zip), response(second_zip),
        ]
        with patch.object(mineru.time, "sleep") as sleep:
            stdout, stderr = self.run_cli(
                "--base-url", "https://api.example/", "--model", "pipeline", "--ocr",
                "--poll-interval", "0.25", "--save-images", "--keep-zip", files=[self.first, second],
            )
        sleep.assert_called_once_with(0.25)

        post, *requests = self.connection.request.call_args_list
        auth = {"Authorization": "Bearer test-token"}
        self.assertEqual(post.args, ("POST", "/api/v4/file-urls/batch"))
        self.assertEqual(post.kwargs["headers"], {**auth, "Content-Type": "application/json"})
        self.assertEqual(json.loads(post.kwargs["body"]), {
            "model_version": "pipeline", "enable_formula": True, "enable_table": True,
            "files": [
                {"name": "first.pdf", "data_id": "f0", "is_ocr": True},
                {"name": "second.pdf", "data_id": "f1", "is_ocr": True},
            ],
        })
        poll = call("GET", "/api/v4/extract-results/batch/batch-1", body=None, headers=auth)
        self.assertEqual(requests, [
            call("PUT", "/input%20file?Signature=a%2Bb%3D&part=1", body=self.first.read_bytes(), headers={}),
            call("PUT", "/second?Signature=two", body=second.read_bytes(), headers={}),
            poll, poll,
            call("GET", "/first.zip", body=None, headers={}),
            call("GET", "/second.zip", body=None, headers={}),
        ])
        self.assertEqual(self.https.call_args_list[0].args, ("api.example", None))
        self.http.assert_called_once_with("cdn.example", 8080, timeout=60)
        self.assertIn("done=2", stderr)
        first_md, second_md = self.out_dir / "first.md", self.out_dir / "second.md"
        self.assertEqual(stdout.splitlines(), [str(first_md), str(second_md)])
        self.assertIn("first result\n\n![](first_images/first.jpg)", first_md.read_text(encoding="utf-8"))
        self.assertEqual(second_md.read_text(encoding="utf-8"), f"{FALLBACK_NOTE}\n\nsecond result\n")
        self.assertEqual((self.out_dir / "first_images" / "first.jpg").read_bytes(), b"image")
        self.assertEqual((self.out_dir / "first.zip").read_bytes(), first_zip)

    def test_nonzero_api_code_reports_http_status_and_raw_body(self):
        raw = b'{  "code": -10002, "msg": "invalid parameter"  }'
        self.connection.getresponse.return_value = response(raw)
        stdout, stderr = self.run_cli(exit_code=1)
        self.assertEqual(stdout, "")
        self.assertIn("HTTP 200", stderr)
        self.assertIn(raw.decode("utf-8"), stderr)
        self.connection.request.assert_called_once()
        self.https.assert_called_once_with("mineru.net", None, timeout=60)
        payload = json.loads(self.connection.request.call_args.kwargs["body"])
        self.assertEqual(payload["model_version"], "vlm")
        self.assertFalse(payload["files"][0]["is_ocr"])

    def test_http_error_on_upload_exits_before_polling(self):
        raw = b"<Error>SignatureDoesNotMatch</Error>"
        self.connection.getresponse.side_effect = [batch_response(UPLOAD_URL), response(raw, status=403)]
        _, stderr = self.run_cli(exit_code=1)
        self.assertIn("first.pdf", stderr)
        self.assertIn("HTTP 403", stderr)
        self.assertIn(raw.decode("utf-8"), stderr)
        self.assertEqual(self.connection.request.call_count, 2)

    def test_failed_and_error_states_are_reported_after_all_items_end(self):
        second = self.folder / "second.pdf"
        second.write_bytes(b"second file")
        failed = {"file_name": "first.pdf", "state": "failed", "err_msg": "unsupported document"}
        error = {"file_name": "second.pdf", "state": "error", "err_msg": "parse error"}
        self.connection.getresponse.side_effect = [
            batch_response(UPLOAD_URL, UPLOAD_URL), response(b""), response(b""),
            poll_response(failed, {"file_name": "second.pdf", "state": "running"}),
            poll_response(failed, error),
        ]
        with patch.object(mineru.time, "sleep") as sleep:
            stdout, stderr = self.run_cli(files=[self.first, second], exit_code=1)
        sleep.assert_called_once_with(5.0)
        self.assertIn("first.pdf: failed: unsupported document", stderr)
        self.assertIn("second.pdf: error: parse error", stderr)
        self.assertEqual(stdout, "")
        self.assertEqual(self.connection.request.call_count, 5)
        self.assertFalse(self.out_dir.exists())

    def test_polling_timeout_uses_monotonic_deadline(self):
        self.connection.getresponse.side_effect = [
            batch_response(UPLOAD_URL), response(b""),
            poll_response({"file_name": "first.pdf", "state": "running"}),
        ]
        with (
            patch.object(mineru.time, "monotonic", side_effect=[10.0, 10.0, 10.25, 11.0]),
            patch.object(mineru.time, "sleep") as sleep,
        ):
            stdout, stderr = self.run_cli("--timeout", "1", exit_code=1)
        sleep.assert_called_once_with(0.75)
        self.assertIn("timed out after 1 s", stderr)
        self.assertIn("running=1", stderr)
        self.assertEqual(stdout, "")
        self.assertEqual(self.connection.request.call_count, 3)
        self.assertEqual(self.https.call_args.kwargs["timeout"], 1.0)


if __name__ == "__main__":
    unittest.main()
