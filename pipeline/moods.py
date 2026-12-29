"""Pick the kind of music a story should have.

Quotes carry their mood in the bank. News, funding and science posts are
written fresh, so one small text call reads the finished copy and names the
mood. It can never cost a post: any failure falls back to a safe mood.
"""

from anthropic import Anthropic

from . import config, science

MOODS = {
    "tech": "sleek electronic; startups, software, AI, gadgets, robotics",
    "uplifting": "bright and positive; wins, growth, good news, medicine that helps",
    "driving": "energetic and purposeful; business, competition, big deals",
    "epic": "big orchestral; historic feats, giant scale, defence, space launches",
    "wonder": "curious and atmospheric; space, physics, nature, discovery",
    "calm": "gentle; health, everyday life, environment",
    "reflective": "sober and quiet; deaths, disasters, loss, human hardship",
    "tense": "suspenseful; conflict, crime, crises, scandals, crashes, layoffs",
    "playful": "light and fun; oddities, humour. Never for anything serious",
}
FALLBACK = {"carousel": "tech", "science": "wonder"}

SYSTEM = ("You choose background music for a news account's posts. Pick the one "
          "mood that fits the story's subject and tone. If anyone is hurt, "
          "killed or suffering, only 'reflective' or 'tense' will do.\n\n"
          + "\n".join(f"{name}: {what}" for name, what in MOODS.items()))


def choose(content: dict, style: str) -> str:
    fallback = FALLBACK.get(style, "tense")
    try:
        schema = science._object({"mood": {"type": "string", "enum": list(MOODS)}})
        copy = f"{content.get('headline', '')}\n\n{content.get('caption', '')}"
        client = Anthropic(api_key=config.ANTHROPIC_API_KEY())
        mood = science._ask(client, SYSTEM, schema, copy[:2500])["mood"]
        return mood if mood in MOODS else fallback
    except Exception as e:
        print(f"  mood call failed ({type(e).__name__}); using {fallback}")
        return fallback
