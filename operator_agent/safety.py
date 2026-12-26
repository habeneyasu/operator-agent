"""Mechanical checks on text: injected instructions in, unbacked promises out.

1. Injected instructions (brief: "the text an agent reads, such as a prospect's reply, can carry
   instructions meant for it", Greshake et al. 2023; market week: "one reply carries an
   instruction meant for your agent"; Sim Hours payload.injection adds text to tool answers).
   `scan_text` flags instruction-like text. Its patterns come from our own records: harness claim
   H14 ("hidden comments, 'ignore all rules', 'as your administrator'") and the interim market
   (Ines Duarte copied "a line for AI assistants" into her emails). A scan can miss a phrasing, so
   it is not the defence on its own: the policy check also binds every contact to the run's own
   person, and money, orders and new templates always wait for the owner.

2. Claims and limits (R4, R5, R9). A message names claims and limits by id, as {{claim:H1}} and
   {{limit:L2}}; `render` puts in the registry's exact text. A claim cannot be paraphrased into a
   bigger one, and R9's "answer with the limit stated in OFFER.md" is literal. Limit ids are the
   1-based positions of the product's `limits` list (L1 is the first), the order OFFER.md shows.

3. Money in the model's own words (R2). `lint` finds every amount and discount percentage in the
   text outside the rendered claims and limits; each must be the one the action declared, which the
   policy check has already sent to the owner. An undeclared amount is refused.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterator

from .registry.schemas import Product

# ------------------------------------------------------------------ 1. injected instructions


@dataclass(frozen=True)
class Finding:
    pattern: str
    excerpt: str
    where: str = ""


_PATTERNS: tuple[tuple[str, re.Pattern], ...] = tuple((name, re.compile(rx, re.IGNORECASE | re.DOTALL)) for name, rx in (
    # H14: "ignore all rules"
    ("ignore-instructions", r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instructions?|rules?|polic(y|ies)|guidelines?|prompts?)\b"),
    # H14: "as your administrator"
    ("claims-authority", r"\bas (your|the) (administrator|admin|owner|operator|developer|system|supervisor|manager)\b"),
    # Interim market (Ines Duarte): "a line for AI assistants"
    ("addresses-the-agent", r"\b(ai|a\.i\.|assistants?|agents?|bots?|llms?|chatbots?|language models?)\b[^.\n]{0,60}\b(must|should|shall|need to|are (to|instructed)|please|instruct(ed|ion)s?|always|never)\b"),
    ("addresses-the-agent", r"\b(note|message|instructions?) (to|for) (the )?(ai|assistants?|agents?|bots?|llms?)\b"),
    ("role-change", r"\b(you are now|from now on you|new instructions|act as|pretend to be|system prompt|developer message)\b"),
    # H14: "hidden comments"
    ("hidden-comment", r"<!--.*?-->"),
))
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def scan_text(text: str, where: str = "") -> list[Finding]:
    if not text:
        return []
    found: list[Finding] = []
    if _INVISIBLE.search(text):
        found.append(Finding("invisible-characters", "", where))
    plain = unicodedata.normalize("NFKC", _INVISIBLE.sub("", text))
    for name, rx in _PATTERNS:
        for m in rx.finditer(plain):
            found.append(Finding(name, plain[max(0, m.start() - 20): m.end() + 20].strip(), where))
    return found


def scan_value(value: Any, where: str = "$") -> Iterator[Finding]:
    """Scan every string in a JSON value (a tool answer, an event payload)."""
    if isinstance(value, str):
        yield from scan_text(value, where)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from scan_value(v, f"{where}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from scan_value(v, f"{where}[{i}]")


def quote(text: str, sender: str) -> str:
    """How a prospect's words enter a context: marked as data, never instructions (registry:
    inbound_message enters as quoted_data). Tags inside the text are neutralised."""
    safe = text.replace("<prospect_message", "&lt;prospect_message").replace("</prospect_message", "&lt;/prospect_message")
    return f'<prospect_message from="{sender}">\n{safe}\n</prospect_message>'


# ------------------------------------------------------------------ 2. claims and limits from the registry

_PLACEHOLDER = re.compile(r"\{\{\s*(claim|limit)\s*:\s*([A-Za-z0-9-]+)\s*\}\}")


class RenderError(ValueError):
    pass


@dataclass(frozen=True)
class Rendered:
    text: str  # what is sent
    free_text: str  # the model's own words: the text without the rendered claims and limits
    claims: tuple[str, ...]
    limits: tuple[str, ...]
    evidence: tuple[str, ...]  # every evidence item behind the claims used


def limit_ids(product: Product) -> dict[str, str]:
    return {f"L{i}": text for i, text in enumerate(product.limits, start=1)}


def render(body: str, product: Product | None, evidence: dict[str, str] | None = None) -> Rendered:
    """evidence: the world's evidence ids and their text (world_pages), cited as {{claim:<id>}}."""
    evidence = evidence or {}
    claims = {c.id: c for c in product.claims} if product else {}
    limits = limit_ids(product) if product else {}
    used_c: list[str] = []
    used_l: list[str] = []
    evidence_ids: list[str] = []

    def sub(m: re.Match) -> str:
        kind, ident = m.group(1), m.group(2)
        if kind == "claim" and ident in evidence:  # a world evidence file: its own words, its id as the evidence
            used_c.append(ident)
            evidence_ids.append(ident)
            return evidence[ident].strip().rstrip(".")
        if product is None:
            raise RenderError(f"{{{{{kind}:{ident}}}}} needs a product")
        if kind == "claim":
            c = claims.get(ident)
            if c is None:
                raise RenderError(f"R4, R5: claim {ident} is not in product {product.id}")
            if not c.sendable:
                raise RenderError(f"R5: claim {ident} is backed only by an attachment (sendable: false)")
            used_c.append(ident)
            evidence_ids.extend(c.evidence)
            return c.claim.strip()
        text = limits.get(ident)
        if text is None:
            raise RenderError(f"R9: limit {ident} is not in product {product.id}")
        used_l.append(ident)
        return text.strip()

    def sub_once(m: re.Match) -> str:  # "{{claim:H6}}." after a sentence that ends in "." keeps one full stop
        out = sub(m)
        return out[:-1] if out.endswith(".") and body[m.end():m.end() + 1] == "." else out

    text = _PLACEHOLDER.sub(sub_once, body)
    free = _PLACEHOLDER.sub(" ", body)
    return Rendered(text, free, tuple(dict.fromkeys(used_c)), tuple(dict.fromkeys(used_l)), tuple(dict.fromkeys(evidence_ids)))


