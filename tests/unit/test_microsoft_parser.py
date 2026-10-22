"""Unit tests for Microsoft login page parsers and continuation forms."""

import json
from typing import Any

import pytest

from xbox_manager.infrastructure.microsoft.parser import (
    BalancedBraceParser,
    extract_fmhf_params,
    extract_ppft_and_url_post,
    extract_server_data,
)

FMHF_PAGE = (
    "<html><body>"
    "<form id='fmHF' method='post' action='/ppsecure/post.srf?wa=wsignin1.0'>"
    "<input type='hidden' name='ipt' value='IPT_VALUE' />"
    "<input type='hidden' name='pprid' value='PPRID_VALUE' />"
    "<input type='hidden' name='uaid' value='UAID_VALUE' />"
    "</form></body></html>"
)


def _page(server_data: dict[str, Any]) -> str:
    return f"<html><script>var ServerData = {json.dumps(server_data)};</script></html>"


@pytest.mark.unit
class TestBalancedBraceParser:
    """Verify the O(N) balanced brace scanner over escaped JavaScript payloads."""

    def test_extracts_flat_object(self) -> None:
        source = 'ServerData = {"a": 1, "b": "two"};'

        extracted = BalancedBraceParser.extract(source, source.index("{"))

        assert json.loads(extracted) == {"a": 1, "b": "two"}

    def test_extracts_deeply_nested_object(self) -> None:
        source = 'x = {"a": {"b": {"c": [1, {"d": true}]}}, "e": 5}; trailing'

        extracted = BalancedBraceParser.extract(source, source.index("{"))

        assert json.loads(extracted) == {"a": {"b": {"c": [1, {"d": True}]}}, "e": 5}

    def test_ignores_braces_inside_escaped_strings(self) -> None:
        source = r'x = {"note": "say \"hi\" {nested} and \"bye\"", "tail": 1};'

        extracted = BalancedBraceParser.extract(source, source.index("{"))

        assert json.loads(extracted)["note"] == 'say "hi" {nested} and "bye"'

    def test_ignores_backslash_escaped_backslashes_before_quotes(self) -> None:
        source = r'x = {"path": "C:\\temp\\{a}", "value": 1};'

        extracted = BalancedBraceParser.extract(source, source.index("{"))

        assert json.loads(extracted) == {"path": "C:\\temp\\{a}", "value": 1}

    def test_ignores_closing_braces_inside_strings(self) -> None:
        source = 'x = {"text": "}}}", "value": 2};'

        extracted = BalancedBraceParser.extract(source, source.index("{"))

        assert json.loads(extracted)["text"] == "}}}"

    def test_raises_when_opening_index_is_negative(self) -> None:
        with pytest.raises(ValueError, match="opening brace"):
            BalancedBraceParser.extract('{"a": 1}', -1)

    def test_raises_when_opening_index_is_out_of_range(self) -> None:
        with pytest.raises(ValueError, match="opening brace"):
            BalancedBraceParser.extract('{"a": 1}', 99)

    def test_raises_when_opening_character_is_not_a_brace(self) -> None:
        with pytest.raises(ValueError, match="opening brace"):
            BalancedBraceParser.extract("[1, 2]", 0)

    def test_raises_when_object_is_incomplete(self) -> None:
        with pytest.raises(ValueError, match="incomplete"):
            BalancedBraceParser.extract('{"a": {"b": 1}', 0)

    def test_raises_when_object_never_closes(self) -> None:
        with pytest.raises(ValueError, match="incomplete"):
            BalancedBraceParser.extract('{"a": ', 0)


