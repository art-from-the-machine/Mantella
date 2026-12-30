"""What is written into the requests of World Events, besides what they share with World Stories (story_texts.py)"""


def event_task(main_person: str) -> str:
    """What the judge is told the versions are"""
    return f"an event about {main_person}, which begins and ends today"
