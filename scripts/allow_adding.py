"""Let one more account add PDFs, such as a second account of your own.

    .\\.venv\\Scripts\\python.exe -m scripts.allow_adding <username>
    .\\.venv\\Scripts\\python.exe -m scripts.allow_adding <username> off

Their PDFs are kept on this computer. It works only on the computer Verity runs on.
"""

import sys

from src.api.accounts import Accounts
from src.config import get_settings


def main(arguments: list[str]) -> int:
    if len(arguments) not in (1, 2) or arguments[1:] not in ([], ["off"]):
        print(__doc__)
        return 2
    accounts = Accounts(get_settings().data_dir / "accounts.db")
    user = accounts.named(arguments[0])
    if user is None:
        print("There is no account with that username.")
        return 1
    allowed = len(arguments) == 1
    accounts.let_add(user, allowed)
    print(f"Done. {user.name} {'can now' if allowed else 'can no longer'} add PDFs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
