"""Ten people using the running app at once, with the real models.

Start the app with the sample PDFs added, then:
    .\\.venv\\Scripts\\python.exe -m scripts.load_test [users]
Log in with an account that can see them. Checks that each person gets their own right answer. Its chats are removed afterwards.
"""

import json
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from scripts.session import log_in
from src.config import get_settings

# (question, text the right answer must contain)
QUESTIONS = [
    ("What was Infosys' consolidated revenue from operations for fiscal 2026?", "1,78,650"),
    ("When was the Infosys buyback completed?", "December 4, 2025"),
    ("What was Infosys' consolidated goodwill as at March 31, 2026?", "12,117"),
    ("How many times did the Infosys Board meet during fiscal 2026?", "eight"),
    ("What was total world military expenditure in 2025 according to SIPRI?", "2887"),
    ("According to SIPRI, which five countries spent the most on their military in 2025?", "China"),
    ("According to the Stanford AI Index, how large was global private investment in AI in 2025?", "344.7"),
    ("What did Elon Musk say about the danger of AI compared to nuclear warheads?", "nuclear"),
    ("What was Infosys' standalone revenue from operations for fiscal 2026?", "1,48,819"),
    ("What were Infosys' consolidated trade receivables as at March 31, 2026?", "35,234"),
]


def main() -> int:
    users = int(sys.argv[1]) if sys.argv[1:] else 10
    url = f"http://127.0.0.1:{get_settings().api_port}"
    with httpx.Client(base_url=url, timeout=30) as api:
        log_in(api)
        cookies = dict(api.cookies)
    gate, chats, lock = threading.Barrier(users), [], threading.Lock()

    def user(number: int) -> tuple[str, float, str]:
        question, expected = QUESTIONS[number % len(QUESTIONS)]
        with httpx.Client(base_url=url, timeout=300, cookies=cookies) as api:
            gate.wait(30)
            api.get("/documents").raise_for_status()  # what opening the page does
            start = time.perf_counter()
            reply = api.post("/chat", json={"question": question})
            seconds = time.perf_counter() - start
            if reply.status_code != 200:
                return f"refused ({reply.status_code})", seconds, question
            found = [(b.split("\n")[0][7:], json.loads(b.split("data: ", 1)[1]))
                     for b in reply.text.split("\n\n") if b]
            for name, data in found:
                if name == "saved":
                    with lock:
                        chats.append(data["chat_id"])
                if name == "error":
                    return f"error: {data['message']}", seconds, question
            text = " ".join(data["text"] for name, data in found if name == "sentence")
            return ("right" if expected in text else f"WRONG: {text[:120]}"), seconds, question

    try:
        start = time.perf_counter()
        with ThreadPoolExecutor(users) as pool:
            results = list(pool.map(user, range(users)))
        total = time.perf_counter() - start
    finally:
        for chat in chats:
            httpx.delete(f"{url}/chats/{chat}", cookies=cookies)

    for outcome, seconds, question in sorted(results, key=lambda r: r[1]):
        print(f"{seconds:6.1f} s  {outcome:<10} {question}")
    waits = [seconds for _, seconds, _ in results]
    right = sum(outcome == "right" for outcome, _, _ in results)
    print(f"{users} users at once: {right} right, {total:.0f} s in all, first answer after "
          f"{min(waits):.1f} s, typical {statistics.median(waits):.1f} s, last {max(waits):.1f} s")
    alive = httpx.get(f"{url}/health", timeout=10).json()
    print(f"afterwards: server {alive['status']}, worker running: {alive['worker_running']}")
    return 0 if right == users else 1


if __name__ == "__main__":
    raise SystemExit(main())
