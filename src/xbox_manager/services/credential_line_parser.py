"""Parse supported plain text credential line formats."""

import csv
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


@dataclass(slots=True, frozen=True)
class ParsedCredentialLine:
    """Structured representation of one supported credential row."""

    identifier: str
    password: str
    mailbox_address: str | None = None
    mailbox_password: str | None = None
    display_name: str | None = None
    country: str | None = None
    balance_amount: Decimal | None = None
    status: str | None = None


class CredentialLineParser:
    delimiters = (":", ",", "\t", ";", "|", "/", "----")
    _email_pattern = re.compile(
        r"(?<![A-Za-z0-9._%+])[A-Za-z0-9._%+]+(?:-[A-Za-z0-9._%+]+)*@"
        r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*"
        r"(?:\.[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)+"
    )
    _recovery_domain = "hc0210.top"
    # A balance candidate is a bare number bounded by whitespace, a supported
    # delimiter (| , ; : / tab ----) or the line edges.
    _balance_token_pattern = re.compile(
        r"(?:^|(?<=[\s|;:/,])|(?<=----))(\d+(?:[.,]\d+)?)(?=$|[\s|;:/,]|----)"
    )

    @staticmethod
    def normalize_delimiter(delimiter: str | None) -> str | None:
        if delimiter is None:
            return None
        if delimiter == "":
            return None

        if delimiter.isspace():
            return delimiter[0]

        candidate = delimiter.strip()
        if not candidate:
            return None
        alias_map = {
            "tab": "\t",
            "space": " ",
            "comma": ",",
            "semicolon": ";",
            "pipe": "|",
            "slash": "/",
            "hyphen": "-",
            "hyphen4": "-",
            "-": "-",
            "----": "----",
            "|": "|",
            ",": ",",
            ";": ";",
            "/": "/",
            "\t": "\t",
            " ": " ",
            ":": ":",
        }
        return alias_map.get(candidate.lower(), candidate)

    def is_header(self, line: str, _delimiter: str | None = None) -> bool:
        stripped = line.strip().strip("\"'").lower()
        for prefix in ("email", "identifier", "username", "account"):
            if stripped.startswith(prefix):
                remainder = stripped[len(prefix) :]
                if not remainder or remainder[0] in (
                    ",",
                    ":",
                    ";",
                    "\t",
                    " ",
                    "|",
                    "/",
                    "-",
                    '"',
                    "'",
                ):
                    return True
        return False

    is_header_line = is_header

    def parse(self, line: str, delimiter: str | None = None) -> tuple[str, str] | None:
        fields = self._split_fields(line, delimiter)
        if fields is None:
            return None
        identifier = fields[0].lower()
        resolved_delimiter = self._resolve_delimiter(line, delimiter)
        allow_integer_balance = resolved_delimiter in (",", "\t", ";", " ")
        if len(fields) >= 5 and self._looks_like_balance(
            fields[-2], allow_integer=allow_integer_balance
        ):
            return identifier, fields[1]
        if len(fields) >= 6 and self._optional_field(fields, 5) is not None:
            return identifier, fields[1]
        if (
            self._looks_like_balance(fields[-1], allow_integer=allow_integer_balance)
            and len(fields) >= 3
        ):
            password = self._join_fields(fields[1:-1], resolved_delimiter)
            return identifier, password
        return identifier, self._join_fields(fields[1:], self._resolve_delimiter(line, delimiter))

    def parse_extended(
        self, line: str, delimiter: str | None = None
    ) -> ParsedCredentialLine | None:
        if self._requires_email_pair_parsing(line):
            return self._parse_email_pairs(line)

        fields = self._split_fields(line, delimiter)
        if fields is None:
            return None
        identifier = fields[0].lower()
        resolved_delimiter = self._resolve_delimiter(line, delimiter)
        allow_integer_balance = resolved_delimiter in (",", "\t", ";", " ")
        if len(fields) >= 5 and self._looks_like_balance(
            fields[-2], allow_integer=allow_integer_balance
        ):
            return ParsedCredentialLine(
                identifier=identifier,
                password=fields[1],
                display_name=self._optional_field(fields, 2),
                country=self._optional_field(fields, 3),
                balance_amount=self._parse_balance(self._optional_field(fields, 4)),
                status=self._optional_field(fields, 5),
            )
        if len(fields) >= 3 and self._looks_like_balance(
            fields[-1], allow_integer=allow_integer_balance
        ):
            password = self._join_fields(fields[1:-1], resolved_delimiter)
            return ParsedCredentialLine(
                identifier=identifier,
                password=password,
                balance_amount=self._parse_balance(fields[-1]),
            )
        if len(fields) >= 6 and self._optional_field(fields, 5) is not None:
            return ParsedCredentialLine(
                identifier=identifier,
                password=fields[1],
                display_name=self._optional_field(fields, 2),
                country=self._optional_field(fields, 3),
                balance_amount=self._parse_balance(self._optional_field(fields, 4)),
                status=self._optional_field(fields, 5),
            )
        if len(fields) > 2:
            return ParsedCredentialLine(
                identifier=identifier,
                password=self._join_fields(fields[1:], resolved_delimiter),
            )
        return ParsedCredentialLine(
            identifier=identifier,
            password=fields[1],
        )

    def _requires_email_pair_parsing(self, line: str) -> bool:
        matches = self._email_pattern.findall(line)
        return len(matches) > 1 or any(
            self._email_domain(email) == self._recovery_domain for email in matches
        )

    def _parse_email_pairs(self, line: str) -> ParsedCredentialLine | None:
        matches = list(self._email_pattern.finditer(line))
        if not matches:
            return None
        microsoft_match = next(
            (
                match
                for match in matches
                if self._email_domain(match.group(0)) != self._recovery_domain
            ),
            None,
        )
        if microsoft_match is None:
            return None
        mailbox_match = next(
            (
                match
                for match in matches
                if self._email_domain(match.group(0)) == self._recovery_domain
            ),
            None,
        )
        selected_matches = [microsoft_match]
        if mailbox_match is not None:
            selected_matches.append(mailbox_match)

        segments: dict[int, tuple[int, int]] = {}
        for selected_match in selected_matches:
            match_index = matches.index(selected_match)
            segment_end = (
                matches[match_index + 1].start() if match_index + 1 < len(matches) else len(line)
            )
            segments[id(selected_match)] = (selected_match.end(), segment_end)

        # The balance is optional. Passwords may be purely numeric, so pick the
        # last numeric token whose removal still leaves every password non-empty.
        balance_amount: Decimal | None = None
        balance_span: tuple[int, int] | None = None
        for candidate in reversed(list(self._balance_token_pattern.finditer(line))):
            span = (candidate.start(), candidate.end())
            if all(
                self._segment_password(line, seg, span) for seg in segments.values()
            ):
                try:
                    balance_amount = Decimal(candidate.group(0).replace(",", "."))
                except InvalidOperation:
                    continue
                balance_span = span
                break

        microsoft_password = self._segment_password(
            line, segments[id(microsoft_match)], balance_span
        )
        if not microsoft_password:
            return None

        mailbox_address = mailbox_password = None
        if mailbox_match is not None:
            mailbox_address = mailbox_match.group(0).lower()
            mailbox_password = self._segment_password(
                line, segments[id(mailbox_match)], balance_span
            )
            if not mailbox_password:
                return None

        return ParsedCredentialLine(
            identifier=microsoft_match.group(0).lower(),
            password=microsoft_password,
            mailbox_address=mailbox_address,
            mailbox_password=mailbox_password,
            balance_amount=balance_amount,
        )

    @classmethod
    def _segment_password(
        cls, line: str, segment: tuple[int, int], removed: tuple[int, int] | None
    ) -> str:
        start, end = segment
        text = line[start:end]
        if removed is not None and start <= removed[0] and removed[1] <= end:
            text = line[start : removed[0]] + line[removed[1] : end]
        return cls._trim_boundary_separators(text)

    @classmethod
    def _email_domain(cls, email: str) -> str:
        return email.rpartition("@")[2].lower()

    @classmethod
    def _extract_trailing_balance(cls, segment: str) -> tuple[str, Decimal | None]:
        candidate = segment.strip()
        match = re.search(
            r"(?:\s+|----)(?P<value>\d+(?:[.,]\d+)?)\s*$",
            candidate,
        )
        if match is None:
            return cls._trim_boundary_separators(candidate), None
        try:
            balance = Decimal(match.group("value").replace(",", "."))
        except InvalidOperation:
            return cls._trim_boundary_separators(candidate), None
        return cls._trim_boundary_separators(candidate[: match.start()]), balance

    @classmethod
    def _remove_balance_token(cls, segment: str, balance_token: str) -> str:
        cleaned = re.sub(
            rf"(?<!\S){re.escape(balance_token)}(?!\S)",
            "",
            segment,
            count=1,
        )
        return cls._trim_boundary_separators(cleaned)

    @staticmethod
    def _trim_boundary_separators(value: str) -> str:
        return value.strip().strip(",;|:/-").strip()

    def parse_line(self, line: str, delimiter: str | None = None) -> dict[str, Any] | None:
        parsed = self.parse_extended(line, delimiter=delimiter)
        if parsed is None:
            return None
        return {
            "identifier": parsed.identifier,
            "password": parsed.password,
            "mailbox_address": parsed.mailbox_address,
            "mailbox_password": parsed.mailbox_password,
            "display_name": parsed.display_name,
            "country": parsed.country,
            "balance_amount": parsed.balance_amount,
            "status": parsed.status,
        }

    parse_account = parse_extended

    @staticmethod
    def _optional_field(fields: list[str], index: int) -> str | None:
        if index >= len(fields):
            return None
        value = fields[index].strip()
        return value or None

    @staticmethod
    def _looks_like_balance(value: str | None, allow_integer: bool = False) -> bool:
        if value is None:
            return False
        candidate = value.strip()
        if not candidate:
            return False
        try:
            parsed = Decimal(candidate.replace(",", "."))
        except InvalidOperation:
            return False
        return parsed >= 0 and (allow_integer or "." in candidate or "," in candidate)

    @staticmethod
    def _parse_balance(value: str | None) -> Decimal | None:
        if value is None:
            return None
        try:
            parsed = Decimal(value.replace(",", "."))
        except InvalidOperation:
            return None
        return parsed if parsed >= 0 else None

    def _resolve_delimiter(self, line: str, delimiter: str | None = None) -> str | None:
        explicit = self.normalize_delimiter(delimiter)
        if explicit is not None:
            return explicit
        for candidate in self.delimiters:
            if candidate in line:
                return candidate
        if re.search(r"\s+", line):
            return " "
        return None

    @staticmethod
    def _join_fields(fields: list[str], delimiter: str | None) -> str:
        if not fields:
            return ""
        if delimiter is None:
            return fields[0] if len(fields) == 1 else ", ".join(fields)
        return delimiter.join(fields)

    def _split_fields(self, line: str, delimiter: str | None = None) -> list[str] | None:
        stripped = line.strip()
        if not stripped:
            return None

        explicit = self.normalize_delimiter(delimiter)
        if explicit is not None:
            return self._split_by_explicit_delimiter(stripped, explicit)

        for candidate in self.delimiters:
            if candidate not in stripped:
                continue
            try:
                rows = list(csv.reader([stripped], delimiter=candidate, skipinitialspace=True))
            except Exception:
                rows = []
            if rows and len(rows[0]) >= 2:
                return [field.strip().strip("\"'") for field in rows[0]]

        whitespace_fields = re.split(r"\s+", stripped)
        if len(whitespace_fields) >= 2:
            return [field.strip("\"'") for field in whitespace_fields]

        delimiter_positions = [
            (position, candidate)
            for candidate in self.delimiters
            if (position := line.find(candidate)) >= 0
        ]
        if not delimiter_positions:
            return None
        position, candidate = min(delimiter_positions)
        return [
            line[:position].strip().strip("\"'"),
            line[position + len(candidate) :].strip().strip("\"'"),
        ]

    @staticmethod
    def _split_by_explicit_delimiter(stripped: str, delimiter: str) -> list[str] | None:
        single_char_delimiters = {",", ";", "\t", ":", "|", "/", " "}
        if delimiter in single_char_delimiters:
            try:
                rows = list(csv.reader([stripped], delimiter=delimiter, skipinitialspace=True))
            except Exception:
                rows = []
            if rows and len(rows[0]) >= 2:
                return [field.strip().strip("\"'") for field in rows[0]]
            return None

        parts = stripped.split(delimiter)
        if len(parts) >= 2:
            return [field.strip().strip("\"'") for field in parts]
        return None
