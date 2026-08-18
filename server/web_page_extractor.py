"""Public-page extraction with a rendered-browser fallback."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlparse

FetchResult = Tuple[bytes, str, str]
EventCallback = Optional[Callable[[str, str, Dict], None]]
ROUTE_FILE_EXTENSIONS = ("gpx", "kml", "kmz", "geojson")
BLOCK_PATTERNS = (
    "access denied",
    "captcha",
    "cloudflare",
    "security challenge",
    "verify you are human",
    "安全验证",
    "访问受限",
    "登录后查看",
    "请先登录",
)


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: List[str] = []
        self.text_parts: List[str] = []
        self.links: List[str] = []
        self.canonical_url: Optional[str] = None
        self._hidden_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:
        lowered = tag.lower()
        attributes = {str(key).lower(): value for key, value in attrs}
        if lowered in {"script", "style", "noscript", "template"}:
            self._hidden_depth += 1
        if lowered == "title":
            self._in_title = True
        if lowered == "link" and "canonical" in str(
            attributes.get("rel") or ""
        ).lower():
            self.canonical_url = attributes.get("href")
        for key in ("href", "src", "data-url", "data-download-url"):
            value = attributes.get(key)
            if value:
                self.links.append(value)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"script", "style", "noscript", "template"}:
            self._hidden_depth = max(0, self._hidden_depth - 1)
        if lowered == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if not self._hidden_depth:
            self.text_parts.append(data)


def _normalize(value: str) -> str:
    return re.sub(r"[\W_]+", "", value, flags=re.UNICODE).lower()


def excerpt_matches(excerpt: str, page_text: str) -> bool:
    normalized_excerpt = _normalize(excerpt)
    normalized_page = _normalize(page_text)
    if len(normalized_excerpt) < 8:
        return False
    if normalized_excerpt in normalized_page:
        return True
    fragments = [
        _normalize(part)
        for part in re.split(r"(?:\.{2,}|…+)", excerpt)
        if len(_normalize(part)) >= 8
    ]
    if not fragments:
        return False
    matched_length = sum(
        len(fragment) for fragment in fragments if fragment in normalized_page
    )
    total_length = sum(len(fragment) for fragment in fragments)
    return matched_length >= max(8, int(total_length * 0.6))


def _route_file_urls(raw_html: str, links: List[str], base_url: str) -> List[str]:
    extension_pattern = "|".join(ROUTE_FILE_EXTENSIONS)
    candidates = list(links)
    candidates.extend(
        re.findall(
            r"""(?i)["'](https?://[^"']+\.(?:%s)(?:\?[^"']*)?)["']"""
            % extension_pattern,
            raw_html,
        )
    )
    candidates.extend(
        re.findall(
            r"""(?ix)(?:download_url|downloadUrl|route_file_url|routeFileUrl)
            \s*[:=]\s*["']([^"']+)["']""",
            raw_html,
        )
    )
    results: List[str] = []
    for candidate in candidates:
        decoded = unquote(
            html.unescape(str(candidate)).replace("\\/", "/").strip()
        )
        parsed_path = urlparse(decoded).path.lower()
        if not any(parsed_path.endswith("." + ext) for ext in ROUTE_FILE_EXTENSIONS):
            continue
        absolute = urljoin(base_url, decoded)
        if absolute not in results:
            results.append(absolute)
    return results[:24]


def _network_route_file_urls(netlog_path: Path) -> List[str]:
    if not netlog_path.is_file():
        return []
    try:
        payload = json.loads(netlog_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    strings: List[str] = []

    def visit(value) -> None:
        if isinstance(value, dict):
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, str) and value.startswith(("http://", "https://")):
            strings.append(value)

    visit(payload)
    results = []
    for value in strings:
        path = urlparse(value).path.lower()
        if any(path.endswith("." + ext) for ext in ROUTE_FILE_EXTENSIONS):
            if value not in results:
                results.append(value)
    return results[:24]


def parse_page(content: bytes, content_type: str, final_url: str) -> Dict:
    decoded = content.decode("utf-8", errors="ignore")
    is_html = "html" in content_type.lower() or "<html" in decoded[:1000].lower()
    if not is_html:
        text = re.sub(r"\s+", " ", decoded).strip()
        return {
            "title": "",
            "text": text,
            "final_url": final_url,
            "route_file_urls": [],
            "raw_html": decoded,
        }
    parser = _PageParser()
    parser.feed(decoded)
    text = re.sub(r"\s+", " ", " ".join(parser.text_parts)).strip()
    title = re.sub(r"\s+", " ", " ".join(parser.title_parts)).strip()
    canonical = urljoin(final_url, parser.canonical_url) if parser.canonical_url else ""
    return {
        "title": title,
        "text": text,
        "final_url": canonical or final_url,
        "route_file_urls": _route_file_urls(decoded, parser.links, final_url),
        "raw_html": decoded,
    }


