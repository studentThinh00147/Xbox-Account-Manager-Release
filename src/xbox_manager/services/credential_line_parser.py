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
    identifier_2fa: str 
    password_2fa: str


class CredentialLineParser:
    delimiters = (":", ",", "\t", ";")

    def is_header(self, line: str) -> bool:
        stripped = line.strip().strip("\"'").lower()
        for prefix in ("email", "identifier", "username", "account"):
            if stripped.startswith(prefix):
                remainder = stripped[len(prefix) :]
                if not remainder or remainder[0] in (",", ":", ";", "\t", " ", '"', "'"):
                    return True
        return False

    is_header_line = is_header

    def parse(self, line: str) -> tuple[str, str] | None:
        fields = self._split_fields(line)
        if fields is None:
            return None
        return fields[0].lower(), fields[1]

    def parse_extended(self, line: str) -> ParsedCredentialLine | None:
        fields = self._split_fields(line)
        if fields is None:
            return None
        return ParsedCredentialLine(
            identifier=fields[0].lower(),
            password=fields[1],
            display_name=self._optional_field(fields, 2),
            country=self._optional_field(fields, 3),
            balance_amount=self._parse_balance(self._optional_field(fields, 4)),
            status=self._optional_field(fields, 5),
        )

    def parse_line(self, line: str) -> dict[str, Any] | None:
        parsed = self.parse_extended(line)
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
    def _parse_balance(value: str | None) -> Decimal | None:
        if value is None:
            return None
        try:
            return Decimal(value)
        except InvalidOperation:
            return None

    def _split_fields(self, line: str) -> list[str] | None:
        stripped = line.strip()
        if not stripped:
            return None
        delimiter = ","
        if ";" in stripped and "," not in stripped and ":" not in stripped:
            delimiter = ";"
        elif "\t" in stripped and "," not in stripped and ":" not in stripped:
            delimiter = "\t"
        try:
            rows = list(csv.reader([stripped], delimiter=delimiter, skipinitialspace=True))
        except Exception:
            rows = []
        if rows and len(rows[0]) >= 2:
            col0 = rows[0][0].strip().strip("\"'")
            if ":" not in col0 and "\t" not in col0 and (delimiter == ";" or ";" not in col0):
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
