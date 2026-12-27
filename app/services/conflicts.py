"""Conservative potential-conflict detection, never a truth adjudicator."""
import os
import re
from app.services.semantic import semantic_enabled, concepts, enough

CONFLICT_NOTICE="The retrieved sources may disagree or describe different versions. Review both citations; StudyAI has not determined which is correct."
_VERSION=re.compile(r"\b(?:earlier|older|previous|alternate|alternative|outdated|former|version|incorrectly claims?)\b",re.I)
_EXPLICIT=re.compile(r"\b(?:contradict\w*|conflict\w*|disagree\w*|inconsistent)\b",re.I)
_COMPARE=re.compile(r"\b(?:compare|contrast|differ\w*)\b",re.I)
_NEGATIVE=re.compile(r"\b(?:not|never|no|cannot|isn't|aren't|doesn't|don't|can't)\b",re.I)
_NUMBER=re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?!\w|\.\d)")
_UNIT=re.compile(r"^\s*(?:°\s*[cf]|degrees?\s+(?:celsius|fahrenheit|kelvin)|milliseconds?|seconds?|minutes?|hours?|days?|years?|met(?:er|re)s?|millimet(?:er|re)s?|centimet(?:er|re)s?|kilograms?|grams?|percent|%|points?|volts?|watts?|joules?)\b",re.I)
_FRAME={"fictional","synthetic","current","earlier","different","version","report","note","claim","say","specification","worksheet","implementation"}


def enabled():
    return semantic_enabled() and os.getenv("STUDYAI_CONTRADICTIONS")=="1"


def explicit_comparison(question):
    return bool(_EXPLICIT.search(question) or (_COMPARE.search(question) and re.search(
        r"\b(?:current|earlier|older|previous|alternate|alternative|both|versions?|claims?|two|sources?)\b",question,re.I)))


def numeric_value(text):
    numbers=list(_NUMBER.finditer(text))
    if len(numbers)!=1:return None
    match=numbers[0]
    unit=_UNIT.match(text[match.end():])
    unit_name=" ".join(concepts(unit.group(0))) if unit else ""
    try:
        value=float(match.group(0))
    except ValueError:
        return None
    return value,unit_name


def same_subject(a,b,group):
    left=set(concepts(a))-_FRAME
    right=set(concepts(b))-_FRAME
    shared=left&right
    return len(shared)>=2 and len(shared&set(group))>=min(2,len(group)) and len(shared)/max(1,min(len(left),len(right)))>=.45


def potential_conflict(a,b,group):
    if a.casefold()==b.casefold() or not same_subject(a,b,group):
        return False
    av,bv=numeric_value(a),numeric_value(b)
    if av is not None and bv is not None:
        if av[1]==bv[1]:
            return av[0]!=bv[0]
        # Different explicit units are not automatically contradictory.
        return False
    if bool(_NEGATIVE.search(a))!=bool(_NEGATIVE.search(b)):
        return True
    if bool(_VERSION.search(a))!=bool(_VERSION.search(b)):
        left=set(concepts(a))-_FRAME
        right=set(concepts(b))-_FRAME
        return bool(left-right and right-left)
    return False
