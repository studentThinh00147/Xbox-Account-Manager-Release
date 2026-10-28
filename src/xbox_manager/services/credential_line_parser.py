"""Parse supported plain text credential line formats."""


class CredentialLineParser:
    delimiters = (":", ",", "\t", ";")

    def parse(self, line: str) -> tuple[str, str] | None:
        delimiter_positions = [
            (position, delimiter)
            for delimiter in self.delimiters
            if (position := line.find(delimiter)) >= 0
        ]
        if not delimiter_positions:
            return None
        position, delimiter = min(delimiter_positions)
        return (
            line[:position].strip().lower(),
            line[position + len(delimiter) :].strip(),
        )