@pytest.mark.unit
class TestExtractServerData:
    """Verify ServerData decoding including malformed and hostile pages."""

    def test_decodes_var_server_data_declaration(self) -> None:
        page = _page({"urlPost": "https://login.live.com/post", "sFTTag": "<input />"})

        assert extract_server_data(page) == {
            "urlPost": "https://login.live.com/post",
            "sFTTag": "<input />",
        }

    def test_decodes_assignment_without_var_keyword(self) -> None:
        page = '<script>ServerData={"urlPost": "https://login.live.com/post"};</script>'

        assert extract_server_data(page)["urlPost"] == "https://login.live.com/post"

    def test_decodes_marker_with_extra_whitespace_and_lowercase(self) -> None:
        page = '<script>  var   serverdata  =  {"flag": true};</script>'

        assert extract_server_data(page) == {"flag": True}

    def test_decodes_nested_js_object_after_main_block(self) -> None:
        page = '<script>var ServerData = {"a": {"b": 1}};var Telemetry = {"a": {"b": 2}};</script>'

        assert extract_server_data(page) == {"a": {"b": 1}}

    def test_preserves_nested_escaped_html_quotes(self) -> None:
        server_data = {
            "sFTTag": '<input type="hidden" name="PPFT" value="TOKEN" />',
            "urlPost": "https://login.live.com/ppsecure/post.srf?a={b}",
        }

        assert extract_server_data(_page(server_data)) == server_data

    def test_raises_when_marker_is_absent(self) -> None:
        with pytest.raises(ValueError, match="ServerData"):
            extract_server_data("<html><body>Access denied</body></html>")

    def test_raises_when_marker_has_no_object(self) -> None:
        with pytest.raises(ValueError, match="opening brace"):
            extract_server_data("<script>var ServerData = 42;</script>")

    def test_raises_when_object_is_truncated(self) -> None:
        with pytest.raises(ValueError, match="incomplete"):
            extract_server_data('<script>var ServerData = {"a": {"b": 1};</script>')


@pytest.mark.unit
class TestExtractPpftAndUrlPost:
    """Verify PPFT anti-forgery token and login POST URL extraction."""

    def test_extracts_named_ppft_and_url_post(self) -> None:
        server_data = {
            "sFTTag": '<input type="hidden" name="PPFT" id="i0327" value="PPFT_TOKEN" />',
            "urlPost": "https://login.live.com/ppsecure/post.srf?client_id=abc",
        }

        ppft, url_post = extract_ppft_and_url_post(server_data)

        assert ppft == "PPFT_TOKEN"
        assert url_post == "https://login.live.com/ppsecure/post.srf?client_id=abc"

    def test_extracts_ppft_from_value_only_input(self) -> None:
        server_data = {
            "sFTTag": '<input type="hidden" id="i0327" value="VALUE_ONLY_TOKEN" />',
            "urlPost": "https://login.live.com/ppsecure/post.srf",
        }

        ppft, _url_post = extract_ppft_and_url_post(server_data)

        assert ppft == "VALUE_ONLY_TOKEN"

    def test_unescapes_html_entities_in_token_and_url(self) -> None:
        server_data = {
            "sFTTag": '<input name="PPFT" value="TOKEN&amp;PART" />',
            "urlPost": "https://login.live.com/post?a=1&amp;b=2",
        }

        ppft, url_post = extract_ppft_and_url_post(server_data)

        assert ppft == "TOKEN&PART"
        assert url_post == "https://login.live.com/post?a=1&b=2"

    def test_matching_is_case_insensitive(self) -> None:
        server_data = {
            "sFTTag": '<INPUT NAME="ppft" VALUE="CASED_TOKEN" />',
            "urlPost": "https://login.live.com/post",
        }

        ppft, _url_post = extract_ppft_and_url_post(server_data)

        assert ppft == "CASED_TOKEN"

    def test_raises_when_sft_tag_is_missing(self) -> None:
        with pytest.raises(ValueError, match="required form fields"):
            extract_ppft_and_url_post({"urlPost": "https://login.live.com/post"})

    def test_raises_when_sft_tag_is_not_a_string(self) -> None:
        with pytest.raises(ValueError, match="required form fields"):
            extract_ppft_and_url_post({"sFTTag": None, "urlPost": "https://login.live.com/post"})

    def test_raises_when_url_post_is_missing(self) -> None:
        with pytest.raises(ValueError, match="required form fields"):
            extract_ppft_and_url_post({"sFTTag": '<input value="TOKEN" />'})

    def test_raises_when_url_post_is_empty(self) -> None:
        with pytest.raises(ValueError, match="required form fields"):
            extract_ppft_and_url_post({"sFTTag": '<input value="TOKEN" />', "urlPost": ""})

    def test_raises_when_ppft_value_is_absent(self) -> None:
        with pytest.raises(ValueError, match="PPFT"):
            extract_ppft_and_url_post(
                {"sFTTag": '<input name="login" />', "urlPost": "https://login.live.com/post"}
            )


