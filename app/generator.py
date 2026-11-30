import math
from collections import deque
from datetime import date, timedelta

from .personas import PERSONAS
from .derived import derive_extras
from . import economy
from .coherence import (
    choose_language,
    financial_support_for,
    professional_training_for,
    resolve_life_stage,
)
from .config import get_settings
from .geography import get_context, supported_languages
from .rules import validate_profile
from .schemas import DOMAIN_TOPICS, PERSONALITY_ARCHETYPES, PROFILE_COLUMNS, PROFILE_SCHEMA_VERSION
from .utils import choose, level, profile_rng

AGE_BANDS = ((16, 17), (18, 22), (23, 29), (30, 39), (40, 49), (50, 59), (60, 69), (70, 78))
LANGUAGES = supported_languages()

FIELD_OPTIONS = ["Engineering", "Business", "Arts and humanities", "Science", "Commerce", "Healthcare"]
EDUCATION_EDU_SCORE = {"No formal education": 0.12, "School education": 0.30, "Professional diploma": 0.50, "Undergraduate": 0.65, "Postgraduate": 0.85}
CAREER_SCORE = {"None": 0.0, "Early": 0.30, "Mid-level": 0.60, "Senior": 0.85, "Leadership": 1.0, "Former professional": 0.55}

# Population means of the trait combinations that tilt education and pay, so
# the tilt redistributes outcomes between people without moving country totals.
MEAN_TILT, MEAN_MERIT, SD_MERIT = 1.237, 0.599, 0.188

def _clip(value: float) -> float:
    return round(max(0.0, min(1.0, value)), 3)

def _score(rng, base: float, noise: float = .12) -> float:
    return _clip(rng.gauss(base, noise))

def _category(value: float) -> str:
    return level(value)

FIVE_LEVEL_LABELS = {
    "interest_score": ("Not interested", "Slightly interested", "Moderately interested", "Interested", "Highly interested"),
    "usage_frequency_score": ("Never", "Rarely", "Occasionally", "Frequently", "Very frequently"),
    "purchase_intent_score": ("Very unlikely", "Unlikely", "Considering", "Likely", "Very likely"),
}

def _five_level(value: float, measure: str) -> str:
    return FIVE_LEVEL_LABELS[measure][min(4, int(_clip(value) * 5))]

def age_on(date_of_birth: date, reference_date: date) -> int:
    """Return completed calendar years at ``reference_date``."""
    return reference_date.year - date_of_birth.year - (
        (reference_date.month, reference_date.day) < (date_of_birth.month, date_of_birth.day)
    )


def _anniversary(year: int, month: int, day: int) -> date:
    """Return a birthday anniversary, using 28 February for non-leap years."""
    try:
        return date(year, month, day)
    except ValueError:
        return date(year, 2, 28)


def _date_of_birth_for_age(rng, age: int, reference_date: date) -> date:
    """Sample a DOB uniformly from dates that produce exactly ``age``.

    This is calendar-aware (including leap-day births), unlike the historical
    age-times-365 approximation.
    """
    latest = _anniversary(reference_date.year - age, reference_date.month, reference_date.day)
    earliest = _anniversary(reference_date.year - age - 1, reference_date.month, reference_date.day) + timedelta(days=1)
    return earliest + timedelta(days=rng.randint(0, (latest - earliest).days))

def _trait_label(name: str, value: float) -> str:
    descriptions = {
        "technology_affinity": ("Technology cautious", "Technology practical", "Technology comfortable", "Technology enthusiastic", "Technology leading"),
        "price_sensitivity": ("Price insensitive", "Slightly price aware", "Price conscious", "Price sensitive", "Highly price sensitive"),
        "health_orientation": ("Health disengaged", "Health aware", "Health balanced", "Health focused", "Highly health focused"),
    }
    return descriptions.get(name, ("Very low", "Low", "Moderate", "High", "Very high"))[min(4, int(_clip(value) * 5))]

# --- Archetype-anchored personality generation (behavioral anchor) ---
ARCHETYPE_TARGETS = {
    "Analytical":   {"openness":0.78, "conscientiousness":0.80, "extraversion":0.42, "agreeableness":0.50, "risk_tolerance":0.28, "novelty_seeking":0.55, "social_orientation":0.42, "health_orientation":0.55, "luxury_orientation":0.42, "planning_orientation":0.80, "cultural_openness":0.62, "environmental_awareness":0.55, "technology_affinity":0.72, "price_sensitivity":0.55},
    "Adventurous":  {"openness":0.78, "conscientiousness":0.38, "extraversion":0.76, "agreeableness":0.48, "risk_tolerance":0.78, "novelty_seeking":0.82, "social_orientation":0.55, "health_orientation":0.60, "luxury_orientation":0.55, "planning_orientation":0.30, "cultural_openness":0.74, "environmental_awareness":0.48, "technology_affinity":0.62, "price_sensitivity":0.42},
    "Social":       {"openness":0.62, "conscientiousness":0.48, "extraversion":0.82, "agreeableness":0.76, "risk_tolerance":0.55, "novelty_seeking":0.62, "social_orientation":0.82, "health_orientation":0.55, "luxury_orientation":0.55, "planning_orientation":0.42, "cultural_openness":0.72, "environmental_awareness":0.48, "technology_affinity":0.55, "price_sensitivity":0.48},
    "Creative":     {"openness":0.84, "conscientiousness":0.38, "extraversion":0.62, "agreeableness":0.52, "risk_tolerance":0.62, "novelty_seeking":0.76, "social_orientation":0.55, "health_orientation":0.48, "luxury_orientation":0.55, "planning_orientation":0.35, "cultural_openness":0.82, "environmental_awareness":0.70, "technology_affinity":0.62, "price_sensitivity":0.48},
    "Disciplined":  {"openness":0.48, "conscientiousness":0.84, "extraversion":0.42, "agreeableness":0.55, "risk_tolerance":0.26, "novelty_seeking":0.35, "social_orientation":0.42, "health_orientation":0.70, "luxury_orientation":0.35, "planning_orientation":0.84, "cultural_openness":0.48, "environmental_awareness":0.55, "technology_affinity":0.48, "price_sensitivity":0.62},
    "Empathetic":   {"openness":0.55, "conscientiousness":0.52, "extraversion":0.52, "agreeableness":0.84, "risk_tolerance":0.38, "novelty_seeking":0.48, "social_orientation":0.80, "health_orientation":0.72, "luxury_orientation":0.42, "planning_orientation":0.48, "cultural_openness":0.70, "environmental_awareness":0.65, "technology_affinity":0.42, "price_sensitivity":0.48},
    "Independent":  {"openness":0.74, "conscientiousness":0.52, "extraversion":0.48, "agreeableness":0.30, "risk_tolerance":0.76, "novelty_seeking":0.68, "social_orientation":0.35, "health_orientation":0.52, "luxury_orientation":0.48, "planning_orientation":0.48, "cultural_openness":0.62, "environmental_awareness":0.52, "technology_affinity":0.78, "price_sensitivity":0.48},
    "Practical":    {"openness":0.42, "conscientiousness":0.76, "extraversion":0.42, "agreeableness":0.52, "risk_tolerance":0.35, "novelty_seeking":0.35, "social_orientation":0.42, "health_orientation":0.62, "luxury_orientation":0.30, "planning_orientation":0.78, "cultural_openness":0.48, "environmental_awareness":0.55, "technology_affinity":0.48, "price_sensitivity":0.80},
    "Ambitious":    {"openness":0.62, "conscientiousness":0.78, "extraversion":0.76, "agreeableness":0.48, "risk_tolerance":0.70, "novelty_seeking":0.62, "social_orientation":0.62, "health_orientation":0.52, "luxury_orientation":0.76, "planning_orientation":0.68, "cultural_openness":0.55, "environmental_awareness":0.48, "technology_affinity":0.74, "price_sensitivity":0.40},
    "Balanced":     {"openness":0.52, "conscientiousness":0.52, "extraversion":0.52, "agreeableness":0.52, "risk_tolerance":0.50, "novelty_seeking":0.52, "social_orientation":0.52, "health_orientation":0.52, "luxury_orientation":0.50, "planning_orientation":0.52, "cultural_openness":0.52, "environmental_awareness":0.52, "technology_affinity":0.52, "price_sensitivity":0.52},
}
ARCHETYPE_WEIGHTS = [10,10,10,10,10,10,10,10,10,8]  # Balanced slightly less to avoid moderate over-representation

