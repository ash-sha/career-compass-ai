"""Explainable local career ranking. Scores measure preference evidence on a fixed scale."""

import re
import unicodedata

RANKING_VERSION = "career-ranking-v2"
WEIGHTS = {"title": 25, "semantic": 25, "skills": 20, "qualification": 15, "experience": 10, "location": 5}
ROLE_FAMILIES = {
    "Data Science and Analytics": ["Data Scientist", "Data Analyst", "Decision Scientist", "Statistical Analyst", "Data Science Consultant"],
    "AI and Machine Learning": ["AI Engineer", "Machine Learning Engineer", "Applied Scientist", "Research Scientist", "NLP Engineer",
                                "Generative AI Engineer", "Computer Vision Engineer"],
    "Academic and Research": ["Research Fellow", "Research Assistant", "Research Associate", "Research Software Engineer",
                              "Computational Scientist", "Computational Researcher"],
    "Knowledge Transfer Partnerships": ["KTP Associate", "AI KTP Associate", "Machine Learning KTP Associate", "Data Science KTP Associate"],
    "Doctoral Research": ["PhD Researcher", "PhD Studentship", "Doctoral Researcher", "Funded Doctoral Studentship", "UKRI CDT"],
}
CONTEXT_FIELDS = ("description", "responsibilities", "required_skills", "required_qualifications")


def normal(text):
    """Use casefolded phrase boundaries without combining incidental words."""
    text = unicodedata.normalize("NFKC", text or "").casefold().replace("c++", "cplusplus").replace("c#", "csharp")
    return " ".join(re.findall(r"[^\W_]+", text))


def contains(text, phrase):
    """Recognize a complete normalized phrase."""
    phrase = normal(phrase)
    return bool(phrase and f" {phrase} " in f" {normal(text)} ")


def context(vacancy):
    """Bundle only collected, job-relevant text."""
    return " ".join(vacancy.get(field) or "" for field in CONTEXT_FIELDS).strip()


def title_hit(vacancy, preferences):
    """Return exact, alias or phrase evidence, in that priority order."""
    title = vacancy.get("title", "")
    targets = preferences.get("titles", [])
    if any(normal(title) == normal(role) for role in targets):
        return 1.0, "Exact target title"
    for role, aliases in preferences.get("title_aliases", {}).items():
        if any(normal(role) == normal(target) for target in targets) and any(contains(title, alias) for alias in aliases):
            return .95, "Configured title alias: " + role
    for role in targets:
        if contains(title, role):
            return .88, "Target role phrase: " + role
    return 0.0, None


def matched(terms, text):
    """Collect explicit matching preferences with no inferred skill deficiency."""
    return [value for value in terms if contains(text, value)]


def matching_excerpt(vacancy, fields, phrases=()):
    """Select a short original excerpt and its stored locator for an explanation."""
    evidence = vacancy.get("evidence", {})
    entries = evidence.get("fields", {})
    for field in fields:
        item = entries.get(field)
        if not item:
            continue
        text = item["excerpt"]
        spans = re.split(r"(?<=[.!?;])\s+|\n+", text)
        hit = next((span for span in spans if not phrases or matched(phrases, span)), text)
        return {"excerpt": hit[:320], "url": item.get("url") or evidence.get("url"), "selector": item.get("selector")}
    return None


