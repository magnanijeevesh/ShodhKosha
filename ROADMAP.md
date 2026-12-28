# Future plans

Agreed on 27 December 2026. Nothing here is built yet. The order is a suggestion:
small, useful steps first.

| # | Feature | Size |
|---|---|---|
| 1 | Journal abbreviations | Small |
| 2 | Reference from pasted text | Small |
| 3 | .bib from a LaTeX manuscript | Small |
| 4 | Full-text PDF finder | Medium |
| 5 | More search sources | Medium |
| 6 | Many citation styles, and citations in Word | Large |
| 7 | Browser button | Large |
| 8 | Overleaf connection | Medium |

## 1. Journal abbreviations

"Journal of the American Chemical Society" to "J. Am. Chem. Soc." and back, from a
list kept in the application, so it works offline. Choose full or short names when
exporting .bib files and copying citations; the library keeps the full name.

## 2. Reference from pasted text

Paste one or more references copied from a paper or an e-mail. Use the DOI, arXiv
number or PMID if there is one; otherwise search Crossref for the text and let the
user confirm the match. The local AI may help to split messy text, but details
should come from Crossref, not from the AI.

## 3. .bib from a LaTeX manuscript

Read a manuscript's .aux file (or its .tex files), collect the keys it cites, and
write a .bib with only those references. List keys that are not in the library.

## 4. Full-text PDF finder

For a reference without a PDF, look for a free, legal copy in open-access services
(for example Unpaywall, OpenAlex, Europe PMC and arXiv) and attach it after a check
that it is the right paper. Unpaywall asks for an e-mail address with each request:
the user must agree to that first. No way around paywalls.

## 5. More search sources

- INSPIRE and zbMATH: public services; start with these. Consider OpenAlex too.
- IEEE Xplore and Springer: need a free key that each user requests and enters.
- Google Scholar: has no official interface and blocks programs. Offer a button that
  opens the search in the browser instead, and import the .bib file from there.

## 6. Many citation styles, and citations in Word

- Styles: read CSL files, the open format also used by Zotero, so that thousands of
  journal styles can be used. Keep the present seven. Check licences and speed.
- Word: insert citations and a reference list that update together. Decide first
  between a Word add-in and a simpler way: write keys such as `[@smith2024]` in the
  document and let ShodhKosha make a finished copy.

## 7. Browser button

An extension for Chrome, Edge, Firefox and perhaps Safari: one click on a paper's
page saves the reference, and its PDF if the user may open it. Start with pages
that state their DOI or citation details, which most journals do. The extension
talks only to ShodhKosha on the same computer, which must accept requests from
the extension alone, not from any web page. Until then: paste the DOI.

## 8. Overleaf connection

Keep the .bib file of a collection up to date inside an Overleaf project. Overleaf
has no direct connection for programs like ours, but it allows these ways:

- **Synced folder** (paid Overleaf): Overleaf can sync projects with Dropbox.
  Linking a collection to a .bib file in the project's synced folder already uses
  what ShodhKosha has; add a guided set-up and test it.
- **Git** (paid Overleaf): the user pastes the project's Git address and a token
  from their Overleaf account. ShodhKosha fetches the project, changes only its own
  .bib file and sends it back. The token goes in the system's password store,
  never in the library or settings file. Tokens expire after a year. Stop and ask
  if the file was changed in Overleaf.
- **From a web address** (probably also free Overleaf): Overleaf reads the .bib from
  a link, and the user presses Refresh. The file must be online at a direct link,
  so anyone with the link could read the list of references: ask first.

Start with the synced folder and Git. It is enough if the project's owner has the
paid plan; a university may provide it.

## Not decided

SQL database sharing, Git integration, command-line tool,
customisable keyboard shortcuts.
