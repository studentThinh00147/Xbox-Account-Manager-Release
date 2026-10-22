"""Parsers for Microsoft login pages and continuation forms."""

import html
import json
import re
from typing import Any
from urllib.parse import urljoin

_SERVER_DATA_MARKER = re.compile(r"\b(?:var\s+)?ServerData\s*=", re.IGNORECASE)
_ATTRIBUTE_PATTERN = re.compile(r"([\w:-]+)\s*=\s*([\"'])(.*?)\2", re.DOTALL)
_INPUT_PATTERN = re.compile(r"<input\b[^>]*>", re.IGNORECASE | re.DOTALL)
_FORM_PATTERN = re.compile(r"<form\b[^>]*id\s*=\s*([\"'])fmHF\1[^>]*>(.*?)</form>", re.I | re.S)


class BalancedBraceParser:
    """Extract one balanced JSON object from JavaScript source."""

    @staticmethod
    def extract(source: str, opening_index: int) -> str:
        if opening_index < 0 or opening_index >= len(source) or source[opening_index] != "{":
            raise ValueError("A JSON object opening brace was not found.")
        depth = 0
        in_string = False
        escaped = False
        for index in range(opening_index, len(source)):
            character = source[index]
            if in_string:
                if escaped:
                    escaped = False
                elif character == "\\":
                    escaped = True
                elif character == '"':
                    in_string = False
                continue
            if character == '"':
                in_string = True
            elif character == "{":
                depth += 1
            elif character == "}":
                depth -= 1
                if depth == 0:
                    return source[opening_index : index + 1]
        raise ValueError("The JSON object is incomplete.")


def extract_server_data(page_html: str) -> dict[str, Any]:
    """Decode the ServerData JavaScript object from a login page."""
    marker = _SERVER_DATA_MARKER.search(page_html)
    if marker is None:
        raise ValueError("Microsoft login page did not contain ServerData.")
    opening_index = page_html.find("{", marker.end())
    raw_data = BalancedBraceParser.extract(page_html, opening_index)
    decoded: Any = json.loads(raw_data)
    if not isinstance(decoded, dict):
        raise ValueError("Microsoft ServerData was not an object.")
    return decoded


def extract_ppft_and_url_post(server_data: dict[str, Any]) -> tuple[str, str]:
    """Extract the PPFT anti-forgery value and login post URL."""
    form_tag = server_data.get("sFTTag")
    url_post = server_data.get("urlPost")
    if not isinstance(form_tag, str) or not isinstance(url_post, str) or not url_post:
        raise ValueError("Microsoft login page omitted required form fields.")
    match = re.search(
        r"\bname\s*=\s*(['\"])PPFT\1[^>]*\bvalue\s*=\s*(['\"])(.*?)\2", form_tag, re.I | re.S
    )
    if match is None:
        match = re.search(r"\bvalue\s*=\s*(['\"])(.*?)\1", form_tag, re.I | re.S)
        if match is None:
            raise ValueError("Microsoft login page omitted PPFT.")
        ppft = match.group(2)
    else:
        ppft = match.group(3)
    return html.unescape(ppft), html.unescape(url_post)


def extract_fmhf_params(page_html: str, base_url: str = "") -> tuple[str, str, str, str]:
    """Extract continuation action and ipt, pprid, uaid hidden fields."""
    form_match = _FORM_PATTERN.search(page_html)
    if form_match is None:
        raise ValueError("Microsoft continuation page omitted fmHF.")
    form_open_end = page_html.find(">", form_match.start())
    form_open = page_html[form_match.start() : form_open_end + 1]
    attributes = {
        name.lower(): html.unescape(value)
        for name, _, value in _ATTRIBUTE_PATTERN.findall(form_open)
    }
    action = urljoin(base_url, attributes.get("action", ""))
    fields: dict[str, str] = {}
    for input_match in _INPUT_PATTERN.finditer(form_match.group(2)):
        values = {
            name.lower(): html.unescape(value)
            for name, _, value in _ATTRIBUTE_PATTERN.findall(input_match.group())
        }
        name = values.get("name", "").lower()
        if name in {"ipt", "pprid", "uaid"}:
            fields[name] = values.get("value", "")
    if not action or any(name not in fields for name in ("ipt", "pprid", "uaid")):
        raise ValueError("Microsoft continuation page omitted required parameters.")
    return action, fields["ipt"], fields["pprid"], fields["uaid"]