# Hoisted immutable structures: building these per profile wastes ~5% of
# generation time with zero behavioral effect. Module constants are read-only,
# so determinism and thread safety are unaffected.
ARCHETYPE_NAMES = list(PERSONALITY_ARCHETYPES)
ARCHETYPE_INDEX = {name: i for i, name in enumerate(ARCHETYPE_NAMES)}
PERSONA_NAMES = list(PERSONAS)
PROFILE_COLUMN_SET = frozenset(PROFILE_COLUMNS)
# (domain, topic, column prefix, premium keyword?, regional topic?, sustainable topic?)
TOPIC_RULES = tuple(
    (domain, topic, f"{domain}_{topic}_",
     any(word in topic for word in ("international", "artificial", "luxury", "electric", "premium")),
     topic in {"regional_content", "regional_cuisine", "ethnic_wear"},
     topic in {"sustainable_fashion", "energy_saving", "electric_vehicle"})
    for domain, topics in DOMAIN_TOPICS.items() for topic in topics
)

def _entertainment_latents(rng) -> tuple:
    """Shared latent entertainment factors for the joint persona model.

    Drawn before the personality anchor and consumed by BOTH archetype
    selection and entertainment-persona selection, so movie/series taste
    participates in persona construction through shared latents rather than
    being appended after the fact. Strictly feedforward: nothing downstream
    ever feeds back into these factors or the personality anchor.
    - media_appetite: appetite for intense, novel, diverse media.
    - communal_viewing: orientation toward shared/social viewing.
    """
    return _clip(rng.gauss(0.5, 0.16)), _clip(rng.gauss(0.5, 0.16))

def _generate_traits_for_archetype(rng, age: int, archetype: str) -> dict:
    """Archetype-anchored generation: samples each trait around archetype target with controlled variation (0-100 internal, then 0-1).
    Preserves age moderation and anti-correlation, but ensures recognizable archetype signature with diversity.
    Uses tighter sd (0.09) to keep archetype distinctive while allowing variation.
    """
    targets = ARCHETYPE_TARGETS.get(archetype, ARCHETYPE_TARGETS["Balanced"])
    traits = {}
    for trait in ("openness","conscientiousness","extraversion","agreeableness","risk_tolerance","novelty_seeking","social_orientation","health_orientation","luxury_orientation","planning_orientation","cultural_openness","environmental_awareness","technology_affinity","price_sensitivity"):
        base = targets[trait]
        # internal 0-100 then 0-1: sample gauss with sd 9 (~0.09) for tighter archetype signature, clipped
        val = rng.gauss(base, 0.09)
        # add small correlated jitter for realism (e.g., conscientiousness ↔ planning)
        if trait == "planning_orientation":
            val = 0.7 * val + 0.3 * traits.get("conscientiousness", base)
        if trait == "cultural_openness" and "openness" in traits:
            val = 0.75 * val + 0.25 * traits["openness"]
        if trait == "social_orientation" and "extraversion" in traits:
            val = 0.7 * val + 0.3 * traits["extraversion"]
        traits[trait] = _clip(val)
    # Age moderation (weak)
    age_factor = (age - 30) / 50.0
    traits["technology_affinity"] = _clip(traits["technology_affinity"] - age_factor * 0.07)
    traits["novelty_seeking"] = _clip(traits["novelty_seeking"] - max(0, age - 45) * 0.003)
    traits["health_orientation"] = _clip(traits["health_orientation"] + max(0, age - 40) * 0.004)
    traits["planning_orientation"] = _clip(traits["planning_orientation"] + max(0, age - 28) * 0.002)
    # Digital adoption derived from traits + age (geo refined later)
    traits["digital_adoption"] = _clip(0.55 * traits["technology_affinity"] + 0.18 * traits["openness"] + 0.12 * (1 - max(age - 25, 0) / 70) + rng.gauss(0, 0.07))
    if traits["luxury_orientation"] > 0.7 and traits["price_sensitivity"] > 0.6:
        traits["price_sensitivity"] = _clip(traits["price_sensitivity"] - 0.12)
    if traits["luxury_orientation"] < 0.3 and traits["price_sensitivity"] < 0.4:
        traits["price_sensitivity"] = _clip(traits["price_sensitivity"] + 0.10)
    return traits

def _refine_digital_adoption(rng, traits: dict, context, age: int):
    base = traits["digital_adoption"]
    # Geo-conditioned refinement: digital_access adds environmentally conditioned boost
    traits["digital_adoption"] = _clip(base * 0.78 + 0.15 * context.digital_access + 0.07 * traits["technology_affinity"] + rng.gauss(0, 0.05))

def _derive_personality_name(traits: dict[str, float]) -> str:
    """Deterministic behavior-derived archetype summary (not random).
    Uses weighted multi-trait scores; geography does not directly influence.
    Scores are 0-1; Balanced is fallback when no archetype dominates.
    Ordering of PERSONALITY_ARCHETYPES defines deterministic tie-break.
    To ensure validation consistency (profile stores traits as 5-level labels),
    we discretize raw trait values to the same label-midpoints validator uses.
    """
    # Discretize to label midpoints for validator consistency
    def _discretize(name: str, val: float) -> float:
        label = _trait_label(name, val)
        mapping = {
            "Very low": 0.12, "Low": 0.30, "Moderate": 0.50, "High": 0.72, "Very high": 0.88,
            "Technology cautious": 0.12, "Technology practical": 0.30, "Technology comfortable": 0.50, "Technology enthusiastic": 0.72, "Technology leading": 0.88,
            "Price insensitive": 0.12, "Slightly price aware": 0.30, "Price conscious": 0.50, "Price sensitive": 0.72, "Highly price sensitive": 0.88,
            "Health disengaged": 0.12, "Health aware": 0.30, "Health balanced": 0.50, "Health focused": 0.72, "Highly health focused": 0.88,
        }
        return mapping.get(label, 0.50)
    t = {k: _discretize(k, v) for k, v in traits.items()}
    # Helper for inverse
    def inv(v): return 1 - v
    scores = {
        "Analytical":  0.34 * t["openness"] + 0.30 * t["conscientiousness"] + 0.20 * t["planning_orientation"] + 0.10 * t["technology_affinity"] + 0.06 * inv(t["risk_tolerance"]),
        "Adventurous": 0.34 * t["novelty_seeking"] + 0.24 * t["openness"] + 0.20 * t["risk_tolerance"] + 0.12 * t["extraversion"] + 0.10 * t["cultural_openness"],
        "Social":       0.30 * t["extraversion"] + 0.28 * t["social_orientation"] + 0.20 * t["agreeableness"] + 0.12 * t["cultural_openness"] + 0.10 * t["novelty_seeking"],
        "Creative":     0.38 * t["openness"] + 0.24 * t["cultural_openness"] + 0.16 * t["novelty_seeking"] + 0.12 * t["extraversion"] + 0.10 * t["environmental_awareness"],
        "Disciplined":  0.34 * t["conscientiousness"] + 0.30 * t["planning_orientation"] + 0.14 * t["health_orientation"] + 0.12 * inv(t["risk_tolerance"]) + 0.10 * t["conscientiousness"] * 0.2,
        "Empathetic":   0.34 * t["agreeableness"] + 0.24 * t["social_orientation"] + 0.16 * t["health_orientation"] + 0.14 * t["cultural_openness"] + 0.12 * t["openness"],
        "Independent":  0.28 * t["openness"] + 0.24 * t["risk_tolerance"] + 0.20 * t["technology_affinity"] + 0.16 * inv(t["agreeableness"]) + 0.12 * t["extraversion"],
        "Practical":    0.30 * t["conscientiousness"] + 0.24 * t["planning_orientation"] + 0.20 * t["price_sensitivity"] + 0.14 * inv(t["luxury_orientation"]) + 0.12 * t["health_orientation"],
        "Ambitious":    0.28 * t["conscientiousness"] + 0.20 * t["extraversion"] + 0.20 * t["luxury_orientation"] + 0.16 * t["technology_affinity"] + 0.16 * t["risk_tolerance"],
    }
    # Balanced score: high when traits cluster near 0.5 (low variance)
    vals = [t[k] for k in ("openness","conscientiousness","extraversion","agreeableness","risk_tolerance","novelty_seeking","social_orientation","health_orientation","luxury_orientation","planning_orientation","cultural_openness","environmental_awareness","technology_affinity","price_sensitivity")]
    mad = sum(abs(v - 0.5) for v in vals) / len(vals)
    balanced_score = _clip(1 - mad * 2.2)  # 1 at 0.5, ~0.56 at 0.2 avg deviation
    # Slight boost to keep Balanced achievable but not dominant (~8-15% population)
    scores["Balanced"] = balanced_score * 0.92
    # Deterministic winner: max score, tie-break by PERSONALITY_ARCHETYPES order
    best = None
    best_score = -1
    for name in PERSONALITY_ARCHETYPES:
        s = scores[name]
        if s > best_score + 1e-9:
            best_score = s
            best = name
    return best

