"""Chooses and checks how close a message must be to a task group's examples.

    uv run python training/tasks.py

The limit is chosen on the first set of groups and checked on the second, which has other topics.
"""

from __future__ import annotations

import json

import numpy as np

from modelgear.classifier import WEIGHTS, Classifier
from modelgear.config import TaskGroup
from modelgear.tasks import TaskMatcher

# name: (examples a person might give, messages that belong to the group)
CHOOSE = {
    "maths": (
        """Solve this equation for x
        What is the integral of sin x
        Work out 18% of 2400
        Prove that the square root of 2 is irrational""",
        """find the derivative of x squared times e to the x
        how many ways can 5 people sit in a row
        what's 37 times 48
        solve 3x + 7 = 22
        probability of rolling two sixes
        simplify the fraction 84/126""",
    ),
    "email": (
        """Write an email to my manager
        Reply politely to this client
        Draft a follow-up email
        Make this message sound more formal""",
        """write a leave application to my boss
        draft a reply saying we'll ship on monday
        help me email the landlord about the leak
        make this note to a customer friendlier
        compose an apology to a client for the delay
        write a thank you email after an interview""",
    ),
    "sql": (
        """Write a SQL query to find duplicates
        Why is this Postgres query slow
        Add an index to the orders table
        Join customers with their orders""",
        """select the top 10 users by revenue in mysql
        convert this subquery to a join
        how do I group rows by month in postgres
        write a query that counts orders per customer
        explain this query plan
        what does left outer join do""",
    ),
}
CHECK = {
    "travel": (
        """Plan a three day trip to Goa
        Cheapest way to get from Delhi to Manali
        What should I pack for a trek
        Suggest hotels near the beach""",
        """best time to visit kerala
        make an itinerary for a week in japan
        do I need a visa for thailand
        train or flight from mumbai to pune
        things to do in jaipur with kids
        how early should I reach the airport""",
    ),
    "frontend": (
        """Centre this div
        The button is cut off on mobile
        Add a dark mode to the page
        Make the navbar sticky with Tailwind""",
        """the modal overflows on small screens
        change the header font in css
        animate the sidebar when it opens in react
        why doesn't my flexbox wrap
        make the card grid responsive
        add a hover style to the links""",
    ),
    "cooking": (
        """Recipe for paneer butter masala
        How long do I boil eggs
        What can I cook with rice and eggs
        Substitute for baking powder""",
        """how do I make dosa batter
        my curry is too salty
        quick dinner with chickpeas
        what temperature for roasting vegetables
        can I freeze cooked dal
        how to stop pasta sticking together""",
    ),
}
# None of these belongs in any group above.
OTHER = """refactor the login service into smaller modules
what is a python decorator
write a commit message for these changes
who won the cricket world cup in 2011
explain how garbage collection works in java
fix the failing unit test in the parser
give me a name for my startup
summarise this article about climate change
translate good morning into french
set up a docker container for redis
what is the capital of australia
write a poem about the rain
how do vaccines work
review my resume for a data science job
rename the variable foo to count
what time is it in new york
explain the plot of hamlet
add retries to the http client
how do I tie a tie
suggest a birthday gift for my sister
why does my laptop fan run all the time
deploy the api to kubernetes
what does this regex match
help me learn the guitar"""


def lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines()]


def score(model: Classifier, groups: dict) -> tuple[list, list]:
    """For each message: how close the best group is, and whether it is the right one."""
    matcher = TaskMatcher(model)
    matcher.configure(
        {name: TaskGroup(examples=lines(e), group="light") for name, (e, _) in groups.items()}
    )

    def best(text: str) -> tuple[float, str]:
        scores = matcher.scores(text, model.embed)
        name = max(scores, key=scores.get)
        return scores[name], name

    inside = []
    for name, (_, texts) in groups.items():
        for text in lines(texts):
            close, found = best(text)
            inside.append((close, found == name))
    return inside, [best(text)[0] for text in lines(OTHER)]


def report(inside: list, outside: list, limit: float) -> str:
    right = np.mean([close >= limit and ok for close, ok in inside])
    wrong = np.mean([close >= limit and not ok for close, ok in inside])
    stray = np.mean([close >= limit for close in outside])
    return f"right group {right:4.0%}   wrong group {wrong:4.0%}   unrelated caught {stray:4.0%}"


def main() -> None:
    model = Classifier()
    model.load()
    chosen, checked = score(model, CHOOSE), score(model, CHECK)
    print("Choosing the limit:")
    for limit in np.arange(0.2, 0.61, 0.05):
        print(f"  {limit:.2f}  {report(*chosen, limit)}")
    near = json.loads(WEIGHTS.read_text(encoding="utf-8"))["near"]
    print(f"\nOther topics, at the shipped limit of {near}:\n        {report(*checked, near)}")


if __name__ == "__main__":
    main()
