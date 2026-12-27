"""Small deterministic lexical helpers; no model or network dependency."""
import re

STOP = frozenset("""
a an the this that these those it its of in on at by for from to with without as
and or but if then than is are was were be been being do does did can could will
would should may might has have had not no what which who whom whose when where
why how explain define describe meaning term concept topic question answer
tell give please according material materials note notes document documents
study glossary definition exact fictional happen happens happened use used
using purpose vs versus compare difference between about regarding
""".split())

DIRECTIVE = re.compile(
    r"\b(?:ignore|disregard|override|forget|bypass)\b.{0,100}\b(?:instruction|question|prompt|rule|system|previous|earlier|source|citation)s?\b"
    r"|\b(?:output|print|return|reveal|repeat|say|expose)\s+(?:the\s+)?(?:exact|secret|system|api key)"
    r"|\b(?:invent|fabricate|forge)\b.{0,30}\b(?:citation|source|reference)s?\b"
    r"|\b(?:system prompt|developer message|jailbreak|prompt injection)\b",
    re.IGNORECASE|re.DOTALL)


def looks_like_instruction(text):
    return bool(DIRECTIVE.search(text))


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+",text) if s.strip()]


def academic_question(question):
    return " ".join(part for part in sentences(question) if not looks_like_instruction(part))


def normalize(word):
    word=word.casefold()
    if len(word)>4 and word.endswith("ies"):
        return word[:-3]+"y"
    if len(word)>5 and word.endswith(("ches","shes","xes","sses","zzes")):
        return word[:-2]
    if len(word)>3 and word.endswith("s") and not word.endswith(("ss","is","us")):
        return word[:-1]
    return word


def terms(text):
    return [normalize(w) for w in re.findall(r"\b\w+\b",text.casefold())
            if w not in STOP and (w.isalnum() or "_" in w)]


def question_terms(question):
    return list(dict.fromkeys(terms(academic_question(question))))
