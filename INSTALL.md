# Installing ShodhKosha on Windows

**Most people do not need this guide.** To install the finished application with one
line, see [README.md](README.md#install-with-one-line). The steps below run ShodhKosha
from its source code.

This guide takes a Windows 10 or 11 PC from nothing to a working ShodhKosha.
Allow about 20 minutes, most of it downloads.

## 1. What you need

| Program | Needed for | Required? |
|---|---|---|
| Python 3.12 or newer | Running ShodhKosha | Yes |
| Git | Downloading the code | Yes |
| Ollama | AI summaries, tags, filing, chat | Recommended |
| Tesseract OCR | Searching scanned PDFs | Optional |

Open **PowerShell** and install them:

```powershell
winget install Python.Python.3.12
winget install Git.Git
winget install Ollama.Ollama
winget install UB-Mannheim.TesseractOCR
```

Close PowerShell and open it again so the new programs are found.

## 2. Get the code

```powershell
cd $HOME\Documents
git clone https://github.com/magnanijeevesh/ShodhKosha.git ShodhKosha
cd ShodhKosha
```

## 3. Install the Python libraries

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

The prompt now starts with `(.venv)`. If PowerShell refuses to run
`Activate.ps1`, run this once and try again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## 4. Download the AI model

```powershell
ollama pull llama3.2
```

This downloads about 2 GB once. For better folders and tags on a PC with a
graphics card, also run `ollama pull qwen2.5:7b` and pick it in ShodhKosha
under **Tools > Choose AI Model**.

## 5. Check the installation

```powershell
python -m unittest discover tests
```

The last line should be `OK`.

## 6. Start ShodhKosha

```powershell
python -m shodhkosha
```

Each later time, open PowerShell and run:

```powershell
cd $HOME\Documents\ShodhKosha
.venv\Scripts\Activate.ps1
python -m shodhkosha
```

## 7. Optional: build the downloadable application

```powershell
python packaging\build_app.py $HOME\ShodhKosha-build
```

This makes a `.zip` with `ShodhKosha.exe` on Windows, or a `.dmg` on a Mac
(`python packaging/build_app.py ~/ShodhKosha-build`). Each system can only build its
own version. To include Tesseract, add the folder of a conda-forge environment that has it
as a second argument (see `.github/workflows/build-application.yml`). Keep the output folder outside OneDrive. On Windows, keep the whole
`ShodhKosha` folder from the .zip together; the .exe needs the files beside it.

On GitHub, **Actions > Build application > Run workflow** builds both. Pushing a tag
such as `v0.1.0` also puts them in a draft release, to be checked and published by hand.

### Opening the downloaded application the first time

It is not signed with a paid Apple or Microsoft certificate, so the system warns once.

- **Mac** (Apple silicon, macOS 14.4 or newer): open the `.dmg` and drag ShodhKosha to
  Applications. Open it once, close the warning, then go to **System Settings > Privacy &
  Security** and choose **Open Anyway**.
- **Windows**: extract the `.zip`, start `ShodhKosha.exe`, then choose
  **More info > Run anyway**.

The AI is optional. **Tools > AI Setup (Optional)** opens the download pages of Ollama
and Hermes and downloads AI models (Qwen, Gemma, Llama, Mistral, DeepSeek, Phi or
any other by name) with a progress bar. Everything else, also OCR for
scanned PDFs, is included and works without them.

## Where your library is kept

```
C:\Users\<you>\ShodhKosha Library\
    library.sqlite3     the database
    papers\             the library's copy of every imported PDF
    markdown\           a Markdown copy of every PDF
    backups\            copies of the database
```

Copy that folder to back up everything. It is separate from the code, so
updating or reinstalling ShodhKosha does not touch it. Your chats are not in it:
they stay in `%APPDATA%\ShodhKosha`, private to you.

## Updating

```powershell
cd $HOME\Documents\ShodhKosha
git pull
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If you use the .exe, build it again after updating.

If several people share a library, update everyone at the same time. A new version
may upgrade the database (it saves a copy in `backups\` first), and older versions
cannot open an upgraded library.

## What uses the internet

Only these things, and all can be avoided:

- **Looking up details** sends a paper's DOI, arXiv number, PubMed number or ISBN
  to Crossref, arXiv, PubMed or Open Library. For new papers this is automatic;
  turn it off under **Tools > Look Up New Papers Automatically**.
- **Find Papers Online** sends the words you type to the services you tick.
- **Hermes Agent**, if you installed it and choose it in the Chat tab, downloads its
  own components and checks for its updates. Your papers go only to the local model.
- **Installing** the programs and the AI model in the steps above.

Reading, searching, annotating, OCR and all AI features run on your PC.

## Troubleshooting

| What you see | What to do |
|---|---|
| `python` is not recognized | Close and reopen PowerShell. If it persists, reinstall Python and tick "Add python.exe to PATH". |
| `No module named 'shodhkosha'` | Run the command from inside the `ShodhKosha` folder, the one that contains `shodhkosha` and `tests`. |
| `No module named 'PyQt6'` (or `pymupdf`) | The virtual environment is not active. Run `.venv\Scripts\Activate.ps1`, then `pip install -r requirements.txt`. |
| Status bar says "AI unavailable" | Start Ollama from the Start menu, then right-click a reference and choose **Re-analyze with AI**. |
| "The AI model ... is not installed" | Run `ollama pull llama3.2`. |
| Scanned PDFs cannot be searched | Install Tesseract (step 1) and restart ShodhKosha. |
| Read Aloud is greyed out | Your PyQt6 build lacks the speech component; the rest of the app is unaffected. |
| Save & Replace PDF fails | The PDF is open in another program such as Acrobat. Close it there and save again. |
| The .exe does not open | Run `dist\ShodhKosha\ShodhKosha.exe` from PowerShell to see the error message. |
