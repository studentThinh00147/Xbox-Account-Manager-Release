"""Pure Python text masking utilities for application services."""


def mask_email(email: str) -> str:
    clean_email = email.strip()
    if "@" not in clean_email:
        if len(clean_email) <= 2:
            return "***"
        return clean_email[:2] + "***"
    username, domain = clean_email.split("@", 1)
    masked_user = username + "***" if len(username) <= 2 else username[:2] + "***"
    return f"{masked_user}@{domain}"