def rank(vacancy, preferences, similarity=None):
    """Score fixed weighted factors and disclose dimensions with missing input."""
    weights = preferences.get("weights", WEIGHTS)
    factors = {}
    reasons = []
    missing_profile = []
    missing_vacancy = []

    def factor(key, value, *, profile=True, observed=True, reason=None, evidence=None):
        if not profile:
            missing_profile.append(key)
        if not observed:
            missing_vacancy.append(key)
        if profile and observed and reason:
            reasons.append(reason)
        factors[key] = {"value": round(value, 3) if profile and observed else None,
                        "weight": weights[key], "evidence": evidence,
                        "state": "no_preference" if not profile else "unknown" if not observed else "observed"}

    title, title_reason = title_hit(vacancy, preferences)
    roles = preferences.get("titles", [])
    factor("title", title, profile=bool(roles), observed=bool(vacancy["title"]), reason=title_reason,
           evidence=matching_excerpt(vacancy, ("title",)))
    text = context(vacancy)
    substantive = bool(vacancy.get("description") or vacancy.get("responsibilities") or vacancy.get("required_skills"))
    keywords = matched(preferences.get("research_interests", []) + roles, text)
    # Lexical relevance requires whole role or interest phrases. A bare word such as 'data' is insufficient.
    lexical = .72 if keywords else 0.0
    # A conservative similarity floor limits incidental semantic affinity.
    semantic = min(.92, max(0.0, (similarity - .40) / .45)) if similarity is not None else 0.0
    factor("semantic", max(lexical, semantic), profile=bool(roles or preferences.get("research_interests") or preferences.get("interest_description")),
           observed=substantive, reason=("Description phrases: " + ", ".join(keywords)) if keywords else
           "Local semantic similarity" if semantic >= .35 and substantive else None,
           evidence=matching_excerpt(vacancy, ("description", "responsibilities", "required_skills"), keywords))

    skills = preferences.get("skills", [])
    found_skills = matched(skills, text)
    factor("skills", len(found_skills) / len(skills) if skills else 0.0, profile=bool(skills), observed=bool(text),
           reason="Skill evidence: " + ", ".join(found_skills) if found_skills else None,
           evidence=matching_excerpt(vacancy, ("required_skills", "responsibilities", "description"), found_skills))
    for key, pref, field_name in (("qualification", "qualifications", "required_qualifications"),
                                  ("experience", "experience", "experience")):
        terms, statement = preferences.get(pref, []), vacancy.get(field_name)
        hits = matched(terms, statement)
        factor(key, len(hits) / len(terms) if terms else 0.0, profile=bool(terms), observed=bool(statement),
               reason=key.capitalize() + " phrase: " + ", ".join(hits) if hits else None,
               evidence=matching_excerpt(vacancy, (field_name,), hits))

    location_signals = []
    for key, source_field in (("locations", "location"), ("countries", "country"), ("work_modes", "work_mode"),
                              ("employment_types", "employment_type"), ("salary", "salary")):
        if preferences.get(key):
            location_signals.append((source_field, vacancy.get(source_field), preferences[key]))
    observed_locations = [(field, matched(values, statement)) for field, statement, values in location_signals if statement]
    location_hits = [term for _, terms in observed_locations for term in terms]
    factor("location", sum(bool(terms) for _, terms in observed_locations) / max(1, len(location_signals)),
           profile=bool(location_signals), observed=bool(observed_locations),
           reason="Preference evidence: " + ", ".join(location_hits) if location_hits else None)

    score = round(sum((item["value"] or 0) * item["weight"] for item in factors.values()))
    coverage = sum(item["weight"] for item in factors.values() if item["value"] is not None)
    category = ("Strong match" if score >= 65 and coverage >= 65 else "Potential match" if score >= 32 and (title or keywords or found_skills) else
                "Review recommended" if title and (not substantive or coverage < 55) else "Low relevance")
    family = next((family for family, choices in ROLE_FAMILIES.items()
                   if any(contains(vacancy["title"], choice) for choice in choices)), "Other or unspecified")
    support = ("Title and description or skills" if title and substantive and (keywords or found_skills or semantic >= .35)
               else "Title only" if title else "Description or skills" if keywords or found_skills or semantic >= .35 else "No role evidence")
    return {"score": score, "category": category, "coverage": coverage, "factors": factors,
            "reasons": reasons, "matching_skills": found_skills,
            "unverified_skills": [value for value in skills if value not in found_skills],
            "missing_profile": missing_profile, "missing_vacancy": missing_vacancy,
            "family": family, "match_support": support, "keyword": max(title, lexical),
            "exact": int(title == 1.0), "similarity": round(similarity, 4) if similarity is not None else None}
