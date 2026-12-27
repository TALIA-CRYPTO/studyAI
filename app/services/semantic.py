"""Bounded offline concept matching; no new model, network call, or stored vectors.

A small explicit vocabulary normalizes common educational terminology. Aliases are
not facts and cannot be shown as evidence. All output must still quote real text.
"""
import os
import re

from app.services.text_relevance import academic_question, normalize, STOP

# General English and study terminology, not document IDs, answers, or question templates.
# Multi-word aliases are consumed longest-first; exact unmapped words remain intact.
ALIASES = {
    "perimeter": ("circumference","distance around","length around","boundary length"),
    "area": ("space enclosed","surface enclosed","enclosed space","surface area"),
    "circle": ("round disk","circular disk","circular region"),
    "volume": ("space occupied","cubic capacity"),
    "velocity": ("velocity vector",),
    "acceleration": ("rate of change of velocity","change in velocity per unit time"),
    "momentum": ("quantity of motion",),
    "gravity": ("gravitational pull","gravitational force"),
    "temperature": ("thermal reading","degree of hotness"),
    "density": ("mass per unit volume",),
    "frequency": ("repetition rate","cycles per second"),
    "heartbeat": ("liveness signal","keepalive","keep alive signal","heartbeat signal"),
    "acknowledgment": ("acknowledgement","ack","receipt","confirmation of receipt"),
    "retransmit": ("resend","retransmission","retransmitting","retransmitted"),
    "missing": ("missed","absent","absence","fail to arrive","fails to arrive","failed to arrive","not received","did not arrive"),
    "network": ("communication network","networked system"),
    "function": ("routine","subroutine","procedure","method"),
    "output": ("emit","emits","emitting","emitted"),
    "return": ("returns","returned","returning","return value","result"),
    "identifier": ("id","identifying code","identification number"),
    "pack": ("packing","packed","packs"),
    "unpack": ("unpacking","unpacked","unpacks"),
    "raise": ("raises","raised","raising","throw","throws","thrown","throwing","signal"),
    "error": ("exception","fault"),
    "array": ("indexed sequence",),
    "loop": ("iteration","iterating","repetition"),
    "inheritance": ("subclassing","class inheritance"),
    "encapsulation": ("information hiding","data hiding"),
    "concurrency": ("concurrent execution","simultaneous tasks"),
    "authentication": ("identity verification","verify identity"),
    "authorization": ("access permission","access control"),
    "encryption": ("encipherment","encrypting","ciphering"),
    "database": ("data store","datastore"),
    "pollen": ("reproductive grain","reproductive grains","pollen grain","pollen grains"),
    "dispersal": ("disperse","dispersed","dispersing","dispersion","release","released","releasing","distribution"),
    "dawn": ("daybreak",),
    "dusk": ("evening twilight",),
    "midday": ("noon","mid day"),
    "waterconservation": ("conserve water","conserves water","conserving water","water conservation","prevent moisture loss","prevent water loss","reduce water loss","retain moisture"),
    "water": ("moisture",),
    "photosynthesis": ("light driven food production","photosynthetic process"),
    "respiration": ("cellular respiration",),
    "demand": ("buyers willingness to purchase","buyer willingness to purchase","willingness to buy","consumer demand","purchase demand"),
    "supply": ("availability of goods","available supply","market supply"),
    "transport": ("shipping","transportation","carriage","freight transport"),
    "decrease": ("decreases","decreased","decreasing","decline","declines","declining","fall","falls","fell","falling","shrink","shrinks","shrinking","reduction","reduce","reduces","reduced"),
    "increase": ("increases","increased","increasing","rise","rises","rose","rising","growth","grow","grows","growing"),
    "ph": ("acidity level","acidity threshold","ph level"),
    "color": ("colour","hue","shade"),
    "change": ("changes","changed","changing","shift","shifts","shifted","shifting"),
    "store": ("stored","storing","storage","keep","kept"),
    "container": ("vessel","receptacle"),
    "sample": ("specimen","test sample"),
    "library": ("reading institution","book collection","public library"),
    "open": ("opened","opening","opens","inaugurated","inauguration","first welcome visitors","first opened"),
    "finance": ("financed","financing","funded","funding","finance source","money","fund","financial support"),
    "earlier": ("older","previous","outdated","prior","former","historical"),
    "different": ("alternative","alternate","conflicting","inconsistent"),
    "annual": ("annually","yearly","per year","each year"),
    "rainfall": ("precipitation","rain accumulation"),
    "river": ("watercourse","stream"),
    "drain": ("drains","draining","flow into","flows into","flowing into"),
    "basin": ("catchment","drainage basin","watershed"),
    "vehicle": ("transport vehicle","motor vehicle"),
    "plural": ("more than one","multiple entities","plurality"),
    "suffix": ("word ending","terminal affix"),
    "syntax": ("word order","sentence structure","syntactic structure"),
    "verb": ("action word",),
    "equation": ("formula","mathematical expression"),
    "example": ("illustration","instance"),
    "amount": ("quantity","total amount"),
    "cause": ("causes","caused","because of","reason"),
    "require": ("requires","required","requirements","needed","needs","must","mandatory"),
    "name": ("named","naming","called","label","labelled","labeled","labels"),
    "methodology": ("method of investigation","research method"),
    "proof": ("demonstration","mathematical proof"),
    "hypothesis": ("testable prediction","proposed explanation"),
    "mean": ("arithmetic average","average value"),
    "median": ("middle value",),
    "probability": ("likelihood","chance"),
    "meanings": ("definitions",),
    "author": ("writer",),
    "location": ("place","position"),
    "payment": ("amount paid","remittance"),
    "begin": ("began","begins","beginning","start","started","starts","starting"),
    "finish": ("finished","finishes","ending","end","ended","ends"),
    "produce": ("produces","produced","producing","generate","generated","generates","generating"),
    "originate": ("originated","originates","originating","come from","came from"),
    "fictional": ("fictitious","imaginary","invented"),
}