def _block_reason(title: str, text: str) -> Optional[str]:
    sample = (title + " " + text[:3000]).lower()
    for pattern in BLOCK_PATTERNS:
        if pattern.lower() in sample:
            return pattern
    return None


def _chrome_path() -> Optional[str]:
    configured = os.environ.get("TRAIL_CHROME_PATH", "").strip()
    candidates = [
        configured,
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    return next((path for path in candidates if path and Path(path).is_file()), None)


def _public_addresses(hostname: str, port: int) -> List[str]:
    import ipaddress

    addresses = []
    for item in socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM):
        address = item[4][0]
        ip = ipaddress.ip_address(address)
        if any(
            (
                ip.is_private,
                ip.is_loopback,
                ip.is_link_local,
                ip.is_multicast,
                ip.is_reserved,
                ip.is_unspecified,
            )
        ):
            continue
        if address not in addresses:
            addresses.append(address)
    return addresses


def render_with_chrome(url: str, timeout: int = 10) -> FetchResult:
    chrome = _chrome_path()
    if not chrome:
        raise RuntimeError("headless browser is unavailable")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("browser URL is invalid")
    addresses = _public_addresses(
        parsed.hostname,
        parsed.port or (443 if parsed.scheme == "https" else 80),
    )
    if not addresses:
        raise ValueError("browser target is not public")
    resolver_rule = ", ".join(
        [
            "MAP {} {}".format(parsed.hostname, addresses[0]),
            "MAP localhost ~NOTFOUND",
            "MAP *.localhost ~NOTFOUND",
            "MAP 127.* ~NOTFOUND",
            "MAP 10.* ~NOTFOUND",
            "MAP 169.254.* ~NOTFOUND",
            "MAP 172.16.* ~NOTFOUND",
            "MAP 172.17.* ~NOTFOUND",
            "MAP 172.18.* ~NOTFOUND",
            "MAP 172.19.* ~NOTFOUND",
            "MAP 172.2?.* ~NOTFOUND",
            "MAP 172.30.* ~NOTFOUND",
            "MAP 172.31.* ~NOTFOUND",
            "MAP 192.168.* ~NOTFOUND",
            "MAP 0.0.0.0 ~NOTFOUND",
        ]
    )
    with tempfile.TemporaryDirectory(prefix="trail-browser-") as profile:
        netlog_path = Path(profile) / "network.json"
        process = subprocess.Popen(
            [
                chrome,
                "--headless",
                "--disable-gpu",
                "--disable-extensions",
                "--disable-sync",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-default-apps",
                "--disable-features=MediaRouter,OptimizationGuideModelDownloading,AutofillServerCommunication",
                "--no-first-run",
                "--no-default-browser-check",
                "--hide-scrollbars",
                "--log-net-log=" + str(netlog_path),
                "--virtual-time-budget=4000",
                "--user-data-dir=" + profile,
                "--host-resolver-rules=" + resolver_rule,
                "--dump-dom",
                url,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                stdout, stderr = process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate()
        network_urls = _network_route_file_urls(netlog_path)
    if not stdout.strip():
        message = stderr.decode("utf-8", errors="replace")[-500:]
        raise RuntimeError("browser render failed: " + message)
    if network_urls:
        links = "".join(
            '<a href="{}"></a>'.format(html.escape(item, quote=True))
            for item in network_urls
        )
        stdout += ("<template>{}</template>".format(links)).encode("utf-8")
    return stdout, "text/html; rendered=1", url


class PublicPageExtractor:
    def __init__(
        self,
        fetcher: Callable[[str], FetchResult],
        public_url_checker: Callable[[str], bool],
        browser_renderer: Callable[[str], FetchResult] = render_with_chrome,
        snapshot_dir: Optional[Path] = None,
    ) -> None:
        self.fetcher = fetcher
        self.public_url_checker = public_url_checker
        self.browser_renderer = browser_renderer
        self.snapshot_dir = snapshot_dir

    def extract(
        self,
        url: str,
        excerpt: str,
        event_callback: EventCallback = None,
    ) -> Dict:
        result = {
            "status": "unverified",
            "method": "search_result_only",
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "requested_url": url,
            "final_url": url,
            "title": "",
            "text": "",
            "content_hash": None,
            "excerpt_matched": False,
            "route_file_urls": [],
            "snapshot_path": None,
            "block_reason": None,
        }
        if not self.public_url_checker(url):
            result["block_reason"] = "non_public_url"
            self._notify(event_callback, result)
            return result

        direct_page = None
        if event_callback:
            event_callback("page_fetch", "读取公开网页", {"url": url, "method": "direct_http"})
        try:
            body, content_type, final_url = self.fetcher(url)
            direct_page = parse_page(body, content_type, final_url)
            direct_block = _block_reason(direct_page["title"], direct_page["text"])
            direct_match = excerpt_matches(excerpt, direct_page["text"])
            if not direct_block and direct_match:
                completed = self._finish(
                    result,
                    direct_page,
                    "direct_http",
                    True,
                )
                self._notify(event_callback, completed)
                return completed
        except Exception as error:
            direct_block = None
            if event_callback:
                event_callback(
                    "page_fetch",
                    "普通网页读取失败",
                    {"url": url, "error": type(error).__name__},
                )

        if event_callback:
            event_callback("browser", "启动浏览器正文读取", {"url": url})
        try:
            body, content_type, final_url = self.browser_renderer(url)
            browser_page = parse_page(body, content_type, final_url)
            block_reason = _block_reason(browser_page["title"], browser_page["text"])
            if block_reason:
                result.update(
                    {
                        "status": "blocked",
                        "method": "browser_rendered",
                        "title": browser_page["title"],
                        "final_url": browser_page["final_url"],
                        "block_reason": block_reason,
                    }
                )
                self._notify(event_callback, result)
                return result
            matched = excerpt_matches(excerpt, browser_page["text"])
            if matched:
                completed = self._finish(
                    result,
                    browser_page,
                    "browser_rendered",
                    True,
                )
                self._notify(event_callback, completed)
                return completed
            result.update(
                {
                    "method": "browser_rendered",
                    "title": browser_page["title"],
                    "final_url": browser_page["final_url"],
                    "route_file_urls": [
                        item
                        for item in browser_page["route_file_urls"]
                        if self.public_url_checker(item)
                    ],
                }
            )
            self._notify(event_callback, result)
            return result
        except Exception as error:
            if direct_page and direct_block:
                result.update(
                    {
                        "status": "blocked",
                        "method": "direct_http",
                        "title": direct_page["title"],
                        "final_url": direct_page["final_url"],
                        "block_reason": direct_block,
                    }
                )
            if event_callback:
                event_callback(
                    "browser",
                    "浏览器正文读取失败",
                    {"url": url, "error": type(error).__name__},
                )
            self._notify(event_callback, result)
            return result

    @staticmethod
    def _notify(event_callback: EventCallback, result: Dict) -> None:
        if not event_callback:
            return
        event_callback(
            "page_validation",
            "网页正文核验完成",
            {
                "url": result.get("requested_url"),
                "final_url": result.get("final_url"),
                "status": result.get("status"),
                "method": result.get("method"),
                "excerpt_matched": result.get("excerpt_matched"),
                "content_hash": result.get("content_hash"),
                "route_file_count": len(result.get("route_file_urls") or []),
                "block_reason": result.get("block_reason"),
            },
        )

    def _finish(
        self,
        result: Dict,
        page: Dict,
        method: str,
        matched: bool,
    ) -> Dict:
        text = page["text"][:500_000]
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        route_urls = [
            item
            for item in page["route_file_urls"]
            if self.public_url_checker(item)
        ]
        result.update(
            {
                "status": "verified",
                "method": method,
                "title": page["title"],
                "text": text,
                "final_url": (
                    page["final_url"]
                    if self.public_url_checker(page["final_url"])
                    else result["requested_url"]
                ),
                "content_hash": "sha256:" + digest,
                "excerpt_matched": matched,
                "route_file_urls": route_urls,
            }
        )
        if self.snapshot_dir:
            self.snapshot_dir.mkdir(parents=True, exist_ok=True)
            snapshot = self.snapshot_dir / (digest + ".json")
            snapshot.write_text(
                json.dumps(
                    {
                        "retrieved_at": result["retrieved_at"],
                        "final_url": result["final_url"],
                        "content_hash": result["content_hash"],
                        "text_length": len(text),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            result["snapshot_path"] = str(snapshot)
        return result
