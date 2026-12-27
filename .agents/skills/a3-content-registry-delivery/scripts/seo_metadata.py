"""Extract only the posting fields from the linked source document."""
import re
import unicodedata
from urllib.parse import urlsplit


def document_id(value):
    value = value.strip()
    if value.startswith("https://"):
        url = urlsplit(value)
        if url.hostname != "docs.google.com" or url.username or url.password:
            raise ValueError("SEO_DOC is not a Google Docs link")
        match = re.fullmatch(r"/document/d/([A-Za-z0-9_-]+)(?:/.*)?", url.path)
        if not match:
            raise ValueError("SEO_DOC has an unsupported path")
        return match.group(1)
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", value):
        raise ValueError("SEO_DOC is missing or invalid")
    return value


def extract(text):
    def hashtag_char(char):
        return char == "_" or unicodedata.category(char)[0] in "LNM"

    tokens, spans = [], []
    i = 0
    while i < len(text):
        if text[i] == "#" and (i == 0 or not hashtag_char(text[i - 1])):
            end = i + 1
            while end < len(text) and hashtag_char(text[end]):
                end += 1
            if end > i + 1:
                token = text[i:end]
                if token not in tokens:
                    tokens.append(token)
                punctuation_end = end
                while punctuation_end < len(text) and text[punctuation_end] in ".,;!?:":
                    punctuation_end += 1
                spans.append((i, punctuation_end))
                i = end
                continue
        i += 1
    if not tokens:
        raise ValueError("SEO document has no posting hashtags")
    remainder = list(text)
    for start, end in spans:
        remainder[start:end] = " " * (end - start)
    lines = [line.strip(" \t,;|") for line in "".join(remainder).splitlines()]
    lines = [line for line in lines if any(
        not c.isspace() and unicodedata.category(c)[0] != "P" for c in line)]
    if len(lines) != 1:
        raise ValueError("SEO document has missing or ambiguous CTA")
    cta = re.sub(r"^CTA\s*:\s*", "", lines[0], flags=re.IGNORECASE).strip()
    if not cta or len(cta.split()) > 8 or any(c in cta for c in "#\n\r:"):
        raise ValueError("SEO document has an invalid CTA")
    return {"cta": cta, "caption": "Comment " + cta, "hashtags": " ".join(tokens)}