def _domain_base(domain: str, traits: dict[str, float], income_factor: float, age: int, children: int, ses: float, context) -> float:
    return _domain_bases(traits, income_factor, age, children, ses, context)[domain]

def _domain_bases(traits: dict[str, float], income_factor: float, age: int, children: int, ses: float, context) -> dict[str, float]:
    """Base propensity for every domain, computed once per profile."""
    # SES and income_factor now intermediate upstream
    mapping = {
        "commerce": .28 * traits["digital_adoption"] + .20 * income_factor + .15 * traits["novelty_seeking"] + .15 * traits["luxury_orientation"] + .12 * ses + .10 * traits["planning_orientation"],
        "technology": .52 * traits["technology_affinity"] + .25 * traits["digital_adoption"] + .10 * traits["openness"] + .08 * ses + .05 * (1 - max(age-50,0)/50),
        "media": .30 * traits["digital_adoption"] + .25 * traits["social_orientation"] + .20 * traits["cultural_openness"] + .15 * traits["novelty_seeking"] + .10 * ses,
        "food": .30 * traits["openness"] + .20 * income_factor + .15 * traits["social_orientation"] + .12 * traits["health_orientation"] + .13 * ses + .10 * traits["cultural_openness"],
        "travel": .28 * income_factor + .25 * traits["novelty_seeking"] + .18 * traits["cultural_openness"] + .12 * traits["risk_tolerance"] + .10 * ses + .07 * (1 - children/4),
        "fashion": .28 * traits["luxury_orientation"] + .22 * income_factor + .20 * traits["social_orientation"] + .12 * traits["openness"] + .10 * ses + .08 * traits["cultural_openness"],
        "mobility": .30 * income_factor + .18 * traits["environmental_awareness"] + .15 * traits["technology_affinity"] + .12 * ses + .10 * (1 - children/4) + .08 * context.digital_access + .07 * (1 if context.urban_rural=="Urban" else 0),
        "wellness": .50 * traits["health_orientation"] + .18 * traits["planning_orientation"] + .12 * traits["conscientiousness"] + .10 * ses + .10 * traits["openness"],
        "home": .32 * income_factor + .20 * traits["planning_orientation"] + .15 * traits["environmental_awareness"] + .13 * ses + .10 * min(children/2, 1) + .10 * context.cost_factor * 0.2,
        "hobbies": .28 * traits["openness"] + .25 * traits["social_orientation"] + .18 * traits["novelty_seeking"] + .12 * traits["health_orientation"] + .10 * ses + .07 * traits["cultural_openness"],
        "finance": .28 * income_factor + .25 * traits["planning_orientation"] + .18 * traits["conscientiousness"] + .15 * traits["digital_adoption"] + .14 * ses,
    }
    # age tilt: older slightly lower for tech/commerce/media, higher for wellness/home
    digital_tilt = -max(0, age - 58) * 0.004
    home_tilt = min(0.06, max(0, age - 40) * 0.002)
    for domain in ("technology", "commerce", "media"):
        mapping[domain] += digital_tilt
    for domain in ("wellness", "home"):
        mapping[domain] += home_tilt
    return {domain: _clip(value) for domain, value in mapping.items()}

def _base_stage(age: int, status: str) -> str:
    """Age anchor for life stage; enrolment and retirement override it."""
    if age < 18: return "Teenager"
    if status == "Retired": return "Retired"
    if status == "Student" and age < 30: return "University Student"
    if age < 30: return "Early Career"
    if age < 40: return "Established Professional"
    if age < 52: return "Mid-Career"
    if age < 64 or status == "Employed": return "Senior Professional"
    return "Later Life"

def _field_of_study(rng, level: int, traits: dict, isco: str) -> str:
    if level < 3:
        return "General education"
    weights = {
        "Engineering": 10 + traits["technology_affinity"] * 22 + traits["openness"] * 6,
        "Business": 10 + traits["extraversion"] * 10 + traits["planning_orientation"] * 10 + (1 - traits["openness"]) * 5,
        "Arts and humanities": 8 + traits["openness"] * 18 + traits["cultural_openness"] * 12,
        "Science": 10 + traits["openness"] * 14 + traits["conscientiousness"] * 8,
        "Commerce": 10 + traits["planning_orientation"] * 10 + traits["conscientiousness"] * 6,
        "Healthcare": 8 + traits["health_orientation"] * 18 + traits["agreeableness"] * 8,
    }
    link = economy.assumptions()["field_of_study_by_isco"].get(isco[:2], {})
    return choose(rng, list(weights), [w * link.get(f, 1) for f, w in weights.items()])

def _career_level(rng, isco: str, experience: int, job_status: str, merit: float) -> str:
    """Career level from ISCO skill level and experience."""
    major = isco[0]
    if major == "1":
        return "Leadership" if experience >= 10 and rng.random() < 0.35 + 0.3 * merit else "Senior"
    if experience < 3:
        return "Early"
    skilled = major in "23"
    if experience < 8:
        return choose(rng, ["Early", "Mid-level"], [30 - 15 * merit, 70 + 15 * merit])
    if skilled:
        lead = 14 if job_status == "Employer" else 5 if experience >= 15 else 1
        return choose(rng, ["Mid-level", "Senior", "Leadership"], [55 - 25 * merit, 35 + 25 * merit, lead])
    senior = 14 + 10 * merit if experience >= 12 else 5
    return choose(rng, ["Mid-level", "Senior"], [100 - senior, senior])

