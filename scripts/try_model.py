"""Send one short message to the model, to check the connection and the API key."""

import time

from procurement.llm import ModelError, load_model


def main() -> None:
    try:
        model = load_model()
        print(f"Model: {model.model}")
        start = time.perf_counter()
        answer = model.complete("Answer in one short sentence.", "What is a purchase order?")
    except ModelError as error:
        print(f"FAILED: {error}")
        return
    print(f"Answer: {answer}")
    print(f"Time: {time.perf_counter() - start:.1f} seconds")


if __name__ == "__main__":
    main()
