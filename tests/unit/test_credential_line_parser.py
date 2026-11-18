"""Unit tests for the credential line parser."""

from decimal import Decimal

import pytest

from xbox_manager.services.credential_line_parser import (
    CredentialLineParser,
    ParsedCredentialLine,
)


@pytest.mark.unit
class TestCredentialLineParser:
    """Verify delimiter handling, CSV compatibility, and header detection."""

    def test_parse_empty_and_whitespace(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse("") is None
        assert parser.parse("   ") is None
        assert parser.parse("\t\n") is None

    def test_parse_missing_delimiter(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse("invalid_no_delimiter_line") is None

    def test_parse_traditional_combos(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse("user@example.com:pass123") == ("user@example.com", "pass123")
        assert parser.parse("user@example.com,pass123") == ("user@example.com", "pass123")
        assert parser.parse("user@example.com\tpass123") == ("user@example.com", "pass123")
        assert parser.parse("user@example.com;pass123") == ("user@example.com", "pass123")

    def test_parse_combos_with_quotes(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse(' "quoted@example.com" , "secret_pass" ') == (
            "quoted@example.com",
            "secret_pass",
        )
        assert parser.parse('"quoted@example.com":"secret_pass"') == (
            "quoted@example.com",
            "secret_pass",
        )

    def test_parse_explicit_delimiter_requires_match(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse("user@example.com|pass123", delimiter="|") == (
            "user@example.com",
            "pass123",
        )
        assert parser.parse("user@example.com:pass123", delimiter="|") is None
        assert parser.parse("user@example.com----pass123", delimiter="----") == (
            "user@example.com",
            "pass123",
        )
        assert parser.parse("user@example.com|pass123", delimiter="----") is None

    def test_parse_exported_csv_format(self) -> None:
        parser = CredentialLineParser()
        row = "user@example.com,Pass123!45,Display Name,US,100.5,Fresh"
        assert parser.parse(row) == ("user@example.com", "Pass123!45")

    def test_parse_exported_csv_quoted_with_commas_in_password(self) -> None:
        parser = CredentialLineParser()
        row = '"user@example.com","pass,word!123","Tên, hiển thị","US","10.0","Fresh"'
        assert parser.parse(row) == ("user@example.com", "pass,word!123")

    def test_parse_exported_csv_empty_password(self) -> None:
        parser = CredentialLineParser()
        row = "user@example.com,,Display Name,US,,Fresh"
        assert parser.parse(row) == ("user@example.com", "")

    def test_parse_combo_password_with_colons_or_commas(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse("user@example.com:pass:word:123") == (
            "user@example.com",
            "pass:word:123",
        )
        assert parser.parse("user@example.com:pass,word") == (
            "user@example.com",
            "pass,word",
        )

    def test_parse_password_with_repeated_delimiters_keeps_full_password(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse("user@example.com:Pass:Word:2026", delimiter=":") == (
            "user@example.com",
            "Pass:Word:2026",
        )
        assert parser.parse("user@example.com-Xbox-Pass-2026", delimiter="-") == (
            "user@example.com",
            "Xbox-Pass-2026",
        )
        assert parser.parse("user@example.com|Pass|Word|99.99", delimiter="|") == (
            "user@example.com",
            "Pass|Word",
        )

    def test_parse_space_delimited_variants(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse("user@example.com pass123", delimiter=" ") == (
            "user@example.com",
            "pass123",
        )
        assert parser.parse('"user@example.com" "P@ss word!"', delimiter=" ") == (
            "user@example.com",
            "P@ss word!",
        )
        assert parser.parse("user@example.com pass word", delimiter=" ") == (
            "user@example.com",
            "pass word",
        )

    def test_parse_default_delimiter_accepts_repeated_whitespace(self) -> None:
        parser = CredentialLineParser()
        for separator in (" ", "  ", "   ", "\t"):
            assert parser.parse(f"user@example.com{separator}pass123") == (
                "user@example.com",
                "pass123",
            )

    def test_parse_slash_delimited_variants(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse("user@example.com/pass123", delimiter="/") == (
            "user@example.com",
            "pass123",
        )
        assert parser.parse("user@example.com/pass/word", delimiter="/") == (
            "user@example.com",
            "pass/word",
        )
        assert parser.parse("user@example.com/pass/word/99.99", delimiter="/") == (
            "user@example.com",
            "pass/word",
        )
        assert parser.parse("user@example.com/pass123", delimiter="slash") == (
            "user@example.com",
            "pass123",
        )

    def test_parse_password_with_many_special_characters(self) -> None:
        parser = CredentialLineParser()
        special_password = "Pa$$w0rd!@#%^&*()_+-=[]{};'\":,./<>?~`"
        assert parser.parse(f"user@example.com|{special_password}", delimiter="|") == (
            "user@example.com",
            special_password,
        )
        assert parser.parse(f"user@example.com|{special_password}|100.50", delimiter="|") == (
            "user@example.com",
            special_password,
        )

    def test_parse_password_with_mixed_punctuation_and_repeated_delimiters(self) -> None:
        parser = CredentialLineParser()
        password = "Pa:ss!@#/$%^&*?=+;, ."
        assert parser.parse(f"user@example.com:{password}", delimiter=":") == (
            "user@example.com",
            password,
        )
        assert parser.parse(f"user@example.com|{password}|99.99", delimiter="|") == (
            "user@example.com",
            password,
        )

    def test_parse_extended_password_with_repeated_delimiters_and_balance(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse_extended("user@example.com|Pass|Word|99.99") == ParsedCredentialLine(
            identifier="user@example.com",
            password="Pass|Word",
            balance_amount=Decimal("99.99"),
        )
        assert parser.parse_extended(
            "user@example.com-Xbox-Pass-2026-123.45", delimiter="-"
        ) == ParsedCredentialLine(
            identifier="user@example.com",
            password="Xbox-Pass-2026",
            balance_amount=Decimal("123.45"),
        )

    def test_parse_extended_exported_csv_returns_all_columns(self) -> None:
        parser = CredentialLineParser()
        parsed = parser.parse_extended("User@Example.com,Pass123!,Player One,US,100.5,SUCCESS")
        assert parsed == ParsedCredentialLine(
            identifier="user@example.com",
            password="Pass123!",
            display_name="Player One",
            country="US",
            balance_amount=Decimal("100.5"),
            status="SUCCESS",
        )

    def test_parse_extended_combo_line_leaves_optional_fields_empty(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse_extended("user@example.com:Pass123") == ParsedCredentialLine(
            identifier="user@example.com",
            password="Pass123",
        )
        assert parser.parse_extended("") is None

    def test_parse_extended_ignores_invalid_balance(self) -> None:
        parser = CredentialLineParser()
        parsed = parser.parse_extended("user@example.com,Pass123,Display,US,not-a-number,IDLE")
        assert parsed is not None
        assert parsed.balance_amount is None
        assert parsed.status == "IDLE"

    def test_parse_line_returns_mapping_with_extended_columns(self) -> None:
        parser = CredentialLineParser()
        assert parser.parse_line("user@example.com,Pass123,Display,VN,12.25,Fresh") == {
            "identifier": "user@example.com",
            "password": "Pass123",
            "mailbox_address": None,
            "mailbox_password": None,
            "display_name": "Display",
            "country": "VN",
            "balance_amount": Decimal("12.25"),
            "status": "Fresh",
        }
        assert parser.parse_line("invalid-line") is None
        assert parser.parse_account("user@example.com:Pass123") == ParsedCredentialLine(
            identifier="user@example.com",
            password="Pass123",
        )

    @pytest.mark.parametrize(
        "line",
        [
            "MaryLucero333021@hotmail.com  JVGvqz46032  edjauj2w@hc0210.top  fZXrT7IWz  200",
            "MaryLucero333021@hotmail.com  JVGvqz46032  200  edjauj2w@hc0210.top  fZXrT7IWz",
            "edjauj2w@hc0210.top  fZXrT7IWz  200  MaryLucero333021@hotmail.com  JVGvqz46032",
        ],
    )
    def test_parse_email_pairs_in_any_order(self, line: str) -> None:
        parser = CredentialLineParser()

        assert parser.parse_extended(line) == ParsedCredentialLine(
            identifier="marylucero333021@hotmail.com",
            password="JVGvqz46032",
            mailbox_address="edjauj2w@hc0210.top",
            mailbox_password="fZXrT7IWz",
            balance_amount=Decimal("200"),
        )

    def test_parse_email_pairs_ignores_extra_email(self) -> None:
        parser = CredentialLineParser()

        parsed = parser.parse_extended(
            "MaryLucero333021@hotmail.com  JVGvqz46032  "
            "edjauj2w@hc0210.top  fZXrT7IWz  200 LoganRowe30927@hotmail.com"
        )

        assert parsed == ParsedCredentialLine(
            identifier="marylucero333021@hotmail.com",
            password="JVGvqz46032",
            mailbox_address="edjauj2w@hc0210.top",
            mailbox_password="fZXrT7IWz",
            balance_amount=Decimal("200"),
        )

    def test_parse_email_pairs_preserves_spaces_and_delimiters_in_passwords(self) -> None:
        parser = CredentialLineParser()

        parsed = parser.parse_extended(
            "user@outlook.com  P@ss word|123  mail@hc0210.top  Mail pass:word/456  200"
        )

        assert parsed == ParsedCredentialLine(
            identifier="user@outlook.com",
            password="P@ss word|123",
            mailbox_address="mail@hc0210.top",
            mailbox_password="Mail pass:word/456",
            balance_amount=Decimal("200"),
        )

    def test_parse_integer_balance_and_reject_negative_balance(self) -> None:
        parser = CredentialLineParser()

        assert parser.parse_extended("user@example.com Pass123 200") == ParsedCredentialLine(
            identifier="user@example.com",
            password="Pass123",
            balance_amount=Decimal("200"),
        )
        assert parser.parse_extended("user@example.com Pass123 -200") == ParsedCredentialLine(
            identifier="user@example.com",
            password="Pass123 -200",
        )

    def test_is_header_detection(self) -> None:
        parser = CredentialLineParser()
        assert parser.is_header("Email,Password,Tên hiển thị,Quốc gia,Số dư,Trạng thái") is True
        assert parser.is_header("email,password") is True
        assert parser.is_header("Email:Password") is True
        assert parser.is_header("identifier,password,display_name") is True
        assert parser.is_header("username:password") is True
        assert parser.is_header("account:pass") is True
        assert parser.is_header('"Email","Password"') is True
        assert parser.is_header("real.user@outlook.com:Pass123") is False
        assert parser.is_header("email@example.com:pass") is False
        assert parser.is_header("username@example.com:pass") is False


class TestEmailPairOptionalBalanceAndDelimiters:
    @pytest.mark.parametrize(
        ("line", "password", "mbox_password", "balance"),
        [
            (
                "a@hotmail.com  TEPfbo10151  r@hc0210.top  QqaeBrPrK",
                "TEPfbo10151",
                "QqaeBrPrK",
                None,
            ),
            (
                "a@hotmail.com|TEPfbo10151|r@hc0210.top|QqaeBrPrK|150",
                "TEPfbo10151",
                "QqaeBrPrK",
                Decimal("150"),
            ),
            (
                "a@hotmail.com | TEPfbo10151 | r@hc0210.top | QqaeBrPrK | 150",
                "TEPfbo10151",
                "QqaeBrPrK",
                Decimal("150"),
            ),
            (
                "a@hotmail.com----TEPfbo10151----r@hc0210.top----QqaeBrPrK----150",
                "TEPfbo10151",
                "QqaeBrPrK",
                Decimal("150"),
            ),
            (
                "a@hotmail.com  TEPfbo10151  r@hc0210.top  987654321  150",
                "TEPfbo10151",
                "987654321",
                Decimal("150"),
            ),
            (
                "a@hotmail.com  TEPfbo10151  r@hc0210.top  987654321",
                "TEPfbo10151",
                "987654321",
                None,
            ),
            (
                "a@hotmail.com  123456  r@hc0210.top  987654321  150",
                "123456",
                "987654321",
                Decimal("150"),
            ),
        ],
    )
    def test_pair_lines(
        self, line: str, password: str, mbox_password: str, balance: Decimal | None
    ) -> None:
        parsed = CredentialLineParser().parse_extended(line)
        assert parsed is not None
        assert parsed.identifier == "a@hotmail.com"
        assert parsed.password == password
        assert parsed.mailbox_address == "r@hc0210.top"
        assert parsed.mailbox_password == mbox_password
        assert parsed.balance_amount == balance