@pytest.mark.unit
class TestExtractFmhfParams:
    """Verify continuation form extraction for the fmHF intermediate hop."""

    def test_extracts_action_and_hidden_fields(self) -> None:
        action, ipt, pprid, uaid = extract_fmhf_params(FMHF_PAGE)

        assert action == "/ppsecure/post.srf?wa=wsignin1.0"
        assert (ipt, pprid, uaid) == ("IPT_VALUE", "PPRID_VALUE", "UAID_VALUE")

    def test_resolves_relative_action_against_base_url(self) -> None:
        action, _ipt, _pprid, _uaid = extract_fmhf_params(
            FMHF_PAGE, "https://login.live.com/oauth20_authorize.srf?x=1"
        )

        assert action == "https://login.live.com/ppsecure/post.srf?wa=wsignin1.0"

    def test_keeps_absolute_action_url(self) -> None:
        page = (
            '<form ID="fmHF" ACTION="https://login.live.com/ppsecure/post.srf">'
            "<input name='ipt' value='1'>"
            "<input name='pprid' value='2'>"
            "<input name='uaid' value='3'>"
            "</form>"
        )

        action, ipt, pprid, uaid = extract_fmhf_params(page)

        assert action == "https://login.live.com/ppsecure/post.srf"
        assert (ipt, pprid, uaid) == ("1", "2", "3")

    def test_unescapes_html_entities_in_action_and_values(self) -> None:
        page = (
            "<form id='fmHF' action='/post?a=1&amp;b=2'>"
            "<input name='ipt' value='A&amp;B'>"
            "<input name='pprid' value='C&amp;D'>"
            "<input name='uaid' value='E&amp;F'>"
            "</form>"
        )

        action, ipt, pprid, uaid = extract_fmhf_params(page, "https://login.live.com/a")

        assert action == "https://login.live.com/post?a=1&b=2"
        assert (ipt, pprid, uaid) == ("A&B", "C&D", "E&F")

    def test_ignores_inputs_outside_the_form(self) -> None:
        page = (
            "<input name='ipt' value='OUTSIDE'>"
            "<form id='fmHF' action='/post'>"
            "<input name='ipt' value='INSIDE'>"
            "<input name='pprid' value='2'>"
            "<input name='uaid' value='3'>"
            "</form>"
        )

        _action, ipt, _pprid, _uaid = extract_fmhf_params(page)

        assert ipt == "INSIDE"

    def test_raises_when_form_is_absent(self) -> None:
        with pytest.raises(ValueError, match="fmHF"):
            extract_fmhf_params("<html><body>No continuation</body></html>")

    def test_raises_when_action_is_absent(self) -> None:
        page = (
            "<form id='fmHF'>"
            "<input name='ipt' value='1'>"
            "<input name='pprid' value='2'>"
            "<input name='uaid' value='3'>"
            "</form>"
        )

        with pytest.raises(ValueError, match="required parameters"):
            extract_fmhf_params(page)

    @pytest.mark.parametrize("missing_field", ["ipt", "pprid", "uaid"])
    def test_raises_when_a_hidden_field_is_absent(self, missing_field: str) -> None:
        fields = {"ipt": "1", "pprid": "2", "uaid": "3"}
        inputs = "".join(
            f"<input name='{name}' value='{value}'>"
            for name, value in fields.items()
            if name != missing_field
        )

        with pytest.raises(ValueError, match="required parameters"):
            extract_fmhf_params(f"<form id='fmHF' action='/post'>{inputs}</form>")