# Question framing only. Do not discard subject terms, units, negation or numbers.
QUERY_FILLER = frozenset("""
you your please calculate compute measure high much many often rapidly point
s during really currently
times timepoint exactly describe give explain list compare both current earlier
different report specification worksheet claim claims says say example fictional
""".split()) | STOP

_NORMALIZED_STOP=frozenset(normalize(word) for word in STOP)
_NORMALIZED_FILLER=frozenset(normalize(word) for word in QUERY_FILLER)
_WORDS=re.compile(r"[^\W_]+", re.UNICODE)
_TRIE={}
for canonical, variants in ALIASES.items():
    for variant in (canonical,*variants):
        words=tuple(normalize(w) for w in _WORDS.findall(variant.casefold()))
        if not words: continue
        node=_TRIE
        for word in words:
            node=node.setdefault(word,{})
        # Allow one stable canonical form for a phrase.
        node.setdefault("",canonical)


def semantic_enabled():
    return os.getenv("STUDYAI_SEMANTIC_RETRIEVAL")=="1"


# Broad context words are weaker than specific properties, not discarded.
_WEAK=frozenset({"system","send","receive","occur","specy","item","thing","kind","type","value","measure"})
_HYPERNYMS={"color":frozenset("red orange yellow green blue violet purple black white brown pink grey gray".split()),
            "container":frozenset("bottle jar flask beaker vial box canister".split())}


def evidence_refinement_enabled():
    return semantic_enabled() and os.getenv("STUDYAI_EVIDENCE_REFINEMENT")=="1"


# An explicit equality with an arithmetic operation is stronger evidence of a
# formula than merely mentioning the word "formula". These are content-only cues.
_ARITHMETIC = re.compile(r"(?:\b(?:equals?|is equal to)\b|=)[^\n.!?]{1,160}?(?:\b(?:multiplied by|divided by|plus|minus|times|squared|cubed)\b|[×÷*/+²³])",re.I)
_PRODUCT = re.compile(r"\b(?:multiplied by|product of)\b|[×*]",re.I)


def explicit_formula(text):
    return bool(_ARITHMETIC.search(text)) and not bool(re.search(r"\b(?:not|never|incorrectly)\b",text,re.I))


def concepts(text,expand=True):
    words=[normalize(word) for word in _WORDS.findall(text.casefold())]
    output=[]
    i=0
    while i<len(words):
        node=_TRIE; j=i; best=None; end=i+1
        while j<len(words) and words[j] in node:
            node=node[words[j]];j+=1
            if "" in node:
                best=node[""];end=j
        word=best if best is not None else words[i]
        if word not in STOP and word not in _NORMALIZED_STOP:
            output.append(word)
        i=end
    if expand:
        if evidence_refinement_enabled() and explicit_formula(text):
            output.append("equation")
            if _PRODUCT.search(text):output.append("product")
        originals=set(output)
        output.extend(parent for parent,children in _HYPERNYMS.items() if originals&children and parent not in originals)
    return output


def query_concepts(question):
    return list(dict.fromkeys(word for word in concepts(academic_question(question),expand=False) if word not in QUERY_FILLER and word not in _NORMALIZED_FILLER))


def coverage(query,content):
    if not query:return 0.0
    available=set(content)
    weights={word:(.35 if len(query)>2 and word in _WEAK else 1.0) for word in query}
    return sum(weight for word,weight in weights.items() if word in available)/sum(weights.values())


def enough(query,content,threshold=.6):
    matches=set(query)&set(content)
    return bool(query) and len(matches)>=min(2,len(query)) and coverage(query,content)>=threshold


def multi_enabled():
    return semantic_enabled() and os.getenv("STUDYAI_MULTI_DOCUMENT")=="1"


def clause_parts(question):
    clean=academic_question(question)
    if re.search(r"\b(compare|contrast|conflict|contradict|differ)\w*\b",clean,re.I) and re.search(r"\b(current|earlier|older|previous|alternate|alternative|both|versions?|claims?)\b",clean,re.I):
        return [clean]
    parts=re.split(r"\s+(?:and|as well as)\s+|\s*;\s*|\?\s+(?=\w)",clean,flags=re.I)
    if not 2<=len(parts)<=4 or any(not query_concepts(part) for part in parts):
        return [clean]
    return parts


def clause_queries(question):
    """Bounded decomposition of explicit conjunctions, not speculative reasoning."""
    parts=clause_parts(question)
    groups=[query_concepts(part) for part in parts]
    if len(groups)==1:
        return groups
    # Constructions such as "area and circumference of a circle" share a tail.
    tail=re.search(r"\b(?:of|for|in)\s+(.+?)[?.!]*$",parts[-1],re.I)
    if len(groups[0])==1 and tail:
        qualifiers=query_concepts(tail.group(1))
        if 1<=len(qualifiers)<=3:
            groups[0]=list(dict.fromkeys(groups[0]+qualifiers))
    # For an explicit anaphor, reuse named subjects (not arbitrary source text).
    anchors=[word for word in re.findall(r"\b[A-Z][\w]{2,}\b",parts[0]) if normalize(word) in groups[0]]
    for index,part in enumerate(parts[1:],1):
        if re.search(r"\b(it|its|they|their)\b",part,re.I):
            groups[index]=list(dict.fromkeys(groups[index]+[w for a in anchors for w in query_concepts(a)]))
    return groups


def evidence_covers_groups(evidence,groups):
    return all(any(enough(group,concepts(item.quote),.55) for item in evidence) for group in groups)
