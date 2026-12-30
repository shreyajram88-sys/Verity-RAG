# Verity RAG

Ask questions about PDFs and get short answers that name the page they came from, with the evidence highlighted.

[![Watch the demo video](docs/demo/preview.jpg)](https://github.com/shreyajram88-sys/Verity-RAG/raw/main/docs/demo/verity-demo.mp4)

**[▶ Watch the demo video](https://github.com/shreyajram88-sys/Verity-RAG/raw/main/docs/demo/verity-demo.mp4)** (5 minutes, with voice; it downloads as a 10 MB file). The accounts and passwords in it are made up.

**[Open the app](https://sj-verity-rag.tail359869.ts.net)**: <https://sj-verity-rag.tail359869.ts.net>

Create a free account and ask about the four PDFs already there: the Infosys annual report, SIPRI military spending, the Stanford AI Index and an Elon Musk interview. **Install app** at the top of the page adds it to your phone or computer.

- It runs on my own laptop, so the link works only while the laptop is on.
- Please don't type anything private: chats are stored on that laptop. The [privacy note](https://sj-verity-rag.tail359869.ts.net/static/privacy.html) says what is saved, and you can delete your account at any time.
- Visitors can't add PDFs. To use your own, [set up your own copy](#setting-up-from-scratch); your files then stay on your computer.

Everything runs on one computer: no paid services, and no internet once it is set up.

## Everyday use

**Start it** from this folder in PowerShell. It checks that everything is ready, starts the app and opens the page:

```powershell
.\.venv\Scripts\python.exe -m scripts.start
```

**Start it with Windows** (optional): this makes Verity start by itself, without a window, whenever you log in, and start again if it ever stops. The page opens a few minutes after you log in to Windows; a question asked before everything has loaded is answered as soon as it has. Use `off` instead of `on` to undo it.

```powershell
.\.venv\Scripts\python.exe -m scripts.autostart on
```

**Install it as an app** (optional): in Edge or Chrome on this computer, click **Install app** at the top of the page. It opens in its own window, but Verity still has to be started first with the command above.

**Stop it** by pressing Ctrl+C in that window. If it runs without a window, open **Stop Verity RAG** from the Start menu; **Start Verity RAG** brings it back and opens the page. The address is <http://127.0.0.1:8010>.

**Accounts.** The first time, create an account; it takes a username and a password. **Create yours before anyone else does:** the first account receives the chats already in the app and is the only one that can delete shared PDFs. Keep the recovery code you are shown, because there is no email to reset a password.

- **PDFs marked Shared** are seen by every account. PDFs you add yourself, and your chats, are seen only by you.
- **Add a PDF** by dropping it on the page. A long report takes several minutes to read.
- **Ask in full sentences.** Each question is read on its own, so "and the year before?" will not work.
- **Tick PDFs** to search only those. Otherwise the app picks the one that fits the question.
- **New chat** starts a separate conversation. Chats stay in the list, even if you delete their PDF.
- **Click a page number** to see that page with the matching text highlighted.

**Check the page before relying on an answer.** The app checks that figures and citations exist in the source, but it cannot tell whether a figure means what the answer says.

## Phones and other computers

Verity stays on this computer; a free program, [Tailscale](https://tailscale.com), gives it a secure link. Visitors do not need Tailscale. Its free plan is for personal, non-commercial use, and this feature (Funnel) is in beta.

1. **Create your own Verity account on this computer first.** The app refuses to create the first one from outside.
2. Install Tailscale and sign in.
3. Create the link. The first time, it shows a page where you approve it:

   ```powershell
   tailscale funnel --bg 8010
   ```

4. It prints an address like `https://laptop.name.ts.net`. Put it in a file named `.env` in this folder, then restart Verity:

   ```
   PUBLIC_URL=https://laptop.name.ts.net
   ```

5. In Verity, choose who can create an account:
   - **Open sign-ups** lets anyone with the address join. **Close sign-ups** stops new accounts; people who already have one keep it.
   - While sign-ups are closed, **Copy invite link** lets in only the people you send it to. **New invite link** ends the old one.

With a public link, only the first account can add PDFs. Visitors can ask one question at a time and 20 an hour (`VISITOR_QUESTIONS_PER_HOUR` in `.env`). One address can make 3 accounts an hour, and 50 can be made in a day in all.

The link works only while this computer is on, awake and running Verity. Verity keeps it from sleeping, but closing the lid still stops it. To turn the link off:

```powershell
tailscale funnel reset
```

## Backup and restore

Stop the app first.

```powershell
.\.venv\Scripts\python.exe -m scripts.backup save
```

This writes a dated file to `C:\verity-backups`. To bring one back:

```powershell
.\.venv\Scripts\python.exe -m scripts.backup restore C:\verity-backups\NAME.zip
```

Restoring moves your current data to a dated folder beside `C:\verity-data` and never deletes it. A backup contains everyone's PDFs, questions and accounts and is not encrypted. Passwords in it are scrambled.

## Setting up from scratch

You need Windows, [Python 3.13](https://www.python.org/downloads/), [Ollama](https://ollama.com), about 12 GB of free space and, for good speed, an NVIDIA graphics card. Run these from the project folder.

1. Get the language model (3.3 GB):

   ```powershell
   ollama pull qwen3.5:4b
   ```

2. Create the Python environment and install the exact package versions (about 5.5 GB):

   ```powershell
   python -m venv .venv
   ```

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
   ```

3. Download the search and reading models, and test each one:

   ```powershell
   .\.venv\Scripts\python.exe -m scripts.smoke_models
   ```

4. Start it:

   ```powershell
   .\.venv\Scripts\python.exe -m scripts.start
   ```

To add every PDF in `data\sample_documents` at once, shared with every account, run this in a second window while the app is running, and log in with the first account:

```powershell
.\.venv\Scripts\python.exe -m scripts.add_defaults
```

## If something goes wrong

| What you see | What to do |
|---|---|
| "Ollama is not running" | Open Ollama from the Start menu and start the app again. |
| "An Application Control policy has blocked this file" | Windows Smart App Control could not confirm a file. Wait a minute and try again. If the file is the PDF reader (`docling_parse`), Verity uses a backup reader by itself until the block clears. If it is PyTorch (`torch`), questions still work with a backup copy of the search model, but new PDFs need the backup below. If it keeps happening, run `.\.venv\Scripts\python.exe -m scripts.check_env` to see which file. |
| The link shows "Verity isn't ready yet" or "HTTP ERROR 502" | Verity is not running yet. Wait up to five minutes after logging in to Windows; the first page then opens by itself, the second needs a reload. If it stays, open **Start Verity RAG** from the Start menu; `C:\verity-data\logs\start.log` says what is wrong. |
| "Something went wrong (reference …)" | Search for the reference in `C:\verity-data\logs\verity.jsonl`. |
| You forgot your password | Choose **Forgot password?** and use your recovery code. If you lost that too, run `.\.venv\Scripts\python.exe -m scripts.reset_password YOUR-USERNAME` on this computer. |
| Your second account has no **Add PDF** box | With a public link, only the first account can add PDFs. To let another one, run `.\.venv\Scripts\python.exe -m scripts.allow_adding ITS-USERNAME` on this computer. Add `off` at the end to undo it. |
| A PDF says "Failed" | The reason is shown beside it. Password-protected and damaged files cannot be read. |
| Answers are slow | Plug the laptop in. On battery an answer takes about twice as long. |

**Backup for adding PDFs.** If Windows blocks PyTorch, install its official version without graphics card support beside the usual one (119 MB, once), then restart Verity. It is used only while the block lasts, and is slower: a 380-page report can take an hour.

```powershell
.\.venv\Scripts\python.exe -m pip install --no-deps --target C:\verity-data\torch-cpu --index-url https://download.pytorch.org/whl/cpu torch==2.11.0 torchvision==0.26.0
```

## What it does not do

- It does not read charts or pictures, only text and tables. Scanned pages are read by OCR but cannot be highlighted.
- It works out changes only from table rows it can identify. Unusual tables are often declined.
- Phones and other computers can open it only through the secure link described above.
- Accounts keep people apart inside the app. The files in `C:\verity-data` are not encrypted, so anyone who can use your Windows login could open them.
- One question is answered at a time; others wait their turn.
- It has been measured mostly on one annual report. See `PROJECT_STATUS.md` for scores and known faults.

## For developers

| Command (`.\.venv\Scripts\python.exe -m …`) | Purpose |
|---|---|
| `pytest` | All tests, including the page in your installed Microsoft Edge |
| `scripts.load_test` | Ten users at once against the running app |
| `scripts.eval_answers`, `scripts.eval_retrieval` | Score answers and search (stop the app first) |
| `scripts.check_tables` | Compare extracted table figures with hand-read ones |
| `scripts.check_env` | Import every library and look for Windows blocks |

Set `$env:VERITY_E2E="1"` before `pytest tests/test_e2e.py` to include one run with the real models and the internet cut off.

Code is in `src`: `ingestion` (PDF to text and tables), `retriever` (search), `agent` (answers and checks), `api` (server, accounts, chats, highlighting, logs) and `eval` (scoring). The page is in `frontend`. Settings are listed in [.env.example](.env.example). Data is in `C:\verity-data`, outside OneDrive. Logs there hold timings and errors, never your questions.

Rules: no paid services, no GitHub Actions, and run tools as `python -m <tool>` because Smart App Control may block unsigned programs.