def _work_attributes(rng, job: dict, career: str, employment: str, experience: int, age: int, traits: dict) -> tuple:
    """(employer type, work mode, leadership, stability, growth orientation)."""
    skilled = job["isco"][0]
    if job["status"] == "Contributing family worker": employer = "Family business"
    elif job["status"] != "Employee": employer = "Own business"
    elif job["isic"] == "O": employer = "Public sector"
    elif job["isic"] in "PQ": employer = choose(rng, ["Public sector", "Mid-size company", "Large enterprise"], [55, 30, 15])
    elif job["informal"]: employer = "Small informal employer"
    else: employer = choose(rng, ["Startup", "Mid-size company", "Large enterprise"], [22, 42, 36])
    # Only office-type ISCO groups can plausibly work remotely.
    if job["isco"][:2] in {"11", "12", "13", "21", "24", "25", "26", "33", "35", "41", "43"} and traits["digital_adoption"] > .5:
        mode = choose(rng, ["Remote/hybrid", "On-site", "Hybrid"], [25, 50, 25])
    else:
        mode = "On-site"
    leadership = ("People manager" if skilled == "1" or career == "Leadership" or job["status"] == "Employer"
                  else "Team lead" if career == "Senior" and rng.random() < 0.4 else "Individual contributor")
    stability = _category(min(experience, 15) / 15 * 0.4 + traits["conscientiousness"] * 0.25
                          + (0 if job["informal"] else 0.2) + (0.15 if employment == "Employed full-time" else 0))
    growth = _category((traits["novelty_seeking"] + traits["planning_orientation"] + (0.2 if age < 40 else 0)) / 2.2)
    return employer, mode, leadership, stability, growth

def _education_record(rng, level: int, age: int, status: str) -> tuple[str, int, str, int]:
    """(education level, years completed, graduation status, attainment level)."""
    if status != "Student":
        years = economy.EDUCATION_YEARS[level]
        if level == 0:
            years = rng.choice([0, 0, 0, 1, 2, 3, 4])      # incomplete primary counts as none
        elif level < 3 and rng.random() < 0.3:
            years += rng.randint(0, 2)                      # dropped out of the next stage
        return economy.EDUCATION_LABELS[level], min(years, max(0, age - 6)), "Completed", level
    if age < 18 or (level < 3 and age < 20):
        return "School education", min(12, max(6, age - 6 - rng.choice([0, 0, 1]))), "In progress", min(level, 2)
    level = max(level, 3)
    label = "Postgraduate" if level >= 5 else choose(rng, ["Undergraduate", "Professional diploma"], [76, 24])
    base = 16 if level >= 5 else 12
    return label, min(age - 6, base + min(3 if base == 12 else 1, max(0, age - base - 6))), "In progress", level

def _household_labels(rng, home: dict, marital: str, children: int, age: int, ses: float) -> tuple[str, str]:
    """(family type, living arrangement)."""
    size, parents = home["size"], home["parents"]
    if size == 1: family = "Single-person"
    elif parents and not home["partner"] and not children: family = "With parents"
    elif parents or (home["others"] and (home["partner"] or children)): family = "Joint/Extended"
    elif home["partner"]: family = "Nuclear" if children else "Couple"
    elif children: family = "Single parent"
    else: family = "Shared/Flatmates"
    if family == "With parents" or age < 18:
        return family, "Family home"
    if family == "Shared/Flatmates" and age < 35:
        return family, "Shared housing"
    own = next(v for limit, v in economy.assumptions()["owner_share_by_age"] if age <= limit)
    if rng.random() < own * (0.7 + 0.6 * ses):
        return family, "Owned home"
    if family == "Joint/Extended":
        return family, choose(rng, ["Family home", "Rented home"], [70, 30])
    return family, "Rented home"

def _conditional_food_pattern(rng, context, income_factor: float, health_orientation: float, age: int, household_size: int):
    # Weighted by geography foods but with health/income tilts (probabilistic)
    foods = list(context.foods)
    weights = []
    for f in foods:
        w = 1.0
        # health orientation boosts healthy/plant-forward/vegetarian patterns
        if f in {"Vegetarian","Plant-forward","Healthy_food","Seafood","Regional cuisine"} and health_orientation > 0.60:
            w *= 1.35
        if f in {"Street food","Fast food","Barbecue"} and health_orientation > 0.65:
            w *= 0.72
        if f in {"Global cuisine","Premium_dining","Western","Global cuisine"} and income_factor > 0.55:
            w *= 1.25
        if f in {"Street food", "Regional cuisine"} and income_factor < 0.30:
            w *= 1.18
        # household size: larger families favor shared/traditional
        if household_size > 3 and f in {"Regional cuisine", "Street food"}:
            w *= 1.12
        weights.append(w * rng.uniform(0.9,1.1))
    return choose(rng, foods, weights)

def _conditional_transport(rng, context, income_factor: float, traits: dict, age: int, urban_rural: str, employment: str):
    opts = list(context.transport)
    weights = []
    for t in opts:
        w = 1.0
        # Income higher -> car
        if t == "Car" and income_factor > 0.50: w *= 1.6
        if t == "Car" and income_factor < 0.25: w *= 0.45
        if t in {"Bus","Public transit","Metro","Rail","Walking"} and income_factor < 0.32: w *= 1.35
        if t in {"Two-wheeler","Motorcycle taxi"} and age < 42 and income_factor < 0.55: w *= 1.25
        if t in {"Ride-hailing","Metro"} and context.digital_access > 0.78: w *= 1.18
        if t in {"Walking","Cycling","Public transit"} and traits["environmental_awareness"] > 0.62: w *= 1.30
        if t in {"Car","Domestic flight"} and traits["environmental_awareness"] > 0.72: w *= 0.78
        if urban_rural == "Rural" and t in {"Metro","Public transit"}: w *= 0.55
        if urban_rural == "Urban" and t in {"Metro","Public transit","Ride-hailing"}: w *= 1.22
        if employment in {"Student","School student"} and t in {"Two-wheeler","Bus","Metro","Walking"}: w *= 1.15
        weights.append(w * rng.uniform(0.88,1.12))
    return choose(rng, opts, weights)

def _conditional_payment(rng, context, income_factor: float, digital_adoption: float, age: int):
    opts = list(context.payments)
    weights = []
    for p in opts:
        w = 1.0
        # digital adoption boosts digital methods
        if p in {"UPI","PIX","Digital wallet","Mobile payment","Mobile money"} and digital_adoption > 0.60: w *= 1.55
        if p in {"UPI","PIX","Mobile money"} and digital_adoption < 0.35: w *= 0.50
        if p == "Cash" and digital_adoption > 0.70: w *= 0.58
        if p == "Cash" and digital_adoption < 0.35: w *= 1.45
        if p == "Cash" and age > 58: w *= 1.25
        if p in {"Card","Bank transfer"} and income_factor > 0.50: w *= 1.22
        if p in {"Card"} and age < 30 and digital_adoption > 0.60: w *= 0.88  # younger prefer wallet/UPI
        # Payment preferences driven by digital adoption and income, not
        # country-specific hardcoding. All countries use the same generic
        # weighting above, so no country receives an arbitrary payment boost.
        weights.append(w * rng.uniform(0.90,1.10))
    return choose(rng, opts, weights)

def _conditional_platform(rng, context, language: str, traits: dict):
    # Behavior-first weighting for platform affinity, geography defines availability
    # All platforms available in context are plausible; weight by language familiarity + digital/tech
    opts = list(context.platforms)
    weights = []
    for plat in opts:
        w = 1.0
        # Language-specific affinity (not hardcode country→preference, but language ecosystem)
        if language in {"Hindi","Telugu","Tamil","Bengali"} and plat in {"JioHotstar","ZEE5","Aha","Sun NXT"}: w*=1.35
        if language == "Japanese" and plat in {"U-NEXT"}: w*=1.40
        if language == "Portuguese" and plat in {"Globoplay"}: w*=1.40
        if language == "Arabic" and plat in {"Shahid"}: w*=1.40
        # Tech affinity slightly prefers global tech platforms
        if plat in {"Netflix","YouTube","Amazon Prime Video"} and traits["technology_affinity"]>0.60: w*=1.12
        if plat in {"BBC iPlayer"} and traits["cultural_openness"]>0.60: w*=1.10
        weights.append(w * rng.uniform(0.88,1.12))
    return choose(rng, opts, weights)

