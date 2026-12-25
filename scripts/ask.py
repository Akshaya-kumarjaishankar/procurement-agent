"""Ask the agent a question: python -m scripts.ask "Which department ordered the most?" """

import sys

from procurement.agent import ProcurementAgent
from procurement.build_table import DB_FILE
from procurement.database import open_database
from procurement.llm import ModelError, load_model
from procurement.service import ask_and_log


def main() -> None:
    question = " ".join(sys.argv[1:]).strip()
    if not question:
        print('Usage: python -m scripts.ask "your question"')
        return
    try:
        model = load_model()
    except ModelError as error:
        print(f"FAILED: {error}")
        return
    answer = ask_and_log(ProcurementAgent(model, open_database(DB_FILE)), question).answer
    print(f"Status: {answer.status}")
    print(f"Answer: {answer.answer}")
    for number, attempt in enumerate(answer.attempts, start=1):
        print(f"\nQuery {number}: {attempt['error'] or 'worked'}\n{attempt['sql']}")
    if answer.rows:
        print(f"\nResult ({len(answer.rows)} rows): {answer.columns}")
        for row in answer.rows[:5]:
            print("  " + " | ".join(str(value) for value in row))


if __name__ == "__main__":
    main()
