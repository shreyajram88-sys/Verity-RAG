"""Set a new password for someone who has lost both their password and recovery code.

    .\\.venv\\Scripts\\python.exe -m scripts.reset_password <username>

It works only on the computer Verity runs on.
"""

import sys
from getpass import getpass

from src.api.accounts import AccountError, Accounts
from src.config import get_settings


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    accounts = Accounts(get_settings().data_dir / "accounts.db")
    user = accounts.named(sys.argv[1])
    if user is None:
        print("There is no account with that username.")
        return 1
    password = getpass("New password: ")
    if password != getpass("The same again: "):
        print("Those were different. Nothing was changed.")
        return 1
    try:
        code = accounts.reset(user, password)
    except AccountError as error:
        print(error)
        return 1
    print(f"Done. {user.name}'s new recovery code is {code}. Keep it somewhere safe.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