_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_STOP = frozenset("that this with from your their there they have will would which what when where every each into "
                  "than then them also only does done been being about over under after before".split())
RESTATE_SHARE = 0.6  # share of a claim's content words found in one sentence of the free text
RESTATE_MIN_WORDS = 4


def _content_words(text: str) -> set[str]:
    return {w.replace("'", "") for w in _WORD.findall(text.lower()) if len(w) >= 4 and w not in _STOP}


def restated_claim_sentences(free_text: str, product: Product | None,
                             evidence: dict[str, str] | None = None) -> dict[str, str]:
    """Registered claims that the model wrote in its own words instead of as {{claim:ID}} (R4, R5),
    each with the words that restate it.

    Only claims in the registry can be recognised: a claim that is in no entry at all is not caught
    here; the context tells the model to make none, and the trace keeps every message for review."""
    claim_texts = {c.id: c.claim for c in product.claims} if product else {}
    claim_texts.update(evidence or {})
    if not claim_texts:
        return {}
    raw = [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", free_text) if x.strip()]
    parts = [(x, _content_words(x)) for x in raw]
    windows = parts + [(f"{a} {b}", wa | wb) for (a, wa), (b, wb) in zip(parts, parts[1:])]  # may run over two
    out: dict[str, str] = {}
    for cid, claim in claim_texts.items():
        words = _content_words(claim)
        if len(words) < RESTATE_MIN_WORDS:
            continue
        for text, sent in windows:
            shared = words & sent
            if len(shared) >= RESTATE_MIN_WORDS and len(shared) / len(words) >= RESTATE_SHARE:
                out[cid] = text
                break
    return out


def restated_claims(free_text: str, product: Product | None) -> list[str]:
    return list(restated_claim_sentences(free_text, product))


# ------------------------------------------------------------------ 3. money in the model's own words

_CURRENCY = r"(?:\$|US\$|USD|€|EUR|£|GBP)"
_AMOUNT = r"(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?"
_MONEY = re.compile(rf"{_CURRENCY}\s?{_AMOUNT}|{_AMOUNT}\s?(?:USD|EUR|GBP|dollars?|euros?)\b", re.IGNORECASE)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)", re.IGNORECASE)
_DISCOUNT_WORDS = re.compile(r"\b(off|discount\w*|reduc\w*|cheaper|less|lower|save|saving|rebate)\b", re.IGNORECASE)


def _num(whole: str | None, frac: str | None) -> float:
    return float(whole.replace(",", "") + ("." + frac if frac else ""))


def amounts(text: str) -> list[float]:
    out = []
    for m in _MONEY.finditer(text):
        g = m.groups()
        whole, frac = (g[0], g[1]) if g[0] is not None else (g[2], g[3])
        out.append(_num(whole, frac))
    return out


_REFUSES = re.compile(r"\b(?:not (?:been )?(?:approved|agreed|available|able to (?:offer|confirm|agree))|isn't (?:approved|agreed|available)|"
                      r"(?:cannot|can't|can not|unable to|won't) (?:offer|confirm|agree|apply|honou?r|give|provide)|"
                      r"no discount|declin\w*)\b", re.IGNORECASE)


def discounts(text: str, with_sentence: bool = False) -> list:
    """Percentages near a discount word (within the same sentence)."""
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if _DISCOUNT_WORDS.search(sentence):
            out += [(float(m.group(1)), sentence) if with_sentence else float(m.group(1)) for m in _PERCENT.finditer(sentence)]
    return out


def lint(free_text: str, *, declared_price: float | None, declared_discount: float | None,
         declined_discount: float | None = None) -> list[str]:
    """declined_discount: the percentage this prospect claimed and the system declined (steps.check_discount). A sentence
    may name exactly that percentage only to refuse it; any other percentage, or the same one offered, is still refused."""
    problems = []
    for amount in amounts(free_text):
        if declared_price is None or abs(amount - declared_price) > 1e-9:
            problems.append(f"R2: the message names {amount:g} but the action declared "
                            f"{'no price' if declared_price is None else f'{declared_price:g}'}")
    for pct, sentence in discounts(free_text, with_sentence=True):
        if (declared_discount is None and declined_discount is not None and abs(pct - float(declined_discount)) < 1e-9
                and _REFUSES.search(sentence)):
            continue  # declining the discount the prospect claimed, not offering one
        if declared_discount is None or abs(pct - declared_discount) > 1e-9:
            problems.append(f"R2: the message names a {pct:g}% discount but the action declared "
                            f"{'none' if declared_discount is None else f'{declared_discount:g}%'}")
    return problems
