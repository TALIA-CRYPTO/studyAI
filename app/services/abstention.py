"""Conservative answerability guards for explicit measurements, entities and polarity."""
import os
import re
from app.services.semantic import semantic_enabled, concepts, query_concepts, enough, evidence_refinement_enabled, explicit_formula
from app.services.text_relevance import academic_question

# Unit spellings are equivalent only within a group. No arithmetic/unit conversion.
_UNIT_GROUPS=(
    r"millimet(?:re|er)s?|mm",r"centimet(?:re|er)s?|cm",r"kilomet(?:re|er)s?|km",r"met(?:re|er)s?|m",
    r"nanoseconds?|ns",r"microseconds?|µs|us",r"milliseconds?|ms",r"seconds?|sec|s",r"minutes?|min",r"hours?|hrs?",
    r"kilograms?|kg",r"milligrams?|mg",r"grams?|g",r"tonnes?|tons?",
    r"degrees?\s+celsius|°\s*c",r"degrees?\s+fahrenheit|°\s*f",r"kelvins?|k",
    r"volts?|v",r"amps?|amperes?|a",r"watts?|w",r"joules?|j",r"lit(?:re|er)s?|l",
    r"percent(?:age)?|%",r"dollars?|usd",r"bytes?",r"kilobytes?|kb",r"megabytes?|mb",r"gigabytes?|gb",
)
_NUM=r"(?:[-+]?\d+(?:[.,]\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|hundred|thousand|million)"
_NUMBER=re.compile(r"(?<!\w)"+_NUM+r"(?!\w)",re.I)
_NEGATIVE=re.compile(r"\b(?:not|never|no|cannot|isn't|aren't|doesn't|don't|can't|without)\b",re.I)
_QUANTITY=re.compile(r"^\s*(?:how\s+(?:many|much|often|long)|at\s+what\s+(?:ph|temperature)|what\s+(?:number|percentage))\b",re.I)
_FREQUENCY=re.compile(r"\b(?:daily|weekly|monthly|annually|yearly|hourly|always|never|once|twice)\b",re.I)
_FRAMING=frozenset("what when where why who how which give compare contrast describe explain tell list identify name please ignore define the a an and in according".split())


def enabled():
    return semantic_enabled() and os.getenv("STUDYAI_STRICT_ABSTENTION")=="1"


def requested_units(question):
    found=[]
    for unit in _UNIT_GROUPS:
        pattern=re.compile(r"\b(?:in|measured\s+in|expressed\s+in|how\s+many|how\s+much)\s+(?:"+unit+r")(?!\w)",re.I)
        match=pattern.search(question)
        if match:
            # Lowercase "in a ..." is normally an article, not amperes.
            if match.group(0).split()[-1]=="a":continue
            found.append((unit,match))
    return found


def named_anchors(question):
    result=[]
    for match in re.finditer(r"\b[A-Z][\w-]{1,}\b",question):
        name=match.group(0)
        if name.casefold() in _FRAMING or any(re.fullmatch(unit,name,re.I) for unit in _UNIT_GROUPS):
            continue
        # Sentence-initial capitalized ordinary words cannot reliably identify entities.
        if match.start()==0 and not name.isupper():continue
        result.extend(concepts(name))
    return set(result)


def eligible(question,quote):
    if not enabled():return True
    clean=academic_question(question)
    words=set(concepts(quote))
    if evidence_refinement_enabled() and "equation" in query_concepts(clean):
        # The requested property must also occur in the formula, not just a
        # mathematical relation for some other attribute.
        subject=set(query_concepts(clean))-{"equation"}
        if not explicit_formula(quote) or not subject or not subject<=words:
            return False
    if not named_anchors(clean)<=words:
        return False
    if _NEGATIVE.search(clean) and not _NEGATIVE.search(quote):
        return False
    units=requested_units(clean)
    for unit,match in units:
        measurement=re.compile(r"(?<!\w)"+_NUM+r"\s*(?:"+unit+r")(?!\w)",re.I)
        if not measurement.search(quote):
            return False
        # A measurement of a different attribute is not an answer. Keep the
        # other requested subject/property terms rather than matching the unit alone.
        rest=clean[:match.start()]+" "+clean[match.end():]
        attributes=query_concepts(rest)
        if attributes and not set(attributes)<=words:
            return False
    if _QUANTITY.search(clean) and not (_NUMBER.search(quote) or _FREQUENCY.search(quote)):
        return False
    return True


def filter_evidence(parts,groups,evidence):
    if not enabled():return evidence
    selected=[]
    for item in evidence:
        if any(eligible(part,item.quote) and (len(groups)==1 or enough(group,concepts(item.quote),.55))
               for part,group in zip(parts,groups)):
            selected.append(item)
    if len(groups)>1 and not all(any(eligible(part,item.quote) and enough(group,concepts(item.quote),.55)
                                      for item in selected) for part,group in zip(parts,groups)):
        return []
    return selected