def generate_profile(seed: int, index: int, country: str | None = None, age_range=None, preferred_language=None, persona=None, country_mode=None, region=None, continent=None, countries=None, country_sampling="balanced") -> dict:
    if preferred_language and preferred_language not in LANGUAGES: raise ValueError("Unsupported preferred_language")
    if persona and persona not in PERSONAS: raise ValueError("Unsupported persona")
    rng = profile_rng(seed, index)
    reference_date = get_settings().generation_reference_date
    # Direct library callers may omit geography; that means global, while an
    # explicitly supplied country remains a specific-country request.
    if country_mode is None:
        country_mode = "specific" if country else "global"
    # Geography and age use dedicated independent streams so country-specific
    # evidence priors (urban share, age bands, gender, sector weights) never
    # shift the shared personality stream: the same seed/index keeps the same
    # archetype in every country.
    geo_rng = profile_rng(seed, index, "geo")
    age_rng = profile_rng(seed, index, "age")
    context = get_context(geo_rng, country_mode, country, region, continent, countries, country_sampling)
    ref = economy.country(context.country_code)
    age, sex = economy.draw_age_sex(age_rng, context.country_code, age_range)
    gender = economy.draw_gender(age_rng, sex)
    # Labour, pay and household draws also use their own stream.
    work_rng = profile_rng(seed, index, "work")
    # Shared latent persona factors (joint model): these shape both the
    # personality anchor below and entertainment/media choice later.
    # Drawn before geography so they never depend on country.
    media_appetite, communal_viewing = _entertainment_latents(rng)
    # Step 1: Personality Archetype → Core Traits (anchor, not derived after random)
    # Archetype selection is jointly conditioned on the entertainment latents
    # (mild tilt only; the anchor still dominates trait generation).
    _arch_weights = list(ARCHETYPE_WEIGHTS)
    _arch_weights[ARCHETYPE_INDEX["Creative"]] *= 0.60 + 1.10 * media_appetite
    _arch_weights[ARCHETYPE_INDEX["Adventurous"]] *= 0.60 + 1.10 * media_appetite
    _arch_weights[ARCHETYPE_INDEX["Social"]] *= 0.60 + 1.10 * communal_viewing
    _arch_weights[ARCHETYPE_INDEX["Empathetic"]] *= 0.82 + 0.55 * communal_viewing
    archetype = choose(rng, ARCHETYPE_NAMES, _arch_weights)
    traits = _generate_traits_for_archetype(rng, age, archetype)
    # Keep legacy factor diversity as small blended noise for realism (optional)
    # Validate archetype signature remains recognizable but with variation

    _refine_digital_adoption(rng, traits, context, age)
    # Personality name is the anchor archetype (ensures archetype → traits → behavior)
    personality_name = archetype
    # Optional consistency check: derived should match anchor most of the time; if not, keep anchor (anchor is truth)
    # We do not overwrite anchor with derived to preserve archetype → traits direction
    # Step 2: Language (geography-conditioned with migration probability, never deterministic)
    language = preferred_language or choose_language(rng, list(context.languages), context.state, context.city)
    # Step 3: attainment -> labour status -> occupation -> pay (all country tables)
    urban = context.urban_rural == "Urban"
    tilt = traits["conscientiousness"] + traits["openness"] - MEAN_TILT
    level = economy.draw_education(work_rng, ref, sex, age, tilt)
    status = economy.draw_labour_status(work_rng, ref, sex, age)
    education, years_of_education, graduation_status, level = _education_record(work_rng, level, age, status)
    institution_type = choose(work_rng, ["Public", "Private", "Professional institute"], [42, 38, 20]) if level >= 4 else "Not applicable" if years_of_education == 0 else choose(work_rng, ["Public", "Private"], [72, 28])
    worked = status in ("Employed", "Unemployed", "Retired")
    experience = economy.draw_experience(work_rng, ref, sex, age if status != "Retired" else min(age, 62), level) if worked else 0
    merit = (traits["conscientiousness"] + traits["planning_orientation"]) / 2
    isco, isic_section, informal = "", "", False
    if status == "Employed":
        job = economy.draw_job(work_rng, ref, sex, age, level, urban, experience, (merit - MEAN_MERIT) / SD_MERIT)
        isco, isic_section, informal = job["isco"], job["isic"], job["informal"]
        titles = economy.snapshot()["isco_titles"]
        occupation, job_function = titles[isco], titles[isco[:3]]
        industry = economy.assumptions()["isic_labels"][isic_section]
        weekly_hours, own_ppp = job["hours"], job["pay_ppp"]
        if job["status"] == "Employee":
            employment = "Employed full-time" if weekly_hours >= economy.PART_TIME_HOURS else "Employed part-time"
            income_source = "Wage or salary"
        elif job["status"] == "Contributing family worker":
            employment, income_source = "Contributing family worker", "None"
        else:
            employment, income_source = "Self-employed", "Self-employment"
        career = _career_level(work_rng, isco, experience, job["status"], merit)
        employer_type, work_mode, leadership_status, job_stability, growth_orientation = _work_attributes(work_rng, job, career, employment, experience, age, traits)
    else:
        employment = "School student" if status == "Student" and education == "School education" else status
        own_ppp, income_source = economy.other_income(work_rng, ref, status, age)
        occupation, industry, job_function, weekly_hours = employment, "Not applicable", "Not applicable", 0
        career = "Former professional" if status == "Retired" or (status == "Unemployed" and experience) else "None"
        employer_type = {"Student": "University/Internship", "School student": "School"}.get(employment, employment)
        work_mode, leadership_status, job_stability = "Not applicable", "Not applicable", "Low"
        growth_orientation = "Low" if status == "Retired" else _category((traits["novelty_seeking"] + traits["planning_orientation"]) / 2)
    field_of_study = _field_of_study(work_rng, level, traits, isco)
    # Monthly local-currency income is drawn once; annual is exactly twelve times it.
    monthly_income = max(1, round(own_ppp * ref["ppp"])) if own_ppp > 0 else 0
    annual_income = monthly_income * 12

    # Step 4: family and household
    marital = economy.draw_marital(work_rng, ref, sex, age)
    children = economy.draw_children(work_rng, ref, sex, age, marital, reference_date.year)
    home = economy.draw_household(work_rng, context.country_code, sex, age, marital, children)
    household_size, parents_in_house = home["size"], home["parents"] > 0
    rank = math.log(own_ppp / ref["median_ppp"]) / 0.8 if own_ppp > 0 else 0.0
    rank = max(-2.0, min(2.0, rank))
    other_sex = "M" if sex == "F" else "F"
    members = []
    if home["partner"]:
        members.append(economy.draw_member_income(work_rng, ref, other_sex, 0 if age < 22 else 1 if age < 55 else 2 if age < 65 else 3, rank))
    for k in range(home["parents"]):
        members.append(economy.draw_member_income(work_rng, ref, "M" if k == 0 else "F", 1 if age < 30 else 2 if age < 40 else 3, rank / 2))
    for _ in range(home["others"]):      # other adults and children of relatives
        members.append(economy.draw_member_income(work_rng, ref, choose(work_rng, ["F", "M"]), 1, rank / 2) if work_rng.random() < 0.55 else 0.0)
    household_earners = sum(m > 0 for m in members) + (own_ppp > 0)
    dependents = household_size - 1 - sum(m > 0 for m in members)

    # Step 5: household budget (income of all earners, living costs, savings)
    household_ppp, consumption_ppp = economy.household_budget(work_rng, ref, household_size, own_ppp, sum(members), traits["planning_orientation"])
    household_income = annual_income + 12 * round(sum(members) * ref["ppp"])
    financial_support = financial_support_for(work_rng, employment, monthly_income, household_ppp > 0)
    if monthly_income:
        # Own share of household consumption follows own share of household income.
        expenses = max(1, round(consumption_ppp * (own_ppp / household_ppp) * ref["ppp"]))
        savings = monthly_income - expenses
    else:
        expenses = max(1, round(consumption_ppp / household_size * ref["ppp"])) if financial_support != "None" else 0
        savings = 0

    # Step 6: socioeconomic state used by the behavioural layer
    edu_score = EDUCATION_EDU_SCORE[education]
    income_factor = _clip(annual_income / (context.income_scale * 2.2))
    household_factor = _clip(household_income / household_size ** 0.5 / (context.income_scale * 2.2))
    ses = _clip(0.30 * edu_score + 0.20 * CAREER_SCORE.get(career, 0.3) + 0.30 * household_factor + 0.20 * income_factor + rng.gauss(0, 0.05))
    family_type, living_arrangement = _household_labels(work_rng, home, marital, children, age, ses)
    life_stage = resolve_life_stage(rng, age, experience, career, employment, _base_stage(age, status))

    # Persona - behavior first (traits/culture/age) then geography platform mapping
    # Weight personas by traits + shared entertainment latents, not country.
    # The same latents that tilted the personality anchor also tilt media
    # choice, which is what makes taste participate in the persona jointly.
    persona_weights = []
    for name in PERSONAS:
        w = 1.0
        if name == "Sci-Fi Enthusiast": w += 1.8 * traits["technology_affinity"] + 0.9 * traits["openness"] + 1.4 * media_appetite
        if name == "International Cinema Explorer": w += 1.8 * traits["cultural_openness"] + 0.7 * traits["openness"] + 1.4 * media_appetite
        if name == "Family Entertainment Viewer": w += 0.9 * children + 0.4 * traits["agreeableness"] + 1.4 * communal_viewing + 0.5 * traits["extraversion"]
        if name == "Action Enthusiast": w += 0.8 * traits["risk_tolerance"] + 0.5 * traits["extraversion"] + 0.5 * media_appetite if age<40 else 0
        if name == "Documentary Viewer": w += 0.9 * traits["openness"] + 0.6 * traits["conscientiousness"] + 0.5 * media_appetite if age>32 else 0
        if name == "Animation / Anime Fan": w += 0.8 * traits["openness"] + 0.5 * media_appetite if age < 36 else -0.4
        if name == "Classic Cinema Lover": w += 0.7 * traits["cultural_openness"] if age>48 else 0
        if name == "Horror Fan": w += 0.7 * traits["risk_tolerance"] + 0.5 * media_appetite if age<38 else -0.3
        persona_weights.append(max(0.2, w))
    persona_value = persona or choose(rng, PERSONA_NAMES, persona_weights)
    professional_training = ("In progress" if employment == "Student" else "Not applicable" if not worked
                             else professional_training_for(work_rng, education, industry, career, experience))
    # Average order value in local currency: a share of the country's typical
    # monthly income, never more than 40% of the person's own monthly income.
    monthly_scale = context.income_scale / 12
    average_order_value = monthly_scale * (0.025 + 0.11 * income_factor + 0.035 * traits["luxury_orientation"] + 0.02 * ses) * rng.uniform(0.85, 1.20)
    if monthly_income:
        average_order_value = min(average_order_value, monthly_income * 0.40)
    average_order_value = max(1, int(average_order_value))
    domain_bases = _domain_bases(traits, income_factor, age, children, ses, context)
    # Conditional geography behavior (not deterministic)
    local_food_pattern = _conditional_food_pattern(rng, context, income_factor, traits["health_orientation"], age, household_size)
    primary_transport_mode = _conditional_transport(rng, context, income_factor, traits, age, context.urban_rural, employment)
    available_payment_method = _conditional_payment(rng, context, income_factor, traits["digital_adoption"], age)
    preferred_ott_platform = _conditional_platform(rng, context, language, traits)

    profile = {
        "personality_name": personality_name, "profile_id": "", "profile_schema_version": PROFILE_SCHEMA_VERSION, "generation_reference_date": reference_date.isoformat(), "age": age, "age_band": next(f"{a}-{b}" for a,b in AGE_BANDS if a <= age <= b), "date_of_birth": _date_of_birth_for_age(rng, age, reference_date).isoformat(), "gender": gender, "country": context.country, "country_code": context.country_code, "m49_code": ref["m49"]["m49"], "state": context.state, "city": context.city, "region": context.region, "nationality": context.nationality, "primary_language": language, "preferred_language": language if traits["cultural_openness"] < .65 else choose_language(rng, list(context.languages), context.state, context.city), "life_stage": life_stage,
        "marital_status": marital, "number_of_children": children, "dependents_count": dependents, "household_size": household_size, "family_type": family_type, "living_arrangement": living_arrangement, "parents_in_household": parents_in_house,
        "education_level": education, "field_of_study": field_of_study, "institution_type": institution_type, "graduation_status": graduation_status, "years_of_education": years_of_education,
        "employment_status": employment, "labour_force_status": "Employed" if status == "Employed" else "Unemployed" if status == "Unemployed" else "Outside the labour force", "informal_employment": informal, "occupation": occupation, "isco_code": isco or "Not applicable", "isic_section": isic_section or "Not applicable", "industry": industry, "job_function": job_function, "professional_training": professional_training, "career_level": career, "years_of_experience": experience, "employer_type": employer_type, "work_mode": work_mode, "weekly_work_hours": weekly_hours, "leadership_status": leadership_status, "job_stability": job_stability, "career_growth_orientation": growth_orientation,
        "annual_income": annual_income, "monthly_income": monthly_income, "income_source": income_source, "household_earners": household_earners, "income_band": "Limited" if annual_income < context.income_scale*0.5 else "Modest" if annual_income < context.income_scale*1.0 else "Comfortable" if annual_income < context.income_scale*2.0 else "Affluent", "household_income": household_income, "financial_support_source": financial_support, "monthly_expenses": expenses, "monthly_savings": savings, "savings_rate": round(max(-1.0, savings / monthly_income), 3) if monthly_income else 0, "financial_stability": _category((traits["planning_orientation"] + max(-1, min(savings / max(monthly_income,1) * 2, 1))) / 2), "spending_power": _category(_clip(0.55*income_factor+0.45*ses)), "price_sensitivity": traits["price_sensitivity"], "financial_risk_tolerance": _category(traits["risk_tolerance"]), "investment_interest": _category(_clip(0.42*income_factor + 0.38*traits["risk_tolerance"] + 0.20*ses)), "credit_behavior": _category((income_factor + traits["conscientiousness"]) / 2),
        "shopping_frequency": _category(_clip(0.42*income_factor + 0.32*traits["digital_adoption"] + 0.16*ses + 0.10*traits["social_orientation"])), "online_shopping_frequency": _category(_clip(0.65*traits["digital_adoption"]+0.20*income_factor+0.15*ses)), "offline_shopping_frequency": _category(traits["social_orientation"] *0.7 + (0.3 if context.shopping_ecosystems else 0)), "preferred_marketplace": "Value marketplace" if traits["price_sensitivity"] > .58 else "Brand marketplace" if traits["luxury_orientation"]>0.58 else choose(rng, ["Value marketplace","Brand marketplace","Balanced marketplace"], [32,28,40]), "preferred_category": "Home and family" if children else "Electronics" if traits["technology_affinity"] > .62 else "Fashion" if traits["luxury_orientation"]>0.56 else choose(rng, ["Home and family","Electronics","Fashion","Groceries"], [22,28,24,26]), "average_order_value": average_order_value, "discount_sensitivity": _category(traits["price_sensitivity"]), "brand_loyalty": _category(_clip(0.45*traits["conscientiousness"] + 0.25*(1-traits["price_sensitivity"]) + 0.20*income_factor +0.10*ses)), "impulse_buying": _category(1 - traits["planning_orientation"]*0.75 - traits["conscientiousness"]*0.15 + traits["risk_tolerance"]*0.10),         "research_before_purchase": _category(0.40*traits["planning_orientation"] + 0.30*traits["conscientiousness"] + 0.30*traits["price_sensitivity"]), "research_intensity": _category((traits["openness"] + traits["planning_orientation"]) / 2), "premium_preference": _category(_clip(0.42*income_factor + 0.36*traits["luxury_orientation"] +0.22*ses)), "cart_abandonment_tendency": _category(_clip(0.55*traits["price_sensitivity"]+0.25*(1-traits["planning_orientation"])+0.20*(1-income_factor))),
        "technology_affinity": traits["technology_affinity"], "digital_adoption": traits["digital_adoption"], "daily_screen_time_hours": round(max(0.8, 1.2 + traits["digital_adoption"] * 6.2 - max(age-50,0)*.038 + (0.6 if employment in {"Student","School student"} else 0) + rng.gauss(0,0.45)), 1), "device_preference": "Smartphone-first" if traits["technology_affinity"] < .60 else "Multi-device", "ai_interest": _category((traits["technology_affinity"] + traits["openness"]) / 2), "social_media_activity": _category((traits["social_orientation"] + traits["digital_adoption"]) / 2), "instagram_usage": _category((traits["social_orientation"] + (1 if age < 40 else .36)) / 2), "youtube_usage": _category(traits["digital_adoption"]), "facebook_usage": _category(.68 if age > 42 else .34), "linkedin_usage": _category(.74 if employment.startswith("Employed") else .28), "messaging_frequency": _category(traits["social_orientation"]), "content_creation": _category((traits["openness"] + traits["social_orientation"]) / 2), "influencer_following": _category(traits["novelty_seeking"]*0.7 + traits["social_orientation"]*0.3),
        "entertainment_persona": persona_value, "preferred_ott_platform": preferred_ott_platform, "preferred_movie_genres": PERSONAS[persona_value][:2], "streaming_hours_weekly": round(max(1.2, 1.8 + traits["digital_adoption"] * 13.5 + traits["openness"]*2.1 + rng.gauss(0,1.2)), 1), "gaming_frequency": _category(traits["technology_affinity"] * (1.05 if age < 40 else .62) + traits["novelty_seeking"]*0.12), "music_frequency": _category((traits["openness"] + traits["digital_adoption"]) / 2), "preferred_music_genre": choose(rng, ["Film music", "Pop", "Indie", "Regional", "Classical", "Hip-hop", "Electronic"], [18,24,14,18,8,10,8]), "regional_music_preference": _category(.48 + (.22 if language != "English" else 0) + traits["cultural_openness"]*0.18), "international_music_preference": _category(traits["cultural_openness"]*0.75 + traits["openness"]*0.25),
        "dining_frequency": _category(_clip(0.42*income_factor + 0.32*traits["social_orientation"] + 0.14*ses +0.12*traits["openness"])), "vegetarian_preference": _vegetarian_choice(rng, context, traits["health_orientation"], age), "food_experimentation": _category(_clip(traits["openness"]*0.62 + traits["cultural_openness"]*0.28 + traits["novelty_seeking"]*0.10)), "travel_frequency": _category(domain_bases["travel"]), "preferred_destination_type": "Family and relaxation" if children else "Culture and cities" if traits["cultural_openness"] > .62 else "Nature and short breaks" if traits["environmental_awareness"]>0.60 else "Adventure" if traits["risk_tolerance"]>0.66 else choose(rng, ["Culture and cities","Nature and short breaks","Relaxation"], [34,32,34]), "travel_budget": _category(_clip(0.58*income_factor+0.22*ses+0.20*traits["luxury_orientation"])), "planning_behavior": _category(traits["planning_orientation"]), "booking_behavior": "Digital self-service" if traits["digital_adoption"] > .52 else "Assisted booking", "adventure_interest": _category((traits["risk_tolerance"] + traits["novelty_seeking"]) / 2), "home_ownership": _home_ownership_for(living_arrangement), "housing_type": _housing_choice(rng, context, income_factor, household_size, ses),
        "currency": context.currency, "religious_affiliation": choose(rng, list(context.religions)), "local_food_pattern": local_food_pattern, "available_payment_method": available_payment_method, "primary_transport_mode": primary_transport_mode, 
        **{key: _trait_label(key, value) for key, value in traits.items()}, "decision_speed": _category(0.55*traits["risk_tolerance"]+0.30*(1-traits["planning_orientation"])+0.15*traits["extraversion"]), "comparison_behavior": _category(0.50*traits["planning_orientation"]+0.30*traits["openness"]+0.20*traits["conscientiousness"]), "analytical_orientation": _category(0.45*traits["openness"] + 0.35*traits["conscientiousness"] + 0.20*traits["planning_orientation"]), "recommendation_dependence": _category(traits["social_orientation"]*0.75 + traits["agreeableness"]*0.25), "brand_trust": _category(0.55*traits["conscientiousness"]+0.25*traits["agreeableness"]+0.20*income_factor), "information_seeking": _category(traits["openness"]*0.68 + traits["planning_orientation"]*0.32), "digital_payment_preference": _category(_clip(0.68*traits["digital_adoption"]+0.18*income_factor+0.14*ses)), "card_usage": _category(_clip(0.42*income_factor + 0.38*traits["digital_adoption"] + 0.20*ses)), "wallet_usage": _category(_clip(0.72*traits["digital_adoption"]+0.18*income_factor+0.10*ses)), "cash_usage": _category(_clip(0.65*(1-traits["digital_adoption"])+0.20*(1-income_factor)+0.15*(1-ses))), "recurring_payment_behavior": _category((traits["digital_adoption"] + traits["conscientiousness"]) / 2), "pet_ownership": "Yes" if rng.random() < (0.18 + (0.10 if household_size>2 and income_factor>0.35 else 0) + (0.06 if context.housing_types and "Independent house" in context.housing_types else 0)) else "No", "hobby_count": max(1, round(1 + (traits["openness"] + traits["social_orientation"]) * 2.8 + rng.gauss(0,0.45))), "reading_frequency": _category(0.60*traits["openness"]+0.15*traits["conscientiousness"]+0.25*edu_score), "sports_interest": _category((traits["health_orientation"] + traits["social_orientation"]) / 2), "photography_interest": _category((traits["openness"] + traits["cultural_openness"]) / 2), "creative_interest": _category(traits["openness"]*0.78 + traits["novelty_seeking"]*0.22), "volunteering_interest": _category(0.62*traits["agreeableness"]+0.28*traits["environmental_awareness"]+0.10*traits["social_orientation"]),
    }
    # Ensure housing consistency: a personal owner does not occupy shared housing.
    if profile["home_ownership"] == "Owner" and profile["housing_type"] == "Shared/compact home":
        profile["housing_type"] = choose(rng, list(context.housing_types))
    # Per-profile measure offsets are constant across topics; per-topic
    # keyword adjustments are precomputed in TOPIC_RULES.
    measure_offsets = (
        ("interest_score", .04),
        ("usage_frequency_score", 0),
        ("purchase_intent_score", income_factor * .08 + ses * 0.04),
    )
    openness_high = traits["openness"] > .55
    culture_low = traits["cultural_openness"] < 0.38
    env_high = traits["environmental_awareness"] > 0.62
    health_high = traits["health_orientation"] > 0.60
    gauss = rng.gauss
    for domain, topic, column_prefix, premium_word, regional, sustainable in TOPIC_RULES:
        topic_adjustment = .12 if premium_word and openness_high else 0
        # culture/environment tweaks
        if regional and culture_low: topic_adjustment -= 0.07
        if sustainable and env_high: topic_adjustment += 0.08
        # health tweak for wellness
        if health_high and (domain == "wellness" or (domain == "food" and topic == "healthy_food")):
            topic_adjustment += 0.07 if domain == "food" else 0.06
        base = domain_bases[domain] + topic_adjustment
        labels = FIVE_LEVEL_LABELS
        for measure, offset in measure_offsets:
            value = gauss(base + offset, .12)
            value = 0.0 if value < 0 else 1.0 if value > 1 else round(value, 3)
            profile[column_prefix + measure] = labels[measure][min(4, int(value * 5))]
    # Derived experience layer: summary, disposition, review/social-media attributes
    # (built from generated traits + observables, seeded for determinism).
    profile.update(derive_extras(rng, traits, profile, age))
    # Ensure consistent numeric traits overwritten? Keep label version as canonical (as before)
    # Price sensitivity and others already labels; reset numeric version for statistical tests? Keep labels per existing behavior
    missing = PROFILE_COLUMN_SET - profile.keys()
    if missing: raise RuntimeError(f"Generator missed schema columns: {sorted(missing)}")
    # Explicitly order output so personality_name is first (and matches PROFILE_COLUMNS)
    profile = {col: profile[col] for col in PROFILE_COLUMNS}
    # Extra coherence: validate hard constraints
    validate_profile(profile)
    return profile

