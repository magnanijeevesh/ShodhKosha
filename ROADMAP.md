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
| 9 | Retraction warnings | Small |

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

Keep the .bib file of a collection up to date in an Overleaf project, using only
what works without a paid Overleaf plan:

- **From a web address:** ShodhKosha keeps the .bib file current in a place that
  gives a direct download link. In Overleaf the user adds it once with "From
  External URL" and presses Refresh after changes. Test this with a free account
  first, and find out which services give a link that keeps working.
- **By hand:** a button that exports the collection's .bib file and opens Overleaf,
  ready to upload.

Anyone who has the link can read the list of references, so ask before putting a
file online, and never include notes, tags or file locations in it.

## 9. Retraction warnings

Mark references that have been retracted, corrected or given an expression of
concern, and warn before one is cited or exported. Use the Retraction Watch data
that Crossref publishes, matched by DOI or PubMed number. Prefer downloading the
list and checking on this computer, so that the library's contents are not sent
anywhere. Check now and then, link to the notice, and let the user dismiss a
warning. No warning does not prove that a paper is sound.

## Not decided

SQL database sharing, Git integration, command-line tool,
customisable keyboard shortcuts.
