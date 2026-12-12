# Typer

Typer is a Windows desktop editor for Islamic studies notes and other documents that mix Latin-script text and Arabic. Write bilingual notes, follow a reference PDF beside your draft, and organize the project into pages, headings, and topics. Save the editable project as a `.786` file or export it to PDF or HTML.

![Typer editor with bilingual notes, the reference PDF, and the summary panel](docs/screenshots/editor.png)

## Install and run

Use 64-bit Windows and Python 3.12. From the repository directory, run these commands in PowerShell.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\Typer.py
```

Select **Project → New project…** to create a document or **Project → Open project…** to open an existing `.786` file. The editor, the demo, the reference viewer, and document export work offline without API credentials or research databases. Audio recording uses a Windows input device.

## Try the demo

[Download demo.786](demo.786) or run these commands from the repository directory to work on a copy.

```powershell
if (-not (Test-Path -LiteralPath .\demo-copy.786)) {
    Copy-Item -LiteralPath .\demo.786 -Destination .\demo-copy.786
}
.\.venv\Scripts\python.exe .\Typer.py .\demo-copy.786
```

If Typer reopens your last project, use **Project → Open project…** and select `demo-copy.786`.

1. If either pane is hidden, use **View → Display viewer…** to show the sample's embedded reference PDF or **View → Summary panel…** to show the headings beside the editor.
2. Open **View → Open Navigator…** to see the filled page range and jump to its start or end. The sample moves from *Reading a bilingual text* to *Build a glossary* and *Prepare the handout*.
3. Open **Edit → Search…** and search for `glossary` to find matches throughout the notes. Click a result to jump to its page.
4. Use the **…** button below the reference viewer to open the topics dialog and see the tags for the current page.
5. Open **Export → Export to PDF…** and select **All pages** to export the full demo. Use **Export → Export to HTML…** to write the notes as HTML.

### Interface captures

- [Document search](docs/screenshots/document-search.png)
- [Topics](docs/screenshots/topics.png)
- [Document navigation](docs/screenshots/document-navigation.png)
- [PDF export](docs/screenshots/pdf-export.png)
- [Settings](docs/screenshots/preferences.png)
- [Grammar preferences](docs/screenshots/preferences-grammar.png)
- [Grammar correction](docs/screenshots/grammar-correction.png) shows a local LanguageTool suggestion in the editor’s context menu.
- [Quran search](docs/screenshots/quran-search.png)
- [Quran quotation](docs/screenshots/quran-quote.png)
- [Hadith search](docs/screenshots/hadith-search.png)
- [Arabic lexicon](docs/screenshots/lexicon.png)

The Quran screenshots use verses from Al-Ikhlāṣ (112:1–4), sourced from Tanzil Quran Text (Uthmani v1.1), © 2007–2021 Tanzil Project, under Creative Commons Attribution 3.0. [Tanzil Project](https://tanzil.net/), [Tanzil text license](https://tanzil.net/docs/text_license).

The hadith screenshot shows a short Arabic excerpt from Ṣaḥīḥ al-Bukhārī, Book 1, hadith 1. The lexicon screenshot uses an original example definition. [Hadith reference](https://sunnah.com/bukhari:1).

## Work with your own notes

- **Write and format.** Use the **Format** menu for headings, alignment, lists, and inline styles. The summary panel follows the document headings. The `²` key on keyboards that have it transliterates selected text into Arabic or toggles transliteration while typing.
- **Work alongside a PDF.** Save your project, then use **Project → Load reference…** to add a PDF. The project embeds the reference so it travels with your notes. Use **View → Display viewer…** to show the PDF beside the editor.
- **Find and organize.** The search dialog offers whole-word and regular-expression matching, replacement, and an option to ignore Arabic vowel marks. Use the navigator to move between pages and assign topics from the reference pane.
- **Record audio.** Select an input device and storage directory in **Settings**. **Tools → Start Listening…** starts recording and adds a marker to the notes. Invoke the action again to stop. Keep the `.ogg` recording files when moving a project that refers to them. Playback from a note marker uses PotPlayer. Typer looks for `PotPlayerMini64.exe` or `PotPlayerMini.exe` on `PATH`, then tries the standard installation under Program Files.
- **Export a reading copy.** PDF export supports all pages, a range, or a custom list. For example, enter `1;3:5` for page 1 and pages 3 through 5. Use a new destination when exporting HTML for a fresh copy.
- **Set up your workspace.** Settings cover the interface language, theme, editor fonts, toolbars, shortcuts, and custom styles. The interface includes English, Arabic, French, Spanish, and Urdu translations.

### Default shortcuts

| Action | Shortcut |
| --- | --- |
| New / open / save project | `Ctrl+N` / `Ctrl+O` / `Ctrl+S` |
| Add a reference PDF | `Ctrl+R` |
| Find in notes | `Ctrl+F` |
| Open Navigator | `Alt+E` |
| Show the reference viewer / summary panel | `F2` / `F6` |
| Open Settings | `F3` |
| Look up Quran text / insert a Quran quotation | `Ctrl+Alt+C` / `Alt+C` |
| Open Lane's Lexicon / hadith search | `F4` / `F5` |
| Open Tahsin | `Ctrl+T` |

## Optional research databases

Use Typer-compatible SQLite databases you have permission to use. Create the `rsc` directory if needed, then put each file at the path shown below before launching Typer.

| Path from the repository root | Feature |
| --- | --- |
| `rsc/quran.db` | Quran search and quotation. Open **Tools → Insert from / Jump to Quran…** and enter a reference such as `2:4` or `2:4-8`. |
| `rsc/hadith.db` | Hadith search, filtering, and insertion. |
| `rsc/lexicon.db` | Lane's Lexicon lookup by Arabic root. |
| `rsc/lang.db` | Legacy language lookup data. |

A compatible legacy typing corpus can also be placed at `%LOCALAPPDATA%\Typer\corpus.db`. Typer reads project notes and the embedded PDF directly from the demo even when these optional datasets are absent.

## Optional writing assistance

### LanguageTool grammar checking

In **Settings → Global Settings**, select **Enable Grammar Checking**. Use **Grammar Settings** to launch a local LanguageTool server or connect to a server you run.

- For auto-start, install LanguageTool and a compatible Java runtime, then choose the installation directory containing `languagetool-server.jar`. The default installation directory is `tools/LanguageTool`. Set `LANGUAGETOOL_HOME` to override the directory in Settings.
- For a server you run, clear **Auto-start LanguageTool server** and enter its host and port. The default local address is `127.0.0.1:8081`. Typer sends text to the configured endpoint for analysis.
- Right-click an underlined issue in the editor to see an explanation and available replacements or to ignore its rule.

### Tahsin with Ollama

Install Ollama, start its local server, and pull a model before using Tahsin. The default model is `gemma3` and the default local address is `localhost:11434`.

```powershell
ollama pull gemma3
```

Open **Tools → Open Tahsin** to review suggested edits. The **Tahsin Settings** tab controls the model and correction behavior.

### Gemini formatting

Select the text to process and press `Alt+F`. Typer sends the selected text to Google's Gemini service for formatting. Set `GEMINI_API` in the environment of the process that launches Typer. To enter a key for the current PowerShell session without echoing it to the terminal, use these commands.

```powershell
$key = Read-Host "Gemini API key" -AsSecureString
$env:GEMINI_API = [System.Net.NetworkCredential]::new("", $key).Password
Remove-Variable key
.\.venv\Scripts\python.exe .\Typer.py
```

If `GEMINI_API` is already set as a Windows user environment variable, open a fresh PowerShell session before launching the app. Keep credentials out of project files and source control.

## Project files and settings

`.786` is an unencrypted SQLite format for the editable document. A project can contain notes, page metadata, topics, and the embedded reference PDF. Global preferences live in `%LOCALAPPDATA%\Typer\config.yaml`. Recordings use the audio directory selected in Settings.

## Development

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

Use `tests/test_grammar.py` for focused tests of the grammar manager and server launch behavior.

- [Typer.py](Typer.py) starts the app and defines the main window.
- [UI/](UI/) contains the editor, dialogs, toolbars, and research interfaces.
- [tools/](tools/) contains persistence, formatting, export, audio, and optional service integrations.
- [lang/](lang/) contains the interface translation files.
- [tests/](tests/) contains the automated tests.

## License and data

Typer's source is available for inspection. Contact the repository owner for permission to reuse or redistribute it. Optional third-party corpora and services are subject to their own terms.