def _vegetarian_choice(rng, context, health_orientation: float, age: int):
    # Neutral base vegetarian rate applied to all countries equally. No country
    # is assigned a fabricated rate merely to appear culturally distinctive.
    # Health orientation and age drive probabilistic variation within each country.
    base_veg = 0.07
    # Health orientation slightly increases veg/flexible
    veg_prob = base_veg + (health_orientation - 0.5) * 0.10
    # Age slight: younger more flexible
    flex_prob = 0.22 + (0.06 if age<35 else -0.04) + (health_orientation-0.5)*0.08
    meat_prob = 1 - veg_prob - flex_prob
    veg_prob = max(0.02, veg_prob); flex_prob = max(0.12, flex_prob); meat_prob = max(0.35, meat_prob)
    total = veg_prob+flex_prob+meat_prob
    veg_prob/=total; flex_prob/=total; meat_prob/=total
    return choose(rng, ["Vegetarian","Non-vegetarian","Flexible"], [veg_prob, meat_prob, flex_prob])

def _housing_choice(rng, context, income_factor: float, household_size: int, ses: float):
    # Conditional on income, household size, geography housing ecosystem
    # Prefer context.housing_types but weight by income/ses
    candidates = list(context.housing_types) if context.housing_types else ["Apartment","Independent house"]
    # Also add generic fallbacks
    generic = ["Apartment","Independent house","Shared/compact home"]
    # Weighting
    weights = []
    for h in candidates:
        w = 1.0
        if h in {"Independent house","Villa","Single-family home","Bungalow","Compound"} and (income_factor>0.55 or ses>0.60) and household_size>2: w*=1.45
        if h in {"Apartment","Condo","Gated community"} and income_factor>0.42: w*=1.20
        if h in {"Shared housing","Shared/compact home"} and income_factor<0.30: w*=1.40
        if h in {"Council housing","Compound","Traditional house"} and ses<0.35: w*=1.15
        weights.append(w * rng.uniform(0.9,1.1))
    # ensure we can return a value that maps to expected housing_type categories in profile
    chosen = choose(rng, candidates, weights)
    # Normalize to profile housing_type vocabulary: keep original choice if matches expected, else map
    if chosen in {"Apartment","Independent house","Villa","Single-family home","Bungalow","Condo","Terraced house","Semi-detached"}:
        return chosen if rng.random()<0.7 else ("Apartment" if income_factor>0.45 else "Shared/compact home" if income_factor<0.28 else "Independent house")
    return chosen


