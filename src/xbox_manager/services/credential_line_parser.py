"""Parse supported plain text credential line formats."""

import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


@dataclass(slots=True, frozen=True)
class ParsedCredentialLine:
    """Structured representation of one supported credential row."""

    identifier: str
    password: str
    display_name: str | None = None
    country: str | None = None
    balance_amount: Decimal | None = None
    status: str | None = None


class CredentialLineParser:
    delimiters = (":", ",", "\t", ";", "|", "/", "----")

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

    def is_header(self, line: str, delimiter: str | None = None) -> bool:
        stripped = line.strip().strip("\"'").lower()
        for prefix in ("email", "identifier", "username", "account"):
            if stripped.startswith(prefix):
                remainder = stripped[len(prefix) :]
                if not remainder or remainder[0] in (",", ":", ";", "\t", " ", "|", "/", "-", '"', "'"):
                    return True
        return False

    is_header_line = is_header

    def parse(self, line: str, delimiter: str | None = None) -> tuple[str, str] | None:
        fields = self._split_fields(line, delimiter)
        if fields is None:
            return None
        identifier = fields[0].lower()
        if len(fields) >= 5 and self._looks_like_balance(fields[-2]):
            return identifier, fields[1]
        if len(fields) >= 6 and self._optional_field(fields, 5) is not None:
            return identifier, fields[1]
        if self._looks_like_balance(fields[-1]) and len(fields) >= 3:
            password = self._join_fields(fields[1:-1], self._resolve_delimiter(line, delimiter))
            return identifier, password
        return identifier, self._join_fields(fields[1:], self._resolve_delimiter(line, delimiter))

    def parse_extended(self, line: str, delimiter: str | None = None) -> ParsedCredentialLine | None:
        fields = self._split_fields(line, delimiter)
        if fields is None:
            return None
        identifier = fields[0].lower()
        if len(fields) >= 5 and self._looks_like_balance(fields[-2]):
            return ParsedCredentialLine(
                identifier=identifier,
                password=fields[1],
                display_name=self._optional_field(fields, 2),
                country=self._optional_field(fields, 3),
                balance_amount=self._parse_balance(self._optional_field(fields, 4)),
                status=self._optional_field(fields, 5),
            )
        if len(fields) >= 3 and self._looks_like_balance(fields[-1]):
            password = self._join_fields(fields[1:-1], self._resolve_delimiter(line, delimiter))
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
            resolved_delimiter = self._resolve_delimiter(line, delimiter)
            return ParsedCredentialLine(
                identifier=identifier,
                password=self._join_fields(fields[1:], resolved_delimiter),
            )
        return ParsedCredentialLine(
            identifier=identifier,
            password=fields[1],
        )

    def parse_line(self, line: str, delimiter: str | None = None) -> dict[str, Any] | None:
        parsed = self.parse_extended(line, delimiter=delimiter)
        if parsed is None:
            return None
        return {
            "identifier": parsed.identifier,
            "password": parsed.password,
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
    def _looks_like_balance(value: str | None) -> bool:
        if value is None:
            return False
        candidate = value.strip()
        if not candidate:
            return False
        try:
            Decimal(candidate)
        except InvalidOperation:
            return False
        return "." in candidate or "," in candidate

    @staticmethod
    def _parse_balance(value: str | None) -> Decimal | None:
        if value is None:
            return None
        try:
            return Decimal(value)
        except InvalidOperation:
            return None

    def _resolve_delimiter(self, line: str, delimiter: str | None = None) -> str | None:
        explicit = self.normalize_delimiter(delimiter)
        if explicit is not None:
            return explicit
        for candidate in self.delimiters:
            if candidate in line:
                return candidate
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