def _home_ownership_for(living_arrangement: str) -> str:
    """Keep residence arrangement distinct from personal property tenure."""
    if living_arrangement == "Owned home":
        return "Owner"
    if living_arrangement in {"Rented home", "Shared housing"}:
        return "Renter"
    # A family home can be owned by another household member; claiming the
    # synthetic person is a renter would be equally misleading.
    return "Not owner"

def _behavioral_vector(profile: dict) -> tuple:
    """Compact behavioral signature for duplicate/near-duplicate detection."""
    keys = (
        "personality_name","openness","conscientiousness","extraversion","agreeableness","risk_tolerance","novelty_seeking","social_orientation","health_orientation","luxury_orientation","planning_orientation","cultural_openness","environmental_awareness","technology_affinity","price_sensitivity",
        "decision_speed","comparison_behavior","analytical_orientation","recommendation_dependence","brand_trust","information_seeking","discount_sensitivity","impulse_buying","research_before_purchase","premium_preference","cart_abandonment_tendency","booking_behavior","digital_payment_preference",
    )
    return tuple(profile.get(k) for k in keys)

def _is_excessive_moderate(profile: dict) -> bool:
    """Check if too many behavioral dimensions are simultaneously Moderate (low diversity).
    Only traits-derived fields are considered: brand_trust mixes in income (and
    therefore country), which would make retry behaviour country-dependent and
    break same-seed reproducibility across countries."""
    moderate_fields = ["decision_speed","comparison_behavior","analytical_orientation","recommendation_dependence","information_seeking","discount_sensitivity","impulse_buying","research_before_purchase"]
    mods = sum(1 for f in moderate_fields if profile.get(f) == "Moderate")
    return mods / len(moderate_fields) > 0.75

def generate_profiles(count: int, seed: int, country=None, age_range=None, preferred_language=None, persona=None, workers=1, country_mode=None, region=None, continent=None, countries=None, country_sampling="balanced") -> list[dict]:
    profiles = []
    seen = set()
    # A bounded deterministic window gives O(N) duplicate diagnostics at every
    # supported batch size.  Earlier code disabled this check above 500 rows.
    recent = deque(maxlen=80)
    for idx in range(count):
        attempts = 0
        while True:
            eff_seed = seed + attempts * 1000003
            eff_index = idx + 1 + attempts * 1009
            p = generate_profile(eff_seed, eff_index, country, age_range, preferred_language, persona, country_mode, region, continent, countries, country_sampling)
            vec = _behavioral_vector(p)
            if vec in seen:
                attempts += 1
                if attempts > 5:
                    break
                continue
            # Near-duplicate: a fixed recent window keeps the cost O(N).
            is_near = False
            for existing_vec in recent:
                # Stop counting at the 3rd difference: only "< 3" matters.
                dist = 0
                for a, b in zip(vec, existing_vec):
                    if a != b:
                        dist += 1
                        if dist >= 3:
                            break
                if dist < 3:
                    is_near = True
                    break
            if is_near:
                attempts += 1
                if attempts > 5:
                    break
                continue
            if _is_excessive_moderate(p):
                attempts += 1
                if attempts > 3:
                    break
                continue
            break
        seen.add(vec)
        recent.append(vec)
        # Assign sequential profile ID after dedup/retry, so IDs are
        # contiguous within the batch and incorporate the seed for
        # cross-batch uniqueness.
        p["profile_id"] = f"{p['country_code']}-{seed:08x}-{len(profiles)+1:05d}"
        profiles.append(p)
    return profiles
